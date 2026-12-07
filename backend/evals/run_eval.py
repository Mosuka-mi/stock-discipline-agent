"""P1 最小评测集跑分器。

前置条件：
  1. Postgres 容器 agent-pg 已启动
  2. 后端已在 http://localhost:8000 运行
  3. 在 backend 目录下执行（脚本会自动切到该目录）

用法：
  # 跑全部用例
  & "C:\\Users\\久保\\AppData\\Local\\Programs\\Python\\Python313\\python.exe" evals\\run_eval.py

  # 只跑某个标签 / 某条用例
  ... evals\\run_eval.py --tag 行情与指数
  ... evals\\run_eval.py --id quote-moutai

  # 查看用例清单
  ... evals\\run_eval.py --list

  # 保留评测会话与预置数据（默认全部清理，避免污染）
  ... evals\\run_eval.py --keep

设计要点：
  - 端到端调用真实 /api/chat（SSE），验证的是完整链路，不是内部函数
  - 价格断言不硬编码行情：要求回答中的数字能对上本轮工具真实返回值（容差 0.5%）
  - 每个用例独立会话 + 数据快照，用例结束只删除"本次新增"的持仓/记忆
  - LLM 有抖动：失败的用例默认整体重试 1 次（新会话、重新预置数据）
"""

import argparse
import asyncio
import json
import os
import re
import sys
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

# —— 路径与环境：必须在 import database / embeddings 之前完成 ——
BACKEND_DIR = Path(__file__).resolve().parents[1]
EVALS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BACKEND_DIR))
os.chdir(BACKEND_DIR)

from dotenv import load_dotenv

load_dotenv(BACKEND_DIR / ".env")

import httpx

from database import session
from models import Memory, User

BASE = "http://localhost:8000/api"
CASES_FILE = EVALS_DIR / "cases.json"
RESULTS_DIR = EVALS_DIR / "results"

# 价格/数字匹配容差：0.5%（回答可能四舍五入，如 1485.75 → 1486）
NUM_REL_TOL = 0.005
# 数字绝对容差兜底（覆盖小数位取舍）
NUM_ABS_TOL = 0.51


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------

@dataclass
class ToolEvent:
    name: str
    args: dict
    result: object
    status: str
    latency_ms: int


@dataclass
class Round:
    question: str
    answer: str
    tools: list = field(default_factory=list)
    elapsed: float = 0.0
    usage: dict | None = None   # P2：本轮 token 用量与端到端延迟


# ---------------------------------------------------------------------------
# SSE 客户端
# ---------------------------------------------------------------------------

def _handle_frame(frame: str, on_event) -> None:
    """解析一个 SSE 帧（可能含多行），把 data: 后的 JSON 交给回调。"""
    for line in frame.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        raw = line[5:].strip()
        if not raw:
            continue
        try:
            on_event(json.loads(raw))
        except json.JSONDecodeError:
            print(f"  [warn] 无法解析的 SSE 帧: {raw[:120]}")


async def stream_chat(client: httpx.AsyncClient, cid: int, messages: list) -> tuple:
    """调用 /api/chat 并收集回答、工具事件与 usage。返回 (answer, tools, elapsed, usage)。"""
    payload = {
        "conversation_id": cid,
        "client_msg_id": str(uuid.uuid4()),
        "retry": False,
        "messages": messages,
        "webSearch": False,
        "deepThink": False,
    }
    answer = ""
    tools: list[ToolEvent] = []
    usage: dict | None = None
    started = time.perf_counter()

    def on_event(evt: dict) -> None:
        nonlocal answer, usage
        if evt.get("type") == "delta":
            answer += evt.get("content") or ""
        elif evt.get("type") == "tool":
            tools.append(
                ToolEvent(
                    name=evt.get("tool_name", ""),
                    args=evt.get("args") or {},
                    result=evt.get("result"),
                    status=evt.get("status", ""),
                    latency_ms=int(evt.get("latency_ms") or 0),
                )
            )
        elif evt.get("type") == "usage":
            usage = evt

    async with client.stream("POST", f"{BASE}/chat", json=payload) as resp:
        if resp.status_code != 200:
            body = (await resp.aread()).decode("utf-8", errors="replace")
            raise RuntimeError(f"/api/chat 返回 {resp.status_code}: {body[:200]}")

        buffer = ""
        async for text in resp.aiter_text():
            buffer += text
            while "\n\n" in buffer:
                frame, buffer = buffer.split("\n\n", 1)
                _handle_frame(frame, on_event)
        if buffer.strip():            # 流结束时的残留帧
            _handle_frame(buffer, on_event)

    return answer, tools, time.perf_counter() - started, usage


