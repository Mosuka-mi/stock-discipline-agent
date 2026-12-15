"""用合成数据跑通「评分 → 后验收益 → 历史分位 → 组合上下文 → 周报」全链路。

刻意不连库、不联网：所有输入在内存里造，输出直接打印。
目的不是演示真实收益，而是证明这条链路能跑通、字段对得上，可以先用假数据验收。

用法（在 backend/ 下）：
    python scripts/demo_pipeline.py
"""

from __future__ import annotations

import random
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

# 允许直接 `python scripts/demo_pipeline.py`，不必先设 PYTHONPATH
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.portfolio_context import describe as portfolio_describe  # noqa: E402
from services.trade_outcome import compute_outcome  # noqa: E402
from services.trade_percentile import describe as percentile_describe  # noqa: E402
from services.weekly_report import build_weekly  # noqa: E402
from trade_discipline import run_tool  # noqa: E402

TZ = ZoneInfo("Asia/Shanghai")
WEEK_START = date(2026, 11, 30)   # 周一，也是最后一周的周报起点
WEEKS = 3
MIN_SAMPLE = 3                    # 演示数据每周买入只有 6 笔，放低门槛才能看到对照
BARS_START = WEEK_START - timedelta(days=120)
BARS_DAYS = 150

CODES = [
    "600519", "600036", "601318", "000001", "000858", "002594",
    "300750", "688111", "600276", "601888", "000333", "002415",
]
NAMES = {code: f"模拟{i + 1:02d}" for i, code in enumerate(CODES)}

# 每周固定 10 笔：6 买（3 合规 / 3 违规）+ 4 卖（2 恐慌 / 2 拖延止损）
PLAN = [
    (0, 10, 0, "buy", "good"),
    (0, 10, 30, "buy", "bad"),
    (1, 10, 0, "buy", "good"),
    (1, 14, 0, "sell", "panic"),
    (2, 10, 0, "buy", "bad"),
    (2, 14, 0, "sell", "late"),
    (3, 10, 0, "buy", "good"),
    (3, 14, 0, "sell", "panic"),
    (4, 10, 0, "buy", "bad"),
    (4, 14, 0, "sell", "late"),
]


def _trading_days(start: date, n: int) -> list[date]:
    days: list[date] = []
    day = start
    while len(days) < n:
        if day.weekday() < 5:
            days.append(day)
        day += timedelta(days=1)
    return days


# 共用的市场因子：不共享的话各标的收益互相独立，相关性演示出来全是 0
def _market_factor(n: int) -> list[float]:
    rng = random.Random(2026)
    return [rng.uniform(-0.015, 0.015) for _ in range(n)]


def _bars(code: str) -> list[dict]:
    """确定性随机游走：0.6 倍市场因子 + 个体噪声，同一个 code 每次生成同一组 K 线。"""
    rng = random.Random(int(code))
    market = _market_factor(BARS_DAYS)
    price = 10.0
    out: list[dict] = []
    for i, day in enumerate(_trading_days(BARS_START, BARS_DAYS)):
        price = round(price * (1 + 0.6 * market[i] + rng.uniform(-0.012, 0.012)), 2)
        out.append({"date": day.isoformat(), "close": price, "low": round(price * 0.985, 2)})
    return out


def _snapshot(kind: str) -> dict:
    """按场景给快照。价格必须落在 [low, high] 内，否则 schema 直接拒收。"""
    if kind == "good":
        return {"day_change": 1.2, "ma20_dev": 1.5, "ma250_dev": 5.0,
                "day_high": 10.20, "day_low": 9.80, "price": 10.00,
                "reason": "按盘前计划回踩 MA20 分批建仓", "position_pct_after": 12.0}
    if kind == "bad":
        return {"day_change": 6.8, "ma20_dev": 9.5, "ma250_dev": 32.0,
                "day_high": 10.60, "day_low": 9.80, "price": 10.56,
                "reason": None, "position_pct_after": 30.0}
    if kind == "panic":
        return {"day_change": -5.2, "day_high": 10.60, "day_low": 9.80, "price": 10.00,
                "reason": "跌破止损线按计划执行", "position_pct_after": 8.0,
                "hold_days": 2, "pnl_pct": -9.0}
    # late：亏损已超止损线，却拖了 8 天才卖
    return {"day_change": -1.0, "day_high": 10.60, "day_low": 9.80, "price": 10.00,
            "reason": "跌破止损线按计划执行", "position_pct_after": 8.0,
            "hold_days": 8, "pnl_pct": -12.0}


