"""记忆自动归档：软归档长期未访问的低重要性事实类记忆。

只处理 fact/other 且 importance<=50、最近活动（last_used_at 或 created_at）
超过 STALE_DAYS 天；preference/goal/reflection 不自动归档（复盘教训和偏好
需要显式删除或冲突替换）。归档是软删除（archived_at 非空），不会物理删行。

纯函数 should_archive/select_stale 离线可测；DB 操作集中在 archive_stale_memories。
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

STALE_DAYS = 180
ARCHIVE_IMPORTANCE_MAX = 50
ARCHIVE_CATEGORIES = ("fact", "other")


def should_archive(
    *,
    archived_at,
    category: str | None,
    importance: int | None,
    created_at: datetime,
    last_used_at: datetime | None,
    now: datetime,
) -> bool:
    if archived_at is not None:
        return False
    if (category or "other") not in ARCHIVE_CATEGORIES:
        return False
    if int(importance or 50) > ARCHIVE_IMPORTANCE_MAX:
        return False
    last_active = last_used_at or created_at
    if last_active is None:
        return False
    return now - last_active >= timedelta(days=STALE_DAYS)


def select_stale(items, now: datetime | None = None) -> list[int]:
    """items 是含 id/archived_at/category/importance/created_at/last_used_at 的对象或 dict。"""
    now = now or datetime.now()
    stale: list[int] = []
    for item in items:
        get = item.get if isinstance(item, dict) else lambda k, o=item: getattr(o, k, None)
        if should_archive(
            archived_at=get("archived_at"), category=get("category"),
            importance=get("importance"), created_at=get("created_at"),
            last_used_at=get("last_used_at"), now=now,
        ):
            stale.append(get("id"))
    return stale


def archive_stale_memories(now: datetime | None = None) -> int:
    from database import session
    from models import Memory

    now = now or datetime.now()
    try:
        with session() as s:
            rows = (
                s.query(Memory)
                .filter(
                    Memory.archived_at.is_(None),
                    Memory.category.in_(ARCHIVE_CATEGORIES),
                    Memory.importance <= ARCHIVE_IMPORTANCE_MAX,
                )
                .all()
            )
            ids = select_stale(rows, now)
            if not ids:
                return 0
            s.query(Memory).filter(Memory.id.in_(ids)).update(
                {"archived_at": now}, synchronize_session=False
            )
            s.commit()
            return len(ids)
    except Exception as exc:
        print(f"[memory] 自动归档失败（忽略）: {type(exc).__name__}: {exc}")
        return 0


async def memory_archive_loop(interval_seconds: float = 24 * 3600) -> None:
    while True:
        try:
            archived = await asyncio.to_thread(archive_stale_memories)
            if archived:
                print(f"[memory] 自动归档 {archived} 条长期未访问记忆")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            print(f"[memory] 自动归档循环异常: {type(exc).__name__}: {exc}")
        await asyncio.sleep(interval_seconds)
