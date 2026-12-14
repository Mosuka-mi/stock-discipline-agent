"""周报聚合：把一周的流水 + 后验收益算成一份统计。

刻意保持纯函数：入参是已经查好的列表，出参是可直接序列化的 dict。
不查库、不联网，所以边界（空周、样本不足、窗口未满）都能离线测。

两条口径必须先说清，否则数字会骗人：
1. 「合规 vs 违规」的收益对照只统计买入笔——卖出笔的 ret_t5 含义是
   「卖出之后股价怎么走」，和买入持有收益不是一回事，混在一起求平均是错的
2. 任一组样本少于 min_sample 时不给对照结论，只给明细
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta

from services.report_labels import RULE_LABELS, rule_label

DEFAULT_MIN_SAMPLE = 5


def _day(ts) -> date:
    if isinstance(ts, datetime):
        return ts.date()
    if isinstance(ts, date):
        return ts
    return datetime.fromisoformat(str(ts)).date()


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 2) if values else None


def _group_stats(rows: list[dict]) -> dict | None:
    """一组交易的收益概览；没有可用样本时返回 None。"""
    rets = [r["ret_t5"] for r in rows if r.get("ret_t5") is not None]
    if not rets:
        return None
    return {
        "n": len(rets),
        "mean_ret_t5": _mean(rets),
        # ret_t5 恰好为 0 不算赢：持平既没赚也没亏，计入胜率会虚高
        "win_rate_pct": round(sum(1 for r in rets if r > 0) / len(rets) * 100, 1),
    }


def _score_stats(rows: list[dict]) -> dict:
    scores = [int(r["score"]) for r in rows if r.get("score") is not None]
    if not scores:
        return {"mean": None, "min": None, "max": None}
    return {
        "mean": round(sum(scores) / len(scores), 1),
        "min": min(scores),
        "max": max(scores),
    }


def _by_day(rows: list[dict], week_start: date) -> list[dict]:
    out = []
    for i in range(7):
        day = week_start + timedelta(days=i)
        same = [r for r in rows if _day(r["ts"]) == day]
        out.append({
            "date": day.isoformat(),
            "weekday": day.isoweekday(),
            "total": len(same),
            "buy": sum(1 for r in same if r.get("side") == "buy"),
            "sell": sum(1 for r in same if r.get("side") == "sell"),
            "flagged": sum(1 for r in same if r.get("verdict") != "ok"),
        })
    return out


def _by_stock(rows: list[dict]) -> list[dict]:
    groups: dict[str, dict] = {}
    for r in rows:
        code = r.get("code") or "?"
        item = groups.setdefault(code, {
            "code": code, "name": r.get("name"), "count": 0,
            "flagged": 0, "penalty_sum": 0,
        })
        item["count"] += 1
        if r.get("verdict") != "ok":
            item["flagged"] += 1
        item["penalty_sum"] += sum(int(h.get("penalty") or 0) for h in r.get("hits") or [])
    return sorted(groups.values(), key=lambda x: (-x["count"], x["code"]))


def build_weekly(
    trades: list[dict],
    week_start: date,
    min_sample: int = DEFAULT_MIN_SAMPLE,
) -> dict:
    """trades 每项需含：ts / code / name / side / verdict / hits / ret_t5(可 None) /
    bench_ret_t5(可 None) / max_dd_5(可 None) / window_complete(可 None)。
    """
    week_end = week_start + timedelta(days=6)
    rows = [t for t in trades if week_start <= _day(t["ts"]) <= week_end]

    if not rows:
        return {
            "week": {"start": week_start.isoformat(), "end": week_end.isoformat(),
                     "iso_week": week_start.isocalendar()[1]},
            "count": {"total": 0, "buy": 0, "sell": 0},
            "compliance": {"ok": 0, "risky": 0, "violation": 0, "rate_pct": None,
                           "insufficient_sample": True},
            "top_rules": [],
            "outcome": {"ok": None, "bad": None, "bench_mean_ret_t5": None,
                        "comparable": False},
            "pending": 0,
            "worst_trade": None,
            "score": {"mean": None, "min": None, "max": None},
            "by_day": _by_day(rows, week_start),
            "by_stock": [],
            "hits_total": 0,
            "penalty_total": 0,
            "rule_labels": RULE_LABELS,
        }

    ok_rows = [r for r in rows if r.get("verdict") == "ok"]
    risky_rows = [r for r in rows if r.get("verdict") == "risky"]
    violation_rows = [r for r in rows if r.get("verdict") == "violation"]

    # 违规分布：同次数按规则名字母序，保证输出稳定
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

    # 收益对照只取买入笔，且只取已有 T+5 的
    buys = [r for r in rows if r.get("side") == "buy" and r.get("ret_t5") is not None]
    ok_stats = _group_stats([r for r in buys if r.get("verdict") == "ok"])
    bad_stats = _group_stats([r for r in buys if r.get("verdict") != "ok"])

    comparable = bool(
        ok_stats and bad_stats
        and ok_stats["n"] >= min_sample and bad_stats["n"] >= min_sample
    )

    bench_rets = [r["bench_ret_t5"] for r in buys if r.get("bench_ret_t5") is not None]

    worst = None
    dd_rows = [r for r in rows if r.get("max_dd_5") is not None]
    if dd_rows:
        w = min(dd_rows, key=lambda r: r["max_dd_5"])
        worst = {
            "code": w.get("code"),
            "name": w.get("name"),
            "max_dd_5": w["max_dd_5"],
            "verdict": w.get("verdict"),
        }

    return {
        "week": {"start": week_start.isoformat(), "end": week_end.isoformat(),
                 "iso_week": week_start.isocalendar()[1]},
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
        "score": _score_stats(rows),
        "by_day": _by_day(rows, week_start),
        "by_stock": _by_stock(rows),
        "hits_total": sum(counter.values()),
        "penalty_total": sum(penalty_sum.values()),
        "rule_labels": RULE_LABELS,
    }
