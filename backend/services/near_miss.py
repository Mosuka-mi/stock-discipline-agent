"""near-miss 跨交易统计：看「离违规多近」，而不只是「有没有违规」。

输入是带 `rule_audit` 的流水行（`trade_rows.load_audit_rows`），按规则聚合：
- `hits`：命中次数；
- `readings`：有接近度的通过项数量（规则不适用/缺数据/双条件跨线通过不计）；
- `near_misses`：接近度 ≥ 1−band 的通过项数量；
- `nearest`：最接近的一条（交易 id、时间、代码、actual/limit、接近度）。

接近度算法在评分库 `trade_discipline.near_miss`（方向表也在库里），
本模块只做计数，不查库不联网。
"""

from __future__ import annotations

from typing import Any

from trade_discipline.near_miss import proximity

__all__ = ["DEFAULT_BAND", "build_near_miss"]

DEFAULT_BAND = 0.10


def build_near_miss(rows: list[dict[str, Any]], *, band: float = DEFAULT_BAND) -> dict[str, Any]:
    """按规则聚合 near-miss；rows 按时间升序，nearest 取最接近阈值的一条。"""
    stats: dict[str, dict[str, Any]] = {}
    for row in rows:
        for entry in row.get("rule_audit") or []:
            rule = entry.get("rule")
            if not rule:
                continue
            stat = stats.setdefault(
                rule,
                {"rule": rule, "hits": 0, "readings": 0, "near_misses": 0, "nearest": None},
            )
            if entry.get("outcome") == "hit":
                stat["hits"] += 1
                continue

            near = proximity(rule, entry.get("actual"), entry.get("limit"))
            if near is None:
                continue
            stat["readings"] += 1
            if stat["nearest"] is None or near > stat["nearest"]["proximity"]:
                stat["nearest"] = {
                    "trade_id": row.get("id"),
                    "ts": row.get("ts"),
                    "code": row.get("code"),
                    "actual": entry.get("actual"),
                    "limit": entry.get("limit"),
                    "proximity": round(near, 4),
                }
            if near >= 1.0 - band:
                stat["near_misses"] += 1

    rules = sorted(stats.values(), key=lambda s: (-s["near_misses"], s["rule"]))
    return {
        "trades": len(rows),
        "band": band,
        "near_miss_total": sum(s["near_misses"] for s in rules),
        "rules": rules,
    }