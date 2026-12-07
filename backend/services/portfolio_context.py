"""组合上下文：单笔交易看不到的风险。

一笔 30% 的仓位，如果它和你其余持仓高度相关，真实风险远大于 30%。
本模块只做纯计算（集中度 + 相关性），不查库、不联网。

行业分类目前没有数据源，所以不按行业聚合——用集中度和相关性替代，
等以后接了行业字段再加 sector 维度。
"""

from __future__ import annotations

MIN_RETURNS = 10          # 少于 10 个收益点算相关性噪声太大


def returns_from_closes(closes: list[float]) -> list[float]:
    out = []
    for prev, cur in zip(closes, closes[1:]):
        if prev:
            out.append(cur / prev - 1)
    return out


def correlation(a: list[float], b: list[float]) -> float | None:
    """皮尔逊相关系数；长度不足或某一边方差为 0 时返回 None。"""
    n = min(len(a), len(b))
    if n < MIN_RETURNS:
        return None
    a2, b2 = a[-n:], b[-n:]
    ma, mb = sum(a2) / n, sum(b2) / n
    cov = sum((x - ma) * (y - mb) for x, y in zip(a2, b2))
    va = sum((x - ma) ** 2 for x in a2)
    vb = sum((y - mb) ** 2 for y in b2)
    if va <= 0 or vb <= 0:
        return None
    return round(cov / (va ** 0.5 * vb ** 0.5), 2)


def concentration(this_value: float, others: dict[str, float]) -> dict | None:
    """含这笔成交后的集中度：该票占比、前三大占比、HHI。"""
    vals = [v for v in others.values() if v and v > 0]
    total = this_value + sum(vals)
    if this_value <= 0 or total <= 0:
        return None
    allv = sorted(vals + [this_value], reverse=True)
    return {
        "this_pct": round(this_value / total * 100, 1),
        "top3_pct": round(sum(allv[:3]) / total * 100, 1),
        # HHI：份额平方和 ×10000。>2500 视为高度集中，1500~2500 中等
        "hhi": round(sum((v / total) ** 2 for v in allv) * 10000),
        "positions": len(allv),
    }


def describe(
    this_value: float,
    other_values: dict[str, float],
    target_closes: list[float] | None = None,
    other_closes: dict[str, list[float]] | None = None,
    top: int = 3,
) -> dict:
    out: dict = {"concentration": concentration(this_value, other_values)}

    if target_closes and other_closes:
        t = returns_from_closes(target_closes)
        rows = []
        for code, closes in other_closes.items():
            c = correlation(t, returns_from_closes(closes))
            if c is not None:
                rows.append({"code": code, "corr": c})
        # 按绝对值排：强负相关同样意味着风险没有分散
        rows.sort(key=lambda r: (-abs(r["corr"]), r["code"]))
        out["correlation"] = rows[:top]

    return out
