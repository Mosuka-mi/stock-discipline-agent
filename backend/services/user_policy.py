"""每个用户的密封策略：阈值集有版本、有指纹，历史流水引用当时生效的版本。

策略不可变：修改 = 插入新版本，旧版本永久保留。版本 0 是内置默认策略（不落表）。
指纹算法在评分库 `trade_discipline.policy`（纯函数、有单测），本模块只负责
「存版本」「取当前版本」「把阈值快照转回 Context」。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from models import UserPolicy
from trade_discipline.policy import policy_hash
from trade_discipline.schema import Context

DEFAULT_VERSION = 0


def baseline_policy() -> dict[str, Any]:
    """内置默认策略：与不带任何覆盖参数的 Context 完全一致。"""
    ctx = Context()
    return {
        "version": DEFAULT_VERSION,
        "thresholds": ctx.threshold_snapshot(),
        "policy_hash": policy_hash(ctx),
        "note": None,
        "source": "default",
    }


def load_policy(db: Session, user_id: int) -> dict[str, Any]:
    """当前生效的策略：最新版本行；没有自定义过就是默认策略。"""
    row = (
        db.query(UserPolicy)
        .filter(UserPolicy.user_id == user_id)
        .order_by(UserPolicy.version.desc())
        .first()
    )
    if row is None:
        return baseline_policy()
    return {
        "version": row.version,
        "thresholds": row.thresholds,
        "policy_hash": row.policy_hash,
        "note": row.note,
        "source": "custom",
    }


def context_from_thresholds(thresholds: dict[str, Any]) -> Context:
    """阈值快照（Review 口径，含扁平的 budget_*）→ 可评分/可校验的 Context。"""
    data = dict(thresholds)
    budget = {key[len("budget_"):]: data.pop(key) for key in list(data) if key.startswith("budget_")}
    if budget:
        data["category_budget"] = budget
    return Context(**data)


def merge_overrides(current: dict[str, Any], overrides: dict[str, Any]) -> dict[str, float]:
    """在完整阈值快照上打补丁。快照里没有的键直接报错，避免打错字静默失效。"""
    unknown = set(overrides) - set(current)
    if unknown:
        raise ValueError(
            f"未知阈值字段 {sorted(unknown)}；可用字段见 GET /api/trades/policy 返回的 thresholds"
        )
    return {**current, **overrides}


def seal_policy(
    db: Session, user_id: int, overrides: dict[str, Any], note: str | None = None
) -> dict[str, Any]:
    """校验并封存新版本。与当前策略指纹相同则不产生新版本。"""
    current = load_policy(db, user_id)
    merged = merge_overrides(current["thresholds"], overrides)
    ctx = context_from_thresholds(merged)
    new_hash = policy_hash(ctx)
    if new_hash == current["policy_hash"]:
        return {**current, "changed": False}

    row = UserPolicy(
        user_id=user_id,
        version=current["version"] + 1,
        thresholds=ctx.threshold_snapshot(),
        policy_hash=new_hash,
        note=note,
    )
    db.add(row)
    db.commit()
    return {
        "version": row.version,
        "thresholds": row.thresholds,
        "policy_hash": row.policy_hash,
        "note": row.note,
        "source": "custom",
        "changed": True,
    }


def policy_history(db: Session, user_id: int) -> list[dict[str, Any]]:
    rows = (
        db.query(UserPolicy)
        .filter(UserPolicy.user_id == user_id)
        .order_by(UserPolicy.version.desc())
        .all()
    )
    return [row.to_dict() for row in rows]