"""交易流水的审计链：把冻结字段串成哈希链，事后可验证未被改动。

哈希与链校验在 `trade_discipline.audit`（纯函数、有单测）；本模块只负责
「选哪些字段作为 payload」「从库里取链头/整链」「把新行接进链」。

链按用户各成一条：user_id 进 payload 且出现在查询条件里，跨用户搬行会断链。
"""

from __future__ import annotations

from typing import Any

from models import TradeLog
from trade_discipline.audit import GENESIS_HASH, ChainLink, record_hash, verify_chain

TS_FORMAT = "%Y-%m-%d %H:%M:%S"


def _num(value) -> float | None:
    """Numeric 列插入时是 float、读回时是 Decimal：统一成 float，两侧 payload 才一致。"""
    return None if value is None else float(value)


def _ts(value) -> str | None:
    return value.strftime(TS_FORMAT) if value else None


def audit_payload(row) -> dict[str, Any]:
    """链上要覆盖的字段：成交 + 当日快照 + 冻结评分。

    刻意不含 `created_at`（写入时刻，不属于判定内容）与三个链字段本身
    （否则自己证自己）。改这个字段集合等于改变历史哈希的语义，老流水会验不过——
    加字段前先想清楚要不要重算整条链。
    """
    return {
        "id": row.id,
        "user_id": row.user_id,
        "code": row.code,
        "name": row.name,
        "side": row.side,
        "price": _num(row.price),
        "qty": row.qty,
        "ts": _ts(row.ts),
        "reason": row.reason,
        "day_change": _num(row.day_change),
        "ma20_dev": _num(row.ma20_dev),
        "ma250_dev": _num(row.ma250_dev),
        "day_high": _num(row.day_high),
        "day_low": _num(row.day_low),
        "position_pct_after": _num(row.position_pct_after),
        "score": row.score,
        "verdict": row.verdict,
        "hits": row.hits,
        "rule_audit": row.rule_audit,
        "ruleset_version": row.ruleset_version,
        "thresholds": row.thresholds,
        "pnl_pct": _num(row.pnl_pct),
        "hold_days": row.hold_days,
    }


def next_link_fields(
    head: tuple[int, str] | None, payload: dict[str, Any]
) -> tuple[int, str, str]:
    """纯函数：给定链头 (seq, record_hash) 与 payload，算出新行的三个链字段。"""
    seq = (head[0] + 1) if head else 1
    prev = head[1] if head else GENESIS_HASH
    return seq, prev, record_hash(prev, payload)


def links_from_rows(rows) -> list[ChainLink]:
    """把库里的行映射成链节；payload 一律从行字段重建，不信任行上的指纹。"""
    return [
        ChainLink(
            seq=r.audit_seq,
            payload=audit_payload(r),
            prev_hash=r.prev_hash,
            record_hash=r.record_hash,
        )
        for r in rows
    ]


def append_to_chain(db, row) -> None:
    """在写入流水的事务里调用（row 已 flush，id 已生成）。"""
    head = (
        db.query(TradeLog)
        .filter(TradeLog.user_id == row.user_id, TradeLog.audit_seq.isnot(None))
        .order_by(TradeLog.audit_seq.desc())
        .first()
    )
    seq, prev, digest = next_link_fields(
        (head.audit_seq, head.record_hash) if head else None,
        audit_payload(row),
    )
    row.audit_seq = seq
    row.prev_hash = prev
    row.record_hash = digest


def verify_user_chain(db, user_id: int) -> dict[str, Any]:
    """重放本用户的整条链。有未入链的行时直接报出来，不假装通过。"""
    rows = (
        db.query(TradeLog)
        .filter(TradeLog.user_id == user_id)
        .order_by(TradeLog.id.asc())
        .all()
    )
    unchained = [
        r.id for r in rows
        if r.audit_seq is None or not r.record_hash or not r.prev_hash
    ]
    if unchained:
        return {
            "verified": False,
            "checked_count": 0,
            "first_break_at": None,
            "reason": "存在未入链的流水：请先运行 scripts/backfill_trade_audit.py",
            "unchained": unchained,
            "last_record_hash": None,
        }

    result = verify_chain(links_from_rows(rows))
    result["last_record_hash"] = rows[-1].record_hash if rows else None
    return result