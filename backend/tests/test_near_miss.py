"""near-miss 聚合的纯函数测试：计数、band、最近一条、排除项。"""

from services.near_miss import build_near_miss

ROWS = [
    {
        "id": 1, "ts": "2026-12-01 10:00:00", "code": "600519",
        "rule_audit": [
            {"rule": "chase_day_surge", "outcome": "pass", "actual": 4.8, "limit": 5.0},
            {"rule": "chase_top", "outcome": "hit"},
            # 跌 9% 但拿了 10 天才卖：通过是持有天数拦下的，主读数不算 near-miss
            {"rule": "panic_sell", "outcome": "pass", "actual": 9.0, "limit": 4.0,
             "measured": {"drop_pct": 9.0, "hold_days": 10.0}},
            {"rule": "no_reason", "outcome": "pass", "actual": 20.0, "limit": 8.0},
        ],
    },
    {
        "id": 2, "ts": "2026-12-02 10:00:00", "code": "000001",
        "rule_audit": [
            {"rule": "chase_day_surge", "outcome": "pass", "actual": 3.0, "limit": 5.0},
            {"rule": "chase_day_surge", "outcome": "hit"},
            {"rule": "far_above_ma20", "outcome": "pass", "actual": None, "limit": 8.0},
        ],
    },
]


def test_counts_band_and_nearest():
    report = build_near_miss(ROWS, band=0.10)
    by_rule = {r["rule"]: r for r in report["rules"]}

    surge = by_rule["chase_day_surge"]
    assert (surge["hits"], surge["readings"], surge["near_misses"]) == (1, 2, 1)
    # 4.8/5.0 = 0.96 ≥ 0.9；3.0/5.0 = 0.6 不算
    assert surge["nearest"]["trade_id"] == 1
    assert surge["nearest"]["proximity"] == 0.96
    assert report["near_miss_total"] == 1
    assert report["trades"] == 2


def test_cross_primary_pass_is_excluded():
    by_rule = {r["rule"]: r for r in build_near_miss(ROWS)["rules"]}
    panic = by_rule["panic_sell"]
    assert panic["readings"] == 0
    assert panic["near_misses"] == 0
    assert panic["nearest"] is None


def test_hits_and_missing_readings_do_not_count():
    by_rule = {r["rule"]: r for r in build_near_miss(ROWS)["rules"]}
    assert by_rule["chase_top"]["hits"] == 1
    assert by_rule["chase_top"]["readings"] == 0
    assert by_rule["far_above_ma20"]["readings"] == 0


def test_band_controls_near_miss():
    by_rule = {r["rule"]: r for r in build_near_miss(ROWS, band=0.5)["rules"]}
    # 接近度阈值降到 0.5：0.6 与 0.96 都算
    assert by_rule["chase_day_surge"]["near_misses"] == 2


def test_nearest_picks_highest_proximity_across_rows():
    rows = [
        {"id": 1, "ts": "t1", "code": "600519",
         "rule_audit": [{"rule": "overtrade", "outcome": "pass", "actual": 2.0, "limit": 2.0}]},
        {"id": 2, "ts": "t2", "code": "600519",
         "rule_audit": [{"rule": "overtrade", "outcome": "pass", "actual": 1.8, "limit": 2.0}]},
    ]
    stat = build_near_miss(rows)["rules"][0]
    assert stat["nearest"]["trade_id"] == 1
    assert stat["nearest"]["proximity"] == 1.0


def test_empty_rows():
    assert build_near_miss([]) == {
        "trades": 0, "band": 0.1, "near_miss_total": 0, "rules": []
    }