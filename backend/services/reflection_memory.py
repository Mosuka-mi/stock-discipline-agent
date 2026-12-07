"""reflection 轻量层：复盘结论复用 memories 表，不建独立索引。

为什么轻量：单用户规模下「四层记忆 + 层间迁移」是过度设计；
这里只用一个专用 category 隔离复盘结论，召回走与普通记忆相同的复合排序。

与 remember 的区别：
- 只由系统写入（postmortem / 周报），不暴露给模型工具；
- 只在 reflection 类别内去重，避免与普通事实互相误判；
- 默认重要性更高、时间衰减更慢（见 services.memory_rank）。
"""

from __future__ import annotations

__all__ = ["REFLECTION_IMPORTANCE", "remember_reflection"]

REFLECTION_IMPORTANCE = 80
REFLECTION_DEDUP_DIST = 0.25   # 与 remember 的去重阈值一致


async def remember_reflection(
    user_id: int,
    content: str,
    *,
    ref_trade_id: int | None = None,
    ref_period: str | None = None,
    source_conversation_id: int | None = None,
) -> dict:
    """把一条复盘结论写成 reflection 记忆。best effort：失败返回 error，不抛。"""
    from database import session
    from embeddings import EMBEDDING_MODEL, embed
    from models import Memory

    text = (content or "").strip()
    if not text:
        return {"ok": False, "error": "空的复盘结论，未写入"}

    vec = None
    try:
        vec = await embed(text)
    except Exception as e:
        print(f"[reflection] embedding 失败，记忆照存（embedding 留空）: {e}")

    # 去重只在 reflection 内做：周报/复盘重复生成同一条结论时不重复入库
    if vec is not None:
        try:
            with session() as s:
                dist = Memory.embedding.cosine_distance(vec)
                nearest = (
                    s.query(Memory, dist.label("dist"))
                    .filter(
                        Memory.user_id == user_id,
                        Memory.category == "reflection",
                        Memory.archived_at.is_(None),
                        Memory.embedding.isnot(None),
                    )
                    .order_by(dist)
                    .limit(1)
                    .first()
                )
                if nearest is not None and float(nearest.dist) < REFLECTION_DEDUP_DIST:
                    return {"ok": True, "duplicate": True, "id": nearest[0].id}
        except Exception as e:
            print(f"[reflection] 查重失败，继续写入: {e}")

    try:
        with session() as s:
            m = Memory(
                user_id=user_id,
                content=text,
                category="reflection",
                source_conversation_id=source_conversation_id,
                embedding=vec,
                embedding_model=EMBEDDING_MODEL if vec is not None else None,
                importance=REFLECTION_IMPORTANCE,
                ref_trade_id=ref_trade_id,
                ref_period=ref_period,
            )
            s.add(m)
            s.commit()
            return {"ok": True, "id": m.id}
    except Exception as e:
        return {"ok": False, "error": f"复盘记忆写入失败: {e}"}