"""规则有效性回测：追高四条规则命中的「假设买入」，后续是否真的跑输。

口径（必须先说清，否则数字会骗人）：
- 假设每个交易日「以收盘价买入」，用当日快照跑四条追高规则；
- 四个口径对照：T+5 / T+20 相对沪深300 的超额、前 5 日最大浮亏 max_dd_5，
  以及波动率归一化回撤 dd_per_atr = max_dd_5 / ATR%（排除「高波动日机械放大回撤」的混淆）；
  前向收益复用 services.trade_outcome.compute_outcome，回撤口径最贴合纪律规则的本意；
- 这是「纪律规则有没有区分力」的检验，不是策略回测：
  命中组跑输 → 规则抓到了真实的风险行为；
  差异 ≈ 0 → 该阈值在这批样本上没有区分力，需要重新标定。null 结果同样有价值。
- 只取有 >=250 根历史的交易日，保证四条规则（含年线）都可判定。
- 「收盘价买入」是简化：真实追高发生在盘中。结论只用于规则标定，不构成买卖建议。

用法（在 backend/ 下，需网络取行情）：
    python evals/backtest_rules.py --codes 600519,000858,300750 --days 600
    python evals/backtest_rules.py                 # 默认股票池

纯函数 day_snapshot / summarize 不依赖网络，可离线单测（tests/test_backtest_rules.py）。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

# 允许直接 `python evals/backtest_rules.py`，不必先设 PYTHONPATH
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from trade_discipline.rules import (  # noqa: E402
    chase_day_surge,
    chase_top,
    far_above_ma20,
    far_above_year_line,
)
from trade_discipline.schema import Context, Snapshot, Trade  # noqa: E402
from services.trade_outcome import compute_outcome  # noqa: E402

TZ = ZoneInfo("Asia/Shanghai")
BENCH_SYMBOL = "000300.SH"          # 沪深300，对照基准
MIN_HISTORY = 250                   # 年线要 250 根，保证四条规则都可判定
FORWARD_BUFFER = 20                 # 末尾留 20 根，保证 T+5 / T+20 都可算
DEFAULT_CODES = ["600519", "000858", "300750", "601318", "600036", "000001", "002594", "601899"]
ATR_WINDOW = 14                     # ATR 窗口（只用当日及之前数据，无未来函数）
METRICS = ("excess_t5", "excess_t20", "max_dd_5", "dd_per_atr")
METRIC_LABEL = {
    "excess_t5": "T+5 相对沪深300 超额 %",
    "excess_t20": "T+20 相对沪深300 超额 %",
    "max_dd_5": "前 5 日最大浮亏 %（相对成交价）",
    "dd_per_atr": "前 5 日最大浮亏 / ATR%（波动率归一化，ATR 单位）",
}

CHASE_RULES = {
    "chase_day_surge": chase_day_surge,
    "far_above_ma20": far_above_ma20,
    "far_above_year_line": far_above_year_line,
    "chase_top": chase_top,
}


# --------------------------------------------------------------------- 纯函数
def day_snapshot(closes: list[float], highs: list[float], lows: list[float], i: int) -> dict | None:
    """第 i 个交易日的快照字段（供四条追高规则判定）。历史不足返回 None。"""
    if i < MIN_HISTORY - 1 or i < 1:
        return None
    close = closes[i]
    prev = closes[i - 1]
    ma20 = sum(closes[i - 19 : i + 1]) / 20
    ma250 = sum(closes[i - 249 : i + 1]) / 250
    return {
        "day_change": (close - prev) / prev * 100 if prev else 0.0,
        "ma20_dev": (close - ma20) / ma20 * 100 if ma20 else None,
        "ma250_dev": (close - ma250) / ma250 * 100 if ma250 else None,
        "day_high": highs[i],
        "day_low": lows[i],
    }


def atr_pct(highs: list[float], lows: list[float], closes: list[float], i: int,
            window: int = ATR_WINDOW) -> float | None:
    """第 i 日的 ATR 占当日收盘的百分比。只用 i 及之前的数据，无未来函数。

    真实波幅 TR = max(高−低, |高−昨收|, |低−昨收|)；ATR 取 window 日均值。
    用来把回撤归一化到「典型日波幅」单位，排除「高波动日机械放大回撤」的混淆。
    """
    if i < window or i < 1 or closes[i] <= 0:
        return None
    trs = []
    for j in range(i - window + 1, i + 1):
        prev = closes[j - 1]
        trs.append(max(highs[j] - lows[j], abs(highs[j] - prev), abs(lows[j] - prev)))
    return (sum(trs) / window) / closes[i] * 100


def classify(trade: Trade, ctx: Context) -> dict[str, bool]:
    """只跑四条追高规则，返回每条是否命中。"""
    return {rid: (fn(trade, ctx) is not None) for rid, fn in CHASE_RULES.items()}


def _stats(vals: list[float]) -> dict | None:
    if not vals:
        return None
    vals = sorted(vals)
    n = len(vals)
    median = vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2
    return {
        "n": n,
        "mean": round(sum(vals) / n, 3),
        "median": round(median, 3),
        "win_rate_pct": round(sum(1 for v in vals if v > 0) / n * 100, 1),
    }


def _bench_return(bench_bars: list[dict], trade_date: str, n: int) -> float | None:
    """基准从成交日起第 n 个交易日的涨跌 %。口径与 compute_outcome 的 T+5 基准一致：
    按日期对齐（不按索引），起点取成交日或之前最近一根。供 T+20 超额使用。
    """
    after = [b for b in bench_bars if b["date"] > trade_date]
    if len(after) < n:
        return None
    target_date = after[n - 1]["date"]
    base = None
    for b in bench_bars:
        if b["date"] <= trade_date:
            base = b
    hit = next((b for b in bench_bars if b["date"] == target_date), None)
    if base is None or hit is None or base["close"] <= 0:
        return None
    return (hit["close"] / base["close"] - 1) * 100


def summarize(samples: list[dict], metrics: tuple = METRICS) -> dict:
    """按规则 × 指标汇总命中组 / 未命中组。纯函数，可离线测。

    diff_hit_minus_miss < 0 表示命中组结果更差（超额跑输 / 回撤更深）→ 规则有区分力。
    """
    out: dict = {"n_samples": len(samples), "rules": {}}
    for rid in CHASE_RULES:
        per: dict = {}
        for m in metrics:
            hit = [s[m] for s in samples if s[rid] and s.get(m) is not None]
            miss = [s[m] for s in samples if not s[rid] and s.get(m) is not None]
            hs, ms = _stats(hit), _stats(miss)
            diff = round(hs["mean"] - ms["mean"], 3) if hs and ms else None
            per[m] = {"hit": hs, "miss": ms, "diff_hit_minus_miss": diff}
        out["rules"][rid] = per
    return out


# --------------------------------------------------------------------- 取数层
def _bars(df) -> list[dict]:
    return [
        {
            "date": str(r["trade_date"])[:10],
            "close": float(r["close"]),
            "low": float(r["low"]),
            "high": float(r["high"]),
        }
        for _, r in df.iterrows()
    ]


def run_backtest(codes: list[str], days: int) -> list[dict]:
    from tools.get_quote import _resolve_symbol, tf   # 延迟导入：纯函数测试不碰行情

    bench_df = tf.klines.get(BENCH_SYMBOL, period="1d", count=days, as_dataframe=True)
    bench_bars = _bars(bench_df) if bench_df is not None and not bench_df.empty else []
    ctx = Context()
    samples: list[dict] = []

    for code in codes:
        symbol = _resolve_symbol(code)
        df = tf.klines.get(symbol, period="1d", count=days, as_dataframe=True) if symbol else None
        if df is None or df.empty:
            print(f"[backtest] {code} 无行情，跳过")
            continue
        bars = _bars(df)
        if len(bars) < MIN_HISTORY + FORWARD_BUFFER:
            print(f"[backtest] {code} 历史不足 {MIN_HISTORY + FORWARD_BUFFER} 根，跳过")
            continue
        closes = [b["close"] for b in bars]
        highs = [b["high"] for b in bars]
        lows = [b["low"] for b in bars]
        dates = [b["date"] for b in bars]

        for i in range(MIN_HISTORY - 1, len(bars) - FORWARD_BUFFER):
            snap = day_snapshot(closes, highs, lows, i)
            if snap is None:
                continue
            ts = datetime.fromisoformat(dates[i]).replace(hour=15, tzinfo=TZ)
            trade = Trade(
                ts=ts, code=code, side="buy", price=closes[i], qty=100,
                reason="回测假设收盘价买入",
                snapshot=Snapshot(**snap, captured_at=ts),
            )
            oc = compute_outcome(
                entry_price=closes[i], trade_date=dates[i], bars=bars, bench_bars=bench_bars
            )
            if oc["excess_t5"] is None:
                continue
            bench20 = _bench_return(bench_bars, dates[i], 20)
            excess_t20 = (
                round(oc["ret_t20"] - bench20, 2)
                if oc["ret_t20"] is not None and bench20 is not None else None
            )
            atr = atr_pct(highs, lows, closes, i)
            dd_per_atr = (
                round(oc["max_dd_5"] / atr, 3)
                if oc["max_dd_5"] is not None and atr else None
            )
            samples.append({
                **classify(trade, ctx),
                "excess_t5": oc["excess_t5"],
                "excess_t20": excess_t20,
                "max_dd_5": oc["max_dd_5"],
                "dd_per_atr": dd_per_atr,
                "ret_t5": oc["ret_t5"],
                "ret_t20": oc["ret_t20"],
                "date": dates[i],
                "code": code,
            })
    return samples


# --------------------------------------------------------------------- 入口
def _print_report(summary: dict, codes: list[str]) -> None:
    print(f"\n样本 {summary['n_samples']} 个（{', '.join(codes)}）")
    for m in METRICS:
        print(f"\n=== {METRIC_LABEL[m]} ===")
        print(f"{'规则':<22}{'命中n':>7}{'命中均值':>10}{'未中n':>7}{'未中均值':>10}{'差值':>9}  解读")
        for rid, per in summary["rules"].items():
            r = per[m]
            hs, ms, diff = r["hit"], r["miss"], r["diff_hit_minus_miss"]
            if hs is None or ms is None:
                print(f"{rid:<22}{'—':>7}{'—':>10}{'—':>7}{'—':>10}{'—':>9}  样本不足")
                continue
            verdict = "命中组更差（有区分力）" if diff < 0 else "命中组未更差（无区分力/动量）"
            if hs["n"] < 30:
                verdict += "｜命中样本<30，谨慎"
            print(f"{rid:<22}{hs['n']:>7}{hs['mean']:>10}{ms['n']:>7}{ms['mean']:>10}{diff:>9}  {verdict}")
    print("\n注：差值=命中均值−未中均值。超额为负=命中组跑输；浮亏/归一化回撤为负=命中组回撤更深。")
    print("    dd_per_atr 已除以波动率：若它仍为负，说明回撤差异不是「高波动日机械放大」能解释的。")
    print("    这是规则标定依据，不是买卖建议。")


def main() -> int:
    parser = argparse.ArgumentParser(description="追高四条规则的有效性回测")
    parser.add_argument("--codes", default=",".join(DEFAULT_CODES), help="逗号分隔的 6 位代码")
    parser.add_argument("--days", type=int, default=600, help="每只票取的日K根数")
    parser.add_argument("--out", default=None, help="结果 JSON 路径（默认 evals/results/）")
    args = parser.parse_args()
    codes = [c.strip() for c in args.codes.split(",") if c.strip()]

    samples = run_backtest(codes, args.days)
    summary = summarize(samples)
    summary["meta"] = {"codes": codes, "days": args.days, "bench": BENCH_SYMBOL, "metrics": list(METRICS)}
    _print_report(summary, codes)

    out = Path(args.out) if args.out else (
        Path(__file__).resolve().parent / "results"
        / f"backtest-rules-{datetime.now():%Y%m%d-%H%M%S}.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"summary": summary, "samples": samples}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n结果已存：{out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
