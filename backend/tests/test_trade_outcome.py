"""后验收益的纯函数测试：不联网、不连库，随时可跑。"""

from datetime import date, timedelta

from services.trade_outcome import compute_outcome

TRADE_DAY = date(2026, 12, 1)


def _trading_days(start: date, n: int) -> list[date]:
    """从 start 之后开始取 n 个交易日（跳过周末），用来证明窗口按交易日算。"""
    out, cur = [], start
    while len(out) < n:
        cur += timedelta(days=1)
        if cur.weekday() < 5:
            out.append(cur)
    return out


def _bars(days: list[date], closes: list[float], lows: list[float] | None = None) -> list[dict]:
    lows = lows or [c - 2 for c in closes]
    return [
        {"date": d.isoformat(), "close": c, "low": lo}
        for d, c, lo in zip(days, closes, lows)
    ]


def _after_bars(n: int = 21) -> list[dict]:
    days = _trading_days(TRADE_DAY, n)
    return _bars(days, [100 + i for i in range(1, n + 1)])


def test_excludes_trade_day_bar():
    """成交日当天的 K 线必须排除，否则 T+1 会退化成『当天收盘』。"""
    trade_day_bar = {"date": "2026-12-01", "close": 200.0, "low": 190.0}
    out = compute_outcome(100.0, TRADE_DAY, [trade_day_bar] + _after_bars(5))

    assert out["close_t1"] == 101.0          # 不是 200
    assert out["ret_t1"] == 1.0


def test_windows_use_trading_days():
    out = compute_outcome(100.0, TRADE_DAY, _after_bars(21))

    assert out["bars_after"] == 21
    assert out["ret_t1"] == 1.0
    assert out["ret_t3"] == 3.0
    assert out["ret_t5"] == 5.0
    assert out["ret_t20"] == 20.0
    assert out["window_complete"] is True


def test_insufficient_history_leaves_none():
    out = compute_outcome(100.0, TRADE_DAY, _after_bars(2))

    assert out["bars_after"] == 2
    assert out["ret_t1"] == 1.0
    assert out["ret_t3"] is None
    assert out["ret_t5"] is None
    assert out["ret_t20"] is None
    assert out["window_complete"] is False


def test_no_bars_after_trade_day():
    """成交日之后没有任何行情（当天刚记的流水）→ 全部 None，不报错。"""
    out = compute_outcome(100.0, TRADE_DAY, [{"date": "2026-12-01", "close": 100.0, "low": 99.0}])

    assert out["bars_after"] == 0
    assert out["ret_t1"] is None
    assert out["max_dd_5"] is None
    assert out["window_complete"] is False


def test_max_drawdown_uses_low():
    """最大浮亏用最低价，不能用收盘价——盘中打穿的深度才是真实体验。"""
    days = _trading_days(TRADE_DAY, 5)
    bars = _bars(days, [101, 102, 103, 104, 105], lows=[99, 92, 103, 104, 105])

    out = compute_outcome(100.0, TRADE_DAY, bars)
    assert out["max_dd_5"] == -8.0


def test_max_drawdown_partial_window():
    """不足 5 根时用已有几根，不返回 None。"""
    days = _trading_days(TRADE_DAY, 2)
    bars = _bars(days, [101, 101], lows=[95, 101])

    out = compute_outcome(100.0, TRADE_DAY, bars)
    assert out["max_dd_5"] == -5.0


def test_benchmark_aligned_by_date():
    """基准按日期对齐，不按索引：两边停牌日不同也不会错位。"""
    bars = _after_bars(21)
    t5_date = bars[4]["date"]
    bench = [
        {"date": "2026-11-30", "close": 3800.0, "low": 3790.0},
        {"date": t5_date, "close": 3838.0, "low": 3800.0},
    ]

    out = compute_outcome(100.0, TRADE_DAY, bars, bench_bars=bench)
    assert out["bench_ret_t5"] == 1.0
    assert out["excess_t5"] == 4.0


def test_benchmark_missing_on_target_date():
    bars = _after_bars(21)
    bench = [{"date": "2026-11-30", "close": 3800.0, "low": 3790.0}]

    out = compute_outcome(100.0, TRADE_DAY, bars, bench_bars=bench)
    assert out["bench_ret_t5"] is None
    assert out["excess_t5"] is None


def test_zero_entry_price_does_not_crash():
    out = compute_outcome(0.0, TRADE_DAY, _after_bars(21))
    assert out["ret_t1"] is None
    assert out["max_dd_5"] is None


def test_accepts_string_trade_date():
    """trade_date 允许直接传 'YYYY-MM-DD' 字符串。"""
    out = compute_outcome(100.0, "2026-12-01", _after_bars(5))
    assert out["ret_t1"] == 1.0
