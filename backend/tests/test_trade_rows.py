"""取数层：只测纯映射，不连库。"""

from services.trade_rows import intraday_pos, to_weekly_row

TRADE = {
    "id": 1,
    "code": "600519",
    "name": "模拟01",
    "side": "buy",
    "price": 10.56,
    "qty": 100,
    "ts": "2026-12-01 10:00:00",
    "day_change": 6.8,
    "day_high": 10.6,
    "day_low": 9.8,
    "position_pct_after": 30.0,
    "score": 40,
    "verdict": "violation",
    "hits": [{"rule": "chase_top", "penalty": 15, "evidence": "成交价位于当日振幅 96% 位置"}],
}
OUTCOME = {
    "ret_t1": 1.2,
    "ret_t5": -3.1,
    "max_dd_5": -4.5,
    "bench_ret_t5": -1.0,
    "window_complete": True,
}


def test_intraday_pos():
    assert intraday_pos(10.56, 9.8, 10.6) == 0.95
    assert intraday_pos(10.0, 10.0, 10.0) is None      # 一字板
    assert intraday_pos(10.0, None, 10.6) is None


def test_to_weekly_row_keeps_frozen_score_and_outcome():
    row = to_weekly_row(TRADE, OUTCOME)

    assert row["verdict"] == "violation"
    assert row["score"] == 40
    assert row["hits"][0]["rule"] == "chase_top"
    assert row["price"] == 10.56
    assert row["position_pct_after"] == 30.0
    assert row["ret_t5"] == -3.1
    assert row["bench_ret_t5"] == -1.0
    assert row["window_complete"] is True


def test_missing_outcome_is_none_not_zero():
    """没有后验数据必须留 None：写成 0 会被周报当成「持平」。"""
    row = to_weekly_row(TRADE, None)

    assert row["ret_t5"] is None
    assert row["max_dd_5"] is None
    assert row["window_complete"] is None
