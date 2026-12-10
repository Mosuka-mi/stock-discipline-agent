"""系统自检接口：配额用量 + 熔断状态 + 存活探针。

只读：给运维和前端一个「现在还能不能用、哪个依赖坏了」的观测点，
不暴露任何密钥与内部路径。
"""
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import text

from auth import UserRef, get_current_user
from database import session
from services import circuit, quota

router = APIRouter()


@router.get("/health")
def health():
    """托管平台的存活/就绪探针：不鉴权，只报告进程与数据库是否可用。"""
    try:
        with session() as s:
            s.execute(text("select 1"))
        return {"ok": True, "db": True}
    except Exception:
        return JSONResponse(status_code=503, content={"ok": False, "db": False})


@router.get("/system/limits")
def system_limits(user: UserRef = Depends(get_current_user)):
    return {
        "ok": True,
        "data": {
            "quota": quota.snapshot(user.id),
            "circuits": circuit.snapshot(),
        },
    }
