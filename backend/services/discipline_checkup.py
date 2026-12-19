"""个人纪律体检报告：把全部流水汇总成一份可读的基线。

输入是 trade_rows.load_rows 的形状（已含后验收益字段），纯函数、不查库。
和 weekly/monthly 的区别：不限时间窗口，用于「导入交割单后 / 第一次使用」
生成一份基线，看违规率、最常踩的规则、合规与违纪的结果对照。
"""
from __future__ import annotations

from collections import Counter

from services.discipline_outcomes import DEFAULT_MIN_SAMPLE, build_report

VERDICTS = ("ok", "risky", "violation")


def _mean(values: list[float]) -> float | None:
    vals = [v for v in values if v is not None]
    return round(sum(vals) / len(vals), 2) if vals else None


def build_checkup(rows: list[dict], *, min_sample: int = DEFAULT_MIN_SAMPLE) -> dict:
    """rows 按时间升序也可、乱序也可：内部只做聚合，顺序不影响结果。"""
    rows = list(rows or [])
    scored = [r for r in rows if r.get("score") is not None]
    verdict_counter = Counter(str(r.get("verdict")) for r in scored if r.get("verdict"))
    verdicts = {key: verdict_counter.get(key, 0) for key in VERDICTS}

    rule_counter: Counter = Counter()
    rule_penalty: Counter = Counter()
    for r in scored:
        for hit in r.get("hits") or []:
            rule = hit.get("rule")
            if not rule:
                continue
            rule_counter[rule] += 1
            try:
                rule_penalty[rule] += int(hit.get("penalty") or 0)
            except (TypeError, ValueError):
                pass

    scored_n = len(scored)
    rule_hits = [
        {
            "rule": rule,
            "count": count,
            "rate_pct": round(count / scored_n * 100, 1) if scored_n else None,
            "penalty_total": rule_penalty[rule],
        }
        for rule, count in sorted(rule_counter.items(), key=lambda kv: (-kv[1], kv[0]))
    ]

    reasonless = sum(1 for r in scored if not (r.get("reason") or "").strip())
    days = sorted(str(r["ts"])[:10] for r in rows if r.get("ts"))
    outcomes = build_report(rows, min_sample=min_sample)
    return {
        "total": len(rows),
        "scored": scored_n,
        "by_side": {
            "buy": sum(1 for r in rows if r.get("side") == "buy"),
            "sell": sum(1 for r in rows if r.get("side") == "sell"),
        },
        "avg_score": _mean([float(r["score"]) for r in scored]),
        "verdicts": verdicts,
        "violation_rate_pct": (
            round(verdicts["violation"] / scored_n * 100, 1) if scored_n else None
        ),
        "rule_hits": rule_hits,
        "top_rules": rule_hits[:5],
        "reasonless": reasonless,
        "range": {"start": days[0] if days else None, "end": days[-1] if days else None},
        "outcomes": outcomes,
    }
