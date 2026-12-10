"""重算并回填 trade_logs 的审计链。

迁移只加列，回填在这里跑：按用户、按 id 升序重算整条链。
幂等——链完全由冻结字段决定，重跑得到同一串哈希。

用法（在 backend 目录下）：
    python scripts/backfill_trade_audit.py            # 回填
    python scripts/backfill_trade_audit.py --verify   # 只验证，不回填
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from database import session                      # noqa: E402
from models import TradeLog                       # noqa: E402
from services.trade_audit import audit_payload, verify_user_chain  # noqa: E402
from trade_discipline.audit import GENESIS_HASH, record_hash       # noqa: E402


def _user_ids(db) -> list[int]:
    return [uid for (uid,) in db.query(TradeLog.user_id).distinct().all()]


def backfill() -> dict:
    with session() as db:
        user_ids = _user_ids(db)
        total = 0
        for uid in user_ids:
            prev = GENESIS_HASH
            rows = (
                db.query(TradeLog)
                .filter(TradeLog.user_id == uid)
                .order_by(TradeLog.id.asc())
                .all()
            )
            for seq, row in enumerate(rows, 1):
                row.audit_seq = seq
                row.prev_hash = prev
                row.record_hash = record_hash(prev, audit_payload(row))
                prev = row.record_hash
                total += 1
        db.commit()
        return {"users": len(user_ids), "rows": total}


def verify() -> dict:
    with session() as db:
        return {str(uid): verify_user_chain(db, uid) for uid in _user_ids(db)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="回填/验证 trade_logs 审计链")
    parser.add_argument("--verify", action="store_true", help="只验证，不回填")
    args = parser.parse_args()
    result = verify() if args.verify else backfill()
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))