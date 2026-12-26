"""长期记忆冲突替换：新记忆与旧记忆互斥时，自动删掉旧的。

为什么需要：用户改主意（"只买蓝筹股" → "开始投入成长股"）后，如果两条都留着，
每轮召回的 top-5 会同时注入互斥的说法，模型提醒就会自相矛盾。

为什么用 LLM 判定而不是只看向量距离：
- 距离近只说明"相关"，不说明"互斥"。"偏好低波动"和"偏好高股息"可以共存；
- "只买蓝筹"和"只投成长"模板几乎一样，距离也很近，纯距离会误删。
所以向量只用来缩小候选集，是否互斥由模型判，且**不确定就保留**（fail-safe）。

删除发生在 remember 的确认事务里，与写入同提交；判定失败/超时/解析失败一律不删。
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time

CANDIDATE_K = 6              # 候选旧记忆条数
# 与召回阈值一致：实测相关 0.33~0.58、无关 0.65+，取 0.60 把"可能被同时召回"的都纳入候选
CANDIDATE_MAX_DIST = 0.60
MAX_SUPERSEDE = 3            # 一次最多替换几条，防止误删扩大
LLM_TIMEOUT = 20.0

SYSTEM = """你是长期记忆冲突判定器。判断【旧记忆】里哪些会被【新记忆】取代。

只标记「同一件事、新旧说法互斥、不能同时成立」的旧记忆。
示例：
- 旧「用户只买蓝筹股」 vs 新「用户开始投入成长股」→ 互相排斥，标记旧记忆。
- 旧「用户偏好低波动」 vs 新「用户偏好高股息」→ 可以同时成立，不标记。
- 旧「用户计划今年攒 50 万」 vs 新「用户计划明年买房」→ 不相关，不标记。

规则：
1. 不确定就保留（不标记）。
2. 最多标记 3 条。
3. 只输出 JSON，不要多余文字：{"supersede": [旧记忆编号...], "reason": "一句话"}"""

_client = None


def _get_client():
    global _client
    if _client is None:
        from services.llm_config import create_chat_client

        _client = create_chat_client()
    if _client is None:
        raise RuntimeError("LLM 未配置，跳过记忆冲突判定")
    return _client


def build_prompt(new_content: str, candidates: list[dict]) -> str:
    """把新记忆与候选旧记忆拼成判定输入。纯函数，可离线测。"""
    lines = [f"【新记忆】{new_content}", "【旧记忆】"]
    for c in candidates:
        lines.append(f"[{c['id']}]（{c.get('category') or 'other'}）{c['content']}")
    return "\n".join(lines)


def parse_supersede(text: str, valid_ids: set[int]) -> list[int]:
    """解析模型输出，只保留合法 id，去重并截断。任何异常返回空列表（不删）。"""
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE)
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        return []
    try:
        payload = json.loads(raw[start : end + 1])
    except json.JSONDecodeError:
        return []
    values = payload.get("supersede")
    if not isinstance(values, list):
        return []
    out: list[int] = []
    for value in values:
        try:
            item = int(value)
        except (TypeError, ValueError):
            continue
        if item in valid_ids and item not in out:
            out.append(item)
    return out[:MAX_SUPERSEDE]


def _candidates(user_id: int, vec: list[float]) -> list[dict]:
    """同用户、向量相近的旧记忆（只做候选，不判定）。"""
    from database import session
    from models import Memory

    with session() as s:
        dist = Memory.embedding.cosine_distance(vec)
        rows = (
            s.query(Memory, dist.label("dist"))
            .filter(
                Memory.user_id == user_id,
                Memory.archived_at.is_(None),
                # 复盘结论不参与冲突替换：新偏好不该「取代」一条交易教训
                Memory.category != "reflection",
                Memory.embedding.isnot(None),
                dist < CANDIDATE_MAX_DIST,
            )
            .order_by(dist)
            .limit(CANDIDATE_K)
            .all()
        )
        return [
            {
                "id": m.id,
                "content": m.content,
                "category": m.category,
                "dist": round(float(d), 4),
            }
            for m, d in rows
        ]


def _recent_candidates(user_id: int, category: str | None = None,
                       limit: int = 10) -> list[dict]:
    """向量不可用时的降级候选：同分类最近若干条（含没有向量的老记忆）。

    embedding 服务故障时，语义召回本来就退化为全量注入；此时用最近记忆做候选，
    仍能让"改主意"替换掉旧的矛盾说法。
    """
    from database import session
    from models import Memory

    with session() as s:
        q = s.query(Memory).filter(
            Memory.user_id == user_id,
            Memory.archived_at.is_(None),
        )
        if category:
            q = q.filter(Memory.category == category)
        else:
            # 无指定分类时也排除复盘结论，避免被当作普通事实替换掉
            q = q.filter(Memory.category != "reflection")
        rows = q.order_by(Memory.created_at.desc(), Memory.id.desc()).limit(limit).all()
        return [
            {"id": m.id, "content": m.content, "category": m.category, "dist": None}
            for m in rows
        ]


async def _ask_model(prompt: str, user_id: int | None = None) -> str:
    from services.llm_config import chat_model

    resolved_model = chat_model()
    started = time.perf_counter()
    resp = await asyncio.wait_for(
        _get_client().chat.completions.create(
            model=resolved_model,
            messages=[
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": prompt},
            ],
            temperature=0,
        ),
        timeout=LLM_TIMEOUT,
    )
    try:
        from services.llm_usage import record_usage_async

        await record_usage_async(
            phase="conflict", route="memory_conflict", model=resolved_model,
            user_id=user_id, usage=getattr(resp, "usage", None),
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
    except Exception as exc:
        print(f"[usage] 记录记忆冲突调用失败（忽略）: {exc}")
    return resp.choices[0].message.content or ""


async def find_superseded(user_id: int, content: str, vec: list[float] | None,
                          category: str | None = None) -> list[dict]:
    """返回应被新记忆替换的旧记忆。任何失败都返回空列表（保留旧记忆）。

    vec 可用时按向量取候选；不可用时降级为同分类最近记忆。
    """
    try:
        if vec is not None:
            candidates = await asyncio.to_thread(_candidates, user_id, vec)
        else:
            candidates = await asyncio.to_thread(_recent_candidates, user_id, category)
    except Exception as e:
        print(f"[memory] 冲突候选查询失败，保留旧记忆: {type(e).__name__}: {e}")
        return []
    if not candidates:
        return []
    try:
        text = await _ask_model(build_prompt(content, candidates), user_id=user_id)
    except Exception as e:
        print(f"[memory] 冲突判定失败，保留旧记忆: {type(e).__name__}: {e}")
        return []
    ids = set(parse_supersede(text, {c["id"] for c in candidates}))
    return [c for c in candidates if c["id"] in ids]