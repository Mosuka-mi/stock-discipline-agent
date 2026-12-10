"""审计链的载荷与接链测试：不连库，用假行对象验证纯映射。"""

from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace

from services.trade_audit import audit_payload, links_from_rows, next_link_fields
from trade_discipline.audit import GENESIS_HASH, verify_chain

EXPECTED_KEYS = {
    "id", "user_id", "code", "name", "side", "price", "qty", "ts", "reason",
    "day_change", "ma20_dev", "ma250_dev", "day_high", "day_low", "position_pct_after",
    "score", "verdict", "hits", "rule_audit", "ruleset_version", "thresholds",
    "pnl_pct", "hold_days",
}


def _row(**kw):
    base = dict(
        id=1, user_id=7, code="600519", name="贵州茅台", side="buy",
        price=Decimal("10.46"), qty=100, ts=datetime(2026, 12, 1, 10, 0, 0),
        reason="盘前计划内的分批建仓",
        day_change=Decimal("6.80"), ma20_dev=Decimal("9.20"), ma250_dev=None,
        day_high=Decimal("10.50"), day_low=Decimal("9.50"),
        position_pct_after=Decimal("30.00"), score=70, verdict="risky",
        hits=[{"rule": "chase_top", "penalty": 15, "actual": 0.96, "limit": 0.9}],
        rule_audit=[{"rule": "chase_top", "outcome": "hit", "actual": 0.96,
                     "limit": 0.9, "subjects": ["intraday_pos"], "measured": {}}],
        ruleset_version="v1", thresholds={"chase_intraday_pos": 0.9},
        pnl_pct=None, hold_days=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def test_payload_covers_trade_snapshot_and_score_fields():
    payload = audit_payload(_row())
    assert set(payload) == EXPECTED_KEYS


def test_payload_normalizes_decimal_to_float():
    """读回时 Numeric 是 Decimal；payload 统一成 float。"""
    payload = audit_payload(_row())
    assert payload["price"] == 10.46
    assert isinstance(payload["price"], float)
    assert payload["ts"] == "2026-12-01 10:00:00"


def test_payload_same_for_insert_floats_and_readback_decimals():
    """插入时是 float、读回时是 Decimal：两侧必须得到逐字节相同的 payload。"""
    readback = audit_payload(_row())
    insert = audit_payload(_row(
        price=10.46, day_change=6.8, ma20_dev=9.2,
        day_high=10.5, day_low=9.5, position_pct_after=30.0,
    ))
    assert insert == readback


def test_payload_excludes_hash_columns():
    """自己证自己没有意义：链字段不能进 payload。"""
    payload = audit_payload(_row(audit_seq=5, prev_hash="a" * 64, record_hash="b" * 64))
    assert "audit_seq" not in payload
    assert "prev_hash" not in payload
    assert "record_hash" not in payload


def test_payload_keeps_rule_audit_intact():
    """rule_audit 是冻结的一部分：改它必须同样断链。"""
    payload = audit_payload(_row())
    assert payload["rule_audit"][0]["actual"] == 0.96


def test_next_link_starts_at_genesis():
    seq, prev, digest = next_link_fields(None, audit_payload(_row()))
    assert (seq, prev) == (1, GENESIS_HASH)
    assert len(digest) == 64


def test_next_link_chains_to_head():
    seq, prev, digest = next_link_fields((1, "a" * 64), audit_payload(_row(id=2)))
    assert (seq, prev) == (2, "a" * 64)
    assert len(digest) == 64


def test_links_verify_and_detect_off_chain_edit():
    row1 = _row(id=1)
    seq1, prev1, hash1 = next_link_fields(None, audit_payload(row1))
    row1.audit_seq, row1.prev_hash, row1.record_hash = seq1, prev1, hash1

    row2 = _row(id=2, score=80, verdict="ok")
    seq2, prev2, hash2 = next_link_fields((seq1, hash1), audit_payload(row2))
    row2.audit_seq, row2.prev_hash, row2.record_hash = seq2, prev2, hash2

    assert verify_chain(links_from_rows([row1, row2]))["verified"] is True

    # 直接改库（不经过链）：重放时在第 2 条断链
    row2.score = 100
    result = verify_chain(links_from_rows([row1, row2]))
    assert result["verified"] is False
    assert result["first_break_at"] == 2