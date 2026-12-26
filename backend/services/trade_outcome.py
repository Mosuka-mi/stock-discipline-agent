"""后验收益：一笔交易之后 T+1 / T+3 / T+5 / T+20 的走势。

三个刻意的设计：
1. 窗口按「交易日」算，不按自然日——节假日不算一根
2. 成交日当天的 K 线必须排除，否则 T+1 会变成「当天的收盘」
3. compute_outcome 是纯函数，不碰网络、不碰数据库，可以离线单测

数据库层 refresh_outcomes 放在文件末尾，且延迟导入 DB 依赖，
这样上面的纯函数在没装数据库的环境里也能被测试。
"""

from __future__ import annotations

from datetime import date, datetime

WINDOWS = (1, 3, 5, 20)
MAX_DD_WINDOW = 5


def _pct(new: float, base: float) -> float | None:
    if not base:
        return None
    return round((new / base - 1) * 100, 2)


def _day(bar: dict) -> str:
    """bar 的日期统一成 'YYYY-MM-DD'，兼容 date / datetime / str。"""
    raw = bar["date"]
    if isinstance(raw, str):
        return raw[:10]
    return raw.strftime("%Y-%m-%d")


def compute_outcome(
    entry_price: float,
    trade_date: date | str,
    bars: list[dict],
    bench_bars: list[dict] | None = None,
) -> dict:
    """算这笔交易之后的表现。

    bars / bench_bars：交易日升序，每根至少含 {"date", "close", "low"}。
    返回的 ret_tN 是「成交价 → 之后第 N 个交易日收盘」的百分比。
    对卖出笔同样调用，此时含义是「卖出之后股价怎么走」（卖飞了吗）。
    """
    target = trade_date.isoformat() if isinstance(trade_date, date) else str(trade_date)[:10]
    after = [b for b in bars if _day(b) > target]

    out: dict = {
        "bars_after": len(after),
        "window_complete": len(after) >= max(WINDOWS),
        "last_bar_date": _day(after[-1]) if after else None,
        "close_t1": None,
        "ret_t1": None,
        "ret_t3": None,
        "ret_t5": None,
        "ret_t20": None,
        "max_dd_5": None,
        "bench_ret_t5": None,
        "excess_t5": None,
    }

    if not after or entry_price <= 0:
        return out

    for n in WINDOWS:
        if len(after) >= n:
            close = float(after[n - 1]["close"])
            if n == 1:
                out["close_t1"] = round(close, 2)
            out[f"ret_t{n}"] = _pct(close, entry_price)

    # 最大浮亏：成交后前 5 个交易日里最低价相对成交价的最差表现
    lows = [float(b["low"]) for b in after[:MAX_DD_WINDOW] if b.get("low") is not None]
    if lows:
        out["max_dd_5"] = _pct(min(lows), entry_price)

    # 基准按「日期」对齐，不按索引对齐：两边停牌日可能不同
    if bench_bars and out["ret_t5"] is not None:
        t5_date = _day(after[4])
        bench_at = {_day(b): b for b in bench_bars}
        hit = bench_at.get(t5_date)
        if hit is not None:
            # 基准用相对成交日的涨跌，起点取成交日或之前最近一根
            base_bar = None
            for b in bench_bars:
                if _day(b) <= target:
                    base_bar = b
            if base_bar is not None:
                bench_ret = _pct(float(hit["close"]), float(base_bar["close"]))
                out["bench_ret_t5"] = bench_ret
                if bench_ret is not None:
                    out["excess_t5"] = round(out["ret_t5"] - bench_ret, 2)

    return out


# ---------------------------------------------------------------------------
# 数据库层：取行情 → 算 → upsert
# 只有这个函数需要 DB / 网络，所以依赖全部延迟导入
# ---------------------------------------------------------------------------

OUTCOME_LOOKBACK = 300       # 取最近 300 根日K：覆盖 20 个交易日的后验窗口，并留出成交日之前的锚点
BENCH_SYMBOL = "000300.SH"   # 沪深300，用作对照基准


