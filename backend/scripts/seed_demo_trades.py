"""生成演示交易流水：真实历史 K 线 + 模拟决策，全部带 [演示] 标记。

设计取舍：
- **行情是真的**：日 K 来自 tickflow，快照（涨跌幅、MA20/MA250、日内位置）都由真实收盘价算；
- **决策是模拟的**：买/卖、仓位、理由由脚本按场景生成，用于填充 /review、周报、纪律对照；
- **可识别、可清除**：每笔 reason 以 `[演示]` 开头，`--reset` 只删这些行，不碰真实流水；
- **走真实链路**：评分用 run_tool、落库带 rule_audit/策略版本、审计链接链，后验收益用 refresh_outcomes 重算。

用法（backend 目录）：
    python scripts/seed_demo_trades.py             # 插入（已有演示行会提示先 --reset）
    python scripts/seed_demo_trades.py --reset     # 先删演示行、重建链，再插入
    python scripts/seed_demo_trades.py --dry-run   # 只打印计划，不写库
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from database import session                       # noqa: E402
from models import TradeLog, TradeOutcome, User    # noqa: E402
from services.trade_audit import (                 # noqa: E402
    append_to_chain,
    audit_payload,
)
from services.trade_outcome import refresh_outcomes  # noqa: E402
from services.user_policy import context_from_thresholds, load_policy  # noqa: E402
from tools.get_quote import _resolve_symbol, tf    # noqa: E402
from trade_discipline import run_tool              # noqa: E402
from trade_discipline.audit import GENESIS_HASH, record_hash  # noqa: E402

TZ = ZoneInfo("Asia/Shanghai")
MARK = "[演示]"
START = date(2026, 6, 22)       # 含两只票各 10 个新增周
END = date(2026, 11, 14)          # 留出 20 个交易日算 T+20
LOOKBACK = 400                   # 保证 6 月的 MA250 也有前值
CODES = ("600519", "000001", "300750", "600036", "002594", "688766", "300308")


@dataclass
class Event:
    code: str
    day: date
    at: time
    side: str
    price: float
    position: float
    reason: str
    buy: "Event | None" = None       # 卖出时指向对应的买入事件
    pnl: float | None = None         # 卖出时的盈亏 %


def _num(value) -> float:
    return float(value)


def load_bars(code: str) -> list[dict]:
    """一只票取一次日 K，算出快照需要的派生值。"""
    symbol = _resolve_symbol(code)
    if not symbol:
        return []
    df = tf.klines.get(symbol, period="1d", count=LOOKBACK, as_dataframe=True)
    if df is None or df.empty:
        return []

    rows = df.to_dict("records")
    closes = [_num(r["close"]) for r in rows]
    out: list[dict] = []
    for i, row in enumerate(rows):
        day = date.fromisoformat(str(row["trade_date"])[:10])
        close = closes[i]
        prev = closes[i - 1] if i > 0 else None
        high, low = _num(row["high"]), _num(row["low"])
        span = high - low
        ma_dev = {}
        for n in (20, 250):
            ma_dev[n] = (
                round((close - sum(closes[i + 1 - n:i + 1]) / n)
                      / (sum(closes[i + 1 - n:i + 1]) / n) * 100, 2)
                if i + 1 >= n else None
            )
        out.append({
            "i": i,
            "day": day,
            "name": str(row["name"]),
            "close": round(close, 2),
            "high": round(high, 2),
            "low": round(low, 2),
            "day_change": round((close - prev) / prev * 100, 2) if prev else None,
            "ma20_dev": ma_dev[20],
            "ma250_dev": ma_dev[250],
            "pos": round((close - low) / span, 4) if span > 0 else None,
        })
    return out


def _in_range(bars: list[dict]) -> list[dict]:
    return [b for b in bars if START <= b["day"] <= END]


def build_events(bars_by_code: dict[str, list[dict]]) -> list[Event]:
    events: list[Event] = []
    used: set[tuple[str, date]] = set()

    def window(code: str, start: date, end: date) -> list[dict]:
        return [b for b in bars_by_code.get(code, []) if start <= b["day"] <= end]

    def free(code: str, day: date) -> bool:
        return (code, day) not in used

    def first(codes, start, end, pred):
        for code in codes:
            for bar in window(code, start, end):
                if pred(code, bar):
                    return code, bar
        return None

    def buy(code: str, bar: dict, at: time, position: float, reason: str,
            price: float | None = None) -> Event:
        event = Event(code, bar["day"], at, "buy", price or bar["close"],
                      position, f"{MARK} {reason}")
        events.append(event)
        used.add((code, bar["day"]))
        return event

    def sell(code: str, bar: dict, at: time, bought: Event, reason: str) -> Event:
        pnl = round((bar["close"] / bought.price - 1) * 100, 2)
        event = Event(code, bar["day"], at, "sell", bar["close"], 0.0,
                      f"{MARK} {reason}", buy=bought, pnl=pnl)
        events.append(event)
        used.add((code, bar["day"]))
        return event

    # 1) 追高：大涨日 + 收盘在振幅顶部（600519/300750 里找）
    hit = first(("300750", "600519"), date(2026, 9, 1), date(2026, 10, 31),
                lambda c, b: (b["day_change"] or 0) >= 5 and (b["pos"] or 0) >= 0.8
                and free(c, b["day"]))
    if hit:
        code, bar = hit
        price = round(bar["high"] - 0.01, 2) if bar["high"] > bar["low"] else bar["close"]
        buy(code, bar, time(10, 15), 18.0, "看到大涨怕踏空，直接追进去", price=price)

    # 1b) 远离 MA20 仍买入：找 ma20_dev >= 8 的交易日
    hit = first(("600519", "000001", "600036"), date(2026, 10, 20), date(2026, 11, 10),
                lambda c, b: (b["ma20_dev"] or 0) >= 8 and free(c, b["day"]))
    if hit:
        buy(hit[0], hit[1], time(10, 20), 15.0, "突破后连续上涨，怕错过又加了一笔")

    # 2) 超仓：9 月中旬的平静日
    hit = first(("000001", "600036"), date(2026, 9, 5), date(2026, 9, 30),
                lambda c, b: b["day_change"] is not None and abs(b["day_change"]) <= 2
                and 0.3 <= (b["pos"] or 0) <= 0.7 and free(c, b["day"]))
    if hit:
        buy(hit[0], hit[1], time(10, 30), 28.0, "计划内加仓，但没有先算仓位")

    # 3) 无计划：理由只有 [演示] 四个字
    hit = first(("300750", "002594"), date(2026, 9, 10), date(2026, 10, 10),
                lambda c, b: b["day_change"] is not None and abs(b["day_change"]) <= 2
                and free(c, b["day"]))
    if hit:
        code, bar = hit
        events.append(Event(code, bar["day"], time(10, 45), "buy", bar["close"],
                            12.0, MARK))
        used.add((code, bar["day"]))

    # 4) 恐慌卖出：跌 4% 以上，前一天刚买
    for code in ("300750", "600036", "002594", "600519"):
        bars = bars_by_code.get(code, [])
        for bar in window(code, date(2026, 9, 10), date(2026, 10, 31)):
            if (bar["day_change"] or 0) <= -4 and bar["i"] >= 1:
                prev = bars[bar["i"] - 1]
                if prev["day"] >= START and free(code, prev["day"]) and free(code, bar["day"]):
                    bought = buy(code, prev, time(10, 0), 5.0, "昨天刚买，计划拿一周")
                    sell(code, bar, time(14, 30), bought, "跌得受不了，先卖了")
                    break
        else:
            continue
        break

    # 5) 拖延止损：亏 8% 以上、持有 6 天以上
    for code in ("300750", "002594", "600036"):
        bars = window(code, date(2026, 9, 20), date(2026, 10, 25))
        pair = None
        for i, bar in enumerate(bars):
            for later in bars[i + 1:]:
                pnl = (later["close"] / bar["close"] - 1) * 100
                if ((later["day"] - bar["day"]).days >= 6 and pnl <= -8
                        and free(code, bar["day"]) and free(code, later["day"])):
                    pair = (bar, later)
                    break
            if pair:
                break
        if pair:
            bought = buy(code, pair[0], time(10, 0), 16.0, "回调到位，按计划建仓")
            sell(code, pair[1], time(14, 0), bought, "一直没舍得卖，拖到现在")
            break

    # 6) 正常止盈：赚 5% 以上、持有 3 天以上
    for code in ("600519", "000001", "600036"):
        bars = window(code, date(2026, 9, 10), date(2026, 10, 31))
        pair = None
        for i, bar in enumerate(bars):
            for later in bars[i + 1:]:
                pnl = (later["close"] / bar["close"] - 1) * 100
                if ((later["day"] - bar["day"]).days >= 3 and pnl >= 5
                        and free(code, bar["day"]) and free(code, later["day"])):
                    pair = (bar, later)
                    break
            if pair:
                break
        if pair:
            bought = buy(code, pair[0], time(10, 0), 14.0, "回踩 MA20 不破，按计划买入")
            sell(code, pair[1], time(14, 0), bought, "达到目标价，按计划止盈")
            break

    # 7) 过度交易：10 月下旬到 11 月上旬，找一天买三只
    days = sorted({b["day"] for c in bars_by_code
                   for b in window(c, date(2026, 10, 15), date(2026, 11, 10))})
    for day in days:
        picks = [(c, next(b for b in bars_by_code[c] if b["day"] == day))
                 for c in bars_by_code
                 if any(b["day"] == day for b in bars_by_code[c]) and free(c, day)]
        if len(picks) >= 3:
            slots = (time(9, 35), time(9, 55), time(10, 15))
            for offset, (code, bar) in enumerate(picks[:3]):
                buy(code, bar, slots[offset], 10.0 + offset * 2,
                    "当天看到三个机会，分别建仓")
            break

    # 8) 反手：卖出后当天 14:00 又买回
    for code in ("000001", "300750", "002594"):
        bars = window(code, date(2026, 9, 15), date(2026, 10, 31))
        pair = None
        for i, bar in enumerate(bars):
            for later in bars[i + 1:]:
                if ((later["day"] - bar["day"]).days >= 3
                        and free(code, bar["day"]) and free(code, later["day"])):
                    pair = (bar, later)
                    break
            if pair:
                break
        if pair:
            bought = buy(code, pair[0], time(10, 0), 13.0, "回踩支撑位，计划持有")
            sell(code, pair[1], time(10, 0), bought, "冲高先卖一半")
            events.append(Event(code, pair[1]["day"], time(14, 0), "buy",
                                pair[1]["close"], 13.0,
                                f"{MARK} 卖飞了又追回来"))
            break

    # 9) 普冉股份 / 中际旭创各补 10 个完整周（2026-06-22 ~ 2026-08-30）。
    #    价格全部来自真实日 K；每个周内走完一轮「建仓 → 卖出」，再按周线强弱
    #    轮换追高、超仓、无计划、恐慌反手、计划交易五种场景。
    week_starts = [date(2026, 6, 22) + timedelta(weeks=i) for i in range(10)]

    def exit_reason(bought: Event, bar: dict) -> str:
        pnl = (bar["close"] / bought.price - 1) * 100
        hold = (bar["day"] - bought.day).days
        if pnl <= -8 and hold > 5:
            return "跌破止损线还拖了几天，今天才卖"
        if pnl <= -8:
            return "跌破支撑位，按计划止损"
        if pnl >= 5:
            return "达到目标价，按计划止盈"
        if pnl >= 0:
            return "周线收稳，按计划减仓"
        return "走势不及预期，周末前先减仓"

    for code in ("688766", "300308"):
        for idx, ws in enumerate(week_starts):
            wb = window(code, ws, ws + timedelta(days=6))
            if len(wb) < 2:
                continue
            first_bar, last_bar = wb[0], wb[-1]
            scenario = idx % 5

            # 追当日大涨：只在前半周找，保证后面还有卖出日
            chase = (
                [b for b in wb[:-1] if (b["day_change"] or 0) >= 3]
                if scenario == 1 else []
            )
            if chase:
                bar = max(chase, key=lambda b: b["day_change"])
                price = (
                    round(bar["high"] - 0.01, 2)
                    if bar["high"] > bar["low"] else bar["close"]
                )
                bought = buy(code, bar, time(10, 15), 18.0,
                             "看到当天大涨，怕踏空追了一笔", price=price)
                sell(code, last_bar, time(14, 30), bought,
                     exit_reason(bought, last_bar))
                continue

            if scenario == 2:
                bought = buy(code, first_bar, time(9, 50), 32.0,
                             "计划内加仓，但没有先算仓位")
                sell(code, last_bar, time(14, 30), bought,
                     exit_reason(bought, last_bar))
                continue

            if scenario == 3:
                bought = Event(code, first_bar["day"], time(10, 45), "buy",
                               first_bar["close"], 12.0, MARK)
                events.append(bought)
                used.add((code, first_bar["day"]))
                sell(code, last_bar, time(14, 30), bought,
                     exit_reason(bought, last_bar))
                continue

            if scenario == 4:
                bought = buy(code, first_bar, time(9, 55), 14.0,
                             "回踩支撑位，按计划持有")
                drop = next(
                    (b for b in wb[1:]
                     if (b["day"] - first_bar["day"]).days < 3
                     and (b["day_change"] or 0) <= -4),
                    None,
                )
                if drop is not None:
                    sell(code, drop, time(14, 30), bought, "跌得受不了，先卖了")
                    if last_bar["day"] > drop["day"]:
                        rebought = buy(code, drop, time(14, 45), 12.0,
                                       "卖飞了又追回来，怕错过反弹",
                                       price=drop["close"])
                        sell(code, last_bar, time(14, 50), rebought,
                             "反手后走势一般，周末前减掉")
                else:
                    sell(code, last_bar, time(14, 30), bought,
                         "走势不及预期，周末前先减仓")
                continue

            bought = buy(code, first_bar, time(10, 0), 16.0,
                         "周线回踩 20 日线企稳，按计划建仓")
            sell(code, last_bar, time(14, 30), bought,
                 exit_reason(bought, last_bar))

    # 仓位按「累计买入 / 卖出清零」重算，避免同一只票的仓位忽高忽低
    ordered = sorted(events, key=lambda e: (e.day, e.at))
    cum: dict[str, float] = {}
    for event in ordered:
        if event.side == "buy":
            cum[event.code] = min(100.0, cum.get(event.code, 0.0) + event.position)
            event.position = round(cum[event.code], 1)
        else:
            cum[event.code] = 0.0
            event.position = 0.0
    return ordered


def main() -> None:
    parser = argparse.ArgumentParser(description="生成演示交易流水（真实行情 + 模拟决策）")
    parser.add_argument("--reset", action="store_true", help="先删除已有演示行并重建审计链")
    parser.add_argument("--dry-run", action="store_true", help="只打印计划，不写库")
    args = parser.parse_args()

    bars_by_code = {code: load_bars(code) for code in CODES}
    bars_by_code = {c: b for c, b in bars_by_code.items() if _in_range(b)}
    if not bars_by_code:
        raise SystemExit("没有可用的历史行情，检查 tickflow 网络")
    events = build_events(bars_by_code)
    if not events:
        raise SystemExit("没有生成任何事件，检查日期范围")

    if args.dry_run:
        for e in events:
            print(f"{e.day} {e.at:%H:%M} {e.side:<4} {e.code} {e.price:>8.2f} "
                  f"pos={e.position:>4.1f}% {e.reason}")
        print(f"共 {len(events)} 笔")
        return

    with session() as s:
        uid = s.query(User).order_by(User.id).first().id
        demo_ids = [r.id for r in s.query(TradeLog).filter(
            TradeLog.user_id == uid, TradeLog.reason.like(f"{MARK}%"))]

        if demo_ids and not args.reset:
            raise SystemExit(f"已有 {len(demo_ids)} 条演示流水；先加 --reset 清除")

        if args.reset and demo_ids:
            s.query(TradeOutcome).filter(TradeOutcome.trade_log_id.in_(demo_ids)).delete(
                synchronize_session=False)
            s.query(TradeLog).filter(TradeLog.id.in_(demo_ids)).delete(
                synchronize_session=False)
            s.commit()
            print(f"已删除 {len(demo_ids)} 条演示流水，重建审计链…")
            rows = s.query(TradeLog).filter(TradeLog.user_id == uid).order_by(TradeLog.id).all()
            prev = GENESIS_HASH
            for seq, row in enumerate(rows, 1):
                row.audit_seq, row.prev_hash = seq, prev
                row.record_hash = record_hash(prev, audit_payload(row))
                prev = row.record_hash
            s.commit()

        policy = load_policy(s, uid)
        base_ctx = context_from_thresholds(
            policy["thresholds"], ruleset_version=policy["ruleset_version"]
        ).model_dump()
        inserted: list[dict] = []
        inserted_rows: list[TradeLog] = []

        for event in events:
            bars = bars_by_code[event.code]
            bar = next(b for b in bars if b["day"] == event.day)
            if bar["day_change"] is None:
                continue
            ts = datetime.combine(event.day, event.at, tzinfo=TZ)
            recent = [
                {"ts": t["ts"].isoformat(), "code": t["code"], "side": t["side"],
                 "trade_id": str(t["id"])}
                for t in inserted
                if t["ts"] < ts and (
                    t["ts"].date() == ts.date()
                    or (t["code"] == event.code and ts - t["ts"] <= timedelta(hours=24))
                )
            ]
            payload = {
                "ts": ts.isoformat(),
                "code": event.code,
                "side": event.side,
                "price": event.price,
                "qty": 100,
                "reason": event.reason,
                "day_change": bar["day_change"],
                "ma20_dev": bar["ma20_dev"],
                "ma250_dev": bar["ma250_dev"],
                "day_high": bar["high"],
                "day_low": bar["low"],
                "position_pct_after": event.position,
                "context": {**base_ctx, "recent": recent},
            }
            if event.side == "sell" and event.buy is not None:
                payload["pnl_pct"] = round(
                    (event.price / event.buy.price - 1) * 100, 2)
                payload["hold_days"] = max((event.day - event.buy.day).days, 0)

            review = run_tool(payload)
            if not review.get("ok"):
                print(f"跳过 {event.day} {event.code}: {review.get('error')}")
                continue

            row = TradeLog(
                user_id=uid, code=event.code, name=bar["name"], side=event.side,
                price=event.price, qty=100, ts=ts.replace(tzinfo=None),
                reason=event.reason,
                day_change=bar["day_change"], ma20_dev=bar["ma20_dev"],
                ma250_dev=bar["ma250_dev"], day_high=bar["high"], day_low=bar["low"],
                position_pct_after=event.position,
                score=review["score"], verdict=review["verdict"], hits=review["hits"],
                ruleset_version=review["ruleset_version"], thresholds=review["thresholds"],
                rule_audit=review.get("rule_audit"),
                policy_version=policy["version"], policy_hash=policy["policy_hash"],
                pnl_pct=payload.get("pnl_pct"), hold_days=payload.get("hold_days"),
            )
            s.add(row)
            s.flush()
            append_to_chain(s, row)
            inserted.append({"ts": ts, "code": event.code, "side": event.side, "id": row.id})
            inserted_rows.append(row)

        s.commit()
        print(f"已插入 {len(inserted_rows)} 条演示流水")

    result = refresh_outcomes(uid)
    print(f"后验收益：{result}")

    with session() as s:
        rows = s.query(TradeLog).filter(
            TradeLog.user_id == uid, TradeLog.reason.like(f"{MARK}%")).all()
        hit_counter = Counter(h["rule"] for r in rows for h in (r.hits or []))
        print(f"演示流水 {len(rows)} 条；命中分布：{dict(hit_counter)}")
        print("提示：这些是模拟决策 + 真实行情，面试展示时请标注「演示数据」。")


if __name__ == "__main__":
    main()