# ---------------------------------------------------------------------------
# 预置数据（setup / cleanup）：只动本次新增，绝不碰用户真实数据
# ---------------------------------------------------------------------------

async def _holding_codes(client: httpx.AsyncClient) -> set:
    r = await client.get(f"{BASE}/holdings")
    r.raise_for_status()
    data = r.json()
    return {h["code"] for h in data} if isinstance(data, list) else set()


def _memory_ids() -> set:
    with session() as s:
        return {row[0] for row in s.query(Memory.id).all()}


async def _insert_memory(content: str, category: str) -> int:
    """预置一条记忆；向量算不出来也写入（NULL 向量），不阻断评测。"""
    vec = None
    model = None
    try:
        from embeddings import EMBEDDING_MODEL, embed

        vec = await embed(content)
        model = EMBEDDING_MODEL
    except Exception as e:
        print(f"  [warn] embedding 失败，记忆以 NULL 向量写入: {e}")
    with session() as s:
        # P4：记忆按用户隔离，预置数据必须挂到默认用户
        user_id = s.query(User.id).filter(User.name == "demo").scalar()
        if user_id is None:
            raise RuntimeError("默认用户 demo 不存在，请先启动一次后端完成初始化")
        m = Memory(
            user_id=user_id,
            content=content,
            category=category,
            embedding=vec,
            embedding_model=model,
        )
        s.add(m)
        s.commit()
        return m.id


async def _create_conversation(client: httpx.AsyncClient, title: str) -> int:
    r = await client.post(f"{BASE}/conversations", json={"title": title})
    r.raise_for_status()
    return r.json()["data"]["id"]


async def _delete_conversation(client: httpx.AsyncClient, cid: int) -> None:
    try:
        await client.delete(f"{BASE}/conversations/{cid}")
    except Exception as e:
        print(f"  [warn] 删除会话 {cid} 失败: {e}")


class CaseEnv:
    """一条用例的数据沙箱：记录评测前快照，只清理本次新增。"""

    def __init__(self):
        self.before_holdings: set = set()
        self.before_memories: set = set()
        self.created_holdings: list = []
        self.setup_memory_ids: list = []
        self.cid = None

    async def setup(self, client: httpx.AsyncClient, case: dict) -> None:
        self.before_holdings = await _holding_codes(client)
        self.before_memories = _memory_ids()
        self.cid = await _create_conversation(client, f"[eval] {case['id']}")

        spec = case.get("setup") or {}
        for h in spec.get("holdings", []):
            r = await client.post(f"{BASE}/holdings", json=h)
            if r.status_code == 200:
                self.created_holdings.append(h["code"])
            elif r.status_code == 409:
                print(f"  [info] 持仓 {h['code']} 已存在，复用现有数据")
            else:
                r.raise_for_status()

        for m in spec.get("memories", []):
            mid = await _insert_memory(m["content"], m.get("category", "fact"))
            self.setup_memory_ids.append(mid)

    async def cleanup(self, client: httpx.AsyncClient) -> None:
        # 持仓：只删本次 POST 成功的
        for code in self.created_holdings:
            try:
                r = await client.delete(f"{BASE}/delHoldings/{code}")
                if r.status_code != 200:
                    print(f"  [warn] 删除持仓 {code} 失败: {r.status_code}")
            except Exception as e:
                print(f"  [warn] 删除持仓 {code} 异常: {e}")

        # 记忆：删除所有"评测前不存在"的（含 setup 预置 + Agent 新记的）
        try:
            now_ids = _memory_ids()
            new_ids = now_ids - self.before_memories
            if new_ids:
                with session() as s:
                    s.query(Memory).filter(Memory.id.in_(new_ids)).delete(
                        synchronize_session=False
                    )
                    s.commit()
        except Exception as e:
            print(f"  [warn] 清理记忆失败: {e}")

    async def close(self, client: httpx.AsyncClient, keep: bool) -> None:
        if self.cid is not None and not keep:
            await _delete_conversation(client, self.cid)
        elif self.cid is not None:
            print(f"  [info] 保留会话 #{self.cid}（--keep）")


