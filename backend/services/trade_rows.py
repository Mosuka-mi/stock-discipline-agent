"""取数层：把 trade_logs + trade_outcomes 拼成下游纯函数要的行。

weekly_report / trade_percentile / postmortem 都只吃普通 dict，
所以「查库 + 拼装」集中在这里，那些模块继续不碰数据库。

本周报口径下，卖出笔的 ret_t5 表示「卖出之后股价怎么走」，
不是持有收益——拼行时不做任何过滤，过滤留给 weekly_report 自己决定。
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

__all__ = [
    "intraday_pos",
    "to_weekly_row",
    "load_rows",
    "load_week_rows",
    "load_month_rows",
    "load_prior_rows",
    "load_audit_rows",
]


def _f(value) -> float | None:
    """Numeric → float；None 原样返回。"""
    return float(value) if value is not None else None


def intraday_pos(price, low, high) -> float | None:
    """成交价在当日振幅中的位置；一字板 / 缺数据返回 None。"""
    if price is None or low is None or high is None:
        return None
    span = float(high) - float(low)
    if span <= 0:
        return None
    return round(min(max((float(price) - float(low)) / span, 0.0), 1.0), 4)


def to_weekly_row(trade: dict, outcome: dict | None = None) -> dict:
    """TradeLog.to_dict() + TradeOutcome.to_dict() → build_weekly 的入参。

    缺后验数据时相关字段为 None，周报会把它计入 pending，而不是当作 0 收益。
    同时带上规则留痕、策略版本与后验元数据：报告层要算覆盖度、跨版本不可比
    和「未计算 vs 未满窗口」的区分。
    """
    outcome = outcome or {}
    computed_at = outcome.get("computed_at")
    if computed_at is not None and not isinstance(computed_at, str):
        computed_at = str(computed_at)
    return {
        "id": trade.get("id"),
        "ts": trade.get("ts"),
        "code": trade.get("code"),
        "name": trade.get("name"),
        "side": trade.get("side"),
        "verdict": trade.get("verdict"),
        "hits": trade.get("hits") or [],
        "score": trade.get("score"),
        "reason": trade.get("reason"),
        "price": trade.get("price"),
        "qty": trade.get("qty"),
        "position_pct_after": trade.get("position_pct_after"),
        "pnl_pct": trade.get("pnl_pct"),
        "hold_days": trade.get("hold_days"),
        "day_change": trade.get("day_change"),
        "ma20_dev": trade.get("ma20_dev"),
        "ret_t1": _f(outcome.get("ret_t1")),
        "ret_t3": _f(outcome.get("ret_t3")),
        "ret_t5": _f(outcome.get("ret_t5")),
        "ret_t20": _f(outcome.get("ret_t20")),
        "max_dd_5": _f(outcome.get("max_dd_5")),
        "bench_ret_t5": _f(outcome.get("bench_ret_t5")),
        "excess_t5": _f(outcome.get("excess_t5")),
        "window_complete": outcome.get("window_complete"),
        "bars_after": outcome.get("bars_after"),
        "last_bar_date": outcome.get("last_bar_date"),
        "outcome_computed": bool(outcome),
        "outcome_computed_at": computed_at,
        # 报告口径字段：命中级别需要 hits 自带 level；旧数据缺 level 时
        # report_labels.hit_level 会按规则表兜底。
        "rule_audit": trade.get("rule_audit") or [],
        "policy_version": trade.get("policy_version"),
        "policy_hash": trade.get("policy_hash"),
        "ruleset_version": trade.get("ruleset_version"),
        "thresholds": trade.get("thresholds"),
        "category_penalty": trade.get("category_penalty"),
    }


def _bounds(start: date, end: date) -> tuple[datetime, datetime]:
    return datetime.combine(start, time.min), datetime.combine(end, time.max)


def load_rows(user_id: int, start: date, end: date) -> list[dict]:
    """按 [start, end] 自然日取流水 + 后验收益，按成交时间升序。"""
    from database import session
    from models import TradeLog, TradeOutcome

    low, high = _bounds(start, end)
    with session() as s:
        rows = (
            s.query(TradeLog, TradeOutcome)
            .outerjoin(TradeOutcome, TradeOutcome.trade_log_id == TradeLog.id)
            .filter(
                TradeLog.user_id == user_id,
                TradeLog.ts >= low,
                TradeLog.ts <= high,
            )
            .order_by(TradeLog.ts, TradeLog.id)
            .all()
        )
        return [
            to_weekly_row(t.to_dict(), o.to_dict() if o is not None else None)
            for t, o in rows
        ]


def load_week_rows(user_id: int, week_start: date) -> list[dict]:
    """周报只需要一周的数据；多取一天边界由 weekly_report 再切一次。"""
    return load_rows(user_id, week_start, week_start + timedelta(days=6))


def load_month_rows(user_id: int, month_start: date) -> list[dict]:
    """月报按月取数；month_start 允许不是 1 号，内部归一到当月 1 号。"""
    from services.monthly_report import month_bounds

    start, end = month_bounds(month_start)
    return load_rows(user_id, start, end)


def load_prior_rows(user_id: int, before: datetime, limit: int = 60) -> list[dict]:
    """本笔之前的流水，按时间升序返回：历史分位要用「过去的你」做参照。"""
    from database import session
    from models import TradeLog

    with session() as s:
        rows = (
            s.query(TradeLog)
            .filter(TradeLog.user_id == user_id, TradeLog.ts < before)
            .order_by(TradeLog.ts.desc(), TradeLog.id.desc())
            .limit(limit)
            .all()
        )
    return [r.to_dict() for r in reversed(rows)]


def load_audit_rows(user_id: int, start: date, end: date) -> list[dict]:
    """near-miss 统计用：只要判定留痕与定位字段，不拼后验收益。"""
    from database import session
    from models import TradeLog

    low, high = _bounds(start, end)
    with session() as s:
        rows = (
            s.query(TradeLog)
            .filter(
                TradeLog.user_id == user_id,
                TradeLog.ts >= low,
                TradeLog.ts <= high,
            )
            .order_by(TradeLog.ts, TradeLog.id)
            .all()
        )
        return [
            {
                "id": r.id,
                "ts": r.ts.strftime("%Y-%m-%d %H:%M:%S") if r.ts else None,
                "code": r.code,
                "side": r.side,
                "rule_audit": r.rule_audit or [],
            }
            for r in rows
        ]
