"""周报聚合的纯函数测试：不连库，边界（空周/样本不足/窗口未满）全部覆盖。"""

from datetime import date

from services.weekly_report import build_weekly

WEEK = date(2026, 11, 30)          # 周一


def _t(
    day: str = "2026-12-01",
    side: str = "buy",
    verdict: str = "ok",
    hits: list | None = None,
    ret_t5: float | None = None,
    bench: float | None = None,
    dd: float | None = None,
    code: str = "600519",
    **kwargs,
):
    row = {
        "ts": f"{day}T10:15:00+08:00",
        "code": code,
        "name": "测试票",
        "side": side,
        "verdict": verdict,
        "hits": hits or [],
        "ret_t5": ret_t5,
        "bench_ret_t5": bench,
        "max_dd_5": dd,
    }
    row.update(kwargs)
    return row


def test_empty_week():
    r = build_weekly([], WEEK)

    assert r["count"]["total"] == 0
    assert r["compliance"]["rate_pct"] is None      # 不能除零成 0.0
    assert r["compliance"]["insufficient_sample"] is True
    assert r["top_rules"] == []
    assert r["outcome"]["comparable"] is False


def test_compliance_rate():
    rows = [_t() for _ in range(4)] + [_t(verdict="violation")]
    r = build_weekly(rows, WEEK)

    assert r["count"]["total"] == 5
    assert r["compliance"]["ok"] == 4
    assert r["compliance"]["violation"] == 1
    assert r["compliance"]["rate_pct"] == 80.0


def test_top_rules_sorted_and_stable():
    rows = [
        _t(hits=[{"rule": "chase_top", "penalty": 15}]),
        _t(hits=[{"rule": "over_position", "penalty": 25},
                 {"rule": "chase_top", "penalty": 15}]),
        _t(hits=[{"rule": "chase_top", "penalty": 15},
                 {"rule": "no_reason", "penalty": 5}]),
    ]
    r = build_weekly(rows, WEEK)

    # 次数降序；同次数按规则名字母序 → chase_top, no_reason, over_position
    assert [x["rule"] for x in r["top_rules"]] == ["chase_top", "no_reason", "over_position"]
    assert r["top_rules"][0]["count"] == 3
    assert r["top_rules"][0]["penalty_sum"] == 45
    assert r["top_rules"][0]["label"] == "追在日内高点"
    assert r["rule_labels"]["over_position"] == "单票仓位超限"


def test_insufficient_sample_blocks_comparison():
    rows = [_t(ret_t5=1.0) for _ in range(4)] + [_t(verdict="risky", hits=[{"rule": "over_position", "penalty": 25, "level": "violation"}], ret_t5=-2.0)]
    r = build_weekly(rows, WEEK)

    assert r["outcome"]["comparable"] is False       # 违规组只有 1 笔
    assert r["outcome"]["ok"]["n"] == 4


def test_comparison_when_both_groups_enough():
    rows = [_t(ret_t5=float(i)) for i in range(1, 6)]                  # 1..5 → 均值 3
    rows += [_t(verdict="risky", hits=[{"rule": "over_position", "penalty": 25, "level": "violation"}], ret_t5=float(-i)) for i in range(1, 6)]  # -1..-5 → 均值 -3
    r = build_weekly(rows, WEEK)

    assert r["outcome"]["comparable"] is True
    assert r["outcome"]["ok"]["mean_ret_t5"] == 3.0
    assert r["outcome"]["bad"]["mean_ret_t5"] == -3.0
    assert r["outcome"]["ok"]["win_rate_pct"] == 100.0
    assert r["outcome"]["bad"]["win_rate_pct"] == 0.0


def test_sell_rows_excluded_from_return_comparison():
    """卖出笔的 ret_t5 是『卖出后股价怎么走』，混进买入收益会污染均值。"""
    rows = [_t(ret_t5=float(i)) for i in range(1, 6)]
    rows += [_t(side="sell", ret_t5=50.0) for _ in range(5)]
    r = build_weekly(rows, WEEK)

    assert r["outcome"]["ok"]["n"] == 5           # 卖出笔没进来
    assert r["outcome"]["ok"]["mean_ret_t5"] == 3.0


def test_pending_counts_rows_without_t5():
    rows = [_t(ret_t5=1.0), _t(ret_t5=None), _t(side="sell", ret_t5=None)]
    r = build_weekly(rows, WEEK)

    assert r["pending"] == 2


def test_zero_return_is_not_a_win():
    rows = [_t(ret_t5=0.0), _t(ret_t5=2.0)]
    r = build_weekly(rows, WEEK)

    assert r["outcome"]["ok"]["win_rate_pct"] == 50.0


def test_benchmark_mean():
    rows = [_t(ret_t5=5.0, bench=1.0), _t(ret_t5=1.0, bench=-1.0)]
    r = build_weekly(rows, WEEK)

    assert r["outcome"]["bench_mean_ret_t5"] == 0.0


def test_filters_out_of_week_trades():
    rows = [
        _t(day="2026-11-27"),   # 上周五
        _t(day="2026-11-30"),   # 周一，算
        _t(day="2026-12-06"),   # 周日，算
        _t(day="2026-12-07"),   # 下周一，不算
    ]
    r = build_weekly(rows, WEEK)

    assert r["count"]["total"] == 2
    assert r["week"]["start"] == "2026-11-30"
    assert r["week"]["end"] == "2026-12-06"


def test_worst_trade_picks_deepest_drawdown():
    rows = [
        _t(code="600519", dd=-2.0),
        _t(code="000001", dd=-9.5),
        _t(code="600036", dd=-4.0),
    ]
    r = build_weekly(rows, WEEK)

    assert r["worst_trade"]["code"] == "000001"
    assert r["worst_trade"]["max_dd_5"] == -9.5


def test_enriched_fields_present_even_when_empty():
    r = build_weekly([], WEEK)

    assert r["score"] == {"mean": None, "min": None, "max": None}
    assert len(r["by_day"]) == 7
    assert r["by_stock"] == []
    assert r["hits_total"] == 0
    assert r["penalty_total"] == 0


def test_score_stats():
    rows = [
        {**_t(), "score": 100},
        {**_t(), "score": 80},
        {**_t(), "score": 60},
    ]
    r = build_weekly(rows, WEEK)

    assert r["score"] == {"mean": 80.0, "min": 60, "max": 100}


def test_by_day_covers_week_and_counts_verdicts():
    rows = [
        _t(day="2026-11-30"),
        _t(day="2026-12-01"),
        _t(day="2026-12-01", side="sell", verdict="risky"),
        _t(day="2026-12-06", verdict="violation"),
    ]
    r = build_weekly(rows, WEEK)

    by_day = {d["date"]: d for d in r["by_day"]}
    assert len(r["by_day"]) == 7
    assert by_day["2026-11-30"]["total"] == 1
    assert by_day["2026-12-01"]["total"] == 2
    assert by_day["2026-12-01"]["buy"] == 1
    assert by_day["2026-12-01"]["sell"] == 1
    assert by_day["2026-12-01"]["flagged"] == 1
    assert by_day["2026-12-06"]["flagged"] == 1
    assert by_day["2026-12-02"]["total"] == 0


def test_by_stock_sorted_by_count_then_code():
    rows = [
        _t(code="600519", hits=[{"rule": "chase_top", "penalty": 15}]),
        _t(code="600519", verdict="risky", hits=[{"rule": "over_position", "penalty": 25}]),
        _t(code="000001"),
        _t(code="600036", verdict="violation", hits=[{"rule": "no_reason", "penalty": 5}]),
    ]
    r = build_weekly(rows, WEEK)

    assert [x["code"] for x in r["by_stock"]] == ["600519", "000001", "600036"]
    top = r["by_stock"][0]
    assert top["count"] == 2
    assert top["flagged"] == 1
    assert top["penalty_sum"] == 40
    assert r["hits_total"] == 3
    assert r["penalty_total"] == 45


# ---------------------------------------------------------------------------
# 口径回归：零命中分组、级别、卖出语义、实际扣分、策略版本、规则覆盖
# ---------------------------------------------------------------------------

def test_warn_hit_is_not_clean_even_if_verdict_ok():
    rows = [
        _t(verdict="ok", hits=[{"rule": "chase_top", "penalty": 15, "level": "warn"}], ret_t5=1.0),
        _t(verdict="ok", ret_t5=2.0),
    ]
    r = build_weekly(rows, WEEK)

    assert r["compliance"]["ok"] == 2                 # verdict 仍按 ok 统计
    assert r["compliance"]["clean"] == 1
    assert r["compliance"]["warn_only"] == 1
    assert r["compliance"]["clean_rate_pct"] == 50.0
    assert r["compliance"]["rate_pct"] == 100.0
    # outcome 按零命中分组：warn 命中那笔进违规组
    assert r["outcome"]["ok"]["n"] == 1
    assert r["outcome"]["bad"]["n"] == 1


def test_sell_rows_never_become_best_or_worst_buy():
    rows = [
        _t(code="600519", ret_t5=2.0, dd=-1.0),
        _t(side="sell", ret_t5=9.9, dd=-30.0),
    ]
    r = build_weekly(rows, WEEK)

    assert r["best_trade"]["code"] == "600519"
    assert r["worst_trade"]["code"] == "600519"
    assert r["sell_side"]["n"] == 1
    assert r["sell_side"]["post_sell_up_count"] == 1
    assert r["sell_side"]["mean_post_sell_ret_t5"] == 9.9


def test_applied_penalty_uses_category_budget():
    rows = [
        _t(hits=[
            {"rule": "chase_day_surge", "penalty": 10, "level": "violation"},
            {"rule": "far_above_ma20", "penalty": 10, "level": "violation"},
            {"rule": "chase_top", "penalty": 15, "level": "warn"},
        ]),
    ]
    r = build_weekly(rows, WEEK)

    assert r["penalty_total"] == 35                   # 原始扣分
    assert r["applied_penalty_total"] == 30           # chase 类别封顶 30


def test_mixed_policy_versions_flagged():
    rows = [
        _t(day="2026-12-01", policy_version=0),
        _t(day="2026-12-02", policy_version=1),
    ]
    r = build_weekly(rows, WEEK)

    assert r["policy_versions"] == [0, 1]
    assert r["mixed_policy"] is True
    assert any("策略版本" in g for g in r["data_gaps"])


def test_rule_coverage_separates_unmeasured_from_pass():
    audit = [
        {"rule": "over_position", "outcome": "pass"},
        {"rule": "chase_day_surge", "outcome": "pass", "actual": 1.0, "limit": 5.0},
        {"rule": "chase_top", "outcome": "hit", "level": "warn", "actual": 0.95, "limit": 0.9},
    ]
    rows = [_t(rule_audit=audit)]
    r = build_weekly(rows, WEEK)

    cov = {x["rule"]: x for x in r["rule_coverage"]}
    assert cov["over_position"]["unmeasured"] == 1
    assert cov["chase_day_surge"]["readings"] == 1
    assert cov["chase_top"]["hits"] == 1
    assert r["unmeasured_total"] == 1


def test_missing_rule_audit_is_reported_as_data_gap():
    r = build_weekly([_t()], WEEK)

    assert r["missing_rule_audit"] == 1
    assert any("rule_audit" in g for g in r["data_gaps"])


def test_rule_coverage_excludes_not_applicable_status():
    audit = [
        {"rule": "panic_sell", "outcome": "pass", "status": "not_applicable"},
        {"rule": "averaging_down", "outcome": "pass", "status": "skipped"},
        {"rule": "chase_day_surge", "outcome": "pass", "status": "pass", "actual": 1.0, "limit": 5.0},
    ]
    r = build_weekly([_t(rule_audit=audit)], WEEK)
    cov = {x["rule"]: x for x in r["rule_coverage"]}
    assert cov["panic_sell"]["unmeasured"] == 0
    assert cov["averaging_down"]["unmeasured"] == 1
    assert cov["chase_day_surge"]["readings"] == 1
    assert r["unmeasured_total"] == 1


def test_mixed_ruleset_versions_flagged():
    rows = [
        _t(day="2026-12-01", policy_version=1, ruleset_version="v1"),
        _t(day="2026-12-02", policy_version=1, ruleset_version="v2"),
    ]
    r = build_weekly(rows, WEEK)
    assert r["ruleset_versions"] == ["v1", "v2"]
    assert r["mixed_policy"] is True
    assert any("规则集版本" in g for g in r["data_gaps"])
