from fastapi import APIRouter, HTTPException, Depends

from auth import get_current_user, UserRef
from database import session
from models import Memory

router = APIRouter()


@router.get("/memories")
def list_memories(user: UserRef = Depends(get_current_user)):
    """列出当前用户的全部长期记忆（内存管理层：查看 / 删除）"""
    with session() as s:
        rows = (
            s.query(Memory)
            .filter(Memory.user_id == user.id, Memory.archived_at.is_(None))
            .order_by(Memory.id.desc())
            .all()
        )
        data = [m.to_dict() for m in rows]
    return {"ok": True, "data": data}


@router.delete("/memories/{mid}")
def delete_memory(mid: int, user: UserRef = Depends(get_current_user)):
    with session() as s:
        m = s.get(Memory, mid)
        # 别人的记忆一律按"不存在"处理，不泄露 id 是否有效
        if m is None or m.user_id != user.id:
            raise HTTPException(status_code=404, detail="记忆不存在")
        s.delete(m)
        s.commit()
    return {"ok": True}
