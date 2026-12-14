"""月报聚合：把一个月（可跨 5 个自然周）的流水算成一份确定性统计。

与周报保持同一套口径：
1. 收益对照只统计买入笔；卖出笔的 T+5 是「卖出之后怎么走」；
2. 任一组样本不足 min_sample 时只给明细，不给对照结论；
3. 纯函数：不查库、不联网，空月/休市周都能离线测。
"""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta

from services.report_labels import RULE_LABELS, rule_label
from services.weekly_report import (
    DEFAULT_MIN_SAMPLE,
    _by_stock,
    _day,
    _group_stats,
    _mean,
    _score_stats,
)


def month_bounds(month_start: date) -> tuple[date, date]:
    start = month_start.replace(day=1)
    next_month = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
    return start, next_month - timedelta(days=1)


def _by_day(rows: list[dict], start: date, end: date) -> list[dict]:
    out = []
    day = start
    while day <= end:
        same = [r for r in rows if _day(r["ts"]) == day]
        out.append({
            "date": day.isoformat(),
            "weekday": day.isoweekday(),
            "total": len(same),
            "buy": sum(1 for r in same if r.get("side") == "buy"),
            "sell": sum(1 for r in same if r.get("side") == "sell"),
            "flagged": sum(1 for r in same if r.get("verdict") != "ok"),
        })
        day += timedelta(days=1)
    return out


def _by_week(rows: list[dict], start: date, end: date) -> list[dict]:
    """按 ISO 周（周一起）聚合；跨月的周只算落在本月内的笔。"""
    out = []
    cursor = start - timedelta(days=start.weekday())
    while cursor <= end:
        week_end = min(cursor + timedelta(days=6), end)
        same = [r for r in rows if cursor <= _day(r["ts"]) <= week_end]
        scores = [int(r["score"]) for r in same if r.get("score") is not None]
        out.append({
            "week_start": cursor.isoformat(),
            "week_end": week_end.isoformat(),
            "iso_week": cursor.isocalendar()[1],
            "total": len(same),
            "buy": sum(1 for r in same if r.get("side") == "buy"),
            "sell": sum(1 for r in same if r.get("side") == "sell"),
            "ok": sum(1 for r in same if r.get("verdict") == "ok"),
            "flagged": sum(1 for r in same if r.get("verdict") != "ok"),
            "rate_pct": (
                round(sum(1 for r in same if r.get("verdict") == "ok") / len(same) * 100, 1)
                if same else None
            ),
            "score_mean": round(sum(scores) / len(scores), 1) if scores else None,
            "penalty_total": sum(
                int(h.get("penalty") or 0) for r in same for h in r.get("hits") or []
            ),
        })
        cursor += timedelta(days=7)
    return out


def build_monthly(
    trades: list[dict],
    month_start: date,
    min_sample: int = DEFAULT_MIN_SAMPLE,
) -> dict:
    """trades 每项需含：ts / code / name / side / verdict / hits / score /
    ret_t5 / bench_ret_t5 / max_dd_5。缺后验字段按 None 处理。"""
    start, end = month_bounds(month_start)
    rows = [t for t in trades if start <= _day(t["ts"]) <= end]
    label = f"{start.year} 年 {start.month} 月"

    if not rows:
        return {
            "month": {"start": start.isoformat(), "end": end.isoformat(),
                      "year": start.year, "month": start.month, "label": label},
            "count": {"total": 0, "buy": 0, "sell": 0},
            "compliance": {"ok": 0, "risky": 0, "violation": 0, "rate_pct": None,
                           "insufficient_sample": True},
            "top_rules": [],
            "outcome": {"ok": None, "bad": None, "bench_mean_ret_t5": None,
                        "comparable": False},
            "pending": 0,
            "worst_trade": None,
            "best_trade": None,
            "score": {"mean": None, "min": None, "max": None},
            "by_week": [],
            "by_day": _by_day(rows, start, end),
            "by_stock": [],
            "hits_total": 0,
            "penalty_total": 0,
            "rule_labels": RULE_LABELS,
        }

    ok_rows = [r for r in rows if r.get("verdict") == "ok"]
    risky_rows = [r for r in rows if r.get("verdict") == "risky"]
    violation_rows = [r for r in rows if r.get("verdict") == "violation"]

    counter: Counter[str] = Counter()
    penalty_sum: Counter[str] = Counter()
    for r in rows:
        for h in r.get("hits") or []:
            rule = h.get("rule")
            if not rule:
                continue
            counter[rule] += 1
            penalty_sum[rule] += int(h.get("penalty") or 0)

    top_rules = [
        {"rule": rule, "label": rule_label(rule),
         "count": n, "penalty_sum": penalty_sum[rule]}
        for rule, n in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))
    ]

    buys = [r for r in rows if r.get("side") == "buy" and r.get("ret_t5") is not None]
    ok_stats = _group_stats([r for r in buys if r.get("verdict") == "ok"])
    bad_stats = _group_stats([r for r in buys if r.get("verdict") != "ok"])
    comparable = bool(
        ok_stats and bad_stats
        and ok_stats["n"] >= min_sample and bad_stats["n"] >= min_sample
    )
    bench_rets = [r["bench_ret_t5"] for r in buys if r.get("bench_ret_t5") is not None]

    dd_rows = [r for r in rows if r.get("max_dd_5") is not None]
    worst = None
    if dd_rows:
        w = min(dd_rows, key=lambda r: r["max_dd_5"])
        worst = {
            "code": w.get("code"),
            "name": w.get("name"),
            "max_dd_5": w["max_dd_5"],
            "verdict": w.get("verdict"),
        }

    # 最好的一笔按买入笔的后验收益选：卖出笔的 T+5 是「卖出后走势」，
    # 拿它当「本月最佳交易」会误导。
    best = None
    if buys:
        b = max(buys, key=lambda r: r["ret_t5"])
        best = {
            "code": b.get("code"),
            "name": b.get("name"),
            "ret_t5": b["ret_t5"],
            "verdict": b.get("verdict"),
        }

    return {
        "month": {"start": start.isoformat(), "end": end.isoformat(),
                  "year": start.year, "month": start.month, "label": label},
        "count": {
            "total": len(rows),
            "buy": sum(1 for r in rows if r.get("side") == "buy"),
            "sell": sum(1 for r in rows if r.get("side") == "sell"),
        },
        "compliance": {
            "ok": len(ok_rows),
            "risky": len(risky_rows),
            "violation": len(violation_rows),
            "rate_pct": round(len(ok_rows) / len(rows) * 100, 1),
            "insufficient_sample": len(rows) < min_sample,
        },
        "top_rules": top_rules,
        "outcome": {
            "ok": ok_stats,
            "bad": bad_stats,
            "bench_mean_ret_t5": _mean(bench_rets),
            "comparable": comparable,
        },
        "pending": sum(1 for r in rows if r.get("ret_t5") is None),
        "worst_trade": worst,
        "best_trade": best,
        "score": _score_stats(rows),
        "by_week": _by_week(rows, start, end),
        "by_day": _by_day(rows, start, end),
        "by_stock": _by_stock(rows),
        "hits_total": sum(counter.values()),
        "penalty_total": sum(penalty_sum.values()),
        "rule_labels": RULE_LABELS,
    }
