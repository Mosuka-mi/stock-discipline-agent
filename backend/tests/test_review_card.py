"""复盘卡纯函数测试：证据、接近阈值、策略指纹与审计链状态。"""
from services.review_card import build_trade_card


def _trade(**kw):
    base = {
        "id": 12, "code": "600519", "name": "贵州茅台", "side": "buy",
        "ts": "2026-12-01 10:15:00", "price": 10.46, "qty": 300,
        "reason": "怕踏空追进去", "score": 55, "verdict": "violation",
        "raw_penalty": 60, "snapshot_date": "2026-12-01",
        "day_change": 6.8, "ma20_dev": 9.2, "day_high": 10.5, "day_low": 9.5,
        "position_pct_after": 30.0, "pnl_pct": None, "hold_days": None,
        "hits": [{"rule": "chase_top", "level": "warn", "penalty": 15,
                  "evidence": "成交价位于当日振幅 96% 位置",
                  "advice": "追高时把委托价下移到 VWAP 附近"}],
        "rule_audit": [
            {"rule": "chase_top", "outcome": "hit", "actual": 0.96, "limit": 0.9},
            {"rule": "chase_day_surge", "outcome": "pass", "actual": 4.5, "limit": 5.0},
        ],
        "policy_version": 2, "policy_hash": "a" * 64, "ruleset_version": "v1",
    }
    base.update(kw)
    return base


def test_card_contains_evidence_near_miss_and_proof():
    proof = {
        "audit_seq": 12, "record_hash": "b" * 64,
        "self_consistent": True, "chain_verified": True, "checked_count": 12,
        "first_break_at": None,
    }
    card = build_trade_card(_trade(), proof=proof)
    md = card["markdown"]
    assert card["verdict_label"] == "违规"
    assert card["raw_penalty"] == 60
    assert "成交价位于当日振幅 96% 位置" in md
    assert "怕踏空追进去" in md
    assert "审计链序号：#12" in md
    assert "本笔自校验：通过" in md
    assert "整链校验：通过（已检查 12 条）" in md
    assert "追当日暴涨" in md            # 接近阈值项的规则中文名
    assert [n["rule"] for n in card["near_misses"]] == ["chase_day_surge"]
    assert card["near_misses"][0]["proximity"] == 0.9


def test_card_handles_unchained_legacy_trade_and_broken_chain():
    card = build_trade_card(_trade(hits=[], verdict="ok", score=100, raw_penalty=None), proof={})
    assert "未入链" in card["markdown"]
    assert "没有命中任何纪律规则" in card["markdown"]
    assert card["raw_penalty"] == 0

    broken = {
        "audit_seq": 3, "self_consistent": False, "chain_verified": False,
        "checked_count": 0, "first_break_at": 2,
    }
    card = build_trade_card(_trade(), proof=broken)
    assert "本笔自校验：未通过" in card["markdown"]
    assert "第一条断链在第 2 条" in card["markdown"]
