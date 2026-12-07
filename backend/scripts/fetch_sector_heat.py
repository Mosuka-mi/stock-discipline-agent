"""抓取板块热度，生成 data/sector_heat.json 快照。

口径固定为东财行业板块（一只票唯一归属）：
- 板块近 5/20 日涨幅
- 成交额、换手率及其近 250 日分位
- 主力净流入（推算值）
- 板块内涨停家数、个股成交额排名

用法（在 backend/ 下）：
    python scripts/fetch_sector_heat.py --codes 600519,000001
    python scripts/fetch_sector_heat.py              # 默认取最近 120 天流水里的代码

盘中运行会自动丢掉当日未收盘的那根 K 线，避免把收盘数据写进上午的快照。
"""

from __future__ import annotations

import argparse
import json
import sys
import time as clock
from datetime import date, datetime, time, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import akshare as ak  # noqa: E402
import pandas as pd  # noqa: E402

from services.sector_heat import DEFAULT_SNAPSHOT, percentile, retry  # noqa: E402

NOTE = "东财行业板块；资金流为推算值；涨停按涨幅≥9.8%近似"
CLOSE_HOUR = time(15, 0)


def _find(df: pd.DataFrame, *names: str) -> str | None:
    """列名在 akshare 各版本间会变，按精确 → 包含的顺序找。"""
    for name in names:
        if name in df.columns:
            return name
    for column in df.columns:
        for name in names:
            if name in str(column):
                return column
    return None