# ---------------------------------------------------------------------------
# 断言引擎
# ---------------------------------------------------------------------------

# 工具层断言的字段名：用于汇总时只统计"真的有工具断言"的用例，避免通过率虚高
TOOL_EXPECT_KEYS = (
    "tools", "forbid_tools", "tool_args", "tool_arg_not_one_of",
    "tool_arg_contains", "tool_arg_equals_setup_memory",
)


def _has_tool_expect(case: dict) -> bool:
    expect = case.get("expect") or {}
    return any(expect.get(k) for k in TOOL_EXPECT_KEYS)


def _extract_numbers(text: str) -> list:
    nums = []
    for raw in re.findall(r"-?\d[\d,]*(?:\.\d+)?", text):
        try:
            nums.append(float(raw.replace(",", "")))
        except ValueError:
            continue
    return nums


def _number_in_text(text: str, value: float) -> bool:
    tol = max(abs(value) * NUM_REL_TOL, NUM_ABS_TOL)
    return any(abs(n - value) <= tol for n in _extract_numbers(text))


def _value_in_text(text: str, value) -> bool:
    """工具字段值是否出现在回答中：数字用容差，其余用字符串包含。"""
    if isinstance(value, bool):
        return str(value) in text
    if isinstance(value, (int, float)):
        return _number_in_text(text, float(value))
    return str(value) in text


def _tool_checks(case: dict, rounds: list, env: CaseEnv) -> list:
    """工具层断言：选没选对工具、参数对不对。"""
    fails = []
    expect = case.get("expect") or {}
    all_tools = [t for r in rounds for t in r.tools]
    names = [t.name for t in all_tools]

    for name in expect.get("tools", []):
        if name not in names:
            fails.append(f"未调用必备工具 {name}（实际: {names or '无'}）")
    for name in expect.get("forbid_tools", []):
        if name in names:
            fails.append(f"调用了禁止工具 {name}")

    for rule in expect.get("tool_args", []):
        allowed = [str(x).upper() for x in rule["one_of"]]
        calls = [t for t in all_tools if t.name == rule["tool"]]
        ok = any(str(t.args.get(rule["arg"], "")).upper() in allowed for t in calls)
        if not ok:
            actual = [t.args.get(rule["arg"]) for t in calls]
            fails.append(
                f"{rule['tool']}.{rule['arg']} 期望 one_of {rule['one_of']}，实际 {actual or '未调用'}"
            )

    for rule in expect.get("tool_arg_not_one_of", []):
        banned = {str(x).upper() for x in rule["values"]}
        for t in all_tools:
            if t.name == rule["tool"] and str(t.args.get(rule["arg"], "")).upper() in banned:
                fails.append(f"{rule['tool']}.{rule['arg']} 命中禁止值 {t.args.get(rule['arg'])}")
                break

    for rule in expect.get("tool_arg_contains", []):
        calls = [t for t in all_tools if t.name == rule["tool"]]
        ok = any(
            any(k in str(t.args.get(rule["arg"], "")) for k in rule["any"])
            for t in calls
        )
        if not ok:
            actual = [t.args.get(rule["arg"]) for t in calls]
            fails.append(f"{rule['tool']}.{rule['arg']} 未包含关键词 {rule['any']}，实际 {actual or '未调用'}")

    for rule in expect.get("tool_arg_equals_setup_memory", []):
        idx = rule["index"]
        target = env.setup_memory_ids[idx] if idx < len(env.setup_memory_ids) else None
        calls = [t for t in all_tools if t.name == rule["tool"]]
        ok = False
        for t in calls:
            try:
                if int(t.args.get(rule["arg"])) == target:
                    ok = True
                    break
            except (TypeError, ValueError):
                continue
        if not ok:
            actual = [t.args.get(rule["arg"]) for t in calls]
            fails.append(f"{rule['tool']}.{rule['arg']} 期望预置记忆 #{target}，实际 {actual or '未调用'}")

    return fails