def _rows_to_bars(rows: list[dict]) -> list[dict]:
    return [
        {
            "date": str(row["trade_date"])[:10],
            "close": float(row["close"]),
            "low": float(row["low"]),
        }
        for row in rows
        if row.get("trade_date") and row.get("close") is not None and row.get("low") is not None
    ]


def refresh_outcomes(user_id: int | None = None, only_incomplete: bool = False) -> dict:
    """重算后验收益（幂等，原地覆盖同一行）。

    only_incomplete=True 时只处理「还没有 outcome 或 T+20 窗口未满」的交易：
    报告接口默认用它做增量刷新，避免每次打开报告都把已完结的历史交易重算一遍。
    返回 {"updated": n, "skipped": n, "skipped_complete": n, ...}
    """
    from sqlalchemy import or_
    from models import TradeLog, TradeOutcome
    from database import session
    from services.klines import fetch_kline_rows
    from tools.get_quote import _resolve_symbol, tf

    with session() as s:
        q = (
            s.query(TradeLog, TradeOutcome)
            .outerjoin(TradeOutcome, TradeOutcome.trade_log_id == TradeLog.id)
        )
        if user_id is not None:
            q = q.filter(TradeLog.user_id == user_id)
        if only_incomplete:
            q = q.filter(or_(
                TradeOutcome.id.is_(None),
                TradeOutcome.window_complete.is_(False),
            ))
        pairs = q.order_by(TradeLog.ts).all()
        if not pairs:
            reason = "没有未完成的后验收益" if only_incomplete else "没有交易流水"
            return {"updated": 0, "skipped": 0, "skipped_complete": 0, "reason": reason}

        # 同一只票只取一次行情
        bars_cache: dict[str, list[dict]] = {}

        def _bars_for(code: str) -> list[dict]:
            if code in bars_cache:
                return bars_cache[code]
            symbol = _resolve_symbol(code)
            rows = fetch_kline_rows(tf, symbol, period="1d", count=OUTCOME_LOOKBACK) if symbol else []
            bars_cache[code] = _rows_to_bars(rows) if rows else []
            return bars_cache[code]

        bench_rows = fetch_kline_rows(tf, BENCH_SYMBOL, period="1d", count=OUTCOME_LOOKBACK)
        bench_bars = _rows_to_bars(bench_rows) if bench_rows else []

        updated = skipped = skipped_complete = 0
        for t, existing in pairs:
            if only_incomplete and existing is not None and existing.window_complete:
                skipped_complete += 1
                continue
            bars = _bars_for(t.code)
            if not bars:
                skipped += 1
                continue
            # 成交流水早于行情窗口 → 看不到后续，跳过而不是算错
            if t.ts.date().isoformat() < _day(bars[0]):
                skipped += 1
                continue

            outcome = compute_outcome(
                entry_price=float(t.price),
                trade_date=t.ts.date(),
                bars=bars,
                bench_bars=bench_bars,
            )

            row = existing
            if row is None:
                row = TradeOutcome(trade_log_id=t.id, user_id=t.user_id)
                s.add(row)
            row.bars_after = outcome["bars_after"]
            row.ret_t1 = outcome["ret_t1"]
            row.ret_t3 = outcome["ret_t3"]
            row.ret_t5 = outcome["ret_t5"]
            row.ret_t20 = outcome["ret_t20"]
            row.max_dd_5 = outcome["max_dd_5"]
            row.bench_ret_t5 = outcome["bench_ret_t5"]
            row.excess_t5 = outcome["excess_t5"]
            row.window_complete = outcome["window_complete"]
            row.last_bar_date = outcome["last_bar_date"]
            row.computed_at = datetime.now()
            updated += 1

        s.commit()
        return {
            "updated": updated,
            "skipped": skipped,
            "skipped_complete": skipped_complete,
            "bench_bars": len(bench_bars),
        }
