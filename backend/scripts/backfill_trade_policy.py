"""给存量流水补 policy_hash（策略版本按能否确定填 0 或留 NULL）。

迁移只加列；这里按行上冻结的 thresholds 重算指纹。幂等：已有 policy_hash 的行跳过。
阈值等于内置默认策略的行补 `policy_version=0`（历史上从没自定义过策略）；
对不上的保持 NULL——当时没有版本可引用，不猜。

用法（在 backend 目录下）：
    python scripts/backfill_trade_policy.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from database import session                                              # noqa: E402
from models import TradeLog                                              # noqa: E402
from services.user_policy import baseline_policy, context_from_thresholds  # noqa: E402
from trade_discipline.policy import policy_hash                          # noqa: E402


def backfill() -> dict:
    with session() as db:
        rows = db.query(TradeLog).filter(TradeLog.policy_hash.is_(None)).all()
        filled = 0
        for row in rows:
            if not row.thresholds:
                continue
            rv = row.ruleset_version or "v1"
            default_hash = baseline_policy(rv)["policy_hash"]
            ctx = context_from_thresholds(row.thresholds, ruleset_version=rv)
            row.policy_hash = policy_hash(ctx)
            row.policy_version = 0 if row.policy_hash == default_hash else None
            filled += 1
        db.commit()
        return {"filled": filled, "scanned": len(rows)}


if __name__ == "__main__":
    print(json.dumps(backfill(), ensure_ascii=False, indent=2))