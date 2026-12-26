"""事后评价：让 LLM 结合行业、板块热度、后验收益讲清楚一笔交易，但不许改分。

边界只有一条，但必须写死：**评分归规则，叙事归模型**。
本模块的输出只用于解释与归因，永远不回写 `score` / `verdict`。

两个时点口径必须分开，否则评价会变成后见之明：

- 当时视角：只喂 as_of 不晚于成交时点（盘中按当日 15:00 收盘算）的数据
- 事后视角：成交之后的走势与结果（判断「后来发生了什么」）

板块热度（成交额分位、主力净流入、涨停家数等）只描述「当时有多拥挤」，
不构成「买得对」的证据——它比行业景气度更可核对，但同样不能用来豁免违规。

纯函数部分不联网、不查库；真正的模型调用放在文件末尾，依赖延迟导入。
"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import date, datetime

__all__ = [
    "FIELDS",
    "build_messages",
    "review_text_from_row",
    "parse_evaluation",
    "pick_industry",
    "evaluate_postmortem",
]

FIELDS = (
    "discipline",
    "attribution",
    "context_at_the_time",
    "what_happened",
    "lesson",
    "data_gaps",
)

_MISSING = "数据缺失（不要编造，写进 data_gaps）"

# A 股收盘时间：此前成交的，看不到当日的成交额/资金流终值
_CLOSE_HOUR = 15

# 只拦明确的「改写分数」表述；引用原文里的分数不算，否则会大量误杀
_SCORE_REWRITE = re.compile(
    r"(?:评分|分数|score)\s*(?:应?改为|应?改成|调整为|修正为)\s*\d+", re.IGNORECASE
)

SYSTEM_PROMPT = """你是交易复盘助手。你的任务是把已经算好的事实讲清楚，不是重新判分。

硬性规则：
1. 评分、定级、命中规则全部来自【评分卡】，不得修改、不得新增或删除命中项。
2. discipline 字段只能复述命中规则与证据，并至少引用一个规则 id（如 chase_top）。
3. 板块热度只能出现在 attribution / context_at_the_time 字段，不得用来解释 discipline。
   热度描述的是「当时有多拥挤」，不是「买得对」：热度越高，越可能是最差的入场点。
   不得把「板块很热」当作违规的豁免理由，也不得据此推断后续涨跌。
4. 严格区分「当时可得」与「事后发生」：输入里的 as_of 是数据截止日，
   晚于成交时点的数据已由程序丢弃；不要用后来才知道的信息评价当时的决定。
5. 板块热度里的资金流、成交额分位多由数据源推算，有口径误差，不得当成精确事实。
6. 缺数据就写进 data_gaps，不得编造数字、不得用常识补全。
7. 不给买卖指令、不预测涨跌、不评价用户这个人。

