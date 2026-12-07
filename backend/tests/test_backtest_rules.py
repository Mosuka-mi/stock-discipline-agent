"""规则有效性回测的纯函数测试：不联网、不连库，随时可跑。"""

from datetime import datetime
from zoneinfo import ZoneInfo

from evals.backtest_rules import CHASE_RULES, atr_pct, classify, day_snapshot, summarize
from trade_discipline.schema import Context, Snapshot, Trade

TZ = ZoneInfo("Asia/Shanghai")


def test_day_snapshot_constant_series_has_zero_dev():
    n = 260
    closes = [100.0] * n
    highs = [101.0] * n
    lows = [99.0] * n
    snap = day_snapshot(closes, highs, lows, 250)
    assert snap is not None
    assert snap["day_change"] == 0.0
    assert snap["ma20_dev"] == 0.0
    assert snap["ma250_dev"] == 0.0
    assert snap["day_high"] == 101.0 and snap["day_low"] == 99.0


def test_day_snapshot_insufficient_history_returns_none():
    closes = [100.0] * 260
    assert day_snapshot(closes, closes, closes, 248) is None   # 年线不足 250 根


def test_summarize_diff_negative_when_hit_group_underperforms():
    samples = [
        {"chase_day_surge": True, "excess_t5": -2.0, "excess_t20": -3.0, "max_dd_5": -6.0},
        {"chase_day_surge": True, "excess_t5": -4.0, "excess_t20": -5.0, "max_dd_5": -8.0},
        {"chase_day_surge": False, "excess_t5": 1.0, "excess_t20": 2.0, "max_dd_5": -2.0},
        {"chase_day_surge": False, "excess_t5": 3.0, "excess_t20": 4.0, "max_dd_5": -3.0},
    ]
    # 其余规则全部未命中
    for s in samples:
        for rid in CHASE_RULES:
            s.setdefault(rid, False)
    out = summarize(samples)
    r = out["rules"]["chase_day_surge"]
    assert r["excess_t5"]["hit"]["mean"] == -3.0
    assert r["excess_t5"]["diff_hit_minus_miss"] == -5.0      # 命中组跑输 → 有区分力
    assert r["max_dd_5"]["hit"]["mean"] == -7.0
    assert r["max_dd_5"]["miss"]["mean"] == -2.5
    assert r["max_dd_5"]["diff_hit_minus_miss"] == -4.5       # 命中组回撤更深 → 有区分力
    assert out["rules"]["far_above_ma20"]["excess_t5"]["hit"] is None   # 无命中样本


def test_bench_return_aligns_by_date():
    from evals.backtest_rules import _bench_return

    bench = [
        {"date": "2026-12-01", "close": 100.0},
        {"date": "2026-12-02", "close": 101.0},
        {"date": "2026-12-03", "close": 102.0},
        {"date": "2026-12-04", "close": 103.0},
    ]
    # 成交日 12-01，n=2 → 第 2 个交易日是 12-03（102），起点 12-01（100）→ +2%
    assert round(_bench_return(bench, "2026-12-01", 2), 2) == 2.0
    assert _bench_return(bench, "2026-12-01", 5) is None      # 前向不足


def test_classify_flags_chase_on_hot_day():
    ts = datetime(2026, 3, 2, 15, 0, tzinfo=TZ)
    trade = Trade(
        ts=ts, code="600519", side="buy", price=10.46, qty=100, reason="回测假设买入",
        snapshot=Snapshot(
            day_change=6.8, ma20_dev=None, ma250_dev=None,
            day_high=10.5, day_low=9.5, captured_at=ts,
        ),
    )
    hits = classify(trade, Context())
    assert hits["chase_day_surge"] is True     # 当日涨幅 6.8% > 5%
    assert hits["chase_top"] is True           # 日内位置 0.96 > 0.9
    assert hits["far_above_ma20"] is False     # 均线偏离缺失 → 跳过
    assert hits["far_above_year_line"] is False


def test_atr_pct_constant_range():
    n = 30
    closes = [100.0] * n
    highs = [101.0] * n
    lows = [99.0] * n
    # 每日 TR = max(2, 1, 1) = 2 → ATR=2 → 占收盘 2%
    assert round(atr_pct(highs, lows, closes, 20), 6) == 2.0
    assert atr_pct(highs, lows, closes, 5) is None      # 不足 14 日窗口


def test_normalization_removes_pure_volatility_effect():
    # 命中组波动率与原始回撤都是未中组 2 倍 → 归一化后相等（纯波动率效应被消除）
    samples = [
        {"chase_day_surge": True, "max_dd_5": -6.0, "dd_per_atr": -3.0},
        {"chase_day_surge": False, "max_dd_5": -3.0, "dd_per_atr": -3.0},
    ]
    for s in samples:
        for rid in CHASE_RULES:
            s.setdefault(rid, False)
        s.setdefault("excess_t5", 0.0)
        s.setdefault("excess_t20", 0.0)
    r = summarize(samples)["rules"]["chase_day_surge"]
    assert r["max_dd_5"]["diff_hit_minus_miss"] == -3.0     # 原始口径显示差异
    assert r["dd_per_atr"]["diff_hit_minus_miss"] == 0.0    # 归一化后差异消失
