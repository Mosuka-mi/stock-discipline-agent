"""板块热度的数据库读写。

为什么落库：外部接口（akshare/东财）会限流、断连、改字段，
而复盘是隔几天才做一次——抓一次存下来，比每次复盘现场请求可靠。

写入按 (code, as_of) 覆盖；读取只取 as_of 不晚于成交日的最近一条，
保证不会把成交之后才产生的热度数据喂给模型。
"""

from __future__ import annotations

from datetime import date, datetime

__all__ = ["save_rows", "load_for_code"]


def _as_date(value) -> date:
    if isinstance(value, datetime):     # datetime 也是 date 的子类，必须先判
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def save_rows(rows: list[dict], source: str = "eastmoney/akshare") -> int:
    """rows 每项需含 code / as_of / sector / metrics / note；返回写入行数。"""
    from database import session
    from models import SectorHeatDaily

    saved = 0
    with session() as s:
        for row in rows:
            as_of = _as_date(row["as_of"])
            existing = (
                s.query(SectorHeatDaily)
                .filter_by(code=row["code"], as_of=as_of)
                .first()
            )
            if existing is None:
                existing = SectorHeatDaily(code=row["code"], as_of=as_of)
                s.add(existing)
            existing.sector = row["sector"]
            existing.source = source
            existing.metrics = row["metrics"]
            existing.note = row.get("note")
            saved += 1
        s.commit()
    return saved


def load_for_code(code: str, on_or_before: date) -> dict | None:
    """取该票在 `on_or_before` 当日或之前最近一条热度；没有返回 None。"""
    from database import session
    from models import SectorHeatDaily

    with session() as s:
        row = (
            s.query(SectorHeatDaily)
            .filter(
                SectorHeatDaily.code == code,
                SectorHeatDaily.as_of <= _as_date(on_or_before),
            )
            .order_by(SectorHeatDaily.as_of.desc())
            .first()
        )
        return row.to_dict() if row is not None else None