def _recent(ts: datetime, code: str, history: list[dict]) -> list[dict]:
    """按 Context 契约筛 recent：同日全部 + 24h 内同标的。"""
    out = []
    day = ts.astimezone(TZ).date()
    for h in history:
        same_day = h["ts"].astimezone(TZ).date() == day
        within_24h = h["code"] == code and (ts - h["ts"]).total_seconds() <= 24 * 3600
        if same_day or within_24h:
            out.append({
                "ts": h["ts"].isoformat(),
                "code": h["code"],
                "side": h["side"],
                "trade_id": h["trade_id"],
            })
    return out


def build_demo() -> dict:
    """跑完整条链路，返回每一步的结果。纯函数：同一份种子永远同样的输出。"""
    bars_cache = {code: _bars(code) for code in [*CODES, "000300"]}
    bench_bars = bars_cache["000300"]

    history: list[dict] = []
    rows: list[dict] = []
    reviews: list[dict] = []
    outcomes: list[dict] = []

    for week in range(WEEKS):
        week_start = WEEK_START - timedelta(days=(WEEKS - 1 - week) * 7)
        for slot, (offset, hour, minute, side, kind) in enumerate(PLAN):
            code = CODES[(week * 10 + slot) % len(CODES)]
            ts = datetime.combine(
                week_start + timedelta(days=offset), datetime.min.time(), tzinfo=TZ
            ).replace(hour=hour, minute=minute)
            snap = _snapshot(kind)

            args = {
                "trade_id": f"demo-{week}-{slot}",
                "ts": ts.isoformat(),
                "code": code,
                "side": side,
                "price": snap["price"],
                "qty": 100,
                "reason": snap["reason"],
                "day_change": snap["day_change"],
                "day_high": snap["day_high"],
                "day_low": snap["day_low"],
                "position_pct_after": snap["position_pct_after"],
                "context": {"recent": _recent(ts, code, history)},
            }
            if kind in ("good", "bad"):
                args["ma20_dev"] = snap["ma20_dev"]
                args["ma250_dev"] = snap["ma250_dev"]
            else:
                args["hold_days"] = snap["hold_days"]
                args["pnl_pct"] = snap["pnl_pct"]

            review = run_tool(args)
            if not review["ok"]:
                raise RuntimeError(f"合成数据没有通过 schema：{review['error']}")

            outcome = compute_outcome(
                entry_price=snap["price"],
                trade_date=ts.date(),
                bars=bars_cache[code],
                bench_bars=bench_bars,
            )

            span = snap["day_high"] - snap["day_low"]
            row = {
                "ts": ts,
                "code": code,
                "name": NAMES[code],
                "side": side,
                "verdict": review["verdict"],
                "hits": review["hits"],
                "score": review["score"],
                "raw_penalty": review["raw_penalty"],
                "category_penalty": review["category_penalty"],
                "ret_t1": outcome["ret_t1"],
                "ret_t3": outcome["ret_t3"],
                "ret_t5": outcome["ret_t5"],
                "ret_t20": outcome["ret_t20"],
                "max_dd_5": outcome["max_dd_5"],
                "bench_ret_t5": outcome["bench_ret_t5"],
                "excess_t5": outcome["excess_t5"],
                "window_complete": outcome["window_complete"],
                # 分位与组合上下文要用的原始指标
                "day_change": snap["day_change"],
                "intraday_pos": round((snap["price"] - snap["day_low"]) / span, 4) if span else None,
                "position_pct_after": snap["position_pct_after"],
            }
            rows.append(row)
            reviews.append(review)
            outcomes.append(outcome)
            history.append({"ts": ts, "code": code, "side": side, "trade_id": args["trade_id"]})

    # 历史分位：挑最后一笔被分类预算截断的交易，顺便展示它和历史比有多异常
    focus_index = max(i for i, r in enumerate(rows) if r["raw_penalty"] > 100 - r["score"])
    focus = rows[focus_index]
    percentile = percentile_describe(
        {k: focus[k] for k in ("position_pct_after", "intraday_pos", "day_change")},
        [{k: r[k] for k in ("position_pct_after", "intraday_pos", "day_change")}
         for r in rows[:focus_index]],
    )

    # 组合上下文：该票 30% 的仓位，和其他持仓比集中度，并算相关性
    others = {"600036": 18.0, "000001": 12.0, "002415": 15.0}
    portfolio = portfolio_describe(
        this_value=focus["position_pct_after"] or 0.0,
        other_values=others,
        target_closes=[b["close"] for b in bars_cache[focus["code"]]],
        other_closes={code: [b["close"] for b in bars_cache[code]] for code in others},
    )

    weekly = build_weekly(rows, WEEK_START, min_sample=MIN_SAMPLE)

    return {
        "rows": rows,
        "reviews": reviews,
        "outcomes": outcomes,
        "percentile": percentile,
        "portfolio": portfolio,
        "weekly": weekly,
        "focus": focus,
    }


