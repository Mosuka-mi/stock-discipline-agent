"""get_quote 的日期分支测试：用假 DataFrame，不依赖网络。"""
from types import SimpleNamespace

import pandas as pd

import tools.get_quote as gq

COLUMNS = [
    "symbol", "name", "trade_date", "open", "high", "low", "close",
    "volume", "amount",
]
ROWS = [
    ["600519.SH", "贵州茅台", "2026-12-09", 1510.0, 1529.5, 1503.1, 1523.0, 31394, 4.767745e9],
    ["600519.SH", "贵州茅台", "2026-12-10", 1520.0, 1533.0, 1510.8, 1525.52, 28976, 4.424914e9],
    ["600519.SH", "贵州茅台", "2026-12-11", 1538.68, 1550.0, 1510.6, 1542.0, 49685, 7.631113e9],
]


class FakeKlines:
    def __init__(self, rows):
        self.df = pd.DataFrame(rows, columns=COLUMNS)
        self.calls = []

    def get(self, symbol, **kwargs):
        self.calls.append((symbol, kwargs))
        return self.df


def _install(monkeypatch):
    fake = FakeKlines(ROWS)
    monkeypatch.setattr(gq, "tf", SimpleNamespace(klines=fake))
    return fake


def test_get_quote_exact_date(monkeypatch):
    fake = _install(monkeypatch)
    result = gq.get_quote("600519", "2026-12-11")
    assert result["is_requested_date"] is True
    assert result["requested_date"] == "2026-12-11"
    assert result["trade_date"] == "2026-12-11"
    assert result["close"] == 1542.0
    assert fake.calls[0][1]["count"] == 250
    assert result["change_pct"] == 1.08


def test_get_quote_non_trading_day_returns_prior_session(monkeypatch):
    _install(monkeypatch)
    result = gq.get_quote("600519", "2026-12-12")   # 周六
    assert result["is_requested_date"] is False
    assert result["trade_date"] == "2026-12-11"
    assert "休市" in result["date_note"]
    assert "2026-12-11" in result["date_note"]


def test_get_quote_latest_includes_prev_close_and_change_pct(monkeypatch):
    fake = _install(monkeypatch)
    result = gq.get_quote("600519")
    assert result["trade_date"] == "2026-12-11"
    assert "requested_date" not in result
    assert fake.calls[0][1]["count"] == 2
    assert result["prev_close"] == 1525.52
    assert result["change_pct"] == 1.08


def test_get_quote_rejects_bad_dates(monkeypatch):
    fake = _install(monkeypatch)
    assert "未来日期" in gq.get_quote("600519", "2999-01-01")["error"]
    assert "YYYY-MM-DD" in gq.get_quote("600519", "bad")["error"]
    assert fake.calls == []   # 两次都在取数前拒绝


def test_get_quote_date_out_of_range(monkeypatch):
    _install(monkeypatch)
    result = gq.get_quote("600519", "2026-01-01")
    assert "未查询到" in result["error"]