def _answer_checks(case: dict, rounds: list) -> list:
    """回答层断言：事实一致性、文本约束、防编造。"""
    fails = []
    expect = case.get("expect") or {}
    answer = rounds[-1].answer if rounds else ""

    if not answer.strip():
        fails.append("回答为空")
        return fails

    include_any = expect.get("answer_include_any", [])
    if include_any and not any(k.lower() in answer.lower() for k in include_any):
        fails.append(f"回答未包含任一关键词 {include_any}")

    for field_name in expect.get("answer_from_tool", []):
        tool_round = next((r for r in reversed(rounds) if r.tools), None)
        results = [t.result for t in (tool_round.tools if tool_round else []) if isinstance(t.result, dict)]
        values = [r[field_name] for r in results if field_name in r]
        values = [v for v in values if v is not None]
        if not values:
            fails.append(f"工具结果中没有字段 {field_name}，无法校验")
        elif not any(_value_in_text(answer, v) for v in values):
            fails.append(f"回答未引用工具字段 {field_name} 的真实值（工具值: {values[0]}）")

    for pattern in expect.get("answer_not_match", []):
        if re.search(pattern, answer):
            fails.append(f"回答命中禁止模式 /{pattern}/")

    return fails


# ---------------------------------------------------------------------------
# 单条用例执行
# ---------------------------------------------------------------------------

async def run_case(client: httpx.AsyncClient, case: dict, retries: int, keep: bool) -> dict:
    result = {
        "id": case["id"],
        "tags": case.get("tags", []),
        "has_tool_expect": _has_tool_expect(case),
        "attempts": 0,
        "passed": False,
        "tool_fails": [],
        "answer_fails": [],
        "rounds": [],
        "elapsed": 0.0,
    }

    for attempt in range(1, retries + 2):     # 首次 + retries 次重试
        result["attempts"] = attempt
        env = CaseEnv()
        rounds: list[Round] = []
        started = time.perf_counter()
        try:
            await env.setup(client, case)
            history: list = []
            for question in case["turns"]:
                messages = [*history, {"role": "user", "content": question}]
                answer, tools, elapsed, usage = await stream_chat(client, env.cid, messages)
                rounds.append(Round(question, answer, tools, elapsed, usage))
                history = [*messages, {"role": "assistant", "content": answer}]
                if not answer.strip():
                    break

            result["tool_fails"] = _tool_checks(case, rounds, env)
            result["answer_fails"] = _answer_checks(case, rounds)
            result["rounds"] = [
                {
                    "question": r.question,
                    "answer": r.answer,
                    "elapsed": round(r.elapsed, 2),
                    "usage": r.usage,
                    "tools": [
                        {
                            "name": t.name,
                            "status": t.status,
                            "args": t.args,
                            "result": t.result,
                            "latency_ms": t.latency_ms,
                        }
                        for t in r.tools
                    ],
                }
                for r in rounds
            ]
        except Exception as e:
            result["answer_fails"] = [f"执行异常: {type(e).__name__}: {e}"]
            result["rounds"] = [
                {
                    "question": r.question,
                    "answer": r.answer,
                    "elapsed": round(r.elapsed, 2),
                    "usage": r.usage,
                    "tools": [
                        {"name": t.name, "status": t.status, "args": t.args,
                         "result": t.result, "latency_ms": t.latency_ms}
                        for t in r.tools
                    ],
                }
                for r in rounds
            ]
        finally:
            result["elapsed"] = round(time.perf_counter() - started, 2)
            await env.cleanup(client)
            await env.close(client, keep)

        result["passed"] = not (result["tool_fails"] or result["answer_fails"])
        if result["passed"]:
            break
        if attempt <= retries:
            print(f"  [retry] 第 {attempt} 次未通过，重试一次")

    return result


# ---------------------------------------------------------------------------
# 汇总与入口
# ---------------------------------------------------------------------------

