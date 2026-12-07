"""纪律—结果对照：遵守纪律 vs 违反纪律，实际收益与回撤有什么不同。

与 weekly_report 的区别：
- 全历史（不限一周）；
- 分组按「有无命中规则」而非 verdict：chase_top 等 warn 命中也可能 verdict=ok
  （扣 15 分正好 85），用 verdict 会把违纪笔误判成合规。「符合纪律」= 零命中；
- 对照同时含收益（ret_t5 / ret_t20）与回撤（max_dd_5），不只是收益；
- 只统计买入笔：卖出笔的 T+N 是「卖出之后股价怎么走」，不是持有收益。

纯函数：入参是查好的行（trade_rows.to_weekly_row / demo_pipeline 的形状），不查库不联网。
这是观测性对照（关联，非因果）：可能你在波动大时更容易违纪，而波动大本身结果就差。
对个人纪律反馈，关联就够用；样本不足时只给明细，不下结论。
"""

from __future__ import annotations

from collections import Counter

DEFAULT_MIN_SAMPLE = 10


def _mean(vals: list) -> float | None:
    vals = [v for v in vals if v is not None]
    return round(sum(vals) / len(vals), 3) if vals else None


def _group_stats(rows: list[dict]) -> dict:
    ret5 = [r.get("ret_t5") for r in rows if r.get("ret_t5") is not None]
    ret20 = [r.get("ret_t20") for r in rows if r.get("ret_t20") is not None]
    dd = [r.get("max_dd_5") for r in rows if r.get("max_dd_5") is not None]
    return {
        "n": len(rows),
        "n_ret_t5": len(ret5),
        "mean_ret_t5": _mean(ret5),
        "mean_ret_t20": _mean(ret20),
        "mean_max_dd_5": _mean(dd),
        "win_rate_t5_pct": round(sum(1 for v in ret5 if v > 0) / len(ret5) * 100, 1) if ret5 else None,
    }


def build_report(rows: list[dict], min_sample: int = DEFAULT_MIN_SAMPLE) -> dict:
    """全历史「合规 vs 违纪」对照。rows 每项需含 side / hits / ret_t5 / ret_t20 / max_dd_5 / ts。

    contrast_violated_minus_complied：负值代表违纪组结果更差
    （收益更低 / 回撤更深）。两组 ret_t5 样本各 >= min_sample 才给对照。
    """
    buys = [r for r in rows if r.get("side") == "buy"]
    complied = [r for r in buys if not r.get("hits")]
    violated = [r for r in buys if r.get("hits")]
    cs, vs = _group_stats(complied), _group_stats(violated)

    comparable = cs["n_ret_t5"] >= min_sample and vs["n_ret_t5"] >= min_sample
    contrast: dict = {}
    if comparable:
        for m in ("mean_ret_t5", "mean_ret_t20", "mean_max_dd_5"):
            if cs[m] is not None and vs[m] is not None:
                contrast[m] = round(vs[m] - cs[m], 3)

    counter: Counter = Counter()
    for r in violated:
        for h in r.get("hits") or []:
            if h.get("rule"):
                counter[h["rule"]] += 1
    top_rules = [
        {"rule": rule, "count": n}
        for rule, n in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))
    ]

    days = sorted(str(r["ts"])[:10] for r in rows if r.get("ts"))
    return {
        "count": {
            "total": len(rows),
            "buy": len(buys),
            "sell": len(rows) - len(buys),
            "complied": len(complied),
            "violated": len(violated),
            "pending": sum(1 for r in buys if r.get("ret_t5") is None),
        },
        "min_sample": min_sample,
        "comparable": comparable,
        "complied": cs,
        "violated": vs,
        "contrast_violated_minus_complied": contrast,
        "top_rules": top_rules,
        "verdicts": dict(Counter(r.get("verdict") for r in rows)),
        "range": {"start": days[0] if days else None, "end": days[-1] if days else None},
    }
