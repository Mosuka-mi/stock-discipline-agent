"""板块热度快照：读文件，不联网。

热度回答的是「成交时这个板块有多拥挤」，不是「该不该买」：
- 成交额/换手率分位：参与度
- 主力净流入：资金方向（数据源推算值，有误差）
- 板块内涨停家数、个股成交额排名：赚钱效应与拥挤位置

快照由 scripts/fetch_sector_heat.py 生成，接口只读文件——
一次外部调用失败不应该让一次复盘挂掉。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

__all__ = ["DEFAULT_SNAPSHOT", "percentile", "retry", "load_snapshot", "for_code"]

DEFAULT_SNAPSHOT = Path(__file__).resolve().parents[1] / "data" / "sector_heat.json"

# 少于这么多样本，分位没有意义（新股、新板块）
MIN_SAMPLES = 60


def percentile(series, value) -> float | None:
    """value 在 series 中的分位（0~100，严格小于的比例）。

    NaN / None 先剔除；样本不足返回 None，让 prompt 写「数据缺失」而不是编一个数。
    """
    values = []
    for x in series:
        try:
            f = float(x)
        except (TypeError, ValueError):
            continue
        if f == f:                       # 排除 NaN
            values.append(f)
    if len(values) < MIN_SAMPLES or value is None:
        return None
    return round(sum(1 for v in values if v < float(value)) / len(values) * 100, 1)


def retry(fn, attempts: int = 3, base_delay: float = 1.5, label: str = ""):
    """外部接口偶发断连时的退避重试；最终失败仍抛出，由调用方降级。

    东财对同一 IP 的限流通常是秒级恢复，所以指数退避足够；
    不要无限重试——抓不到就少一个指标，比整轮卡死好。
    """
    last: Exception | None = None
    for i in range(max(1, attempts)):
        try:
            return fn()
        except Exception as exc:
            last = exc
            if i + 1 < attempts:
                delay = base_delay * (2 ** i)
                print(f"  ! {label} 第 {i + 1} 次失败：{exc}；{delay:.1f}s 后重试")
                time.sleep(delay)
    assert last is not None
    raise last


def load_snapshot(path: str | Path | None = None) -> dict | None:
    """读最新快照；文件缺失或损坏都返回 None，由调用方标数据缺失。"""
    target = Path(path or os.getenv("SECTOR_HEAT_SNAPSHOT") or DEFAULT_SNAPSHOT)
    if not target.exists():
        return None
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def for_code(snapshot: dict | None, code: str) -> dict | None:
    """拼出 postmortem 需要的板块热度块；没有该票的板块归属时返回 None。"""
    if not snapshot:
        return None
    sector = (snapshot.get("code_sector") or {}).get(code)
    heat = (snapshot.get("sectors") or {}).get(sector) if sector else None
    if not heat:
        return None
    return {
        "sector": sector,
        "as_of": snapshot.get("as_of"),
        "metrics": heat.get("metrics") or [],
        "note": heat.get("note"),
    }
