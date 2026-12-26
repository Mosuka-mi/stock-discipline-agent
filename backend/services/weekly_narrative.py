"""AI 周报：把确定性周报喂给模型，生成一份结构化的交易纪律周报。

边界与 postmortem 一致：**统计归规则，叙事归模型**。
模型只能引用输入里的数字；校验不过就重试一次，仍不过/调用失败则降级为
确定性文案（fallback），保证接口永远有可展示的结果。

纯函数部分（build_messages / parse_narrative / fallback_narrative）不联网，
单测覆盖；模型调用在文件末尾。
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

from services.narrative_common import (
    DISCLAIMER,
    check_texts,
    display_report,
    extract_json,
    get_client,
)

__all__ = [
    "FIELDS",
    "SYSTEM_PROMPT",
    "build_messages",
    "parse_narrative",
    "fallback_narrative",
    "generate_weekly_narrative",
]

FIELDS = (
    "headline",
    "overview",
    "discipline_review",
    "behavior_patterns",
    "outcome_review",
    "best_trade",
    "worst_trade",
    "week_over_week",
    "next_week_actions",
    "data_gaps",
    "disclaimer",
)

SYSTEM_PROMPT = """你是交易纪律周报助手。你的任务是把已经算好的统计数据讲清楚，不是重新判分、不是推荐股票。

硬性规则：
1. 只能引用【确定性周报】【本周交易明细】【上周摘要】里出现的数字与事实；不得编造、不得用常识补全。
2. 不预测涨跌、不给买卖指令、不推荐具体标的、不写目标价/止损价；可以给「纪律动作」（如把下单推迟、先算仓位、写理由）。
3. 严格区分事实与推断：推断必须写明「可能」；样本不足时必须明说，不得下结论。
4. 合规对照按「零命中」分组：outcome.clean/ok（hits 为空） vs outcome.violated/bad（任意命中），
   只统计买入笔；卖出笔的 T+5 含义是「卖出之后怎么走」（sell_side 单独描述，正值=卖飞、负值=避损），
   不要混进买入收益。verdict=ok 仍可能命中 warn/note 级规则（如 chase_top 扣 15 分 = 85 分 ok），
   所以 compliance.clean_rate_pct 才是零命中率，compliance.rate_pct 是 verdict=ok 占比；
   top_rules 带 level 且包含 warn/note，by_day/by_stock.flagged 是 risky+violation，三者不要当成数据错误。
   best_trade/worst_trade 以 deterministic 报告里的字段为准（只在买入笔里选）。
5. 如果输入里包含 [演示] 标记的交易，必须在 data_gaps 里说明「行情真实、决策为模拟」。
6. 缺失数据写进 data_gaps（优先引用 deterministic report.data_gaps）；没有上周数据就明说，不要编。
   以下字段存在时必须说明：policy_versions/mixed_policy（跨策略版本不可直接比较）、
   rule_coverage/missing_rule_audit/unmeasured_total（零命中不等于规则全部通过）、
   pending_t20/not_computed（后验窗口状态）。
