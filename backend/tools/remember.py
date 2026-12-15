from tools import register_tool
from services.memory_rank import importance_for

# 去重阈值（余弦距离）：实测近重复 ≤0.18，相关但不同 ≥0.40，取中间值 0.25
MEMORY_DEDUP_DIST = 0.25

Schema = {
    "type": "function",
    "function": {
        "name": "remember",
        "description": "记录关于用户的长期有效信息（偏好、事实、目标），跨会话可用。仅当用户表达了持久性信息时调用，不要记录一次性的临时问题。如果新信息与已有记忆相互矛盾（例如投资风格从只买蓝筹改为投入成长股），直接调用本工具，系统会自动替换冲突的旧记忆",
        "parameters": {
            "type": "object",
            "properties": {
                "content": {
                    "type": "string",
                    "description": "要记住的内容，用第三人称描述用户，一句话。例：用户偏好低波动的蓝筹股"
                },
                "category": {
                    "type": "string",
                    "enum": ["preference", "fact", "goal", "other"],
                    "description": "类别：preference=投资偏好, fact=客观事实, goal=投资目标, other=其他"
                }
            },
            "required": ["content", "category"]
        }
    }
}

@register_tool(Schema)
async def remember(content: str, category: str = "fact"):
    # 延迟导入，与 get_holdings 保持同一套路
    from auth import current_user_id
    from database import session
    from models import Memory
    from embeddings import EMBEDDING_MODEL, embed

    user_id = current_user_id.get()
    # 向量是增强项：算失败也照常存记忆（embedding 留 NULL），不能因向量服务故障丢记忆
    vec = None
    try:
        vec = await embed(content)
    except Exception as e:
        print(f"[remember] embedding 失败，记忆照存（embedding 留空）: {e}")

    # 去重：同一用户内语义近重复不再入库（阈值 0.25，见文件头说明）；算不出向量则跳过查重
    if vec is not None:
        try:
            with session() as s:
                dist = Memory.embedding.cosine_distance(vec)
                nearest = (
                    s.query(Memory, dist.label("dist"))
                    .filter(
                        Memory.user_id == user_id,
                        Memory.embedding.isnot(None),
                        # 复盘结论不参与普通记忆的语义去重：新偏好不该被一条教训挡住
                        Memory.category != "reflection",
                    )
                    .order_by(dist)
                    .limit(1)
                    .first()
                )
                if nearest is not None and nearest.dist < MEMORY_DEDUP_DIST:
                    existing = nearest[0]
                    if existing.archived_at is not None:
                        # 用户重新提到一条已归档的等价记忆：复活它，不新建重复行
                        s.query(Memory).filter(Memory.id == existing.id).update(
                            {"archived_at": None, "last_used_at": None},
                            synchronize_session=False,
                        )
                        s.commit()
                        return {
                            "ok": True,
                            "revived": True,
                            "id": existing.id,
                            "content": existing.content,
                            "message": "已复活此前归档的等价记忆",
                        }
                    return {
                        "ok": True,
                        "duplicate": True,
                        "id": existing.id,
                        "content": existing.content,
                        "message": "已存在语义等价的记忆，未重复写入",
                    }
        except Exception as e:
            print(f"[remember] 查重失败，继续写入: {e}")

    # 与新记忆互斥的旧记忆：自动替换（判定失败/不确定则一条都不删）
    # 向量不可用时自动降级为「同分类最近记忆」做候选，功能不因 embedding 故障失效
    superseded: list[dict] = []
    try:
        from services.memory_conflicts import find_superseded

        superseded = await find_superseded(user_id, content, vec, category)
    except Exception as e:
        print(f"[remember] 冲突检测失败，保留旧记忆: {type(e).__name__}: {e}")

    try:
        with session() as s:
            # 删除与新增同一个事务：要么都成，要么都不成
            if superseded:
                s.query(Memory).filter(
                    Memory.user_id == user_id,
                    Memory.id.in_([x["id"] for x in superseded]),
                ).delete(synchronize_session=False)
            m = Memory(
                user_id=user_id,
                content=content,
                category=category,
                # 基础重要性由类别决定：不随机，保证同一类记忆起点一致、可审计
                importance=importance_for(category),
                embedding=vec,
                # 记录向量来自哪个模型：换模型后旧向量不能混用，需要重建
                embedding_model=EMBEDDING_MODEL if vec is not None else None,
            )
            s.add(m)
            s.commit()
            return {
                "ok": True,
                "id": m.id,
                "content": content,
                "category": category,
                "superseded": [
                    {"id": x["id"], "content": x["content"]} for x in superseded
                ],
            }
    except Exception as e:
        return {"error": f"记忆写入失败: {e}"}