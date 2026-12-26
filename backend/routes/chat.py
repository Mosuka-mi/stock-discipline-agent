from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse
import asyncio
import json
import os
import sys
import time
import traceback
import uuid
from contextlib import suppress
from types import SimpleNamespace

import httpx

from auth import UserRef, current_user_id, get_current_user
from database import session
from models import Message
from services import actions, circuit, compress, history, quota
from services.chat_prompts import (
    MEMORY_CONTEXT_MESSAGES,
    SYSTEM_PROMPT,
    build_system_prompt,
    load_memories_text,
    load_recent_tool_notes as _load_recent_tool_notes,
)
from services.chat_router import (
    QuoteRoute, render_holdings_answer, render_quote_answer, route_holdings, route_quote,
)
from services.chat_store import (
    create_turn as _create_turn,
    get_owned_conversation as _get_owned_conversation,
    save_checkpoint_sync as _save_checkpoint_sync,
    save_message_outcome as _save_message_outcome,
    save_message_outcome_async as _save_message_outcome_async,
    save_tool_call as _save_tool_call,
)
from services.chat_tool_runtime import (
    EXTERNAL_TOOLS,
    chat_tool_schemas as _chat_tool_schemas_impl,
    compact_tool_result as _compact_tool_result_impl,
    is_infra_error as _is_infra_error,
    run_tool_call as _run_tool_call_impl,
    shrink_value as _shrink_value,
    tool_message_content as _tool_message_content_impl,
    trim_context_budget as _trim_context_budget_impl,
    with_user_policy as _with_user_policy,
)
from services.llm_config import chat_model, create_chat_client, is_llm_configured
from services.llm_usage import record_usage_async, usage_dict
from services.memory_query import last_user_messages
from services.tool_fingerprint import tool_fingerprint as _tool_fingerprint

router = APIRouter()

# P3 稳定性：显式超时与重试，可用环境变量覆盖
LLM_CONNECT_TIMEOUT = float(os.getenv("LLM_CONNECT_TIMEOUT", "10"))
LLM_READ_TIMEOUT = float(os.getenv("LLM_READ_TIMEOUT", "90"))
TOOL_TIMEOUT = float(os.getenv("TOOL_TIMEOUT", "60"))
LLM_MAX_RETRIES = int(os.getenv("LLM_MAX_RETRIES", "2"))
# 行情直连：命中「单一标的 + 明确行情意图」时跳过双阶段，直接调 get_quote 出模板答案
QUOTE_FAST_PATH_ENABLED = os.getenv("CHAT_QUOTE_FAST_PATH", "1") == "1"
print(f"[chat] 超时配置: LLM connect={LLM_CONNECT_TIMEOUT:g}s read={LLM_READ_TIMEOUT:g}s "
      f"retries={LLM_MAX_RETRIES} tool={TOOL_TIMEOUT:g}s")
print(f"[chat] 行情直连: {'on' if QUOTE_FAST_PATH_ENABLED else 'off'}")

_llm_timeout = httpx.Timeout(
    LLM_READ_TIMEOUT, connect=LLM_CONNECT_TIMEOUT, write=30.0, pool=10.0
)
client = create_chat_client(timeout=_llm_timeout, max_retries=LLM_MAX_RETRIES)


def _get_llm_client():
    global client
    if client is None:
        client = create_chat_client(timeout=_llm_timeout, max_retries=LLM_MAX_RETRIES)
    return client


MODEL = chat_model()
MAX_TOOL_ROUNDS = 5      # 工具调用循环上限，防止死循环
CHECKPOINT_CHARS = 100   # 边流边存窗口：每攒够 100 字符落一次库

# 请求预算与保护：防止一次请求吃光配额/长时间无响应流被代理切断
MAX_INPUT_CHARS = int(os.getenv("MAX_INPUT_CHARS", "8000"))
MODEL_TOOL_MAX_TOKENS = int(os.getenv("MODEL_TOOL_MAX_TOKENS", "800"))
MODEL_MAX_TOKENS = int(os.getenv("MODEL_MAX_TOKENS", "3000"))
MAX_TOOL_CALLS_PER_ROUND = int(os.getenv("MAX_TOOL_CALLS_PER_ROUND", "6"))
MAX_TOOL_RESULT_CHARS = int(os.getenv("MAX_TOOL_RESULT_CHARS", "6000"))
MAX_CONTEXT_CHARS = int(os.getenv("MAX_CONTEXT_CHARS", "24000"))
REQUEST_DEADLINE_SECONDS = float(os.getenv("REQUEST_DEADLINE_SECONDS", "180"))
STREAM_GRACE_SECONDS = float(os.getenv("STREAM_GRACE_SECONDS", "30"))
TOOL_HEARTBEAT_SECONDS = float(os.getenv("TOOL_HEARTBEAT_SECONDS", "10"))
HIDE_SCORING_PREVIEW = os.getenv("CHAT_HIDE_SCORING_PREVIEW", "1") == "1"


