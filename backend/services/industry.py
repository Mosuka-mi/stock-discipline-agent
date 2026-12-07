"""行业归属：读一张静态 CSV，不联网。

为什么是 CSV 而不是表：
- 申万分类每季度才变一次，一张文件足够；
- 变更要能一眼 diff，放库里反而看不到历史；
- 关键是必须带 effective_date——行业归属会变，用最新值解释旧交易就是未来函数。

默认路径 backend/data/industry.csv，可用环境变量 INDUSTRY_CSV 覆盖。
文件不存在时返回空列表，调用方自行决定「数据缺失」怎么展示。
"""

from __future__ import annotations

import csv
import os
from pathlib import Path

from services.postmortem import pick_industry

__all__ = ["DEFAULT_PATH", "normalize_code", "load_rows", "industry_for", "coverage"]

DEFAULT_PATH = Path(__file__).resolve().parents[1] / "data" / "industry.csv"
COLUMNS = ("code", "industry_l1", "industry_l2", "effective_date")


def normalize_code(raw) -> str | None:
    """`600519.SH` / `sh600519` / `1` → 6 位代码；识别不了返回 None。"""
    text = str(raw or "").strip().upper()
    text = text.split(".")[0].replace("SH", "").replace("SZ", "").replace("BJ", "")
    if not text.isdigit():
        return None
    return text.zfill(6)


def load_rows(path: str | Path | None = None) -> list[dict]:
    """读 CSV；坏行跳过，不抛异常——一张行业表不该让整条链路挂掉。"""
    target = Path(path or os.getenv("INDUSTRY_CSV") or DEFAULT_PATH)
    if not target.exists():
        return []

    rows: list[dict] = []
    with target.open("r", encoding="utf-8-sig", newline="") as f:
        for raw in csv.DictReader(f):
            code = normalize_code(raw.get("code"))
            industry_l1 = (raw.get("industry_l1") or "").strip()
            effective = (raw.get("effective_date") or "").strip()
            if code is None or not industry_l1 or not effective:
                continue
            rows.append({
                "code": code,
                "industry_l1": industry_l1,
                "industry_l2": (raw.get("industry_l2") or "").strip(),
                "effective_date": effective,
            })
    return rows


def industry_for(code: str, as_of, rows: list[dict] | None = None) -> dict | None:
    """取 as_of 当时生效的行业；没有记录返回 None（不要拿最新值顶替）。"""
    return pick_industry(rows if rows is not None else load_rows(), code, as_of)


def coverage(rows: list[dict]) -> dict:
    """导入后的自检：覆盖多少只票、多少行业、有没有重复版本。"""
    codes = {r["code"] for r in rows}
    levels = {r["industry_l1"] for r in rows}
    versions = {(r["code"], r["effective_date"]) for r in rows}
    return {
        "rows": len(rows),
        "codes": len(codes),
        "industries_l1": len(levels),
        "duplicate_versions": len(rows) - len(versions),
        "missing_l2": sum(1 for r in rows if not r["industry_l2"]),
    }
