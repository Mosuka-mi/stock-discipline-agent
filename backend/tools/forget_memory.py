from tools import register_tool

Schema = {
    "type": "function",
    "function": {
        "name": "forget_memory",
        "description": "删除一条长期记忆。仅当用户明确要求忘记/删除某条记忆时调用；memory_id 取长期记忆条目前的编号",
        "parameters": {
            "type": "object",
            "properties": {
                "memory_id": {
                    "type": "integer",
                    "description": "要删除的记忆编号，即长期记忆里 [#N] 的 N",
                }
            },
            "required": ["memory_id"],
        },
    },
}


@register_tool(Schema)
def forget_memory(memory_id: int):
    from auth import current_user_id
    from database import session
    from models import Memory
    try:
        with session() as s:
            m = s.get(Memory, memory_id)
            # 只能删自己的记忆；别人的按"不存在"处理
            if m is None or m.user_id != current_user_id.get():
                return {"error": f"记忆 #{memory_id} 不存在"}
            content = m.content
            s.delete(m)
            s.commit()
            return {"ok": True, "id": memory_id, "content": content}
    except Exception as e:
        return {"error": f"记忆删除失败: {e}"}
