"""密封策略的纯函数测试：阈值快照 ↔ Context 往返、覆盖合并、未知键拒绝。"""

import pytest
from pydantic import ValidationError

from services.user_policy import (
    baseline_policy,
    context_from_thresholds,
    merge_overrides,
)
from trade_discipline.policy import policy_hash
from trade_discipline.schema import Context


def test_roundtrip_default_snapshot():
    ctx = Context()
    snapshot = ctx.threshold_snapshot()
    again = context_from_thresholds(snapshot)
    assert again.threshold_snapshot() == snapshot
    assert policy_hash(again) == policy_hash(ctx)


def test_roundtrip_custom_thresholds():
    custom = Context(chase_day_change_pct=6.0, category_budget={"chase": 45})
    again = context_from_thresholds(custom.threshold_snapshot())
    assert again.chase_day_change_pct == 6.0
    assert again.category_budget == {"chase": 45}
    assert policy_hash(again) == policy_hash(custom)


def test_baseline_matches_default_context():
    baseline = baseline_policy()
    assert baseline["version"] == 0
    assert baseline["policy_hash"] == policy_hash(Context())


def test_merge_overrides_applies_patch_only():
    current = Context().threshold_snapshot()
    merged = merge_overrides(current, {"chase_day_change_pct": 6.0})
    assert merged["chase_day_change_pct"] == 6.0
    assert merged["max_single_pct"] == current["max_single_pct"]
    assert policy_hash(context_from_thresholds(merged)) != baseline_policy()["policy_hash"]


def test_merge_overrides_rejects_unknown_key():
    """打错一个键必须报错：静默失效的配置比报错难查一个数量级。"""
    with pytest.raises(ValueError, match="未知阈值字段"):
        merge_overrides(Context().threshold_snapshot(), {"chase_day_change": 6.0})


def test_invalid_value_rejected_by_context():
    with pytest.raises(ValidationError):
        context_from_thresholds({**Context().threshold_snapshot(), "max_single_pct": 200.0})


def test_same_values_do_not_create_new_version():
    """把当前值再写一遍，指纹不变 → 调用方据此不产生新版本。"""
    current = baseline_policy()
    merged = merge_overrides(current["thresholds"], {"chase_day_change_pct": 5.0})
    assert policy_hash(context_from_thresholds(merged)) == current["policy_hash"]