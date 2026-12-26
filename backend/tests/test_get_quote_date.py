"""get_quote 的日期分支测试：使用原生 TickFlow 列式字典，不依赖 pandas 或网络。"""
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from services.klines import compact_to_rows
import tools.get_quote as gq

TZ = ZoneInfo("Asia/Shanghai")


def _ts_ms(iso_date: str) -> int:
    dt = datetime.strptime(f"{iso_date} 15:00:00", "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ)
    return int(dt.timestamp() * 1000)


COMPACT_ROWS = {
    "timestamp": [_ts_ms("2026-12-09"), _ts_ms("2026-12-10"), _ts_ms("2026-12-11")],
    "open": [1510.0, 1520.0, 1538.68],
    "high": [1529.5, 1533.0, 1550.0],
    "low": [1503.1, 1510.8, 1510.6],
    "close": [1523.0, 1525.52, 1542.0],
    "volume": [31394, 28976, 49685],
    "amount": [4.767745e9, 4.424914e9, 7.631113e9],
}


class FakeKlines:
    def __init__(self, data):
        self.data = data
        self.calls = []

    def _resolve_name(self, symbol):
        return "贵州茅台" if symbol == "600519.SH" else symbol

    def get(self, symbol, **kwargs):
        self.calls.append((symbol, kwargs))
        return self.data


def _install(monkeypatch):
    fake = FakeKlines(COMPACT_ROWS)
    monkeypatch.setattr(gq, "tf", SimpleNamespace(klines=fake))
    return fake


def test_get_quote_exact_date(monkeypatch):
    fake = _install(monkeypatch)
    result = gq.get_quote("600519", "2026-12-11")
    assert result["is_requested_date"] is True
    assert result["requested_date"] == "2026-12-11"
    assert result["trade_date"] == "2026-12-11"
    assert result["name"] == "贵州茅台"
    assert result["close"] == 1542.0
    assert fake.calls[0][1]["count"] == 250
    assert "as_dataframe" not in fake.calls[0][1]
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


def test_get_quote_before_history_window_errors(monkeypatch):
    _install(monkeypatch)
    result = gq.get_quote("600519", "2020-01-02")
    assert "error" in result
    assert "250" in result["error"]


def test_get_quote_future_date_errors(monkeypatch):
    fake = _install(monkeypatch)
    result = gq.get_quote("600519", "2099-01-02")
    assert "error" in result
    assert "未来" in result["error"]
    assert fake.calls == []


def test_compact_to_rows_empty():
    assert compact_to_rows(None) == []
    assert compact_to_rows({"timestamp": []}) == []
