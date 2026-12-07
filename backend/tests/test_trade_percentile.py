"""历史分位的纯函数测试。"""

from services.trade_percentile import MIN_HISTORY, describe, percentile_rank


def test_percentile_rank_basic():
    assert percentile_rank(5, [1, 2, 3, 4]) == 100.0
    assert percentile_rank(0, [1, 2, 3, 4]) == 0.0
    assert percentile_rank(3, [1, 2, 3, 4]) == 50.0     # 严格小于 3 的只有 1、2


def test_equal_values_are_not_above():
    """和以前一样不该被说成『创新高』。"""
    assert percentile_rank(3, [3, 3, 3]) == 0.0


def test_empty_history():
    assert percentile_rank(1, []) is None


def test_describe_rank_and_pct():
    trade = {"position_pct_after": 30.0}
    history = [{"position_pct_after": 10.0},
               {"position_pct_after": 20.0},
               {"position_pct_after": 40.0}]

    out = describe(trade, history)
    f = out["position_pct_after"]

    assert f["value"] == 30.0
    assert f["rank"] == 2                # 只有 40 比它高
    assert f["pct"] == 66.7              # 高于 3 笔里的 2 笔
    assert f["compared"] == 3


def test_insufficient_history_flagged():
    trade = {"position_pct_after": 30.0}
    history = [{"position_pct_after": float(i)} for i in range(5)]

    out = describe(trade, history)
    assert out["sample"] == 5
    assert out["sufficient"] is False
    assert "不足" in out["reason"]


def test_skips_missing_fields():
    out = describe({"position_pct_after": 30.0, "day_change": None},
                   [{"position_pct_after": 10.0}, {"position_pct_after": 50.0}])

    assert "position_pct_after" in out
    assert "day_change" not in out
    assert "intraday_pos" not in out


def test_history_rows_with_null_are_ignored():
    trade = {"day_change": 6.0}
    history = [{"day_change": 1.0}, {"day_change": None}, {"day_change": 9.0}]

    out = describe(trade, history)
    assert out["day_change"]["compared"] == 2
    assert out["day_change"]["rank"] == 2   # 9.0 比它高


def test_enough_history_marked_sufficient():
    history = [{"position_pct_after": float(i)} for i in range(MIN_HISTORY)]
    out = describe({"position_pct_after": 5.0}, history)

    assert out["sufficient"] is True
    assert "reason" not in out
