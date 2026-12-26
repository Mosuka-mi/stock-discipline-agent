"""纯 Python TickFlow K 线数据转换（零 pandas 依赖）。

为什么不用 `as_dataframe=True`：
`pandas` + `numpy` 会把 Serverless 部署包推高到 Vercel 225MB 上限以上（实测 268.89MB）；
日 K 指标（涨跌幅 / MA20 / MA250 / 后验窗口）只需要简单的列式字典遍历。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")


def compact_to_rows(
    data: Any,
    *,
    symbol: str | None = None,
    name: str | None = None,
) -> list[dict[str, Any]]:
    """把 TickFlow CompactKlineData 列式字典（或兼容记录集）转为标准行列表。"""
    if data is None:
        return []
    if isinstance(data, list):
        return [dict(item) for item in data]
    if hasattr(data, "to_dict") and hasattr(data, "empty"):
        if data.empty:
            return []
        return [dict(r) for r in data.to_dict("records")]
    if not isinstance(data, dict):
        return []

    timestamps = list(data.get("timestamp") or [])
    trade_dates_in = data.get("trade_date")
    count = len(timestamps) if timestamps else len(trade_dates_in or [])
    if count == 0:
        return []

    opens = list(data.get("open") or [None] * count)
    highs = list(data.get("high") or [None] * count)
    lows = list(data.get("low") or [None] * count)
    closes = list(data.get("close") or [None] * count)
    volumes = list(data.get("volume") or [None] * count)
    amounts = list(data.get("amount") or [0.0] * count)
    symbols = list(data.get("symbol") or [])
    names = list(data.get("name") or [])

    rows: list[dict[str, Any]] = []
    for i in range(count):
        if trade_dates_in is not None and i < len(trade_dates_in) and trade_dates_in[i]:
            trade_date = str(trade_dates_in[i])[:10]
        elif i < len(timestamps) and timestamps[i] is not None:
            dt = datetime.fromtimestamp(float(timestamps[i]) / 1000.0, TZ)
            trade_date = f"{dt.year:04d}-{dt.month:02d}-{dt.day:02d}"
        else:
            trade_date = None

        rows.append(
            {
                "symbol": symbols[i] if i < len(symbols) else symbol,
                "name": names[i] if i < len(names) else (name or symbol),
                "trade_date": trade_date,
                "open": opens[i] if i < len(opens) else None,
                "high": highs[i] if i < len(highs) else None,
                "low": lows[i] if i < len(lows) else None,
                "close": closes[i] if i < len(closes) else None,
                "volume": volumes[i] if i < len(volumes) else None,
                "amount": amounts[i] if i < len(amounts) else 0.0,
            }
        )
    return rows


def fetch_kline_rows(
    tf_client: Any,
    symbol: str,
    *,
    period: str = "1d",
    count: int = 2,
) -> list[dict[str, Any]]:
    """调用 TickFlow 原生列式接口（as_dataframe=False），零 pandas 开销。"""
    klines = tf_client.klines
    data = klines.get(symbol, period=period, count=count)
    if data is None:
        return []
    name = None
    resolver = getattr(klines, "_resolve_name", None)
    if callable(resolver):
        try:
            name = resolver(symbol)
        except Exception:
            name = None
    return compact_to_rows(data, symbol=symbol, name=name or symbol)
