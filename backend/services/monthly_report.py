"""月报聚合：把一个月（可跨 5 个自然周）的流水算成一份确定性统计。

与周报保持同一套口径：
1. 收益对照只统计买入笔；卖出笔的 T+5 是「卖出之后怎么走」；
2. 合规按零命中分组（hits 为空 = clean），不按 verdict——verdict=ok 仍可能有 warn 级命中；
3. 任一组样本不足 min_sample 时只给明细，不给对照结论；
4. 纯函数：不查库、不联网，空月/休市周都能离线测。
"""

from __future__ import annotations

from datetime import date, timedelta

from services.report_labels import RULE_LABELS
from services.weekly_report import (
    DEFAULT_MIN_SAMPLE,
    _best_worst,
    _by_stock,
    _compliance_summary,
    _data_gaps,
    _day,
    _empty_common,
    _hits,
    _mean,
    _near_miss,
    _outcome_summary,
    _pending_summary,
    _policy_summary,
    _row_applied_penalty,
    _rule_coverage,
    _score_stats,
    _sell_stats,
    _top_rules,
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
            "clean": sum(1 for r in same if not _hits(r)),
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
        rets = [r["ret_t5"] for r in same if r.get("side") == "buy" and r.get("ret_t5") is not None]
        rets20 = [r["ret_t20"] for r in same if r.get("side") == "buy" and r.get("ret_t20") is not None]
        clean = sum(1 for r in same if not _hits(r))
        out.append({
            "week_start": cursor.isoformat(),
            "week_end": week_end.isoformat(),
            "iso_week": cursor.isocalendar()[1],
            "total": len(same),
            "buy": sum(1 for r in same if r.get("side") == "buy"),
            "sell": sum(1 for r in same if r.get("side") == "sell"),
            "ok": sum(1 for r in same if r.get("verdict") == "ok"),
            "flagged": sum(1 for r in same if r.get("verdict") != "ok"),
            "clean": clean,
            "clean_rate_pct": round(clean / len(same) * 100, 1) if same else None,
            "rate_pct": (
                round(sum(1 for r in same if r.get("verdict") == "ok") / len(same) * 100, 1)
                if same else None
            ),
            "score_mean": round(sum(scores) / len(scores), 1) if scores else None,
            "penalty_total": sum(
                int(h.get("penalty") or 0) for r in same for h in _hits(r)
            ),
            "n_ret_t5": len(rets),
            "ret_t5_mean": _mean(rets),
            "n_ret_t20": len(rets20),
            "ret_t20_mean": _mean(rets20),
            "pending_t5": sum(1 for r in same if r.get("ret_t5") is None),
        })
        cursor += timedelta(days=7)
    return out


def build_monthly(
    trades: list[dict],
    month_start: date,
    min_sample: int = DEFAULT_MIN_SAMPLE,
) -> dict:
    """trades 每项需含：ts / code / name / side / verdict / hits / score /
    ret_t5 / bench_ret_t5 / max_dd_5。缺后验字段按 None 处理。

    可选增强字段与 build_weekly 一致（rule_audit/policy_version/thresholds 等）。
    """
    start, end = month_bounds(month_start)
    rows = [t for t in trades if start <= _day(t["ts"]) <= end]
    label = f"{start.year} 年 {start.month} 月"

    if not rows:
        return {
            "month": {"start": start.isoformat(), "end": end.isoformat(),
                      "year": start.year, "month": start.month, "label": label},
            "count": {"total": 0, "buy": 0, "sell": 0},
            "score": {"mean": None, "min": None, "max": None},
            "by_week": [],
            "by_day": _by_day(rows, start, end),
            "by_stock": [],
            **_empty_common(rows, min_sample),
        }

    compliance = _compliance_summary(rows, min_sample)
    outcome = _outcome_summary(rows, min_sample)
    top_rules, hits_total, penalty_total = _top_rules(rows)
    applied_penalty_total = sum(_row_applied_penalty(r) for r in rows)
    best, worst = _best_worst(rows)
    pending, pending_t20, not_computed, updated_at = _pending_summary(rows)
    policy = _policy_summary(rows)
    coverage, missing_audit, unmeasured_total = _rule_coverage(rows)
    demo_count = sum(
        1 for r in rows if str(r.get("reason") or "").startswith("[演示]")
    )
    data_gaps = _data_gaps(
        rows=rows, compliance=compliance, pending=pending, pending_t20=pending_t20,
        not_computed=not_computed, min_sample=min_sample, outcome=outcome,
        policy=policy, missing_audit=missing_audit,
        unmeasured_total=unmeasured_total, demo_count=demo_count, unit="本月",
    )

    return {
        "month": {"start": start.isoformat(), "end": end.isoformat(),
                  "year": start.year, "month": start.month, "label": label},
        "count": {
            "total": len(rows),
            "buy": sum(1 for r in rows if r.get("side") == "buy"),
            "sell": sum(1 for r in rows if r.get("side") == "sell"),
        },
        "compliance": compliance,
        "top_rules": top_rules,
        "outcome": outcome,
        "pending": pending,
        "pending_t20": pending_t20,
        "not_computed": not_computed,
        "outcome_updated_at": updated_at,
        "best_trade": best,
        "worst_trade": worst,
        "sell_side": _sell_stats(rows),
        "score": _score_stats(rows),
        "by_week": _by_week(rows, start, end),
        "by_day": _by_day(rows, start, end),
        "by_stock": _by_stock(rows),
        "hits_total": hits_total,
        "penalty_total": penalty_total,
        "raw_penalty_total": penalty_total,
        "applied_penalty_total": applied_penalty_total,
        "rule_coverage": coverage,
        "missing_rule_audit": missing_audit,
        "unmeasured_total": unmeasured_total,
        "near_miss": _near_miss(rows),
        "policy_versions": policy["policy_versions"],
        "policy_hashes": policy["policy_hashes"],
        "mixed_policy": policy["mixed_policy"],
        "policy_version_missing": policy["policy_version_missing"],
        "ruleset_versions": policy["ruleset_versions"],
        "demo_count": demo_count,
        "data_gaps": data_gaps,
        "rule_labels": RULE_LABELS,
    }