def _sse(event: dict) -> str:
    """把一条事件序列化成 SSE 帧：data: {json}\\n\\n"""
    return f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"


# 以下薄包装保留模块级配置读取，确保单测对 routes.chat.* 的 monkeypatch 继续生效
def _chat_tool_schemas() -> list:
    return _chat_tool_schemas_impl(hide_scoring_preview=HIDE_SCORING_PREVIEW)


def _compact_tool_result(result, tool_name: str | None = None) -> object:
    return _compact_tool_result_impl(result, tool_name, max_chars=MAX_TOOL_RESULT_CHARS)


def _tool_message_content(tool_name: str, result) -> str:
    return _tool_message_content_impl(tool_name, result, max_chars=MAX_TOOL_RESULT_CHARS)


def _trim_context_budget(messages: list) -> None:
    _trim_context_budget_impl(messages, max_context_chars=MAX_CONTEXT_CHARS)


async def _run_tool_call(call):
    return await _run_tool_call_impl(call, tool_timeout=TOOL_TIMEOUT, circuit_mod=circuit)


async def _quote_fast_gen(
    route: QuoteRoute,
    *,
    user: UserRef,
    conversation_id,
    placeholder_id,
    request_started: float,
    request_id: str | None = None,
):
    """行情直连：执行 get_quote → 模板回答，不经过任何 LLM。

    SSE 事件、工具台账、消息终态与双阶段路径保持一致，前端无需区分。
    """
    uid_token = current_user_id.set(user.id)
    acc = ""
    first_token_ms = None
    error_note = None
    try:
        call_args = {"code": route.code}
        if route.date:
            call_args["date"] = route.date
        call = SimpleNamespace(
            function=SimpleNamespace(
                name="get_quote",
                arguments=json.dumps(call_args, ensure_ascii=False),
            )
        )
        result, tool_status, latency_ms, args = await _run_tool_call(call)
        await asyncio.to_thread(
            _save_tool_call,
            conversation_id, placeholder_id, "get_quote",
            args, result, tool_status, latency_ms, request_id=request_id,
        )
        yield _sse({
            "type": "tool",
            "tool_name": "get_quote",
            "status": tool_status,
            "latency_ms": latency_ms,
            "args": args,
            "result": result,
        })

        acc = render_quote_answer(route, result)
        first_token_ms = int((time.perf_counter() - request_started) * 1000)
        await record_usage_async(
            phase="fast_path", route="quote_direct", model="deterministic",
            user_id=user.id, conversation_id=conversation_id,
            message_id=placeholder_id, request_id=request_id,
            latency_ms=int((time.perf_counter() - request_started) * 1000),
        )
        yield _sse({"type": "delta", "content": acc})
        yield _sse({
            "type": "usage",
            "prompt_tokens": None,
            "completion_tokens": None,
            "total_tokens": None,
            "latency_ms": int((time.perf_counter() - request_started) * 1000),
            "first_token_ms": first_token_ms,
            "route": "quote_direct",
        })
        yield _sse({"type": "done", "status": "completed"})
    except Exception as e:
        traceback.print_exc()
        print(f"[chat] 行情直连失败: {type(e).__name__}: {e}", flush=True)
        error_note = "行情查询失败，请稍后重试。"
        if acc:
            acc += f"\n\n[生成中断：{error_note}]"
            tail = f"\n\n[生成中断：{error_note}]"
        else:
            acc = error_note
            tail = error_note
        yield _sse({"type": "delta", "content": tail})
        yield _sse({"type": "done", "status": "failed"})
    finally:
        current_user_id.reset(uid_token)
        if placeholder_id:
            exc = sys.exc_info()[1]
            if exc is None:
                outcome = "failed" if error_note else "completed"
            elif isinstance(exc, (asyncio.CancelledError, GeneratorExit)):
                outcome = "interrupted"
            else:
                outcome = "failed"
            try:
                await _save_message_outcome_async(
                    placeholder_id, acc, outcome, request_started, first_token_ms
                )
            except Exception as exc:
                print(f"[chat] 行情直连终态落库失败: {exc}")


