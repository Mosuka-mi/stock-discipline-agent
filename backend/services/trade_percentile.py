"""历史分位：这笔交易在你自己的历史里算不算异常。

「仓位 30%」单独看没有意义；「30% 是你过去 60 笔里第 2 高的」才有意义。
分位不判断好坏，只提供参照系——判断交给 LLM 或用户自己。

纯函数，不查库、不联网。
"""

from __future__ import annotations

MIN_HISTORY = 20          # 少于 20 笔谈分位没有意义

FIELDS = ("position_pct_after", "intraday_pos", "day_change")


def percentile_rank(value: float, history: list[float]) -> float | None:
    """返回 value 高于历史上多少比例的值（0~100）。

    严格小于才算「高于」，相等不计——这样「和以前一样」不会被说成「创了新高」。
    """
    if not history:
        return None
    below = sum(1 for h in history if h < value)
    return round(below / len(history) * 100, 1)


def describe(trade: dict, history: list[dict]) -> dict:
    """trade / history 都需含 FIELDS 里的键（可缺失，缺失则跳过）。"""
    sample = len(history)
    out: dict = {"sample": sample, "sufficient": sample >= MIN_HISTORY}

    for field in FIELDS:
        value = trade.get(field)
        if value is None:
            continue
        past = [h[field] for h in history if h.get(field) is not None]
        if not past:
            continue
        # 并列时取最小的名次，保证「第 N 高」不会因排序抖动而变
        rank = 1 + sum(1 for h in past if h >= value)
        out[field] = {
            "value": value,
            "pct": percentile_rank(value, past),
            "rank": rank,
            "compared": len(past),
        }

    if not out["sufficient"]:
        out["reason"] = f"历史只有 {sample} 笔，不足 {MIN_HISTORY} 笔，分位仅供参考"
    return out
