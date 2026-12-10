"""记忆复合排序纯函数测试：不连库、不联网。"""

from datetime import datetime, timedelta

import pytest

from services.memory_rank import category_label, importance_for, score_memory

NOW = datetime(2026, 12, 7, 12, 0, 0)
W = (0.70, 0.15, 0.15)


def test_importance_by_category():
    assert importance_for("preference") == 70
    assert importance_for("goal") == 80
    assert importance_for("fact") == 50
    assert importance_for("reflection") == 80
    assert importance_for("unknown") == 50


def test_category_label():
    assert category_label("reflection") == "复盘教训"
    assert category_label("fact") == "事实"
    assert category_label("unknown") == "其他"


def test_semantic_dominates():
    fresh = score_memory(
        sim=0.9, created_at=NOW, importance=50, access_count=0,
        category="fact", now=NOW, weights=W,
    )
    stale = score_memory(
        sim=0.5, created_at=NOW, importance=50, access_count=0,
        category="fact", now=NOW, weights=W,
    )
    assert fresh > stale


def test_sim_is_clamped():
    def s(x):
        return score_memory(
            sim=x, created_at=NOW, importance=50, access_count=0,
            category="fact", now=NOW, weights=W,
        )

    assert s(-0.5) == s(0.0)
    assert s(1.5) == s(1.0)


def test_access_boost_monotonic_and_capped():
    def s(access, importance=50):
        return score_memory(
            sim=0.6, created_at=NOW, importance=importance, access_count=access,
            category="fact", now=NOW, weights=W,
        )

    assert s(0) < s(1) < s(10) < s(100)

    # 基础重要性已到 100 时，访问强化不再加分（封顶在 100）
    assert s(1000, importance=100) == s(0, importance=100)


def test_reflection_decays_slower_than_fact():
    old = NOW - timedelta(days=60)
    ref = score_memory(
        sim=0.5, created_at=old, importance=80, access_count=0,
        category="reflection", now=NOW, weights=W,
    )
    fact = score_memory(
        sim=0.5, created_at=old, importance=50, access_count=0,
        category="fact", now=NOW, weights=W,
    )
    # 同样 60 天前：反思 τ=180 且重要性更高，应高于事实（τ=30）
    assert ref > fact


def test_future_timestamp_treated_as_now():
    future = NOW + timedelta(days=10)
    a = score_memory(
        sim=0.5, created_at=future, importance=50, access_count=0,
        category="fact", now=NOW, weights=W,
    )
    b = score_memory(
        sim=0.5, created_at=NOW, importance=50, access_count=0,
        category="fact", now=NOW, weights=W,
    )
    assert a == b


def test_outcome_factor_scales_score():
    """结果加权是乘数：同一份复合分，1.3 倍就是 1.3 倍。"""
    kwargs = dict(sim=0.8, created_at=NOW, importance=50, access_count=0,
                  category="reflection", now=NOW, weights=W)
    assert score_memory(**kwargs, outcome_factor=1.3) == pytest.approx(
        score_memory(**kwargs) * 1.3
    )


def test_outcome_boost_cannot_flip_far_apart_relevance():
    """语义差得远时，加满 30% 也翻不过来：结果加权只是同等相关下的微调。"""
    strong = score_memory(sim=0.95, created_at=NOW, importance=80, access_count=0,
                          category="reflection", now=NOW, weights=W)
    weak = score_memory(sim=0.30, created_at=NOW, importance=80, access_count=0,
                        category="reflection", now=NOW, weights=W, outcome_factor=1.3)
    assert strong > weak