async def _holdings_fast_gen(
    *,
    user: UserRef,
    conversation_id,
    placeholder_id,
    request_started: float,
    request_id: str | None = None,
):
    """持仓列表确定性快路：直接读持仓表渲染模板，0 次 LLM。"""
    uid_token = current_user_id.set(user.id)
    acc = ""
    first_token_ms = None
    error_note = None
    try:
        from routes.holdings import query_holdings

        result = await asyncio.to_thread(query_holdings, "", user.id)
        tool_result = result if isinstance(result, dict) else {"holdings": result}
        await asyncio.to_thread(
            _save_tool_call, conversation_id, placeholder_id, "get_holdings",
            {}, tool_result, "success", 0, request_id=request_id,
        )
        yield _sse({
            "type": "tool", "tool_name": "get_holdings", "status": "success",
            "latency_ms": 0, "args": {}, "result": tool_result,
        })
        acc = render_holdings_answer(result)
        first_token_ms = int((time.perf_counter() - request_started) * 1000)
        await record_usage_async(
            phase="fast_path", route="holdings_direct", model="deterministic",
            user_id=user.id, conversation_id=conversation_id,
            message_id=placeholder_id, request_id=request_id,
            latency_ms=first_token_ms,
        )
        yield _sse({"type": "delta", "content": acc})
        yield _sse({
            "type": "usage", "prompt_tokens": None, "completion_tokens": None,
            "total_tokens": None, "latency_ms": first_token_ms,
            "first_token_ms": first_token_ms, "route": "holdings_direct",
        })
        yield _sse({"type": "done", "status": "completed"})
    except Exception as e:
        traceback.print_exc()
        print(f"[chat] 持仓直连失败: {type(e).__name__}: {e}", flush=True)
        error_note = "持仓查询失败，请稍后重试。"
        tail = f"\n\n[生成中断：{error_note}]" if acc else error_note
        acc += tail
        yield _sse({"type": "delta", "content": tail})
        yield _sse({"type": "done", "status": "failed"})
    finally:
        current_user_id.reset(uid_token)
        if placeholder_id:
            exc = sys.exc_info()[1]
            if exc is None:
                outcome = "failed" if error_note else "completed"
            elif isinstance(exc, (asyncio.CancelledError, GeneratorExit)):
                outcome = "interrupted"
            else:
                outcome = "failed"
            try:
                await _save_message_outcome_async(
                    placeholder_id, acc, outcome, request_started, first_token_ms
                )
            except Exception as exc2:
                print(f"[chat] 持仓直连终态落库失败: {exc2}")


