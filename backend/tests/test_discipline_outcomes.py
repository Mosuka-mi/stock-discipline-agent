"""纪律—结果对照的纯函数测试：不联网、不连库，随时可跑。"""

from services.discipline_outcomes import build_report


def _row(side="buy", hits=None, verdict="ok", ret_t5=1.0, ret_t20=2.0,
         max_dd_5=-2.0, ts="2026-12-01 10:00:00"):
    return {
        "side": side, "hits": hits or [], "verdict": verdict,
        "ret_t5": ret_t5, "ret_t20": ret_t20, "max_dd_5": max_dd_5, "ts": ts,
    }


def test_split_by_hits_not_verdict():
    # 第二笔有 chase_top 命中但 verdict=ok（扣 15 正好 85）→ 仍应算违纪
    rows = [_row(hits=[], verdict="ok"), _row(hits=[{"rule": "chase_top"}], verdict="ok")]
    r = build_report(rows, min_sample=1)
    assert r["count"]["complied"] == 1
    assert r["count"]["violated"] == 1


def test_contrast_includes_drawdown_and_return():
    rows = [
        _row(hits=[], ret_t5=1.0, max_dd_5=-2.0),
        _row(hits=[], ret_t5=1.0, max_dd_5=-2.0),
        _row(hits=[{"rule": "over_position"}], ret_t5=-1.0, max_dd_5=-6.0),
        _row(hits=[{"rule": "over_position"}], ret_t5=-1.0, max_dd_5=-6.0),
    ]
    r = build_report(rows, min_sample=2)
    assert r["comparable"] is True
    ct = r["contrast_violated_minus_complied"]
    assert ct["mean_ret_t5"] == -2.0       # 违纪组收益更低
    assert ct["mean_max_dd_5"] == -4.0     # 违纪组回撤更深


def test_sample_guard_blocks_conclusion():
    rows = [_row(hits=[]), _row(hits=[{"rule": "chase_top"}])]
    r = build_report(rows, min_sample=5)
    assert r["comparable"] is False
    assert r["contrast_violated_minus_complied"] == {}


def test_sell_rows_excluded_from_contrast():
    rows = [_row(side="sell", hits=[{"rule": "panic_sell"}]), _row(side="buy", hits=[])]
    r = build_report(rows, min_sample=1)
    assert r["count"]["buy"] == 1 and r["count"]["sell"] == 1
    assert r["count"]["complied"] == 1 and r["count"]["violated"] == 0


def test_top_rules_counted_from_violated():
    rows = [
        _row(hits=[{"rule": "chase_top"}, {"rule": "over_position"}]),
        _row(hits=[{"rule": "chase_top"}]),
    ]
    r = build_report(rows, min_sample=1)
    assert r["top_rules"][0] == {"rule": "chase_top", "count": 2}