7. 提到规则时写中文名（用输入里的 label，如「单票仓位超限」），不要写内部英文 id；提到股票时写中文名，代码只放在括号里。
8. 输出一个 JSON 对象，不要 markdown、不要额外文字。字段固定为：
{
  "headline": "一句话结论（带本周最重要的数字）",
  "overview": "本周交易与合规概览：笔数、买卖、合规率、评分范围、待补数据",
  "discipline_review": "纪律执行：命中的规则、次数、扣分、代表交易与证据",
  "behavior_patterns": ["按证据归纳的行为模式，如追高、超仓、拖延止损、频繁交易"],
  "outcome_review": "合规 vs 违规的 T+5 / 回撤 / 胜率对照；样本不足要说明",
  "best_trade": "本周最好的一笔（按后验收益或纪律执行），没有就明说",
  "worst_trade": "本周最差的一笔（回撤或违规）",
  "week_over_week": "与上周对比（笔数、合规率、违规次数、T+5）；没有上周数据就明说",
  "next_week_actions": ["下周可执行的纪律动作，3~5 条，不要买卖建议"],
  "data_gaps": ["数据缺口：T+5 未满、样本不足、上周缺失、演示数据等"],
  "disclaimer": "免责声明"
}"""


def _rule_family(rule: str) -> str:
    if rule.startswith("chase_"):
        return "chase"
    if rule in ("over_position", "overtrade"):
        return "position"
    if rule in ("panic_sell", "late_stop_loss"):
        return "exit"
    if rule == "revenge_trade":
        return "behavior"
    return "record"


def build_messages(
    report: dict,
    trades: list[dict],
    prev_report: dict | None = None,
) -> list[dict]:
    """同一份输入永远得到同一段 prompt。"""
    lines = []
    for t in trades:
        hits = "、".join(
            f"{h.get('label') or h.get('rule', '')}({h.get('level') or ''})".strip("()")
            for h in t.get("hits") or []
        ) or "无"
        lines.append(
            f"- {t.get('ts')} {t.get('side')} {t.get('code')} {t.get('name') or ''}"
            f" score={t.get('score')} verdict={t.get('verdict')} hits={hits}"
            f" price={t.get('price')} qty={t.get('qty')}"
            f" pos_after={t.get('position_pct_after')}"
            f" pnl={t.get('pnl_pct')} hold_days={t.get('hold_days')}"
            f" day_change={t.get('day_change')} ma20_dev={t.get('ma20_dev')}"
            f" ret_t1={t.get('ret_t1')} ret_t3={t.get('ret_t3')}"
            f" ret_t5={t.get('ret_t5')} ret_t20={t.get('ret_t20')}"
            f" excess_t5={t.get('excess_t5')} max_dd_5={t.get('max_dd_5')}"
            f" policy_v={t.get('policy_version')}"
            f" reason={t.get('reason') or '无'}"
        )

    blocks = [
        "【确定性周报】\n" + json.dumps(display_report(report), ensure_ascii=False, indent=2),
        "【本周交易明细】\n" + ("\n".join(lines) if lines else "无"),
        "【上周摘要】\n" + (json.dumps(display_report(prev_report), ensure_ascii=False, indent=2)
                          if prev_report else "无"),
        "【数据口径】\n"
        "行情与评分来自系统统计；交易决策为真实记录"
        + ("，其中包含 [演示] 模拟交易" if any(
            str(t.get("reason") or "").startswith("[演示]") for t in trades) else "")
        + "。",
    ]
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "\n\n".join(blocks) + "\n\n请输出固定字段的 JSON。"},
    ]


def parse_narrative(
    text: str,
    report: dict,
    trades: list[dict],
    prev_report: dict | None = None,
) -> dict[str, Any]:
    """校验模型输出：字段齐全、非空、不给买卖建议、数字必须来自输入。"""
    payload = extract_json(text)

    missing = [f for f in FIELDS if f not in payload]
    extra = [k for k in payload if k not in FIELDS]
    if missing or extra:
        raise ValueError(f"字段不符：缺少 {missing}，多余 {extra}")

    for field in FIELDS:
        value = payload[field]
        if field in ("behavior_patterns", "next_week_actions", "data_gaps"):
            if not isinstance(value, list) or any(not isinstance(x, str) for x in value):
                raise ValueError(f"{field} 必须是字符串数组")
            continue
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} 必须是非空字符串")

    if not payload["behavior_patterns"]:
        raise ValueError("behavior_patterns 不能为空")
    if not payload["next_week_actions"]:
        raise ValueError("next_week_actions 不能为空")

    check_texts(payload, FIELDS, report, trades, prev_report)
    return payload


def fallback_narrative(
    report: dict,
    trades: list[dict],
    prev_report: dict | None = None,
) -> dict[str, Any]:
    """确定性兜底文案：LLM 失败/校验不过时使用，保证接口有结果。"""
    count = report.get("count") or {}
    comp = report.get("compliance") or {}
    score = report.get("score") or {}
    outcome = report.get("outcome") or {}
    total = count.get("total") or 0
    rate = comp.get("clean_rate_pct")
    if rate is None:
        rate = comp.get("rate_pct")
    top = report.get("top_rules") or []

    headline = f"第 {report['week']['iso_week']} 周：{total} 笔交易"
    if rate is not None:
        headline += f"，零命中率 {rate}%"
    if comp.get("insufficient_sample"):
        headline += "（样本不足）"

    overview = (
        f"本周共 {total} 笔（买入 {count.get('buy', 0)} / 卖出 {count.get('sell', 0)}）；"
        + (f"零命中 {comp.get('clean', 0)} 笔、仅提示级 {comp.get('warn_only', 0)} 笔、"
           f"含硬性违规 {comp.get('violation_hits', 0)} 笔；"
           if comp.get("clean") is not None else "")
        + (f"评分均值 {score['mean']}（最低 {score['min']} / 最高 {score['max']}）；"
           if score.get("mean") is not None else "评分暂缺；")
        + f"待补 T+5 {report.get('pending', 0)} 笔。"
    )

    if top:
        discipline = "命中规则：" + "；".join(
            f"{r.get('label') or r['rule']} × {r['count']}（原始扣 {r['penalty_sum']}）" for r in top
        ) + f"。原始扣分合计 {report.get('penalty_total', 0)}"
        if report.get("applied_penalty_total") is not None:
            discipline += f"，按类别封顶后实际扣分 {report.get('applied_penalty_total', 0)}"
        discipline += "。"
    else:
        discipline = "本周没有命中任何规则。"

    patterns: list[str] = []
    families: dict[str, int] = {}
    for r in top:
        families[_rule_family(r["rule"])] = families.get(_rule_family(r["rule"]), 0) + r["count"]
    label = {"chase": "追高类", "position": "仓位与频率类", "exit": "卖出纪律类",
             "behavior": "反手类", "record": "记录类"}
    for key in ("chase", "position", "exit", "behavior", "record"):
        if families.get(key):
            patterns.append(f"{label[key]}规则命中 {families[key]} 次")
    for day in report.get("by_day") or []:
        if day.get("total", 0) >= 3:
            patterns.append(f"{day['date']} 集中交易 {day['total']} 笔")
    if not patterns:
        patterns.append("本周没有明显的重复行为模式。")

    sell_side = report.get("sell_side") or {}
    if outcome.get("comparable"):
        ok, bad = outcome.get("ok") or {}, outcome.get("bad") or {}
        outcome_text = (
            f"合规组（零命中）{ok.get('n')} 笔，T+5 均值 {ok.get('mean_ret_t5')}%，胜率 {ok.get('win_rate_pct')}%；"
            f"违规组（任意命中）{bad.get('n')} 笔，T+5 均值 {bad.get('mean_ret_t5')}%，胜率 {bad.get('win_rate_pct')}%；"
            f"基准 T+5 {outcome.get('bench_mean_ret_t5')}%。"
        )
    else:
        ok, bad = outcome.get("ok") or {}, outcome.get("bad") or {}
        outcome_text = (
            "样本不足，只给明细："
            f"合规组 {ok.get('n', 0)} 笔、违规组 {bad.get('n', 0)} 笔；"
            "两组各需达到最少样本才给对照结论。"
        )
    if sell_side.get("n_outcome"):
        outcome_text += (
            f"卖出笔 {sell_side.get('n_outcome')} 笔，卖出后 T+5 均值 "
            f"{sell_side.get('mean_post_sell_ret_t5')}%（正值=卖飞，负值=避损）。"
        )

    best = report.get("best_trade")
    best_text = (
        f"{best.get('name') or best.get('code')}（{best.get('code')}）：T+5 {best['ret_t5']}%"
        if best else "本周没有可比较的后验收益。"
    )

    worst = report.get("worst_trade")
    worst_text = (
        f"{worst.get('name')}（{worst.get('code')}）：5 日最大浮亏 {worst.get('max_dd_5')}%"
        if worst else "本周没有可比较的回撤数据。"
    )

    if prev_report:
        prev_count = (prev_report.get("count") or {}).get("total") or 0
        prev_comp = prev_report.get("compliance") or {}
        prev_rate = prev_comp.get("clean_rate_pct")
        if prev_rate is None:
            prev_rate = prev_comp.get("rate_pct")
        wow = (
            f"上周 {prev_count} 笔、零命中率 {prev_rate}%；"
            f"本周 {total} 笔、零命中率 {rate}%。"
        )
    else:
        wow = "缺少上周数据，无法做环比。"

    actions: list[str] = []
    if families.get("chase"):
        actions.append("追高类规则命中最多：下单前先看当日涨幅与均线偏离，超过阈值就推迟到次日。")
    if families.get("position"):
        actions.append("先算仓位再下单：单票不超过上限，每天不超过计划笔数。")
    if families.get("exit"):
        actions.append("卖出纪律：下单前写清止损线，触发后按计划执行，不拖到第 5 天以后。")
    if families.get("behavior"):
        actions.append("反手：卖出后至少隔一个交易日再决定是否买回。")
    if families.get("record"):
        actions.append("每笔交易写满 8 字以上的理由，包含触发条件与失效条件。")
    if not actions:
        actions.append("保持当前纪律，继续完整记录每笔交易。")

    gaps: list[str] = list(report.get("data_gaps") or [])
    if not prev_report:
        gaps.append("缺少上周数据，无法做环比。")
    if any(str(t.get("reason") or "").startswith("[演示]") for t in trades) and not any(
        "模拟交易" in g for g in gaps
    ):
        gaps.append("本周包含 [演示] 模拟交易：行情真实、决策为模拟。")

    return {
        "headline": headline,
        "overview": overview,
        "discipline_review": discipline,
        "behavior_patterns": patterns,
        "outcome_review": outcome_text,
        "best_trade": best_text,
        "worst_trade": worst_text,
        "week_over_week": wow,
        "next_week_actions": actions,
        "data_gaps": gaps,
        "disclaimer": DISCLAIMER,
    }


async def generate_weekly_narrative(
    report: dict,
    trades: list[dict],
    prev_report: dict | None = None,
    model: str | None = None,
    user_id: int | None = None,
) -> dict[str, Any]:
    """调模型；校验失败重试一次，仍失败或调用异常则降级为确定性文案。"""
    from services.llm_config import chat_model

    messages = build_messages(report, trades, prev_report)
    resolved_model = model or chat_model()
    last_error: Exception | None = None
    raw = ""

    for _ in range(2):
        try:
            started = time.perf_counter()
            resp = await get_client().chat.completions.create(
                model=resolved_model,
                messages=messages,
                temperature=0.2,
            )
            try:
                from services.llm_usage import record_usage_async

                await record_usage_async(
                    phase="weekly", route="weekly", model=resolved_model,
                    user_id=user_id, usage=getattr(resp, "usage", None),
                    latency_ms=int((time.perf_counter() - started) * 1000),
                )
            except Exception as exc:
                print(f"[usage] 记录周报调用失败（忽略）: {exc}")
            raw = resp.choices[0].message.content or ""
            narrative = parse_narrative(raw, report, trades, prev_report)
            return {
                "narrative": narrative,
                "raw": raw,
                "messages": messages,
                "model": resolved_model,
                "fallback": False,
                "fallback_reason": None,
            }
        except ValueError as exc:
            last_error = exc
            messages = messages + [
                {"role": "assistant", "content": raw},
                {"role": "user", "content": f"输出不合格：{exc}。只输出修正后的 JSON，不要解释。"},
            ]
        except Exception as exc:          # 网络/网关异常：直接兜底，不再重试
            last_error = exc
            break

    return {
        "narrative": fallback_narrative(report, trades, prev_report),
        "raw": raw,
        "messages": messages,
        "model": resolved_model,
        "fallback": True,
        "fallback_reason": str(last_error) if last_error else "unknown",
    }