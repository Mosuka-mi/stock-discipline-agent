"""检索层评测：直接调 search_documents，不走 FastAPI。

用法（在 backend 目录下）：
    python evals/run_rag_eval.py                # 跑一次，写入 evals/results/
    python evals/run_rag_eval.py --top-k 8
    python evals/run_rag_eval.py --compare evals/results/rag-20261203-101500.json

指标：
- Recall@1 / Recall@5：期望文档是否出现在前 1 / 5 条
- MRR：首个命中的倒数排名
- neg_pass_rate：否定例「召回为空」的比例（下限建议 0.9）
- P50 / P95 延迟：单次检索耗时

为什么用否定例：研报库里硬凑一篇不相关文档，比召回为空更糟——
模型会拿它当依据回答。所以优化目标不是「召回越多越好」。
"""
import argparse
import asyncio
import json
import os
import statistics
import sys
import time
from datetime import datetime

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
os.chdir(BACKEND)

from dotenv import load_dotenv  # noqa: E402

load_dotenv(os.path.join(BACKEND, ".env"))

from services.retrieval import search_documents  # noqa: E402

EVALS_DIR = os.path.dirname(os.path.abspath(__file__))
CASES = os.path.join(EVALS_DIR, "rag_cases.json")
RESULTS = os.path.join(EVALS_DIR, "results")


def hit_at_k(results: list[dict], expect: list[int], k: int) -> bool:
    return bool({r["document_id"] for r in results[:k]} & set(expect))


def mrr(results: list[dict], expect: list[int]) -> float:
    for rank, r in enumerate(results, 1):
        if r["document_id"] in expect:
            return 1.0 / rank
    return 0.0


def pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round((p / 100) * (len(ordered) - 1))))
    return ordered[idx]


def mean(values: list[float]) -> float:
    return round(statistics.mean(values), 4) if values else 0.0


async def run(top_k: int, cases_path: str = CASES) -> dict:
    cases = json.load(open(cases_path, encoding="utf-8"))
    rows: list[dict] = []

    for case in cases:
        started = time.perf_counter()
        try:
            results = await search_documents(case["query"], top_k=top_k)
            err = None
        except Exception as e:  # 检索异常也要计入，不能静默跳过
            results, err = [], f"{type(e).__name__}: {e}"
        latency_ms = int((time.perf_counter() - started) * 1000)

        expect = case.get("expect_doc_ids") or []
        if not expect:  # 否定例：期望召回为空
            rows.append({
                "id": case["id"], "tag": case["tag"], "difficulty": case.get("difficulty"),
                "query": case["query"], "neg": True, "latency_ms": latency_ms,
                "pass": len(results) == 0, "n": len(results), "error": err,
            })
            continue

        rows.append({
            "id": case["id"], "tag": case["tag"], "difficulty": case.get("difficulty"),
            "query": case["query"], "neg": False, "latency_ms": latency_ms,
            "recall@1": hit_at_k(results, expect, 1),
            "recall@5": hit_at_k(results, expect, 5),
            "mrr": mrr(results, expect),
            "n": len(results),
            "top_doc_ids": [r["document_id"] for r in results],
            "error": err,
        })

    pos = [r for r in rows if not r["neg"]]
    neg = [r for r in rows if r["neg"]]
    latencies = [r["latency_ms"] for r in rows]

    summary = {
        "cases": len(rows),
        "positive": len(pos),
        "negative": len(neg),
        "recall@1": mean([r["recall@1"] for r in pos]),
        "recall@5": mean([r["recall@5"] for r in pos]),
        "mrr": mean([r["mrr"] for r in pos]),
        "neg_pass_rate": mean([1.0 if r["pass"] else 0.0 for r in neg]),
        "empty_rate": mean([1.0 if r["n"] == 0 else 0.0 for r in rows]),
        "errors": sum(1 for r in rows if r["error"]),
        "latency_p50_ms": pct(latencies, 50),
        "latency_p95_ms": pct(latencies, 95),
        "by_tag": {},
        "by_difficulty": {},
    }
    for tag in sorted({r["tag"] for r in pos}):
        subset = [r for r in pos if r["tag"] == tag]
        summary["by_tag"][tag] = {
            "n": len(subset),
            "recall@5": mean([r["recall@5"] for r in subset]),
            "mrr": mean([r["mrr"] for r in subset]),
        }
    for diff in sorted({r["difficulty"] for r in pos}):
        subset = [r for r in pos if r["difficulty"] == diff]
        summary["by_difficulty"][diff] = {
            "n": len(subset),
            "recall@5": mean([r["recall@5"] for r in subset]),
        }
    return {"summary": summary, "rows": rows}


def compare(baseline_path: str, current: dict) -> None:
    baseline = json.load(open(baseline_path, encoding="utf-8"))["summary"]
    cur = current["summary"]
    print("\n对比基线:", os.path.basename(baseline_path))
    for key in ("recall@1", "recall@5", "mrr", "neg_pass_rate", "latency_p95_ms"):
        before, after = baseline.get(key, 0), cur.get(key, 0)
        delta = after - before
        arrow = "→" if abs(delta) < 1e-9 else ("↑" if delta > 0 else "↓")
        print(f"  {key:16s} {before:>8} {arrow} {after:>8}  ({delta:+.4f})")


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--cases", type=str, default=CASES,
                        help="用例文件，默认 rag_cases.json；难题集用 rag_cases_hard.json")
    parser.add_argument("--compare", type=str, default=None, help="与历史结果对比")
    args = parser.parse_args()

    result = await run(args.top_k, args.cases)

    os.makedirs(RESULTS, exist_ok=True)
    stem = "hard" if "hard" in os.path.basename(args.cases) else "base"
    out = os.path.join(RESULTS, f"rag-{stem}-{datetime.now():%Y%m%d-%H%M%S}-k{args.top_k}.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    print(json.dumps(result["summary"], ensure_ascii=False, indent=2))
    print(f"\n结果已写入 {out}")

    if args.compare:
        compare(args.compare, result)


if __name__ == "__main__":
    asyncio.run(main())
