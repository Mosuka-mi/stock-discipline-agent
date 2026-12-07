"""写操作二次确认。

职责边界：
- 模型只负责「提出要写什么」（工具参数就是提案）
- 这里负责登记提案、生成给用户看的一句话、在用户确认后原样执行
- 执行仍走原来的工具函数，评分/校验逻辑一行不改

状态机：pending → executing → executed / failed
        pending → cancelled（用户拒绝）
        pending → expired（超过 TTL）
"""
import asyncio
import inspect
from datetime import datetime, timedelta

from database import session
from models import PendingAction

WRITE_TOOLS = {"record_trade", "remember", "forget_memory"}
CONFIRM_TTL_MINUTES = 10

_SIDE = {"buy": "买入", "sell": "卖出"}


def _short(value, limit: int = 60) -> str:
    text = " ".join(str(value if value is not None else "").split())
    return text if len(text) <= limit else text[:limit] + "…"


def build_preview(tool_name: str, args: dict) -> str:
    """把工具参数翻成人话：用户点确认前必须看得懂会发生什么。"""
    args = args or {}
    if tool_name == "record_trade":
        side = _SIDE.get(args.get("side"), _short(args.get("side"), 8))
        text = (
            f"记录一笔{side}：{_short(args.get('code'), 12)} "
            f"{_short(args.get('price'), 12)} 元 × {_short(args.get('qty'), 12)} 股"
            f"，成交时间 {_short(args.get('ts') or '现在', 30)}"
        )
        if args.get("reason"):
            text += f"，理由「{_short(args.get('reason'), 40)}」"
        return text
    if tool_name == "remember":
        return (
            f"写入一条长期记忆（{_short(args.get('category'), 12)}）："
            f"{_short(args.get('content'), 80)}（如有冲突的旧记忆会自动替换）"
        )
    if tool_name == "forget_memory":
        return f"删除长期记忆 #{_short(args.get('memory_id'), 12)}"
    return f"执行 {tool_name}"


def create_pending(
    user_id: int,
    conversation_id: int | None,
    message_id: int | None,
    tool_name: str,
    args: dict,
) -> dict:
    """登记一条待确认操作。返回给工具层的提案回执（不含执行结果）。"""
    row = PendingAction(
        user_id=user_id,
        conversation_id=conversation_id,
        message_id=message_id,
        tool_name=tool_name,
        args=args,
        preview=build_preview(tool_name, args),
    )
    with session() as s:
        s.add(row)
        # 顺手清掉一周前已了结的动作：确认状态本身没有长期留存价值
        s.query(PendingAction).filter(
            PendingAction.resolved_at.isnot(None),
            PendingAction.resolved_at < datetime.now() - timedelta(days=7),
        ).delete(synchronize_session=False)
        s.commit()
        return {"id": row.id, "preview": row.preview}


async def _execute(tool_name: str, args: dict, user_id: int) -> tuple[bool, dict]:
    """确认后执行：与工具循环里同样的调用方式（异步直接 await，同步丢线程池）。"""
    import tools
    from auth import current_user_id

    func = tools.FUNCTIONS.get(tool_name)
    if func is None:
        return False, {"error": f"未知工具: {tool_name}"}
    if not isinstance(args, dict):
        return False, {"error": "工具参数必须是 JSON 对象"}

    token = current_user_id.set(user_id)   # record_trade 等从 contextvar 取用户
    try:
        if inspect.iscoroutinefunction(func):
            result = await func(**args)
        else:
            result = await asyncio.to_thread(func, **args)
    except Exception as exc:
        return False, {"error": f"{type(exc).__name__}: {exc}"}
    finally:
        current_user_id.reset(token)

    if not isinstance(result, dict):
        result = {"result": result}
    return not result.get("error"), result


async def confirm(action_id: int, user_id: int) -> dict | None:
    """用户确认：原子占用后执行，重复确认不会写两次。"""
    now = datetime.now()
    with session() as s:
        # 条件更新即"抢占"：并发两次确认只有一次能拿到 pending → executing
        claimed = (
            s.query(PendingAction)
            .filter(
                PendingAction.id == action_id,
                PendingAction.user_id == user_id,
                PendingAction.status == "pending",
                PendingAction.created_at >= now - timedelta(minutes=CONFIRM_TTL_MINUTES),
            )
            .update({"status": "executing"}, synchronize_session=False)
        )
        s.commit()
        row = s.get(PendingAction, action_id)
        if row is None or row.user_id != user_id:
            return None
        if claimed == 0:
            if row.status == "pending":      # 还在 pending 却没抢到 → 已过期
                row.status = "expired"
                row.resolved_at = now
                s.commit()
            return {"status": row.status, "result": row.result}
        tool_name, args = row.tool_name, row.args

    ok, result = await _execute(tool_name, args, user_id)

    with session() as s:
        row = s.get(PendingAction, action_id)
        if row is not None:
            row.status = "executed" if ok else "failed"
            row.result = result
            row.resolved_at = datetime.now()
            s.commit()
    return {"status": "executed" if ok else "failed", "result": result}


def cancel(action_id: int, user_id: int) -> dict | None:
    with session() as s:
        row = s.get(PendingAction, action_id)
        if row is None or row.user_id != user_id:
            return None
        if row.status == "pending":
            row.status = "cancelled"
            row.resolved_at = datetime.now()
            s.commit()
        return {"status": row.status}
