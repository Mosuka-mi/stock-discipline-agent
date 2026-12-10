"""记忆复合排序：语义 + 新近 + 重要性（含访问强化）。

纯函数模块，不连库、不联网，可离线单测。

两个刻意的设计取舍：
- recency 由 created_at 实时算，不落库、不每步改写——避免 FinMem 式
  「每步衰减存储值」带来的状态漂移和重复衰减；
- importance 只存基础值（类别决定），访问强化在对数项里算，
  防止高频记忆在十几轮后被 +5/次的加法饱和到 100 并永久霸榜。
"""

from __future__ import annotations

import math
import os
from datetime import datetime

__all__ = [
    "IMPORTANCE_BY_CATEGORY",
    "RECENCY_TAU_DAYS",
    "CATEGORY_LABEL",
    "importance_for",
    "category_label",
    "score_memory",
]

# 基础重要性：类别决定，不随机（FinMem 的随机初始化不适用于要可审计的复盘）
IMPORTANCE_BY_CATEGORY = {
    "preference": 70,
    "goal": 80,
    "fact": 50,
    "other": 50,
    "reflection": 80,
}

# 新近度衰减参数（天）：事实过期快，反思结论更持久
RECENCY_TAU_DAYS = {
    "preference": 90,
    "goal": 90,
    "fact": 30,
    "other": 30,
    "reflection": 180,
}

CATEGORY_LABEL = {
    "preference": "偏好",
    "fact": "事实",
    "goal": "目标",
    "other": "其他",
    "reflection": "复盘教训",
}

# 权重让语义占主导，新近/重要性只做「同等相关」时的排序微调
WEIGHT_SIM = float(os.getenv("MEMORY_WEIGHT_SIM", "0.70"))
WEIGHT_RECENCY = float(os.getenv("MEMORY_WEIGHT_RECENCY", "0.15"))
WEIGHT_IMPORTANCE = float(os.getenv("MEMORY_WEIGHT_IMPORTANCE", "0.15"))
ACCESS_BOOST = float(os.getenv("MEMORY_ACCESS_BOOST", "5.0"))


def importance_for(category: str) -> int:
    """新记忆的基础重要性；未知类别按 50。"""
    return IMPORTANCE_BY_CATEGORY.get(category or "other", 50)


def category_label(category: str) -> str:
    """注入 prompt 时用的中文类别名；未知类别回退到「其他」。"""
    return CATEGORY_LABEL.get(category or "other", "其他")


def score_memory(
    *,
    sim: float,
    created_at: datetime,
    importance: int,
    access_count: int,
    category: str,
    now: datetime,
    weights: tuple[float, float, float] | None = None,
    outcome_factor: float = 1.0,
) -> float:
    """复合分 = (w_sim·语义 + w_rec·新近 + w_imp·重要性) × 结果加权。

    sim 是余弦相似度（1 - 余弦距离），先夹到 [0, 1]。
    created_at 与 now 必须同为 naive 或同为 aware，混用会抛 TypeError。
    outcome_factor 只对「关联了亏损/违纪交易」的记忆 >1（1.0~1.3 有界乘数），
    语义仍是主导：差距足够大时，加成翻不过来。
    """
    sim = max(0.0, min(1.0, float(sim)))
    age_days = max((now - created_at).total_seconds() / 86400.0, 0.0)
    tau = RECENCY_TAU_DAYS.get(category or "other", 30)
    recency = math.exp(-age_days / tau)
    importance_eff = min(
        100.0, float(importance) + ACCESS_BOOST * math.log1p(max(0, int(access_count)))
    )
    w_sim, w_rec, w_imp = weights or (WEIGHT_SIM, WEIGHT_RECENCY, WEIGHT_IMPORTANCE)
    base = w_sim * sim + w_rec * recency + w_imp * (importance_eff / 100.0)
    return base * max(0.0, float(outcome_factor))