只输出一个 JSON 对象，不要任何额外文字、不要 markdown 代码块。字段固定为：
{
  "discipline": "复述纪律结论，引用命中的规则 id 与证据",
  "attribution": "收益/亏损里板块 beta、热度贡献、个股 alpha、运气各占多少（定性即可）",
  "context_at_the_time": "成交时点上可得的板块位置与热度（拥挤度）",
  "what_happened": "成交之后的走势，与板块指数/基准的对比",
  "lesson": "一句可执行的下次动作",
  "data_gaps": ["缺失或过期的数据，逐条列出"]
}"""


def _as_date(value) -> date:
    """date / datetime / ISO 字符串 → date；naive datetime 按本地日期处理。"""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return datetime.fromisoformat(str(value)[:10]).date()


# --------------------------------------------------------------------- 时点
def pick_industry(rows: list[dict], code: str, as_of) -> dict | None:
    """取 `as_of` 当日生效的行业归属；没有历史版本记录时返回 None。

    rows 每项需含：code / industry_l1 / industry_l2 / effective_date。
    行业会变（重组、借壳、主业变更），所以不能只存当前值。
    """
    cutoff = _as_date(as_of)
    candidates = [
        r for r in rows
        if r.get("code") == code and _as_date(r["effective_date"]) <= cutoff
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda r: _as_date(r["effective_date"]))


def _heat_available(heat: dict, ts) -> bool:
    """热度数据是否在成交时点已经可得。

    日频指标收盘后才最终确定：当日 10:00 成交却用当日成交额分位，
    就是把收盘后才知道的信息塞回盘中，属于后视偏差。
    """
    as_of = _as_date(heat["as_of"])
    when = ts if isinstance(ts, datetime) else datetime.fromisoformat(str(ts))
    if as_of != when.date():
        return as_of < when.date()
    return when.hour >= _CLOSE_HOUR


# ------------------------------------------------------------------- 拼 prompt
def review_text_from_row(trade: dict) -> str:
    """用库里的冻结字段重建评分卡原文。

    不重新跑 evaluate：历史分数必须按当时写下的规则解释，
    用今天的阈值重算会得到另一张卡。
    """
    hits = trade.get("hits") or []
    lines = [f"评分 {trade.get('score')}/100 ({trade.get('verdict')})", "命中规则："]
    lines += [
        f"- {h.get('rule')} (扣{h.get('penalty')}): {h.get('evidence')}" for h in hits
    ] or ["- 无"]
    lines.append(f"规则版本：{trade.get('ruleset_version')}")
    return "\n".join(lines)


def _block(title: str, lines: list[str]) -> str:
    return "\n".join([f"【{title}】", *lines])


def _industry_lines(industry: dict | None) -> list[str]:
    if not industry:
        return [_MISSING]
    return [
        f"{industry['industry_l1']} / {industry.get('industry_l2') or '未分类'}"
        f"（生效 {industry['effective_date']}）"
    ]


def _sector_heat_lines(heat: dict | None, ts) -> list[str]:
    """板块热度块：成交额分位、资金流、涨停家数等，全部是「当时多拥挤」的事实。"""
    if heat is None:
        return [_MISSING]
    if not _heat_available(heat, ts):
        return ["数据缺失（热度 as_of 晚于成交时点，已丢弃）"]

    lines = [f"板块：{heat.get('sector')}（as_of {_as_date(heat['as_of'])}）"]
    for m in heat.get("metrics") or []:
        unit = m.get("unit") or ""
        pct = m.get("pct")
        suffix = f"，近 250 日分位 {pct}%" if pct is not None else ""
        lines.append(f"{m.get('name')} = {m.get('value')}{unit}{suffix}")
    if heat.get("note"):
        lines.append(f"口径：{heat['note']}")
    return lines


def _position_line(trade: dict) -> str:
    """只写有值的字段；买笔没有持有天数/盈亏，写成 None 会让模型当成 0。"""
    parts = []
    if trade.get("position_pct_after") is not None:
        parts.append(f"仓位占比 {trade['position_pct_after']}%")
    if trade.get("hold_days") is not None:
        parts.append(f"持有 {trade['hold_days']} 天")
    if trade.get("pnl_pct") is not None:
        parts.append(f"盈亏 {trade['pnl_pct']}%")
    return "，".join(parts) or "仓位 / 持有天数 / 盈亏：数据缺失"


def _outcome_lines(outcome: dict | None) -> list[str]:
    if not outcome:
        return [_MISSING]
    keys = ("ret_t1", "ret_t3", "ret_t5", "ret_t20", "max_dd_5", "bench_ret_t5", "excess_t5")
    return [f"{k} = {outcome.get(k)}%" for k in keys if outcome.get(k) is not None] or [_MISSING]


def _percentile_lines(percentile: dict | None) -> list[str]:
    if not percentile:
        return [_MISSING]
    lines = [f"样本 {percentile.get('sample')} 笔，充足：{percentile.get('sufficient')}"]
    for field in ("position_pct_after", "intraday_pos", "day_change"):
        item = percentile.get(field)
        if item:
            lines.append(
                f"{field} = {item.get('value')}，高于历史 {item.get('pct')}%，"
                f"第 {item.get('rank')} 高 / 共 {item.get('compared')} 笔"
            )
    return lines


def _portfolio_lines(portfolio: dict | None) -> list[str]:
    if not portfolio:
        return [_MISSING]
    lines = []
    conc = portfolio.get("concentration")
    if conc:
        lines.append(
            f"该票占比 {conc.get('this_pct')}%，前三大 {conc.get('top3_pct')}%，"
            f"HHI {conc.get('hhi')}，持仓数 {conc.get('positions')}"
        )
    for row in portfolio.get("correlation") or []:
        lines.append(f"与 {row.get('code')} 的日收益相关系数 {row.get('corr')}")
    return lines or [_MISSING]


def build_messages(
    trade: dict,
    *,
    review_text: str,
    industry: dict | None = None,
    sector_heat: dict | None = None,
    outcome: dict | None = None,
    percentile: dict | None = None,
    portfolio: dict | None = None,
) -> list[dict]:
    """拼出 OpenAI 兼容的 messages。同一份输入永远得到同一段 prompt。"""
    side = "买入" if trade.get("side") == "buy" else "卖出"
    hits = trade.get("hits") or []
    hit_lines = [
        f"- {h.get('rule')} (扣{h.get('penalty')}): {h.get('evidence')}" for h in hits
    ] or ["- 无"]

    blocks = [
        _block("评分卡（已冻结，不得修改）", [
            f"规则原文：\n{review_text.strip()}",
            f"score = {trade.get('score')}，verdict = {trade.get('verdict')}",
        ]),
        _block("交易", [
            f"{trade.get('ts')} {side} {trade.get('code')} {trade.get('name') or ''}"
            f" 价格 {trade.get('price')} 数量 {trade.get('qty')}",
            f"下单理由：{trade.get('reason') or _MISSING}",
            _position_line(trade),
        ]),
        _block("命中规则", hit_lines),
        _block("行业归属（as_of = 成交日）", _industry_lines(industry)),
        _block("板块热度（as_of = 最近一个已收盘交易日）",
               _sector_heat_lines(sector_heat, trade.get("ts"))),
        _block("事后结果（成交之后）", _outcome_lines(outcome)),
        _block("历史分位（成交之前的历史）", _percentile_lines(percentile)),
        _block("组合上下文（成交之后）", _portfolio_lines(portfolio)),
    ]

    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": "\n\n".join(blocks)
            + "\n\n请按系统提示输出固定字段的 JSON。",
        },
    ]


# ----------------------------------------------------------------- 解析与校验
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
        raise ValueError(f"模型输出的 JSON 无法解析：{exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("模型输出的顶层必须是对象")
    return payload


def parse_evaluation(
    text: str,
    rule_ids: list[str] | None = None,
    require_gaps: bool = False,
) -> dict:
    """校验模型输出：字段齐全、不重写分数、discipline 必须落在已命中的规则上。

    `require_gaps` 为真时 data_gaps 不能为空——输入缺数据，模型必须承认。
    """
    payload = _extract_json(text)

    missing = [f for f in FIELDS if f not in payload]
    extra = [k for k in payload if k not in FIELDS]
    if missing or extra:
        raise ValueError(f"字段不符：缺少 {missing}，多余 {extra}")

    for field in FIELDS:
        if field == "data_gaps":
            continue
        value = payload[field]
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} 必须是非空字符串")

    if not isinstance(payload["data_gaps"], list) or any(
        not isinstance(x, str) for x in payload["data_gaps"]
    ):
        raise ValueError("data_gaps 必须是字符串数组")
    if require_gaps and not payload["data_gaps"]:
        raise ValueError("输入有缺失数据，data_gaps 不能为空")

    if _SCORE_REWRITE.search(payload["discipline"]):
        raise ValueError("discipline 不得改写评分")

    ids = rule_ids or []
    if ids and not any(rid in payload["discipline"] for rid in ids):
        raise ValueError(f"discipline 必须引用命中的规则 id：{ids}")

    return payload


# --------------------------------------------------------------- 模型调用层
_client = None


def _get_client():
    global _client
    if _client is None:
        from services.llm_config import create_chat_client

        _client = create_chat_client()
    if _client is None:
        raise RuntimeError("LLM 未配置（请设置 LLM_API_KEY 或 OPENAI_API_KEY）")
    return _client


async def evaluate_postmortem(
    trade: dict,
    *,
    review_text: str,
    industry: dict | None = None,
    sector_heat: dict | None = None,
    outcome: dict | None = None,
    percentile: dict | None = None,
    portfolio: dict | None = None,
    model: str | None = None,
    user_id: int | None = None,
) -> dict:
    """调一次模型并校验输出。不写库；调用方自行决定存哪里。"""
    from services.llm_config import chat_model

    messages = build_messages(
        trade,
        review_text=review_text,
        industry=industry,
        sector_heat=sector_heat,
        outcome=outcome,
        percentile=percentile,
        portfolio=portfolio,
    )

    resolved_model = model or chat_model()
    started = time.perf_counter()
    resp = await _get_client().chat.completions.create(
        model=resolved_model,
        messages=messages,
        temperature=0.2,
    )
    try:
        from services.llm_usage import record_usage_async

        await record_usage_async(
            phase="postmortem", route="postmortem", model=resolved_model,
            user_id=user_id, usage=getattr(resp, "usage", None),
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
    except Exception as exc:
        print(f"[usage] 记录事后评价调用失败（忽略）: {exc}")
    text = resp.choices[0].message.content or ""

    missing_any = not all([industry, sector_heat, outcome, percentile, portfolio])
    parsed = parse_evaluation(
        text,
        rule_ids=[h.get("rule") for h in trade.get("hits") or []],
        require_gaps=missing_any,
    )
    return {"evaluation": parsed, "raw": text, "messages": messages}
