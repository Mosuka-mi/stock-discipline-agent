"""组合上下文的纯函数测试：集中度 + 相关性。"""

from services.portfolio_context import (
    MIN_RETURNS,
    concentration,
    correlation,
    describe,
    returns_from_closes,
)


def test_returns_from_closes():
    out = returns_from_closes([100.0, 110.0, 99.0])
    assert [round(x, 4) for x in out] == [0.1, -0.1]


def test_concentration_basic():
    r = concentration(30.0, {"a": 30.0, "b": 20.0, "c": 20.0})

    assert r["this_pct"] == 30.0
    assert r["top3_pct"] == 80.0
    assert r["hhi"] == 2600          # 0.3²+0.3²+0.2²+0.2² = 0.26 → 2600
    assert r["positions"] == 4


def test_concentration_single_position_is_100():
    r = concentration(50.0, {})
    assert r["this_pct"] == 100.0
    assert r["hhi"] == 10000         # 单一持仓 = 极度集中


def test_concentration_zero_value():
    assert concentration(0.0, {"a": 10.0}) is None
    assert concentration(10.0, {"a": 0.0})["this_pct"] == 100.0


def test_correlation_perfect():
    a = [0.01, 0.02, -0.01, 0.03, 0.00, 0.02, -0.02, 0.01, 0.03, -0.01, 0.02, 0.01]
    assert correlation(a, a) == 1.0
    assert correlation(a, [-x for x in a]) == -1.0


def test_correlation_insufficient_points():
    a = [0.01] * (MIN_RETURNS - 1)
    assert correlation(a, a) is None


def test_correlation_zero_variance_is_none():
    a = [0.01, 0.02] * 6
    flat = [0.0] * 12
    assert correlation(a, flat) is None


def test_describe_without_closes_has_no_correlation_key():
    out = describe(30.0, {"a": 10.0})
    assert out["concentration"]["this_pct"] == 75.0
    assert "correlation" not in out


def _closes_from(rets: list[float], start: float = 100.0) -> list[float]:
    """由收益率序列反推收盘价序列，便于构造精确相关/反相关的样本。"""
    out = [start]
    for r in rets:
        out.append(out[-1] * (1 + r))
    return out


def test_describe_sorts_by_absolute_correlation():
    rets = [0.01, 0.02, -0.01, 0.03, 0.00, 0.02, -0.02, 0.01, 0.03, -0.01, 0.02, 0.01]
    up = _closes_from(rets)
    down = _closes_from([-x for x in rets])

    out = describe(
        20.0,
        {"600000": 10.0, "000001": 10.0},
        target_closes=up,
        other_closes={"600000": up, "000001": down},
    )

    codes = [r["code"] for r in out["correlation"]]
    # 绝对值同为 1，按代码升序：000001 在前，且是强负相关
    assert codes == ["000001", "600000"]
    assert out["correlation"][0]["corr"] == -1.0


def test_describe_limits_top_n():
    rets = [0.01, 0.02, -0.01, 0.03, 0.00, 0.02, -0.02, 0.01, 0.03, -0.01, 0.02, 0.01]
    up = _closes_from(rets)
    others = {f"60{i:04d}": up for i in range(5)}

    out = describe(20.0, {k: 10.0 for k in others}, target_closes=up, other_closes=others)
    assert len(out["correlation"]) == 3