def _print(demo: dict) -> None:
    focus = demo["focus"]
    week = demo["weekly"]

    print("=" * 72)
    print("1. 纪律评分（规则 → 分类封顶 → 分数）  最近一周")
    print("=" * 72)
    for row in demo["rows"][-10:]:
        rules = ",".join(h["rule"] for h in row["hits"]) or "-"
        extra = ""
        if row["raw_penalty"] > 100 - row["score"]:
            extra = f"  原始扣分 {row['raw_penalty']}"
        print(f"{row['ts']:%m-%d %H:%M} {row['code']} {row['side']:<4} "
              f"{row['score']:>3}分 {row['verdict']:<9}{extra}  命中：{rules}")
    print(f"\n分类封顶示例：{focus['code']} 原始 {focus['raw_penalty']} → "
          f"各类实际 {focus['category_penalty']}")

    print("\n" + "=" * 72)
    print("2. 后验收益（成交价 → 之后第 N 个交易日收盘）")
    print("   卖出笔的 T+N 是「卖出之后股价怎么走」，不是持有收益")
    print("=" * 72)
    for row in demo["rows"][-6:]:
        print(f"{row['ts']:%m-%d %H:%M} {row['code']} {row['side']:<4} "
              f"T+1 {row['ret_t1']:>6.2f}%  T+3 {row['ret_t3']:>6.2f}%  "
              f"T+5 {row['ret_t5']:>6.2f}%  T+20 {row['ret_t20']:>6.2f}%  "
              f"5日最大浮亏 {row['max_dd_5']:>6.2f}%")

    print("\n" + "=" * 72)
    print("3. 历史分位（这笔在你自己的历史里算不算异常）")
    print("=" * 72)
    pct = demo["percentile"]
    print(f"样本 {pct['sample']} 笔，充足：{pct['sufficient']}")
    for key in ("position_pct_after", "intraday_pos", "day_change"):
        item = pct.get(key)
        if item:
            print(f"  {key:<20} 值 {item['value']:>6.2f}  高于历史 {item['pct']}%  "
                  f"第 {item['rank']} 高 / 共 {item['compared']} 笔")

    print("\n" + "=" * 72)
    print("4. 组合上下文（单笔看不到的风险）")
    print("=" * 72)
    conc = demo["portfolio"]["concentration"]
    print(f"该票占比 {conc['this_pct']}%，前三大 {conc['top3_pct']}%，"
          f"HHI {conc['hhi']}，持仓数 {conc['positions']}")
    for item in demo["portfolio"].get("correlation", []):
        print(f"  与 {item['code']} 的日收益相关系数 {item['corr']}")

    print("\n" + "=" * 72)
    print("5. 周报")
    print("=" * 72)
    print(f"周期 {week['week']['start']} ~ {week['week']['end']}（第 {week['week']['iso_week']} 周）")
    print(f"交易 {week['count']['total']} 笔（买 {week['count']['buy']} / 卖 {week['count']['sell']}）")
    comp = week["compliance"]
    print(f"零命中 {comp.get('clean')} / 仅提示级 {comp.get('warn_only')} / "
          f"含硬性违规 {comp.get('violation_hits')}（零命中率 {comp.get('clean_rate_pct')}%）；"
          f"判定 ok {comp['ok']} / risky {comp['risky']} / violation {comp['violation']}")
    print("高频违规：" + ("、".join(f"{r['rule']}×{r['count']}" for r in week["top_rules"]) or "无"))
    outcome = week["outcome"]
    if outcome["comparable"]:
        print(f"T+5 对照：合规组(零命中) {outcome['ok']['mean_ret_t5']}% "
              f"(n={outcome['ok']['n']}) vs 违规组(任意命中) {outcome['bad']['mean_ret_t5']}% "
              f"(n={outcome['bad']['n']})；基准均值 {outcome['bench_mean_ret_t5']}%")
    else:
        print("T+5 对照：样本不足，只给明细")
    print(f"待补 T+5：{week['pending']} 笔")
    if week["worst_trade"]:
        worst = week["worst_trade"]
        print(f"最大回撤：{worst['name']}({worst['code']}) {worst['max_dd_5']}%，"
              f"评级 {worst['verdict']}")
    print("=" * 72)


if __name__ == "__main__":
    _print(build_demo())
