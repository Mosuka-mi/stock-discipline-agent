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
import re
from typing import Any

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

DISCLAIMER = "本报告由规则统计与模型叙事生成，不构成投资建议；行情与评分均可追溯。"

_ADVICE = re.compile(
    r"(?:建议|应当|应该|务必|推荐)[^。；\n]{0,8}?(?:买入|卖出|加仓|减仓|清仓|抄底|追高|目标价|止损价)"
    r"|目标价|止损价"
)

# 前面不是数字/字母时才把 '-' 当负号：日期 2026-09-07 里的 -09 不是数字 -9
_NUMBER = re.compile(r"(?<![\dA-Za-z])-?\d+(?:\.\d+)?")

SYSTEM_PROMPT = """你是交易纪律周报助手。你的任务是把已经算好的统计数据讲清楚，不是重新判分、不是推荐股票。

硬性规则：
1. 只能引用【确定性周报】【本周交易明细】【上周摘要】里出现的数字与事实；不得编造、不得用常识补全。
2. 不预测涨跌、不给买卖指令、不推荐具体标的、不写目标价/止损价；可以给「纪律动作」（如把下单推迟、先算仓位、写理由）。
3. 严格区分事实与推断：推断必须写明「可能」；样本不足时必须明说，不得下结论。
4. 合规/违规的收益对照只统计买入笔；卖出笔的 T+5 含义是「卖出之后怎么走」，不要混在一起。
   口径说明：verdict=ok 仍可能命中 warn 级规则（如 no_reason 扣 5 分），这不矛盾；compliance 按 verdict 统计，top_rules 是命中次数，by_day/by_stock.flagged 是 risky+violation，三者不要当成数据错误。
5. 如果输入里包含 [演示] 标记的交易，必须在 data_gaps 里说明「行情真实、决策为模拟」。
6. 缺失数据写进 data_gaps；没有上周数据就明说，不要编。
7. 输出一个 JSON 对象，不要 markdown、不要额外文字。字段固定为：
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
        hits = "、".join(h.get("rule", "") for h in t.get("hits") or []) or "无"
        lines.append(
            f"- {t.get('ts')} {t.get('side')} {t.get('code')} {t.get('name') or ''}"
            f" score={t.get('score')} verdict={t.get('verdict')} hits={hits}"
            f" price={t.get('price')} qty={t.get('qty')}"
            f" pos_after={t.get('position_pct_after')}"
            f" pnl={t.get('pnl_pct')} hold_days={t.get('hold_days')}"
            f" day_change={t.get('day_change')} ma20_dev={t.get('ma20_dev')}"
            f" ret_t5={t.get('ret_t5')} max_dd_5={t.get('max_dd_5')}"
            f" reason={t.get('reason') or '无'}"
        )

    blocks = [
        "【确定性周报】\n" + json.dumps(report, ensure_ascii=False, indent=2),
        "【本周交易明细】\n" + ("\n".join(lines) if lines else "无"),
        "【上周摘要】\n" + (json.dumps(prev_report, ensure_ascii=False, indent=2)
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


def _extract_json(text: str) -> dict:
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE)
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型输出里没有 JSON 对象")
    try:
        payload = json.loads(raw[start:end + 1])
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON 无法解析：{exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("顶层必须是对象")
    return payload


def _norm_number(token: str) -> str:
    token = token.strip().replace(",", "").replace("%", "").replace("+", "")
    try:
        value = float(token)
    except ValueError:
        return token
    if value == int(value):
        return str(int(value))
    return f"{value:.4f}".rstrip("0").rstrip(".")


def _allowed_numbers(
    report: dict,
    trades: list[dict],
    prev_report: dict | None = None,
) -> set[str]:
    blobs = [
        json.dumps(report, ensure_ascii=False),
        json.dumps(trades, ensure_ascii=False, default=str),
    ]
    if prev_report:
        blobs.append(json.dumps(prev_report, ensure_ascii=False, default=str))

    allowed: set[str] = set()
    for blob in blobs:
        allowed |= {_norm_number(x) for x in _NUMBER.findall(blob)}

    # 叙事会做简单环比（本周 70 - 上周 5 = 多 65 分），这些推导值也应放行；
    # 只允许「输入里两个数」的和/差/均值，避免整段数字随便编。
    values = []
    for token in allowed:
        try:
            values.append(float(token))
        except ValueError:
            continue
    derived: set[str] = set()
    for i, a in enumerate(values):
        for b in values[i + 1:]:
            derived.add(_norm_number(str(a + b)))
            derived.add(_norm_number(str(a - b)))
            derived.add(_norm_number(str(b - a)))
            derived.add(_norm_number(str(round((a + b) / 2, 4))))
    allowed |= derived

    # 序数、阈值、星期等常见整数；不在集合里的数字（如 987.65）会被判为编造
    allowed |= {str(i) for i in range(0, 32)}
    allowed |= {"100", "250", "20", "10", "5", "3"}
    return allowed


def parse_narrative(
    text: str,
    report: dict,
    trades: list[dict],
    prev_report: dict | None = None,
) -> dict[str, Any]:
    """校验模型输出：字段齐全、非空、不给买卖建议、数字必须来自输入。"""
    payload = _extract_json(text)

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

    for field in FIELDS:
        value = payload[field]
        texts = [value] if isinstance(value, str) else value
        for item in texts:
            if _ADVICE.search(item):
                raise ValueError(f"{field} 含买卖建议/目标价，违反边界")

    allowed = _allowed_numbers(report, trades, prev_report)
    for field in FIELDS:
        value = payload[field]
        texts = [value] if isinstance(value, str) else value
        for item in texts:
            for token in _NUMBER.findall(item):
                if _norm_number(token) not in allowed:
                    raise ValueError(f"{field} 出现输入里没有的数字 {token}")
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
    rate = comp.get("rate_pct")
    top = report.get("top_rules") or []

    headline = f"第 {report['week']['iso_week']} 周：{total} 笔交易"
    if rate is not None:
        headline += f"，合规率 {rate}%"
    if comp.get("insufficient_sample"):
        headline += "（样本不足）"

    overview = (
        f"本周共 {total} 笔（买入 {count.get('buy', 0)} / 卖出 {count.get('sell', 0)}）；"
        + (f"评分均值 {score['mean']}（最低 {score['min']} / 最高 {score['max']}）；"
           if score.get("mean") is not None else "评分暂缺；")
        + f"待补 T+5 {report.get('pending', 0)} 笔。"
    )

    if top:
        discipline = "命中规则：" + "；".join(
            f"{r['rule']} × {r['count']}（扣 {r['penalty_sum']}）" for r in top
        ) + f"。合计扣分 {report.get('penalty_total', 0)}。"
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

    if outcome.get("comparable"):
        ok, bad = outcome.get("ok") or {}, outcome.get("bad") or {}
        outcome_text = (
            f"合规组 {ok.get('n')} 笔，T+5 均值 {ok.get('mean_ret_t5')}%，胜率 {ok.get('win_rate_pct')}%；"
            f"违规组 {bad.get('n')} 笔，T+5 均值 {bad.get('mean_ret_t5')}%，胜率 {bad.get('win_rate_pct')}%；"
            f"基准 T+5 {outcome.get('bench_mean_ret_t5')}%。"
        )
    else:
        ok, bad = outcome.get("ok") or {}, outcome.get("bad") or {}
        outcome_text = (
            "样本不足，只给明细："
            f"合规组 {ok.get('n', 0)} 笔、违规组 {bad.get('n', 0)} 笔；"
            "两组各需达到最少样本才给对照结论。"
        )

    rets = [t for t in trades if t.get("ret_t5") is not None]
    if rets:
        best = max(rets, key=lambda t: t["ret_t5"])
        best_text = f"{best.get('name') or best.get('code')}（{best.get('code')}）：T+5 {best['ret_t5']}%"
    else:
        best_text = "本周没有可比较的后验收益。"

    worst = report.get("worst_trade")
    worst_text = (
        f"{worst.get('name')}（{worst.get('code')}）：5 日最大浮亏 {worst.get('max_dd_5')}%"
        if worst else "本周没有可比较的回撤数据。"
    )

    if prev_report:
        prev_count = (prev_report.get("count") or {}).get("total") or 0
        prev_rate = (prev_report.get("compliance") or {}).get("rate_pct")
        wow = (
            f"上周 {prev_count} 笔、合规率 {prev_rate}%；"
            f"本周 {total} 笔、合规率 {rate}%。"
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

    gaps: list[str] = []
    if report.get("pending"):
        gaps.append(f"{report['pending']} 笔交易的 T+5 尚未满窗口。")
    if comp.get("insufficient_sample"):
        gaps.append("本周样本不足，合规率与收益对照仅作参考。")
    if not prev_report:
        gaps.append("缺少上周数据，无法做环比。")
    if any(str(t.get("reason") or "").startswith("[演示]") for t in trades):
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


_client = None


def _get_client():
    global _client
    if _client is None:
        from openai import AsyncOpenAI

        _client = AsyncOpenAI(
            api_key=os.getenv("Qwen_API_KEY"),
            base_url=os.getenv("Qwen_CHAT_BASE_URL"),
        )
    return _client


async def generate_weekly_narrative(
    report: dict,
    trades: list[dict],
    prev_report: dict | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    """调模型；校验失败重试一次，仍失败或调用异常则降级为确定性文案。"""
    messages = build_messages(report, trades, prev_report)
    last_error: Exception | None = None
    raw = ""

    for _ in range(2):
        try:
            resp = await _get_client().chat.completions.create(
                model=model or os.getenv("MODEL"),
                messages=messages,
                temperature=0.2,
            )
            raw = resp.choices[0].message.content or ""
            narrative = parse_narrative(raw, report, trades, prev_report)
            return {
                "narrative": narrative,
                "raw": raw,
                "messages": messages,
                "model": model or os.getenv("MODEL"),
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
        "model": model or os.getenv("MODEL"),
        "fallback": True,
        "fallback_reason": str(last_error) if last_error else "unknown",
    }