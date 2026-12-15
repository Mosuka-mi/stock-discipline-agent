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
import os
from datetime import datetime, timedelta

from database import session
from models import PendingAction

WRITE_TOOLS = {"record_trade", "remember", "forget_memory"}
CONFIRM_TTL_MINUTES = 10
EXECUTE_TIMEOUT = float(os.getenv("ACTION_EXECUTE_TIMEOUT", "60"))
STALE_EXECUTING_MINUTES = 5

_SIDE = {"buy": "买入", "sell": "卖出"}


def _short(value, limit: int = 60) -> str:
    text = " ".join(str(value if value is not None else "").split())
    return text if len(text) <= limit else text[:limit] + "…"


def validate_proposal(tool_name: str, args: dict) -> str | None:
    """登记 pending 前做一次格式预校验，避免用户点了确认才发现参数非法。

    只校验结构与明显越界，不抓行情、不替代工具执行时的业务校验。
    """
    if not isinstance(args, dict):
        return "工具参数必须是 JSON 对象"
    if tool_name == "record_trade":
        code = str(args.get("code") or "").strip()
        if not (len(code) == 6 and code.isdigit()):
            return f"股票代码必须是 6 位数字，收到 {code!r}"
        if args.get("side") not in ("buy", "sell"):
            return "side 必须是 buy 或 sell"
        try:
            if float(args.get("price")) <= 0:
                return "price 必须大于 0"
            if int(args.get("qty")) <= 0:
                return "qty 必须是正整数"
        except (TypeError, ValueError):
            return "price / qty 必须是数字"
        pct = args.get("position_pct_after")
        if pct is not None:
            try:
                if not (0 <= float(pct) <= 100):
                    return "position_pct_after 必须在 0~100 之间"
            except (TypeError, ValueError):
                return "position_pct_after 必须是数字"
        return None
    if tool_name == "remember":
        if not str(args.get("content") or "").strip():
            return "记忆内容不能为空"
        if args.get("category") not in ("preference", "fact", "goal", "other"):
            return "category 必须是 preference/fact/goal/other"
        return None
    if tool_name == "forget_memory":
        try:
            int(args.get("memory_id"))
        except (TypeError, ValueError):
            return "memory_id 必须是整数"
        return None
    return None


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
    now = datetime.now()
    with session() as s:
        # 幂等：同一用户、同一工具、同样参数已有未过期/已执行的提案时，复用那一条。
        # 重试/重复提问不会制造两条可分别确认的 pending → 不会重复记交易。
        recent = (
            s.query(PendingAction)
            .filter(PendingAction.user_id == user_id, PendingAction.tool_name == tool_name)
            .order_by(PendingAction.id.desc())
            .limit(30)
            .all()
        )
        for item in recent:
            if item.args != args:
                continue
            if item.status in ("pending", "executing"):
                if item.created_at >= now - timedelta(minutes=CONFIRM_TTL_MINUTES):
                    return {
                        "id": item.id, "preview": item.preview,
                        "reused": True, "status": item.status,
                    }
                if item.status == "pending":
                    item.status = "expired"
                    item.resolved_at = now
                    s.commit()
                continue
            if item.status == "executed":
                return {
                    "id": item.id, "preview": item.preview,
                    "reused": True, "status": "executed", "result": item.result,
                }

        row = PendingAction(
            user_id=user_id,
            conversation_id=conversation_id,
            message_id=message_id,
            tool_name=tool_name,
            args=args,
            preview=build_preview(tool_name, args),
        )
        s.add(row)
        # 顺手清掉一周前已了结的动作：确认状态本身没有长期留存价值
        s.query(PendingAction).filter(
            PendingAction.resolved_at.isnot(None),
            PendingAction.resolved_at < now - timedelta(days=7),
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
            coro = func(**args)
        else:
            coro = asyncio.to_thread(func, **args)
        result = await asyncio.wait_for(coro, timeout=EXECUTE_TIMEOUT)
    except asyncio.TimeoutError:
        return False, {"error": f"工具执行超时（超过 {EXECUTE_TIMEOUT:g} 秒）"}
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
            elif (
                row.status == "executing"
                # 动作最多可在 TTL 内被确认，所以「执行中」要等 TTL + 宽限才算陈旧，
                # 避免把刚确认、正在执行的正常请求误判成崩溃残留
                and row.created_at < now - timedelta(
                    minutes=CONFIRM_TTL_MINUTES + STALE_EXECUTING_MINUTES
                )
            ):
                # 进程在 pending→executing 后崩溃/被杀：卡住的行要能恢复，
                # 否则用户永远看到「执行中」且无法重试。
                row.status = "failed"
                row.result = {"error": "执行中断或超时，已标记失败；请重新发起该操作"}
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
