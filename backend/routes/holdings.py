from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel
from auth import get_current_user, UserRef
from database import session
from models import Holding

router = APIRouter()
class HoldingIn(BaseModel):
    code: str
    name: str | None = None
    quantity: int | None = None
    cost_price: float | None = None
    current_price: float | None = None

@router.post("/holdings")
def add_holding(h: HoldingIn, user: UserRef = Depends(get_current_user)):
    with session() as s:
        if s.query(Holding).filter_by(user_id=user.id, code=h.code).first():
            raise HTTPException(status_code=409, detail=f"代码 {h.code} 已存在")
        row = Holding(
            user_id=user.id,
            code=h.code, name=h.name, quantity=h.quantity,
            cost_price=h.cost_price, current_price=h.current_price,
        )
        s.add(row)
        s.commit()
        return {"ok": True, "data": row.to_dict()}

def query_holdings(code: str = "", user_id: int = 0):
    """查询持仓（API 路由与工具共用）：
    - 不传 code：返回该用户全部持仓（按自增 id 排序，保持录入顺序）
    - 传 code：返回该代码的单条持仓
    """
    with session() as s:
        if code:
            row = s.query(Holding).filter_by(user_id=user_id, code=code).first()
            if not row:
                return {"ok": False, "msg": "未找到该股票"}
            return row.to_dict()
        rows = s.query(Holding).filter_by(user_id=user_id).order_by(Holding.id).all()
        return [row.to_dict() for row in rows]

@router.get("/holdings")
def list_holdings(code: str = "", user: UserRef = Depends(get_current_user)):
    return query_holdings(code, user.id)

@router.delete("/delHoldings/{code}")
def del_holding(code: str, user: UserRef = Depends(get_current_user)):
    with session() as s:
        row = s.query(Holding).filter_by(user_id=user.id, code=code).first()
        if not row:
            return {"ok": False, "msg": "未找到该股票"}
        s.delete(row)
        s.commit()
        return {"ok": True, "msg": "删除成功"}

@router.post("/changeHoldings")
def change_holding(h: HoldingIn, user: UserRef = Depends(get_current_user)):
    with session() as s:
        row = s.query(Holding).filter_by(user_id=user.id, code=h.code).first()
        if not row:
            return {"ok": False, "msg": "未找到该股票"}
        data = h.model_dump(exclude_unset=True)   # 只返回前端确实传了字段的字典
        data.pop("code", None)                    # 主键（code）不允许被改
        for k, v in data.items():
            setattr(row, k, v)
        s.commit()
        return {"ok": True, "data": row.to_dict()}
