"""系统自检接口：配额用量 + 熔断状态。

只读：给运维和前端一个「现在还能不能用、哪个依赖坏了」的观测点，
不暴露任何密钥与内部路径。
"""
from fastapi import APIRouter, Depends

from auth import UserRef, get_current_user
from services import circuit, quota

router = APIRouter()


@router.get("/system/limits")
def system_limits(user: UserRef = Depends(get_current_user)):
    return {
        "ok": True,
        "data": {
            "quota": quota.snapshot(user.id),
            "circuits": circuit.snapshot(),
        },
    }