@router.post("/chat")
async def chat(payload: dict, user: UserRef = Depends(get_current_user)):
    conversation_id = payload.get("conversation_id")
    # 所有聊天必须落在会话内：没有会话就不落 llm_calls/tool_calls，配额与成本统计会被绕过
    if not conversation_id:
        raise HTTPException(status_code=400, detail="缺少 conversation_id，请先创建会话")
    # P4：会话归属校验，防止拿别人的会话 id 读写消息（DB 丢线程池）
    owned = await asyncio.to_thread(_get_owned_conversation, conversation_id, user.id)
    if not owned:
        raise HTTPException(status_code=404, detail="会话不存在")
    # 本轮问题：新版前端只发 content；兼容只发 messages 的旧客户端（历史一律不采用客户端列表）
    user_text = history.current_question(payload)
    if not (user_text or "").strip():
        raise HTTPException(status_code=400, detail="消息内容为空")
    if len(user_text) > MAX_INPUT_CHARS:
        raise HTTPException(
            status_code=400,
            detail=f"消息过长（{len(user_text)} 字），请压缩到 {MAX_INPUT_CHARS} 字以内",
        )
    deep_think = bool(payload.get("deepThink"))
    request_id = uuid.uuid4().hex[:16]
    request_started = time.perf_counter()
    # 日配额前置：以前排在摘要调用之后，超配额也会先白付一次摘要的钱
    quota_note = await asyncio.to_thread(quota.check, user.id)
    if quota_note:
        async def quota_gen():
            yield _sse({"type": "delta", "content": quota_note})
            yield _sse({
                "type": "usage",
                "prompt_tokens": None, "completion_tokens": None, "total_tokens": None,
                "latency_ms": int((time.perf_counter() - request_started) * 1000),
                "first_token_ms": 0,
            })
            yield _sse({"type": "done", "status": "completed"})
        return StreamingResponse(
            quota_gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    client_msg_id = payload.get("client_msg_id")   # 幂等键：客户端生成、随一次发送固定
    is_retry = payload.get("retry", False)         # 重试语义：同键已落库时重新生成答复，而不是回 409
    placeholder_id = None
    user_msg_id = None       # 本轮用户消息的 id：历史视图取"它之前"的部分
    retry_origin_id = None   # 重试时原用户消息的 id（用它替代 user_msg_id）
    turn = await asyncio.to_thread(
        _create_turn, conversation_id, user_text, client_msg_id, is_retry, user.id
    )
    if turn["kind"] == "duplicate":
        return JSONResponse(
            status_code=409,
            content={"ok": False, "duplicate": True, "message_id": turn["message_id"]},
        )
    user_text = turn["user_text"]
    user_msg_id = turn.get("user_msg_id")
    retry_origin_id = turn.get("retry_origin_id")
    placeholder_id = turn.get("placeholder_id")

    # 行情直连：命中规则时跳过历史/摘要/记忆注入/双阶段 LLM，直接调 get_quote 出模板答案。
    # 放在消息占位之后，幂等/重试/会话归属逻辑与双阶段路径完全共用。
    if QUOTE_FAST_PATH_ENABLED:
        try:
            quote_route = route_quote(user_text, deep_think=deep_think)
        except Exception as e:
            # 路由是增强项：任何异常都回退双阶段，不能让行情直连拖垮整个聊天
            print(f"[route] 行情直连路由失败，回退双阶段: {type(e).__name__}: {e}")
            quote_route = None
        if quote_route is not None:
            print(
                f"[route] quote_direct code={quote_route.code} "
                f"date={quote_route.date or 'latest'} source={quote_route.source}"
            )
            return StreamingResponse(
                _quote_fast_gen(
                    quote_route,
                    user=user,
                    conversation_id=conversation_id,
                    placeholder_id=placeholder_id,
                    request_started=request_started,
                    request_id=request_id,
                ),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )
        if not deep_think:
            try:
                holdings_hit = route_holdings(user_text)
            except Exception as e:
                print(f"[route] 持仓直连路由失败，回退双阶段: {type(e).__name__}: {e}")
                holdings_hit = False
            if holdings_hit:
                print("[route] holdings_direct")
                return StreamingResponse(
                    _holdings_fast_gen(
                        user=user,
                        conversation_id=conversation_id,
                        placeholder_id=placeholder_id,
                        request_started=request_started,
                        request_id=request_id,
                    ),
                    media_type="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
                )

    # Zero-LLM 模式：未配置模型 API Key 时，纯确定性直连快路（行情/持仓）照常工作，
    # 需要模型的自由对话返回清晰提示并标 failed（不污染后续历史）。
    llm_client = _get_llm_client()
    if llm_client is None or not is_llm_configured():
        guide = (
            "当前运行在 **Zero-LLM 模式**（未配置 `LLM_API_KEY` / `OPENAI_API_KEY`）。\n\n"
            "你无需模型 Key 即可直接体验以下核心功能：\n"
            "- **盘前预检**（`/preflight`）：拖动仓位滑块实时反事实推演纪律分数\n"
            "- **交割单导入与体检**（`/import`）：上传券商 CSV 或使用仓库内 `examples/sample_trades.csv`\n"
            "- **交易流水、复盘卡与审计链**（`/trades`、`/review`）\n"
            "- **零模型直连查询**：在对话框直接问单只股票行情（如“查一下 600519 行情”）或“查看我的持仓”\n\n"
            "如需启用完整 Agent 对话与多股并行研究，请在环境变量中配置任意 OpenAI 兼容的 "
            "`LLM_API_KEY`、`LLM_BASE_URL` 和 `LLM_MODEL` 后重启后端。"
        )

        async def _zero_llm_gen():
            if conversation_id and placeholder_id:
                with session() as s:
                    m = s.get(Message, placeholder_id)
                    if m:
                        m.content = guide
                        m.status = "failed"
                        m.latency_ms = int((time.perf_counter() - request_started) * 1000)
                        s.commit()
            yield _sse({"type": "delta", "content": guide})
            yield _sse({"type": "done", "status": "failed"})

        return StreamingResponse(
            _zero_llm_gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # 视图组装：历史一律从库里重建（失败/中断的答复在一处过滤）→ 滚动压缩只动喂模型的视图。
    # 本轮问题不进 db_history，最后显式追加——两种路径下它都是"游标之外"的最后一条。
    db_history = await asyncio.to_thread(
        history.load_visible, conversation_id, retry_origin_id or user_msg_id
    )
    view, summary_stats = await compress.maybe_compress(conversation_id, db_history)
    # 摘要调用的成本也进台账（phase=summary）：配额与 token 统计不再漏掉它
    for st in summary_stats:
        usage_obj = st.get("usage")
        if conversation_id and placeholder_id:
            try:
                await record_usage_async(
                    phase="summary", route="agent", model=MODEL,
                    user_id=user.id, conversation_id=conversation_id,
                    message_id=placeholder_id, request_id=request_id,
                    usage=usage_obj, latency_ms=st.get("latency_ms"),
                )
            except Exception as e:
                print(f"[usage] 摘要调用记录落库失败: {e}")
    summary_context = None
    if view and isinstance(view[0], dict) and view[0].get("role") == "system":
        summary_context = view[0].get("content") or None
    # 一处注入同时覆盖"工具判断"与"最终回答"两个阶段
    uid_token = current_user_id.set(user.id)
    try:
        system_text = await build_system_prompt(
            user_text, user.id, last_user_messages(view, MEMORY_CONTEXT_MESSAGES),
            summary_context=summary_context,
        )
    finally:
        current_user_id.reset(uid_token)
    recent_tool_notes = await asyncio.to_thread(
        _load_recent_tool_notes, conversation_id, retry_origin_id or user_msg_id, 2
    )
    if recent_tool_notes:
        system_text += (
            "\n## 最近对话中的工具结果摘要（仅作事实参考，可能不是本轮最新数据）\n"
            + "\n".join(recent_tool_notes)
        )
    if deep_think:
        system_text += (
            "\n## 深度思考模式\n用户开启了深度思考：请先调用必要工具核对事实，"
            "再分点给出结论、依据、风险与数据缺口；不要编造未查到的数字。"
        )
    messages = [{"role": "system", "content": system_text}, *view, {"role": "user", "content": user_text}]

    async def gen():
        # 工具层拿不到 request：把当前用户放进 contextvar，供 get_holdings/remember 等使用
        uid_token = current_user_id.set(user.id)
        acc = ''
        last_ckpt_len = 0
        first_token_ms = None                   # 整个请求的首字延迟
        error_note = None                       # 异常兜底提示（用于终态判定）
        fallback_note = None                    # 走了兜底文案（本轮没有有效回答）→ 终态也算 failed
        # 成本累计：摘要调用（压缩时已记）+ 多轮工具判断 + 最终回答
        usage_totals = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        usage_seen = bool(summary_stats)
        for st in summary_stats:
            u = st.get("usage")
            if u:
                for key in usage_totals:
                    val = getattr(u, key, None)
                    if val:
                        usage_totals[key] += val

        async def record_llm_call(phase, usage, latency_ms, ttft_ms=None):
            """记录一次 LLM 调用的成本明细；埋点失败只打日志，不影响回答。"""
            nonlocal usage_seen
            ud = usage_dict(usage)
            pt, ct, tt = ud["prompt_tokens"], ud["completion_tokens"], ud["total_tokens"]
            if usage is not None:
                for key, val in (("prompt_tokens", pt), ("completion_tokens", ct), ("total_tokens", tt)):
                    if val:
                        usage_totals[key] += val
                usage_seen = True
            if conversation_id and placeholder_id:
                try:
                    await record_usage_async(
                        phase=phase, route="agent", model=MODEL,
                        user_id=user.id, conversation_id=conversation_id,
                        message_id=placeholder_id, request_id=request_id,
                        usage=usage, latency_ms=latency_ms, first_token_ms=ttft_ms,
                    )
                except Exception as e:
                    print(f"[usage] LLM 调用记录落库失败: {e}")

        try:
            rounds = 0
            max_rounds = MAX_TOOL_ROUNDS + 3 if deep_think else MAX_TOOL_ROUNDS
            deadline = request_started + REQUEST_DEADLINE_SECONDS
            # 指纹去重：同一 (工具名, 原始参数) 只真实执行一次。
            # 必须是请求级局部变量——放全局会跨用户串号。
            call_seen: dict[str, int] = {}
            call_results: dict[str, dict] = {}
            force_finish = False
            # 外层循环：阶段二可能"空手而归"——模型在流式阶段仍想调工具，
            # 此时 delta.content 全程为空。回到阶段一重新决策，而不是把空回答落库。
            while True:
                # —— 阶段一：工具循环，直到模型给出不带 tool_calls 的决策 ——
                while True:
                    rounds += 1
                    if rounds > max_rounds:
                        break
                    if time.perf_counter() >= deadline:
                        print(f"[chat] 请求超过总时限 {REQUEST_DEADLINE_SECONDS:g}s，提前结束工具循环")
                        break
                    force_finish = False   # 每轮重置：只有本轮检测到连续重复才提前收尾
                    _trim_context_budget(messages)
                    llm_started = time.perf_counter()
                    llm_task = asyncio.create_task(llm_client.chat.completions.create(
                        model=MODEL,
                        messages=messages,
                        tools=_chat_tool_schemas(),
                        stream=False,  # 工具判断阶段非流式，方便拿到完整 tool_calls
                        max_tokens=MODEL_TOOL_MAX_TOKENS,
                    ))
                    while not llm_task.done():
                        remaining = deadline - time.perf_counter()
                        if remaining <= 0:
                            llm_task.cancel()
                            with suppress(BaseException):
                                await llm_task
                            raise asyncio.TimeoutError("request deadline exceeded before tool call")
                        done, _ = await asyncio.wait(
                            {llm_task}, timeout=min(TOOL_HEARTBEAT_SECONDS, remaining)
                        )
                        if llm_task in done:
                            break
                        yield _sse({"type": "ping", "stage": "llm_tool"})
                    resp = await llm_task
                    await record_llm_call(
                        "tool",
                        getattr(resp, "usage", None),
                        int((time.perf_counter() - llm_started) * 1000),
                    )
                    msg = resp.choices[0].message

                    if not msg.tool_calls:
                        break  # 模型直接说话 → 退出工具循环，进入最终回答

                    messages.append(msg)  # 把模型"点名"整个记进历史
                    # 先把本轮所有「首次」调用并发跑完：模型一次返回多个 tool_calls 时
                    # 耗时从 sum 变成 max。同一轮内重复的指纹只执行一次。
                    fresh_calls: dict[str, object] = {}
                    for idx_call, call in enumerate(msg.tool_calls):
                        # 单轮工具调用数量上限：多出来的直接返回错误消息，防止模型一次塞几十个调用
                        if idx_call >= MAX_TOOL_CALLS_PER_ROUND:
                            continue
                        # 写操作不进并发批次：它们只登记待确认，等用户在界面上点头
                        if call.function.name in actions.WRITE_TOOLS:
                            continue
                        fp0 = _tool_fingerprint(call.function.name, call.function.arguments)
                        if call_seen.get(fp0, 0) == 0 and fp0 not in fresh_calls:
                            fresh_calls[fp0] = call
                    ran_map: dict[str, tuple] = {}
                    if fresh_calls:
                        batch_task = asyncio.gather(*[_run_tool_call(c) for c in fresh_calls.values()])
                        timed_out = False
                        while not batch_task.done():
                            remaining = deadline - time.perf_counter()
                            if remaining <= 0:
                                batch_task.cancel()
                                with suppress(BaseException):
                                    await batch_task
                                timed_out = True
                                break
                            done, _ = await asyncio.wait(
                                {batch_task}, timeout=min(TOOL_HEARTBEAT_SECONDS, remaining)
                            )
                            if batch_task in done:
                                break
                            yield _sse({"type": "ping", "stage": "tool"})
                        if timed_out:
                            batch = [
                                ({"error": "请求超过总时限，工具未完成", "timeout": True}, "failed", 0, {})
                                for _ in fresh_calls
                            ]
                        else:
                            batch = await batch_task
                        for fp0, outcome in zip(fresh_calls.keys(), batch):
                            ran_map[fp0] = outcome

                    for idx_call, call in enumerate(msg.tool_calls):
                        fn = call.function
                        if idx_call >= MAX_TOOL_CALLS_PER_ROUND:
                            messages.append({
                                "role": "tool",
                                "tool_call_id": call.id,
                                "content": json.dumps({
                                    "error": f"单轮工具调用超过上限 {MAX_TOOL_CALLS_PER_ROUND}，本轮未执行",
                                    "note": "请基于已有结果作答，或减少工具调用",
                                }, ensure_ascii=False),
                            })
                            continue
                        fp = _tool_fingerprint(fn.name, fn.arguments)
                        call_seen[fp] = call_seen.get(fp, 0) + 1
                        repeat = call_seen[fp]

                        # —— 重复调用：不真实执行，复用首次结果；第 3 次强制收尾 ——
                        if repeat >= 2:
                            cached_result = {
                                "cached": True,
                                "repeat_times": repeat,
                                "note": "该调用已执行过，请直接基于已有结果作答，不要重复调用。",
                                "data": call_results.get(fp, {"error": "首次调用未产生结果"}),
                            }
                            if conversation_id and placeholder_id:
                                await asyncio.to_thread(
                                    _save_tool_call, conversation_id, placeholder_id,
                                    fn.name, {"_cached": True}, cached_result, "success", 0,
                                    request_id=request_id,
                                )
                            # 每个 tool_call_id 都必须有对应的 tool 响应，否则下一轮请求会 400
                            messages.append({
                                "role": "tool",
                                "tool_call_id": call.id,
                                "content": _tool_message_content(fn.name, cached_result),
                            })
                            yield _sse({
                                "type": "tool",
                                "tool_name": fn.name,
                                "status": "success",
                                "latency_ms": 0,
                                "args": {"_cached": True},
                                "result": cached_result,
                            })
                            if repeat >= 3:
                                force_finish = True
                            print(f"[tool] 重复调用已复用: {fn.name} x{repeat}")
                            continue

                        args = {}
                        result = None
                        status = "success"
                        latency = 0
                        confirmation = None

                        if fn.name in actions.WRITE_TOOLS:
                            # 写操作只登记提案，不在这里执行：真正的落库要等用户点确认
                            try:
                                args = json.loads(fn.arguments or "{}")
                            except Exception as e:
                                result = {"error": f"参数不是合法 JSON: {e}"}
                                status = "failed"
                            if result is None and not isinstance(args, dict):
                                result = {"error": "工具参数必须是 JSON 对象"}
                                status = "failed"
                            if result is None:
                                invalid = actions.validate_proposal(fn.name, args)
                                if invalid:
                                    result = {"error": f"参数不合法：{invalid}"}
                                    status = "failed"
                            if result is None:
                                pending = await asyncio.to_thread(
                                    actions.create_pending,
                                    user_id=user.id,
                                    conversation_id=conversation_id,
                                    message_id=placeholder_id,
                                    tool_name=fn.name,
                                    args=args,
                                    client_msg_id=client_msg_id,
                                )
                                if pending.get("status") == "executed":
                                    result = {
                                        "status": "already_executed",
                                        "pending_action_id": pending["id"],
                                        "result": pending.get("result"),
                                        "note": "相同操作此前已确认执行，无需重复确认。",
                                    }
                                else:
                                    result = {
                                        "status": "pending_confirmation",
                                        "pending_action_id": pending["id"],
                                        "preview": pending["preview"],
                                        "reused": bool(pending.get("reused")),
                                        "note": "操作尚未执行。必须请用户在下方点击确认，不要声称已完成。",
                                    }
                                    confirmation = {
                                        "type": "confirmation",
                                        "pending_action_id": pending["id"],
                                        "tool_name": fn.name,
                                        "args": args,
                                        "preview": pending["preview"],
                                    }
                        else:
                            # 本轮首次调用已在 gather 阶段执行完，这里只按原顺序取结果
                            executed = ran_map.pop(fp, None)
                            if executed is None:
                                result = {"error": "内部错误：工具未被执行"}
                                status = "failed"
                            else:
                                result, status, latency, args = executed
                        # 供重复调用复用：没有这一行，第 2 次调用只能拿到"首次未产生结果"
                        call_results[fp] = result

                        # 埋点失败不能影响主流程
                        if conversation_id and placeholder_id:
                            await asyncio.to_thread(
                                _save_tool_call, conversation_id, placeholder_id,
                                fn.name, args, result, status, latency,
                                request_id=request_id,
                            )

                        messages.append({
                            "role": "tool",
                            "tool_call_id": call.id,          # 必须对齐 call.id
                            "content": _tool_message_content(fn.name, result),
                        })

                        # 工具事件结构化推给前端（只用于展示，不参与模型上下文）
                        yield _sse({
                            "type": "tool",
                            "tool_name": fn.name,
                            "status": status,
                            "latency_ms": latency,
                            "args": args,
                            "result": result,
                        })

                        # 写操作额外推一条确认事件：前端据此渲染「确认 / 取消」
                        if confirmation:
                            yield _sse(confirmation)

                    # 第三次重复调用：模型已陷入循环，直接进入回答阶段
                    if force_finish:
                        print("[tool] 连续重复调用，提前结束工具循环")
                        break

                # —— 阶段二：带上工具结果，再次流式调用，逐字 yield 给前端 ——
                # tool_choice="none"：这一阶段只负责输出文本。否则模型可能再次返回
                # tool_calls（拿到持仓后又想查行情），而流式分支只读 content → 空回答
                _trim_context_budget(messages)
                stream = await llm_client.chat.completions.create(
                    model=MODEL,
                    messages=messages,
                    tools=_chat_tool_schemas(),
                    tool_choice="none",
                    stream=True,
                    stream_options={"include_usage": True},  # 让最后一个 chunk 带上 token 用量
                    max_tokens=MODEL_MAX_TOKENS,
                )
                stream_started = time.perf_counter()
                stream_usage = None
                answer_ttft = None   # 阶段二首字延迟（不含工具阶段）
                async for chunk in stream:
                    if time.perf_counter() > deadline + STREAM_GRACE_SECONDS:
                        raise asyncio.TimeoutError("request deadline exceeded during streaming")
                    # usage 通常出现在 choices 为空的最后一个 chunk，必须先取再跳过
                    if chunk.usage:
                        stream_usage = chunk.usage
                    if not chunk.choices:
                        continue
                    delta = chunk.choices[0].delta.content
                    if delta:
                        if answer_ttft is None:
                            answer_ttft = int((time.perf_counter() - stream_started) * 1000)
                        if first_token_ms is None:
                            first_token_ms = int((time.perf_counter() - request_started) * 1000)
                        acc += delta
                        if placeholder_id and len(acc) - last_ckpt_len >= CHECKPOINT_CHARS:
                            last_ckpt_len = len(acc)
                            try:
                                await asyncio.to_thread(_save_checkpoint_sync, placeholder_id, acc)
                            except Exception as e:
                                print(f"[chat] checkpoint 落库失败: {e}")
                        yield _sse({"type": "delta", "content": delta})

                await record_llm_call(
                    "answer",
                    stream_usage,
                    int((time.perf_counter() - stream_started) * 1000),
                    answer_ttft,
                )

                if acc.strip():
                    break          # 有文本：本轮正常结束
                if rounds > max_rounds:
                    break          # 工具轮次已耗尽，不再回退，走兜底文案
                print("[chat] 阶段二无文本输出（模型可能仍想调工具），回退阶段一重新决策")

            if not acc.strip():
                # 兜底：宁可明确告知失败，也不要给前端推一个空气泡。
                # 终态标 failed：前端据此显示重试按钮，也不会把这段话当正常回答喂回历史
                acc = "抱歉，这一轮没有生成有效回答，请重试一次。"
                fallback_note = True
                yield _sse({"type": "delta", "content": acc})

            # 成本与延迟事件：前端在消息底部展示；刷新后由历史接口回放
            yield _sse({
                "type": "usage",
                "prompt_tokens": usage_totals["prompt_tokens"] if usage_seen else None,
                "completion_tokens": usage_totals["completion_tokens"] if usage_seen else None,
                "total_tokens": usage_totals["total_tokens"] if usage_seen else None,
                "latency_ms": int((time.perf_counter() - request_started) * 1000),
                "first_token_ms": first_token_ms,
            })
            # 终态事件：让前端拿到与服务端落库一致的状态（completed/failed），不靠猜
            yield _sse({"type": "done", "status": "failed" if fallback_note else "completed"})
        except Exception as e:
            # 上游超时/断连：不把异常直接抛给前端（会表现为流突然断掉），
            # 改推一条可见提示，终态记为 failed
            name = type(e).__name__
            traceback.print_exc()
            print(f"[chat] 生成失败: {name}: {e}", flush=True)
            if "Timeout" in name:
                error_note = "模型响应超时，请稍后重试。"
            elif "Connection" in name:
                error_note = "模型服务连接失败，请检查网络后重试。"
            else:
                error_note = f"模型服务暂时不可用（{name}），请稍后重试。"
            tail = error_note if not acc.strip() else f"\n\n[生成中断：{error_note}]"
            acc += tail
            yield _sse({"type": "delta", "content": tail})
            yield _sse({"type": "done", "status": "failed"})
        finally:
            current_user_id.reset(uid_token)
            # 按结局写终态：无异常→completed；取消/断连→interrupted；其他异常/兜底文案→failed
            if placeholder_id:
                exc = sys.exc_info()[1]
                if exc is None:
                    outcome = "failed" if (error_note or fallback_note) else "completed"
                elif isinstance(exc, (asyncio.CancelledError, GeneratorExit)):
                    outcome = "interrupted"   # 客户端中途断开
                else:
                    outcome = "failed"        # 上游API炸了/其他错误
                try:
                    await _save_message_outcome_async(
                        placeholder_id, acc, outcome, request_started, first_token_ms
                    )
                except Exception as exc:
                    print(f"[chat] 终态落库失败: {exc}")


    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )