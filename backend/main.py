import os
from pathlib import Path
from dotenv import load_dotenv


# 基于文件路径加载 backend/ 目录下的 .env，避免依赖运行时的工作目录
load_dotenv(Path(__file__).parent / ".env")
from database import session
from models import Message, Source
from auth import ensure_default_user
import mcp_bridge

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from routes import (
    chat, holdings, conversations, memories, library, watch, trades, system, actions, preflight,
    trades_import,
)
from services.memory_archive import archive_stale_memories, memory_archive_loop
from services.watch import watch_loop


def ensure_default_source():
    """内置一个可用的研报源，避免部署后知识库是空的"""
    with session() as s:
        if s.query(Source).filter(Source.name == "东方财富研报").one_or_none() is None:
            s.add(Source(
                name="东方财富研报",
                kind="eastmoney_report",
                list_url="https://reportapi.eastmoney.com/report/list",
                config={"q_type": 0},
                interval_minutes=360,
            ))
            s.commit()


def cleanup_zombie_messages() -> int:
    """将上次异常退出遗留的 streaming 僵尸消息标记为 failed。"""
    with session() as s:
        zombies = s.query(Message).filter(Message.status == "streaming").all()
        for zombie in zombies:
            zombie.status = "failed"
        if zombies:
            s.commit()
            print(f"[startup] 清扫僵尸消息 {len(zombies)} 条 → failed")
        return len(zombies)


def bootstrap_db() -> None:
    """启动期数据库初始化：只在 lifespan 内执行，避免 import 期连库导致进程崩溃。"""
    # 默认用户必须早于任何请求存在：否则首次鉴权会 401
    ensure_default_user()
    ensure_default_source()
    cleanup_zombie_messages()


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 数据库初始化失败不阻塞进程启动，让 /api/health 明确返回 503 degraded 便于探针感知
    try:
        await asyncio.to_thread(bootstrap_db)
    except Exception as exc:
        print(f"[startup] 数据库初始化失败（将由 /api/health 报告异常）: {type(exc).__name__}: {exc}")

    # 外部 MCP 工具：连不上就跳过，不阻塞启动
    await mcp_bridge.start()
    # 盯盘调度：进程内后台循环，随服务启停；serverless 部署必须关掉（WATCH_ENABLED=0）
    watch_enabled = os.getenv("WATCH_ENABLED", "1") == "1"
    task = asyncio.create_task(watch_loop()) if watch_enabled else None
    # 记忆自动归档：本地常驻进程每天检查一次；serverless 默认跟随 WATCH_ENABLED 关闭
    archive_enabled = os.getenv(
        "MEMORY_ARCHIVE_ENABLED", "1" if watch_enabled else "0"
    ) == "1"
    archive_task = asyncio.create_task(memory_archive_loop()) if archive_enabled else None
    if archive_enabled:
        try:
            await asyncio.to_thread(archive_stale_memories)
        except Exception:
            pass
    try:
        yield
    finally:
        for bg in (task, archive_task):
            if bg is not None:
                bg.cancel()
                try:
                    await bg
                except asyncio.CancelledError:
                    pass
        await mcp_bridge.stop()


app = FastAPI(lifespan=lifespan)

# P4：生产环境只放开前端域名，逗号分隔可配多个
origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(chat.router,prefix="/api")
app.include_router(holdings.router,prefix="/api")
app.include_router(conversations.router, prefix="/api")  
app.include_router(memories.router, prefix="/api")
app.include_router(library.router, prefix="/api")
app.include_router(watch.router, prefix="/api")
app.include_router(trades.router, prefix="/api")
app.include_router(system.router, prefix="/api")
app.include_router(actions.router, prefix="/api")
app.include_router(preflight.router, prefix="/api")
app.include_router(trades_import.router, prefix="/api")
