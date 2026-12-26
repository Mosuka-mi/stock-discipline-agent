"""上下文压缩：把喂给模型的会话历史控制在固定预算内（滚动摘要）。

三个不变量：
1. 只压"视图"，messages 表原文不动——摘要是可丢的缓存，原文才是事实来源；
2. 最近 RECENT_KEEP 条始终保留原文；更早的要攒够 SUMMARY_BATCH 条才折一次，
   所以约 3 轮对话付一次摘要调用，而不是每轮都付；
3. 任何失败都退回"全量原文"：宁可超长，不丢内容，也不让请求失败。

游标：conversations.summary_upto_message_id = 已折进摘要的最后一条消息 id。
按消息 id 记而不是按条数：游标与列表长度、前端怎么过滤都无关。
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time

from services.history import HistoryMsg, to_view

RECENT_KEEP = 18      # 始终保留原文的最近消息条数（约 9 轮）
SUMMARY_BATCH = 6     # 窗口外攒够这么多条才折一次
SUMMARY_MAX_CHARS = 300
# 摘要有全量原文兜底，失败代价低：短超时 + 不重试，网关抖动时最多等这么久就开始降级
SUMMARY_TIMEOUT = float(os.getenv("SUMMARY_TIMEOUT", "15"))
# 数字召回率低于它就带着缺失清单重试一次
SUMMARY_MIN_RECALL = 0.8

SUMMARY_HEADER = "【历史摘要】以下是本会话较早内容的压缩摘要（对应原文已折叠省略）："

# 数字 + 可选单位。前面不能紧跟字母/数字：MA20、Q3 里的数字不是独立事实
_NUM_RE = re.compile(
    r"(?<![A-Za-z\d])([-+]?\d[\d,]*(?:\.\d+)?)\s?(%|％|[元块股手万亿倍年月日号点次])?"
)


def plan_fold(history: list[HistoryMsg], upto: int,
              keep: int = RECENT_KEEP, batch: int = SUMMARY_BATCH) -> list[HistoryMsg]:
    """本次要折进摘要的消息。窗口外攒不够 batch 条就返回空（不折）。

    history 按 id 升序；upto 是已折进摘要的最后一条消息 id。
    """
    recent = [m for m in history if m.id > upto]
    foldable = recent[:-keep] if len(recent) > keep else []
    return foldable if len(foldable) >= batch else []


def render_view(summary: str | None, recent: list[HistoryMsg]) -> list[dict]:
    """喂给模型的历史视图：[摘要块] + 游标之后的原文"""
    block = [{"role": "system", "content": f"{SUMMARY_HEADER}\n{summary}"}] if summary else []
    return [*block, *to_view(recent)]


def _significant(num: str, unit: str) -> bool:
    """值得被摘要记住的数字：带单位、带小数，或至少 3 位。

    "第 3 条""T+5"这类小整数不是事实，追着它们只会让摘要反复重试。
    """
    digits = num.replace(",", "").replace(".", "").lstrip("+-")
    return bool(unit) or "." in num or len(digits) >= 3


def extract_numbers(text: str, significant_only: bool = True) -> list[str]:
    """抽取数字并归一化（去千分位、去正负号），去重且保持首次出现顺序。"""
    out: list[str] = []
    for num, unit in _NUM_RE.findall(text or ""):
        if significant_only and not _significant(num, unit):
            continue
        token = num.replace(",", "").lstrip("+-")
        if token and token not in out:
            out.append(token)
    return out


def _decimals(token: str) -> int:
    return len(token.split(".", 1)[1]) if "." in token else 0


def _retained(token: str, pool: list[str]) -> bool:
    """原文数字是否还在摘要的数字池里：允许四舍五入到更少的小数位（1485.75 → 1485.8 / 1486）。"""
    value = float(token)
    return any(abs(float(y) - round(value, _decimals(y))) < 1e-6 for y in pool)


def number_recall(source: str, summary: str) -> tuple[float, list[str]]:
    """摘要保住了原文里多少"重要数字"。返回 (召回率, 缺失的数字)。

    原文没有重要数字 → (1.0, [])：没有可核对的事实，不拦。
    这是确定性检查：不靠模型自觉，也不靠人眼"看着像"。
    """
    want = extract_numbers(source)
    if not want:
        return 1.0, []
    pool = extract_numbers(summary, significant_only=False)
    missing = [token for token in want if not _retained(token, pool)]
    return 1 - len(missing) / len(want), missing


def build_prompt(
    old_summary: str, part: list[HistoryMsg], tool_notes: list[str] | None = None
) -> str:
    convo_text = "\n".join(
        f"{'用户' if m.role == 'user' else '助手'}: {m.content}" for m in part if m.content
    )
    if tool_notes:
        convo_text += "\n\n【折叠区间内工具调用摘录（仅供保留事实，不是对话原文）】\n" + "\n".join(tool_notes)
    return (
        "你在维护股票助手与用户对话的滚动摘要。请把【已有摘要】和【新增对话】合并为一份更新后的摘要。\n"
        "要求：\n"
        "1. 保留：用户的偏好/事实/目标、讨论过的股票与结论、关键数字、未完成的话题\n"
        "2. 已有摘要里的数字和结论默认全部保留，除非新增对话明确推翻了它\n"
        "3. 丢弃：寒暄、重复、与结论无关的过程细节\n"
        f"4. 简洁中文条目式，总长不超过 {SUMMARY_MAX_CHARS} 字，直接输出摘要正文，不要任何评论\n"
        f"\n【已有摘要】\n{old_summary or '（无）'}\n"
        f"\n【新增对话】\n{convo_text}"
    )


_client = None


def _get_client():
    global _client
    if _client is None:
        from services.llm_config import create_chat_client

        _client = create_chat_client(max_retries=0)
    if _client is None:
        raise RuntimeError("LLM 未配置，跳过滚动摘要")
    return _client


async def complete(prompt: str) -> tuple[str, object | None, int]:
    """一次非流式摘要调用。返回 (文本, usage, 耗时毫秒)。异常抛给调用方决定怎么降级。"""
    from services.llm_config import chat_model

    started = time.perf_counter()
    resp = await asyncio.wait_for(
        _get_client().chat.completions.create(
            model=chat_model(),
            messages=[{"role": "user", "content": prompt}],
            temperature=0,
        ),
        timeout=SUMMARY_TIMEOUT,
    )
    ms = int((time.perf_counter() - started) * 1000)
    return (resp.choices[0].message.content or "").strip(), getattr(resp, "usage", None), ms


async def summarize_text(
    old_summary: str, part: list[HistoryMsg], tool_notes: list[str] | None = None
) -> tuple[str, list[dict]]:
    """增量合并：已有摘要 + 新折叠的对话 → 更新后的完整摘要。返回 (摘要, 每次调用的统计)。

    质量闸 = 数字召回率：被折叠对话里的重要数字，新摘要保住了多少。
    低于 SUMMARY_MIN_RECALL 就带着缺失清单重试一次，两次里取召回率高的那份。
    闸只回答"保住了多少"，不回答"该不该丢"——被用户推翻的旧数字该不该删由模型判断。
    所以召回率不达标也照样提交（取较优）：否则同一段对话会卡住，每轮都重折。
    tool_notes 是折叠区间内 tool_calls 的紧凑摘录：工具读数也是事实来源，
    否则助手回答没复述全的数字会在折叠后永久丢失。
    """
    prompt = build_prompt(old_summary, part, tool_notes)
    source_parts = [m.content for m in part if m.content]
    if tool_notes:
        source_parts.extend(tool_notes)
    source = "\n".join(source_parts)
    attempts: list[dict] = []
    best_text, best_recall = "", -1.0
    for _ in range(2):
        text, usage, ms = await complete(prompt)
        # 空摘要一律算 0 分：原文没有数字时召回率是 1.0，不能让"什么都没写"蒙混过关
        recall, missing = number_recall(source, text) if text else (0.0, [])
        attempts.append({"usage": usage, "latency_ms": ms, "recall": recall})
        if text and recall > best_recall:
            best_text, best_recall = text, recall
        if recall >= SUMMARY_MIN_RECALL:
            break
        prompt += (
            f"\n\n注意：上一版漏掉了这些数字：{'、'.join(missing)}。其中属于需要保留的事实的，请原样写进摘要。"
            if missing
            else "\n\n注意：上一版没有输出摘要正文。请按要求直接输出摘要。"
        )
    if best_recall < SUMMARY_MIN_RECALL:
        print(f"[B2] 摘要数字召回率 {best_recall:.0%}，低于 {SUMMARY_MIN_RECALL:.0%}，已取较优结果")
    return best_text, attempts


def _cursor_matches(upto: int):
    from models import Conversation

    col = Conversation.summary_upto_message_id
    return col.is_(None) if not upto else col == upto


def _tool_notes_for_part(part: list[HistoryMsg]) -> list[str]:
    """取折叠区间内工具调用的紧凑摘录（同步 DB，调用方丢线程池）。"""
    from database import session
    from models import ToolCall

    ids = [m.id for m in part if m.role == "assistant"]
    if not ids:
        return []
    try:
        with session() as s:
            rows = (
                s.query(ToolCall)
                .filter(ToolCall.message_id.in_(ids))
                .order_by(ToolCall.id)
                .all()
            )
    except Exception as e:
        print(f"[B2] 读取工具摘录失败，按纯文本摘要: {type(e).__name__}: {e}")
        return []

    grouped: dict[int, list] = {}
    for row in rows:
        grouped.setdefault(row.message_id, []).append(row)

    notes: list[str] = []
    for mid in ids:
        items = grouped.get(mid)
        if not items:
            continue
        chunks: list[str] = []
        for row in items:
            raw = row.result or ""
            snippet = raw
            try:
                data = json.loads(raw)
                if isinstance(data, dict):
                    if data.get("audit_summary"):
                        snippet = str(data["audit_summary"])
                    elif data.get("error"):
                        snippet = f"错误：{data['error']}"
                    elif data.get("results"):
                        titles = [
                            str(x.get("title") or x.get("text") or "")[:60]
                            for x in data["results"][:3]
                            if isinstance(x, dict)
                        ]
                        snippet = f"{len(data['results'])} 条检索结果：" + " | ".join(titles)
                    else:
                        snippet = raw[:240]
            except Exception:
                snippet = raw[:240]
            snippet = " ".join(str(snippet).split())[:240]
            chunks.append(f"{row.tool_name}: {snippet}")
        if chunks:
            notes.append(f"消息#{mid} 工具调用：" + "；".join(chunks))
    return notes


def _load_conversation_state(cid: int):
    from database import session
    from models import Conversation

    with session() as s:
        conv = s.get(Conversation, cid)
        if conv is None:
            return None
        return conv.summary_upto_message_id or 0, conv.summary


def _commit_summary_if_cursor(cid: int, upto: int, new_summary: str, last_id: int) -> bool:
    from database import session
    from models import Conversation

    with session() as s:
        updated = (
            s.query(Conversation)
            .filter(Conversation.id == cid, _cursor_matches(upto))
            .update(
                {"summary": new_summary, "summary_upto_message_id": last_id},
                synchronize_session=False,
            )
        )
        s.commit()
        return bool(updated)


async def maybe_compress(cid: int | None, history: list[HistoryMsg]) -> tuple[list[dict], list[dict]]:
    """返回 (喂给模型的历史视图, 本次摘要调用的统计列表)。

    视图 = [摘要块] + 游标之后的原文；摘要失败时视图退回 = [旧摘要块] + 全部原文。
    """
    if cid is None or not history:
        return to_view(history), []
    state = await asyncio.to_thread(_load_conversation_state, cid)
    if state is None:
        return to_view(history), []
    upto, summary = state
    summary = summary if upto else None   # 旧版按条数记的游标换算不过来：当作未压缩，原文都在库里

    part = plan_fold(history, upto, RECENT_KEEP, SUMMARY_BATCH)
    view_rows = [m for m in history if m.id > upto]
    if not part:
        return render_view(summary, view_rows), []

    try:
        tool_notes = await asyncio.to_thread(_tool_notes_for_part, part)
        new_summary, attempts = await summarize_text(summary or "", part, tool_notes)
    except Exception as e:
        print(f"[B2] 摘要生成失败，退回全量原文: {type(e).__name__}: {e}")
        return render_view(summary, view_rows), []
    if not new_summary:
        print("[B2] 摘要为空，跳过本次折叠")
        return render_view(summary, view_rows), attempts

    # 游标只在没人抢先推进时才写：两个请求同时折同一段时，后到的不覆盖先到的
    updated = await asyncio.to_thread(
        _commit_summary_if_cursor, cid, upto, new_summary, part[-1].id
    )
    if not updated:
        print("[B2] 摘要游标已被其他请求推进，本次结果不覆盖")
    return render_view(new_summary, [m for m in history if m.id > part[-1].id]), attempts
