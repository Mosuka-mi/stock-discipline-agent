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
):
    return {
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


def test_insufficient_sample_blocks_comparison():
    rows = [_t(ret_t5=1.0) for _ in range(4)] + [_t(verdict="risky", ret_t5=-2.0)]
    r = build_weekly(rows, WEEK)

    assert r["outcome"]["comparable"] is False       # 违规组只有 1 笔
    assert r["outcome"]["ok"]["n"] == 4


def test_comparison_when_both_groups_enough():
    rows = [_t(ret_t5=float(i)) for i in range(1, 6)]                  # 1..5 → 均值 3
    rows += [_t(verdict="risky", ret_t5=float(-i)) for i in range(1, 6)]  # -1..-5 → 均值 -3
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