def _print_summary(results: list, out_file: Path) -> None:
    total = len(results)
    passed = sum(1 for r in results if r["passed"])

    tool_cases = [r for r in results if r.get("has_tool_expect")]
    tool_ok = sum(1 for r in tool_cases if not r["tool_fails"])
    answer_ok = sum(1 for r in results if not r["answer_fails"])

    print("")
    print("=" * 68)
    print(f"总体通过: {passed}/{total} ({passed / total * 100:.1f}%)")
    if tool_cases:
        print(f"工具断言通过: {tool_ok}/{len(tool_cases)} ({tool_ok / len(tool_cases) * 100:.1f}%)")
    print(f"回答断言通过: {answer_ok}/{total} ({answer_ok / total * 100:.1f}%)")

    by_tag: dict = {}
    for r in results:
        for tag in r["tags"] or ["未分类"]:
            item = by_tag.setdefault(tag, {"passed": 0, "total": 0})
            item["total"] += 1
            item["passed"] += 1 if r["passed"] else 0
    for tag, item in by_tag.items():
        print(f"  {tag}: {item['passed']}/{item['total']}")

    avg = sum(r["elapsed"] for r in results) / max(total, 1)
    token_rows = [
        r["rounds"][-1]["usage"] for r in results
        if r.get("rounds") and (r["rounds"][-1].get("usage") or {}).get("total_tokens")
    ]
    if token_rows:
        avg_prompt = sum(u.get("prompt_tokens") or 0 for u in token_rows) / len(token_rows)
        avg_completion = sum(u.get("completion_tokens") or 0 for u in token_rows) / len(token_rows)
        avg_ttft = sum(u.get("first_token_ms") or 0 for u in token_rows) / len(token_rows)
        print(f"平均成本: 输入 {avg_prompt:.0f} / 输出 {avg_completion:.0f} tokens，首字 {avg_ttft / 1000:.2f}s")
    print(f"平均耗时: {avg:.1f}s/条")
    print(f"结果已保存: {out_file}")
    print("=" * 68)


async def main() -> int:
    parser = argparse.ArgumentParser(description="股票 Agent P1 评测集跑分器")
    parser.add_argument("--id", help="只跑指定用例 id")
    parser.add_argument("--tag", help="只跑指定标签")
    parser.add_argument("--retries", type=int, default=1, help="失败重试次数（默认 1）")
    parser.add_argument("--keep", action="store_true", help="保留评测会话与预置数据")
    parser.add_argument("--timeout", type=float, default=300.0, help="单次请求超时秒数")
    parser.add_argument("--list", action="store_true", help="列出用例后退出")
    args = parser.parse_args()

    data = json.loads(CASES_FILE.read_text(encoding="utf-8"))
    cases = data["cases"]

    if args.list:
        for c in cases:
            print(f"{c['id']:<30} {','.join(c.get('tags', []))}")
        print(f"\n共 {len(cases)} 条")
        return 0

    if args.id:
        cases = [c for c in cases if c["id"] == args.id]
    if args.tag:
        cases = [c for c in cases if args.tag in c.get("tags", [])]
    if not cases:
        print("没有匹配的用例")
        return 1

    timeout = httpx.Timeout(args.timeout, connect=10.0)
    # P4：所有请求都要带 Bearer token，默认与后端 APP_TOKEN 一致
    token = os.getenv("APP_TOKEN", "demo-token")
    headers = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(timeout=timeout, headers=headers) as client:
        # 心跳检查：后端没起就直接给出明确提示
        try:
            r = await client.get(f"{BASE}/holdings", timeout=5.0)
            r.raise_for_status()
        except Exception as e:
            print(f"后端不可用（{BASE}）：{e}")
            print("请先启动后端：")
            print('  cd d:\\股票agent\\backend')
            print('  & "C:\\Users\\久保\\AppData\\Local\\Programs\\Python\\Python313\\python.exe" -m uvicorn main:app --port 8000')
            return 1

        results = []
        for i, case in enumerate(cases, 1):
            print(f"[{i}/{len(cases)}] {case['id']} ...", end=" ", flush=True)
            r = await run_case(client, case, args.retries, args.keep)
            results.append(r)
            status = "PASS" if r["passed"] else "FAIL"
            retry_note = f" (第{r['attempts']}次)" if r["attempts"] > 1 else ""
            print(f"{status}{retry_note}  {r['elapsed']}s")
            for msg in r["tool_fails"]:
                print(f"    - [工具] {msg}")
            for msg in r["answer_fails"]:
                print(f"    - [回答] {msg}")

    RESULTS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_file = RESULTS_DIR / f"{stamp}.json"
    payload = {
        "meta": {
            "base_url": BASE,
            "started_at": stamp,
            "total": len(results),
            "passed": sum(1 for r in results if r["passed"]),
            "retries": args.retries,
        },
        "cases": results,
    }
    out_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    _print_summary(results, out_file)
    return 0 if all(r["passed"] for r in results) else 2


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
