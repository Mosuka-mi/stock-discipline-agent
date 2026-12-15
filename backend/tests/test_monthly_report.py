"""月报聚合纯函数测试：空月、跨月周、样本不足全部离线覆盖。"""

from datetime import date

from services.monthly_report import build_monthly, month_bounds

AUG = date(2026, 8, 1)


def _t(
    day: str = "2026-08-03",
    side: str = "buy",
    verdict: str = "ok",
    hits: list | None = None,
    ret_t5: float | None = None,
    bench: float | None = None,
    dd: float | None = None,
    code: str = "688766",
    score: int = 90,
    **kwargs,
):
    row = {
        "ts": f"{day}T10:15:00",
        "code": code,
        "name": "测试票",
        "side": side,
        "verdict": verdict,
        "hits": hits or [],
        "score": score,
        "ret_t5": ret_t5,
        "bench_ret_t5": bench,
        "max_dd_5": dd,
    }
    row.update(kwargs)
    return row


def test_month_bounds_and_leap_year():
    assert month_bounds(date(2026, 8, 15)) == (date(2026, 8, 1), date(2026, 8, 31))
    assert month_bounds(date(2028, 2, 1)) == (date(2028, 2, 1), date(2028, 2, 29))
    assert month_bounds(date(2026, 12, 31)) == (date(2026, 12, 1), date(2026, 12, 31))


def test_empty_month_shape():
    r = build_monthly([], AUG)

    assert r["month"]["label"] == "2026 年 8 月"
    assert r["count"]["total"] == 0
    assert r["compliance"]["rate_pct"] is None
    assert r["by_week"] == []
    assert len(r["by_day"]) == 31
    assert r["best_trade"] is None
    assert r["worst_trade"] is None


def test_compliance_and_score():
    rows = [_t(score=80) for _ in range(3)] + [_t(verdict="violation", score=40)]
    r = build_monthly(rows, AUG)

    assert r["count"] == {"total": 4, "buy": 4, "sell": 0}
    assert r["compliance"]["ok"] == 3
    assert r["compliance"]["violation"] == 1
    assert r["compliance"]["rate_pct"] == 75.0
    assert r["score"] == {"mean": 70.0, "min": 40, "max": 80}


def test_by_week_clips_to_month_and_counts_penalty():
    # 2026-08-31 是周一；9/1 属于 9 月，不能算进 8 月月报
    rows = [
        _t(day="2026-07-31", hits=[{"rule": "over_position", "penalty": 25}]),
        _t(day="2026-08-03"),
        _t(day="2026-08-04", verdict="risky"),
        _t(day="2026-08-31", verdict="violation"),
        _t(day="2026-09-01"),
    ]
    r = build_monthly(rows, AUG)

    assert r["count"]["total"] == 3
    weeks = {w["week_start"]: w for w in r["by_week"]}
    assert weeks["2026-08-03"]["total"] == 2
    assert weeks["2026-08-03"]["ok"] == 1
    assert weeks["2026-08-03"]["flagged"] == 1
    assert weeks["2026-08-03"]["rate_pct"] == 50.0
    assert weeks["2026-08-31"]["total"] == 1
    assert weeks["2026-08-31"]["week_end"] == "2026-08-31"


def test_top_rules_and_penalty_total():
    rows = [
        _t(hits=[{"rule": "chase_top", "penalty": 15}]),
        _t(hits=[{"rule": "chase_top", "penalty": 15}]),
        _t(hits=[{"rule": "panic_sell", "penalty": 20}]),
    ]
    r = build_monthly(rows, AUG)

    assert [x["rule"] for x in r["top_rules"]] == ["chase_top", "panic_sell"]
    assert r["top_rules"][0]["label"] == "追在日内高点"
    assert r["rule_labels"]["panic_sell"] == "恐慌卖出"
    assert r["hits_total"] == 3
    assert r["penalty_total"] == 50


def test_outcome_only_buys_and_requires_min_sample():
    rows = [_t(ret_t5=1.0) for _ in range(4)]
    rows += [_t(verdict="risky", hits=[{"rule": "over_position", "penalty": 25, "level": "violation"}], ret_t5=-2.0)]
    rows += [_t(side="sell", ret_t5=50.0) for _ in range(5)]
    r = build_monthly(rows, AUG, min_sample=3)

    assert r["outcome"]["ok"]["n"] == 4
    assert r["outcome"]["bad"]["n"] == 1
    assert r["outcome"]["comparable"] is False      # 违规组只有 1 笔
    assert r["outcome"]["ok"]["mean_ret_t5"] == 1.0


def test_outcome_comparable_when_both_groups_enough():
    rows = [_t(ret_t5=float(i)) for i in range(1, 4)]
    rows += [_t(verdict="risky", hits=[{"rule": "over_position", "penalty": 25, "level": "violation"}], ret_t5=-float(i)) for i in range(1, 4)]
    r = build_monthly(rows, AUG, min_sample=3)

    assert r["outcome"]["comparable"] is True
    assert r["outcome"]["ok"]["mean_ret_t5"] == 2.0
    assert r["outcome"]["bad"]["mean_ret_t5"] == -2.0


def test_best_and_worst_trade():
    rows = [
        _t(code="688766", ret_t5=-30.0, dd=-35.0),
        _t(code="300308", ret_t5=8.0, dd=-2.0),
        _t(code="600519", ret_t5=None, dd=None),
    ]
    r = build_monthly(rows, AUG)

    assert r["best_trade"]["code"] == "300308"
    assert r["best_trade"]["ret_t5"] == 8.0
    assert r["worst_trade"]["code"] == "688766"
    assert r["worst_trade"]["max_dd_5"] == -35.0
    assert r["pending"] == 1


def test_by_stock_and_by_day_flags():
    rows = [
        _t(day="2026-08-03", code="688766", verdict="violation",
           hits=[{"rule": "over_position", "penalty": 25}]),
        _t(day="2026-08-03", code="688766", verdict="risky"),
        _t(day="2026-08-04", code="300308"),
    ]
    r = build_monthly(rows, AUG)

    assert r["by_stock"][0]["code"] == "688766"
    assert r["by_stock"][0]["count"] == 2
    assert r["by_stock"][0]["flagged"] == 2
    assert r["by_stock"][0]["penalty_sum"] == 25
    days = {d["date"]: d for d in r["by_day"]}
    assert days["2026-08-03"]["total"] == 2
    assert days["2026-08-03"]["flagged"] == 2
    assert days["2026-08-04"]["flagged"] == 0


def test_monthly_zero_hit_grouping_and_sell_side():
    rows = [
        _t(day="2026-08-03", verdict="ok", hits=[{"rule": "chase_top", "penalty": 15, "level": "warn"}],
           ret_t5=1.0, dd=-1.0),
        _t(day="2026-08-04", verdict="ok", ret_t5=2.0, dd=-2.0),
        _t(day="2026-08-05", side="sell", hits=[{"rule": "panic_sell", "penalty": 20, "level": "violation"}], ret_t5=8.0, dd=-20.0),
    ]
    r = build_monthly(rows, AUG, min_sample=1)

    assert r["compliance"]["clean"] == 1
    assert r["compliance"]["warn_only"] == 1
    assert r["outcome"]["ok"]["n"] == 1
    assert r["outcome"]["bad"]["n"] == 1
    assert r["best_trade"]["code"] == "688766"
    assert r["worst_trade"]["max_dd_5"] == -2.0      # 卖出笔 -20 不参与买入回撤
    assert r["sell_side"]["n_outcome"] == 1
    assert r["sell_side"]["post_sell_up_pct"] == 100.0
