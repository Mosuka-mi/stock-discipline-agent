"""上下文压缩保真度评测：压缩之后，模型还能不能答对早先的关键事实。

与 run_eval.py（端到端问答）不同，这里只测压缩本身：
- 用合成对话（事实集中在前段、必被折叠，后段是无关填充）；
- 按生产的折叠节奏（plan_fold）增量生成摘要；
- 压缩完成后，仅凭「摘要 + 最近窗口」回答事实问题，不调工具、不注入长期记忆；
- 三种模式同题对比：rolling（生产滚动重写）/ structured（固定字段）/ retrieval（滚动摘要 + 原文回查）。

判定：每个事实给若干组备选写法，每组至少命中一个才算答对（容忍四舍五入与措辞差异）。
注意：LLM 有随机性，单次结果是样本值；要下结论应 --repeat 多次取均值。

用法（在 backend 目录，需 .env 里的模型 key；不需要起后端、不写库）：
    python evals/run_compress_eval.py                 # 全部用例 × 三种模式
    python evals/run_compress_eval.py --mode rolling  # 只跑生产基线
    python evals/run_compress_eval.py --case holdings-discipline --repeat 3
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(BACKEND / ".env")

from services import compress as cp  # noqa: E402
from services.history import HistoryMsg  # noqa: E402

# 评测密集顺序调用容易触发上游 TPM 限流（429）：用带退避重试的客户端 + 调用间隔。
# 生产摘要客户端是 max_retries=0（短超时快速降级），评测这里反过来要"宁可慢也要跑完"。
import httpx  # noqa: E402
from openai import AsyncOpenAI  # noqa: E402

cp._client = AsyncOpenAI(
    api_key=os.getenv("Qwen_API_KEY"),
    base_url=os.getenv("Qwen_CHAT_BASE_URL"),
    max_retries=8,
    timeout=httpx.Timeout(180.0, connect=15.0),
)
cp.SUMMARY_TIMEOUT = 180.0
CALL_PACE_SECONDS = 1.5


async def _pace() -> None:
    await asyncio.sleep(CALL_PACE_SECONDS)

CASES_FILE = Path(__file__).parent / "compress_cases.json"
RESULTS_DIR = Path(__file__).parent / "results"
MODES = ("rolling", "structured", "retrieval")

QA_SYSTEM = (
    "你是股票分析助手。下面提供本会话的历史摘要和最近对话原文。"
    "请仅依据这些信息回答用户问题，简短直接，先给结论。"
    "信息里没有的，直接说不知道，绝不编造数字。"
)

STRUCTURED_PROMPT = (
    "你在维护股票助手对话的结构化摘要。把【已有摘要】和【新增对话】合并，"
    "按以下四个固定字段输出，每行一个字段，字段内多条用分号分隔：\n"
    "持仓与成本：\n偏好与纪律：\n关注与结论：\n计划与待办：\n"
    "要求：\n"
    "1. 保留所有关键数字、日期、股票代码、价格、比例\n"
    "2. 已有摘要里的数字和结论默认全部保留，除非新增对话明确推翻\n"
    "3. 丢弃寒暄与无关过程细节\n"
    f"4. 总长不超过 {cp.SUMMARY_MAX_CHARS} 字，直接输出四个字段，不要任何评论\n"
)


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", (text or "").replace("％", "%")).lower()


def fact_hit(answer: str, accept: list[list[str]]) -> bool:
    a = _norm(answer)
    return all(any(_norm(alt) in a for alt in group) for group in accept)


def build_history(turns: list[dict]) -> list[HistoryMsg]:
    return [
        HistoryMsg(id=i + 1, role=t["role"], content=t["content"], status="completed")
        for i, t in enumerate(turns)
    ]


async def ask(messages: list[dict]) -> tuple[str, object | None, int]:
    started = time.perf_counter()
    resp = await asyncio.wait_for(
        cp._get_client().chat.completions.create(
            model=os.getenv("MODEL"), messages=messages, temperature=0,
        ),
        timeout=180,
    )
    ms = int((time.perf_counter() - started) * 1000)
    await _pace()
    return (resp.choices[0].message.content or "").strip(), getattr(resp, "usage", None), ms


async def summarize_mode(mode: str, old_summary: str, part: list[HistoryMsg]) -> tuple[str, list[dict]]:
    """按模式生成摘要。rolling/retrieval 用生产实现；structured 用固定字段 prompt，同一套数字召回闸。"""
    if mode in ("rolling", "retrieval"):
        return await cp.summarize_text(old_summary, part)
    convo = "\n".join(
        f"{'用户' if m.role == 'user' else '助手'}: {m.content}" for m in part if m.content
    )
    source = "\n".join(m.content for m in part if m.content)
    prompt = (
        STRUCTURED_PROMPT
        + f"\n【已有摘要】\n{old_summary or '（无）'}\n\n【新增对话】\n{convo}"
    )
    attempts: list[dict] = []
    best_text, best_recall = "", -1.0
    for _ in range(2):
        text, usage, ms = await cp.complete(prompt)
        recall, missing = cp.number_recall(source, text) if text else (0.0, [])
        attempts.append({"usage": usage, "latency_ms": ms, "recall": recall})
        if text and recall > best_recall:
            best_text, best_recall = text, recall
        if recall >= cp.SUMMARY_MIN_RECALL:
            break
        prompt += (
            f"\n\n注意：上一版漏掉了这些数字：{'、'.join(missing)}。属于需要保留的事实的，请原样写进摘要。"
            if missing else "\n\n注意：上一版没有输出摘要正文，请直接输出四个字段。"
        )
    return best_text, attempts


def _cosine_dist(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    return 1 - dot / (na * nb) if na and nb else 2.0


async def build_retriever(folded: list[HistoryMsg]):
    """回查索引：优先用真实 embedding，失败降级为关键词重叠。返回 (query) -> top-k 原文。"""
    texts = [f"{m.role}: {m.content}" for m in folded]
    vecs = None
    try:
        from embeddings import embed_batch
        vecs = await embed_batch(texts)
        if not all(v is not None for v in vecs):
            vecs = None
    except Exception as e:
        print(f"  [retrieval] embedding 不可用，降级关键词回查: {type(e).__name__}")

    async def retrieve(query: str, k: int = 3) -> list[HistoryMsg]:
        if vecs is not None:
            from embeddings import embed
            qv = await embed(query)
            scored = sorted(
                ((_cosine_dist(qv, v), m) for v, m in zip(vecs, folded) if v is not None),
                key=lambda x: x[0],
            )
            return [m for _, m in scored[:k]]
        q = set(re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z0-9.]+", query))
        scored = sorted(
            ((len(q & set(re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z0-9.]+", m.content))), m) for m in folded),
            key=lambda x: -x[0],
        )
        return [m for _, m in scored[:k]]

    return retrieve


async def run_case_mode(case: dict, mode: str) -> dict:
    turns = case["turns"]
    history = build_history(turns)
    summary, upto = "", 0
    summary_calls = 0
    summary_tokens = 0
    summary_latency = 0
    folded: list[HistoryMsg] = []

    # 按生产节奏增量折叠：每追加一轮，看 plan_fold 是否触发
    for t in range(1, len(turns) // 2 + 1):
        prefix = history[: 2 * t]
        part = cp.plan_fold(prefix, upto)
        if not part:
            continue
        summary, attempts = await summarize_mode(mode, summary, part)
        await _pace()
        summary_calls += len(attempts)
        for a in attempts:
            u = a.get("usage")
            summary_tokens += getattr(u, "total_tokens", 0) or 0
            summary_latency += a.get("latency_ms", 0)
        upto = part[-1].id
        folded = [m for m in history if m.id <= upto]

    window = [m for m in history if m.id > upto]
    folded_source = "\n".join(m.content for m in folded)
    recall, missing = cp.number_recall(folded_source, summary)

    retrieve = await build_retriever(folded) if mode == "retrieval" else None

    results = []
    qa_tokens = 0
    for fact in case["facts"]:
        msgs = [{"role": "system", "content": QA_SYSTEM}]
        if summary:
            msgs.append({"role": "system", "content": f"{cp.SUMMARY_HEADER}\n{summary}"})
        if retrieve is not None:
            hits = await retrieve(fact["question"])
            if hits:
                block = "\n".join(f"{'用户' if m.role=='user' else '助手'}: {m.content}" for m in hits)
                msgs.append({"role": "system", "content": f"【较早对话原文回查（与当前问题相关）】\n{block}"})
        msgs += [{"role": m.role, "content": m.content} for m in window]
        msgs.append({"role": "user", "content": fact["question"]})
        answer, usage, _ = await ask(msgs)
        qa_tokens += getattr(usage, "total_tokens", 0) or 0
        results.append({
            "id": fact["id"], "question": fact["question"],
            "answer": answer, "hit": fact_hit(answer, fact["accept"]),
        })

    passed = sum(1 for r in results if r["hit"])
    return {
        "case": case["id"], "mode": mode,
        "facts_total": len(results), "facts_passed": passed,
        "fact_recall": round(passed / len(results), 3) if results else None,
        "summary_number_recall": round(recall, 3),
        "summary_missing_numbers": missing,
        "summary_chars": len(summary), "summary_calls": summary_calls,
        "summary_tokens": summary_tokens, "summary_latency_ms": summary_latency,
        "qa_tokens": qa_tokens, "folded_count": len(folded), "window_count": len(window),
        "summary_text": summary, "details": results,
    }


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=MODES, help="只跑一种模式（默认三种都跑）")
    ap.add_argument("--case", help="只跑指定用例 id")
    ap.add_argument("--repeat", type=int, default=1, help="每组合重复次数（取均值，抵消 LLM 随机性）")
    args = ap.parse_args()

    cases = json.loads(CASES_FILE.read_text(encoding="utf-8"))["cases"]
    if args.case:
        cases = [c for c in cases if c["id"] == args.case]
    modes = [args.mode] if args.mode else list(MODES)

    all_runs = []
    for case in cases:
        for mode in modes:
            for rep in range(args.repeat):
                tag = f"{case['id']} / {mode}" + (f" #{rep+1}" if args.repeat > 1 else "")
                print(f"\n=== {tag} ===", flush=True)
                run = await run_case_mode(case, mode)
                all_runs.append(run)
                print(f"  事实答对 {run['facts_passed']}/{run['facts_total']}"
                      f" | 摘要数字召回 {run['summary_number_recall']:.0%}"
                      f" | 摘要 {run['summary_chars']} 字 / {run['summary_calls']} 次调用"
                      f" | 折叠 {run['folded_count']} 条 / 窗口 {run['window_count']} 条", flush=True)
                for d in run["details"]:
                    if not d["hit"]:
                        print(f"    ✗ {d['id']}: {d['question']} -> {d['answer'][:60]}", flush=True)

    # 按 (case, mode) 聚合重复
    agg: dict[tuple, list] = {}
    for r in all_runs:
        agg.setdefault((r["case"], r["mode"]), []).append(r)
    summary_rows = []
    for (case_id, mode), runs in agg.items():
        n = len(runs)
        summary_rows.append({
            "case": case_id, "mode": mode, "repeats": n,
            "fact_recall_mean": round(sum(r["fact_recall"] for r in runs) / n, 3),
            "summary_number_recall_mean": round(sum(r["summary_number_recall"] for r in runs) / n, 3),
            "summary_calls_mean": round(sum(r["summary_calls"] for r in runs) / n, 1),
            "summary_chars_mean": round(sum(r["summary_chars"] for r in runs) / n),
        })

    print("\n================ 汇总（事实答对率） ================")
    print(f"{'用例':<22}{'模式':<12}{'答对率':>8}{'摘要数字召回':>12}{'摘要调用':>9}")
    for row in summary_rows:
        print(f"{row['case']:<22}{row['mode']:<12}{row['fact_recall_mean']:>8.0%}"
              f"{row['summary_number_recall_mean']:>12.0%}{row['summary_calls_mean']:>9.1f}")

    RESULTS_DIR.mkdir(exist_ok=True)
    out = RESULTS_DIR / f"compress_{datetime.now():%Y%m%d-%H%M%S}.json"
    out.write_text(json.dumps({
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "model": os.getenv("MODEL"),
        "params": {"RECENT_KEEP": cp.RECENT_KEEP, "SUMMARY_BATCH": cp.SUMMARY_BATCH,
                   "SUMMARY_MIN_RECALL": cp.SUMMARY_MIN_RECALL},
        "summary": summary_rows, "runs": all_runs,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n结果已保存: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
