"""待确认操作：确认 / 取消。

确认是唯一会让写操作真正落库的入口；模型无法自己调用它。
"""
from fastapi import APIRouter, Depends, HTTPException

from auth import UserRef, get_current_user
from services import actions, quota

router = APIRouter()


@router.post("/actions/{action_id}/confirm")
async def confirm_action(action_id: int, user: UserRef = Depends(get_current_user)):
    note = quota.check(user.id)
    if note:
        raise HTTPException(status_code=429, detail=note)
    outcome = await actions.confirm(action_id, user.id)
    if outcome is None:
        raise HTTPException(status_code=404, detail="待确认操作不存在")
    return {"ok": outcome["status"] == "executed", "data": outcome}


@router.post("/actions/{action_id}/cancel")
def cancel_action(action_id: int, user: UserRef = Depends(get_current_user)):
    outcome = actions.cancel(action_id, user.id)
    if outcome is None:
        raise HTTPException(status_code=404, detail="待确认操作不存在")
    return {"ok": outcome["status"] == "cancelled", "data": outcome}