def _num(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def _sector_of(code: str) -> str | None:
    info = ak.stock_individual_info_em(symbol=code)
    mapping = dict(zip(info["item"], info["value"]))
    return str(mapping.get("行业") or "").strip() or None


def _cut_date(explicit: str | None) -> date:
    """快照的数据截止日：盘中运行时不能含当日收盘数据。"""
    if explicit:
        return date.fromisoformat(explicit)
    now = datetime.now()
    today = now.date()
    return today if now.time() >= CLOSE_HOUR else today - timedelta(days=1)


def _flow_row(flow: pd.DataFrame | None, name: str):
    if flow is None:
        return None
    name_col = _find(flow, "名称")
    if name_col is None:
        return None
    matched = flow[flow[name_col].astype(str).str.strip() == name]
    return matched.iloc[0] if not matched.empty else None


def _inflow(flow: pd.DataFrame | None, name: str) -> float | None:
    row = _flow_row(flow, name)
    if row is None:
        return None
    col = _find(flow, "今日主力净流入-净额", "主力净流入-净额", "主力净流入")
    value = _num(row.get(col)) if col else None
    if value is None:
        return None
    # 不同版本单位可能是元或亿元
    return round(value / 1e8, 2) if abs(value) > 1e6 else round(value, 2)


def _members(cons: pd.DataFrame) -> set[str]:
    col = _find(cons, "代码")
    if col is None:
        return set()
    return {str(x).strip().zfill(6) for x in cons[col].tolist()}


def _limit_up_count(name: str, day: date, attempts: int = 3) -> int | None:
    """涨停池按行业计数，比拉全市场 spot 轻得多。"""
    try:
        pool = retry(
            lambda: ak.stock_zt_pool_em(date=day.strftime("%Y%m%d")),
            attempts=attempts,
            label="涨停池",
        )
    except Exception:
        return None
    if pool is None or pool.empty:
        return 0
    sector_col = _find(pool, "所属行业")
    if sector_col is None:
        return None
    return int((pool[sector_col].astype(str).str.strip() == name).sum())


def fetch_sector(name: str, code: str, spot: pd.DataFrame | None, flow: pd.DataFrame | None,
                 cutoff: date, attempts: int = 3) -> tuple[dict, date]:
    """抓一个板块，返回 (热度块, 该板块最后一根K线的日期)。"""
    end = date.today()
    start = end - timedelta(days=420)
    hist = retry(
        lambda: ak.stock_board_industry_hist_em(
            symbol=name,
            period="日k",
            start_date=start.strftime("%Y%m%d"),
            end_date=end.strftime("%Y%m%d"),
            adjust="",
        ),
        attempts=attempts,
        label=f"{name} 日K",
    )
    date_col = _find(hist, "日期")
    hist["_d"] = pd.to_datetime(hist[date_col]).dt.date
    hist = hist[hist["_d"] <= cutoff].reset_index(drop=True)
    if hist.empty:
        raise ValueError(f"{name} 在 {cutoff} 之前没有K线")

    close = hist[_find(hist, "收盘")].astype(float)
    metrics: list[dict] = []

    for days in (5, 20):
        if len(close) > days:
            ret = close.iloc[-1] / close.iloc[-days - 1] - 1
            metrics.append({
                "name": f"板块近 {days} 日涨幅",
                "value": round(ret * 100, 2),
                "unit": "%",
                "pct": percentile(close.pct_change(days).dropna().tolist(), ret),
            })

    amount_col = _find(hist, "成交额")
    if amount_col:
        amount = hist[amount_col].astype(float)
        metrics.append({
            "name": "板块成交额",
            "value": round(amount.iloc[-1] / 1e8, 2),
            "unit": "亿",
            "pct": percentile(amount.tolist(), amount.iloc[-1]),
        })

    turnover_col = _find(hist, "换手率")
    if turnover_col:
        turnover = hist[turnover_col].astype(float)
        metrics.append({
            "name": "板块换手率",
            "value": round(turnover.iloc[-1], 2),
            "unit": "%",
            "pct": percentile(turnover.tolist(), turnover.iloc[-1]),
        })

    inflow = _inflow(flow, name)
    if inflow is not None:
        metrics.append({"name": "主力净流入", "value": inflow, "unit": "亿", "pct": None})

    # 赚钱效应：涨停池一次调用即可；个股排名依赖全市场 spot，失败就跳过
    limit_up = _limit_up_count(name, cutoff, attempts)
    if limit_up is not None:
        metrics.append({"name": "板块内涨停家数", "value": limit_up, "unit": "家", "pct": None})

    if spot is not None:
        try:
            members = _members(ak.stock_board_industry_cons_em(symbol=name))
            spot_code = _find(spot, "代码")
            spot_amount = _find(spot, "成交额")
            sub = spot[spot[spot_code].astype(str).str.zfill(6).isin(members)]
            mine = spot[spot[spot_code].astype(str).str.zfill(6) == code]
            if not sub.empty and spot_amount and not mine.empty:
                amount = float(mine.iloc[0][spot_amount])
                rank = int((sub[spot_amount].astype(float) > amount).sum() + 1)
                metrics.append({
                    "name": "个股成交额排名",
                    "value": f"{rank}/{len(sub)}",
                    "unit": "",
                    "pct": None,
                })
        except Exception as exc:  # 少一个指标也比整块失败好
            print(f"  ! {name} 成分股失败：{exc}")

    last_date = hist["_d"].iloc[-1]
    return {"metrics": metrics, "note": NOTE}, last_date


def _codes_from_db() -> list[str]:
    from datetime import datetime as dt

    from database import session
    from models import TradeLog

    since = dt.now() - timedelta(days=120)
    with session() as s:
        rows = s.query(TradeLog.code).filter(TradeLog.ts >= since).distinct().all()
    return [r[0] for r in rows]


def main() -> int:
    parser = argparse.ArgumentParser(description="生成板块热度快照")
    parser.add_argument("--codes", help="逗号分隔的 6 位代码；省略则取最近 120 天流水")
    parser.add_argument("--as-of", help="数据截止日 YYYY-MM-DD，默认最近一个已收盘交易日")
    parser.add_argument("-o", "--output", type=Path, default=DEFAULT_SNAPSHOT)
    parser.add_argument("--no-db", action="store_true", help="只写快照文件，不落库")
    parser.add_argument("--attempts", type=int, default=3, help="单个接口最大尝试次数")
    parser.add_argument("--interval", type=float, default=0.5, help="板块之间的间隔秒数，避免触发限流")
    args = parser.parse_args()

    codes = [c.strip() for c in (args.codes or "").split(",") if c.strip()]
    if not codes:
        codes = _codes_from_db()
    if not codes:
        print("没有可处理的代码：传 --codes 或先写入交易流水")
        return 1

    cutoff = _cut_date(args.as_of)
    print(f"数据截止 {cutoff}，代码 {len(codes)} 个")

    try:
        flow = retry(
            lambda: ak.stock_sector_fund_flow_rank(indicator="今日", sector_type="行业资金流"),
            attempts=args.attempts,
            label="资金流",
        )
    except Exception as exc:
        print(f"! 资金流获取失败，跳过主力净流入：{exc}")
        flow = None

    # 全市场 spot 数据量大、偶尔被限流；拿不到就少一个排名指标
    try:
        spot = retry(
            lambda: ak.stock_zh_a_spot_em(),
            attempts=args.attempts,
            label="全市场行情",
        )
    except Exception as exc:
        print(f"! 全市场行情获取失败，跳过个股排名：{exc}")
        spot = None

    code_sector: dict[str, str] = {}
    for code in codes:
        try:
            sector = retry(lambda c=code: _sector_of(c), attempts=args.attempts, label=f"{code} 行业")
        except Exception as exc:
            print(f"  ! {code} 行业查询失败：{exc}")
            continue
        if sector:
            code_sector[code] = sector
    if not code_sector:
        print("没有任何代码拿到板块归属")
        return 1

    sectors: dict[str, dict] = {}
    dates: list[date] = []
    for sector in sorted(set(code_sector.values())):
        try:
            block, last = fetch_sector(sector, next(
                c for c, s in code_sector.items() if s == sector
            ), spot, flow, cutoff, args.attempts)
        except Exception as exc:
            print(f"  ! {sector} 抓取失败：{exc}")
            continue
        sectors[sector] = block
        dates.append(last)
        print(f"  + {sector}：{len(block['metrics'])} 个指标（截至 {last}）")
        if args.interval:
            clock.sleep(args.interval)

    if not sectors:
        print("没有抓到任何板块")
        return 1

    snapshot = {
        # 取最早的一天：宁可让模型说「数据旧」，也不让某个板块用上更新的数据
        "as_of": min(dates).isoformat(),
        "source": "eastmoney/akshare",
        "fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "code_sector": code_sector,
        "sectors": sectors,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已写入 {args.output}（as_of={snapshot['as_of']}，板块 {len(sectors)} 个）")

    if not args.no_db:
        try:
            from services.sector_heat_store import save_rows

            saved = save_rows([
                {
                    "code": code,
                    "as_of": snapshot["as_of"],
                    "sector": sector,
                    "metrics": sectors[sector]["metrics"],
                    "note": sectors[sector]["note"],
                }
                for code, sector in code_sector.items()
                if sector in sectors
            ])
            print(f"已落库 {saved} 行（同一 code+as_of 覆盖）")
        except Exception as exc:
            # 数据库不可用不影响快照文件；下次复盘仍能用
            print(f"! 落库失败（快照文件已保留）：{exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
