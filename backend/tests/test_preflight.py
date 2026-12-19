"""盘前纪律预检的纯函数测试：不连库、不联网。"""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from services.preflight import (
    PreflightInputError,
    build_preflight_args,
    compare_plan_actual,
    extract_near_misses,
    parse_when,
    trade_args_from_plan,
    validate_input,
)


def test_validate_input_normalizes_and_rejects_bad_fields():
    ok = validate_input({
        "code": " 600519 ", "side": "buy", "price": "10.46", "qty": "300",
        "reason": "怕踏空", "position_pct_after": "30",
    })
    assert ok["code"] == "600519"
    assert ok["price"] == 10.46 and ok["qty"] == 300
    assert ok["position_pct_after"] == 30.0

    for payload, keyword in [
        ({"code": "60051", "side": "buy", "price": 1, "qty": 100}, "6 位"),
        ({"code": "600519", "side": "hold", "price": 1, "qty": 100}, "side"),
        ({"code": "600519", "side": "buy", "price": 0, "qty": 100}, "price"),
        ({"code": "600519", "side": "buy", "price": 1, "qty": 0}, "qty"),
        ({"code": "600519", "side": "buy", "price": 1, "qty": 100,
          "position_pct_after": 120}, "position"),
    ]:
        with pytest.raises(PreflightInputError, match=keyword):
            validate_input(payload)


def test_parse_when_requires_timezone_and_defaults_to_now():
    when = parse_when("2026-12-02T10:15:00+08:00")
    assert when.utcoffset().total_seconds() == 8 * 3600
    with pytest.raises(PreflightInputError, match="时区"):
        parse_when("2026-12-02T10:15:00")
    with pytest.raises(PreflightInputError, match="ISO8601"):
        parse_when("12/02/2026")
    fixed = parse_when(None, now=datetime(2026, 12, 2, 2, 0, tzinfo=timezone.utc))
    assert fixed.hour == 10 and fixed.utcoffset().total_seconds() == 8 * 3600


def test_build_args_uses_policy_context_and_recent():
    args = build_preflight_args(
        code="600519", side="buy", price=10.46, qty=300, reason="怕踏空",
        when_iso="2026-12-02T10:15:00+08:00",
        snap={"day_change": 6.8, "ma20_dev": 9.2, "ma250_dev": None,
              "high": 10.5, "low": 9.5},
        position_pct_after=30.0, pnl_pct=None, hold_days=None,
        recent=[{"ts": "2026-12-02T09:40:00+08:00", "code": "600519",
                 "side": "buy", "trade_id": "1"}],
        policy_context={"max_single_pct": 25.0, "recent": []},
    )
    assert args["day_high"] == 10.5 and args["day_low"] == 9.5
    assert args["position_pct_after"] == 30.0
    assert args["context"]["max_single_pct"] == 25.0
    assert len(args["context"]["recent"]) == 1
    assert "pnl_pct" not in args and "hold_days" not in args


def test_extract_near_misses_filters_by_proximity_and_skips_hits():
    audit = [
        {"rule": "chase_day_surge", "outcome": "pass", "actual": 4.5, "limit": 5.0},
        {"rule": "over_position", "outcome": "pass", "actual": 10.0, "limit": 20.0},
        {"rule": "chase_top", "outcome": "hit", "actual": 0.96, "limit": 0.9},
        {"rule": "panic_sell", "outcome": "pass", "actual": None, "limit": 4.0},
    ]
    near = extract_near_misses(audit)
    assert [n["rule"] for n in near] == ["chase_day_surge"]
    assert near[0]["proximity"] == 0.9


def test_trade_args_from_plan_respects_auto_position():
    base = dict(
        code="600519", side="buy", price=10.46, qty=300, reason="按计划",
        ts=datetime(2026, 12, 2, 10, 15), position_pct_after=30.0,
    )
    manual = SimpleNamespace(**base, position_auto=False)
    auto = SimpleNamespace(**base, position_auto=True)
    assert trade_args_from_plan(manual)["position_pct_after"] == 30.0
    assert trade_args_from_plan(manual)["ts"] == "2026-12-02T10:15:00+08:00"
    assert "position_pct_after" not in trade_args_from_plan(auto)


def test_compare_plan_actual_computes_score_delta():
    plan = {"score": 70, "verdict": "risky", "price": 10.46, "qty": 300,
            "position_pct_after": 30.0}
    trade = {"id": 9, "score": 55, "verdict": "violation", "price": 10.8,
             "qty": 300, "ts": "2026-12-02 10:20:00", "hits": []}
    cmp = compare_plan_actual(plan, trade)
    assert cmp["score_delta"] == -15
    assert cmp["actual"]["trade_id"] == 9
    empty = compare_plan_actual(plan, None)
    assert empty["actual"]["score"] is None and empty["score_delta"] is None
