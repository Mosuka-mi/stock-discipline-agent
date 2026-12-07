"""P4 权限边界：Bearer Token 鉴权。

设计取舍：
- token 明文只存在于环境变量 APP_TOKEN，库里只存 sha256，泄库不等于泄 token
- 启动时幂等 seed 默认用户 `demo`；改 .env 的 APP_TOKEN 后重启会自动更新其 hash
- 路由层用 Depends(get_current_user) 拿 user_id；工具层拿不到 request，用 contextvar 传递
"""
import hashlib
import os
from contextvars import ContextVar
from dataclasses import dataclass

from fastapi import Header, HTTPException

from database import session
from models import User

DEFAULT_USER_NAME = "demo"

# 当前请求所属用户：chat.py 在生成器里 set/reset，工具函数读取
current_user_id: ContextVar[int] = ContextVar("current_user_id", default=0)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def app_token() -> str:
    return os.getenv("APP_TOKEN", "demo-token")


@dataclass
class UserRef:
    id: int
    name: str


def get_current_user(authorization: str = Header(default="")) -> UserRef:
    """FastAPI 依赖：校验 Authorization: Bearer <token>，返回用户引用。"""
    if not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="缺少 Authorization: Bearer <token>")
    token = authorization[7:].strip()
    if not token:
        raise HTTPException(status_code=401, detail="token 为空")
    with session() as s:
        user = s.query(User).filter_by(token_hash=hash_token(token)).first()
        if user is None:
            raise HTTPException(status_code=401, detail="token 无效")
        return UserRef(id=user.id, name=user.name)


def ensure_default_user() -> int:
    """幂等：确保默认用户存在并同步 token hash，返回 user_id。"""
    with session() as s:
        user = s.query(User).filter_by(name=DEFAULT_USER_NAME).first()
        if user is None:
            user = User(name=DEFAULT_USER_NAME, token_hash=hash_token(app_token()))
            s.add(user)
            s.commit()
            return user.id
        new_hash = hash_token(app_token())
        if user.token_hash != new_hash:
            user.token_hash = new_hash
            s.commit()
        return user.id
