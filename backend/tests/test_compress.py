"""上下文压缩的测试：纯函数直测，摘要生成用假模型（不联网）。"""

import asyncio

from services import compress as cp
from services.history import HistoryMsg


def _m(id_, role, content):
    return HistoryMsg(id=id_, role=role, content=content, status="completed")


def _hist(n, start=1):
    out = []
    for i in range(start, start + n):
        out.append(_m(i, "user" if i % 2 else "assistant", f"第{i}条消息"))
    return out


# ---------------------------------------------------------------------------
# 折叠计划：窗口外攒够 SUMMARY_BATCH 才折（避免每轮都付一次摘要调用）
# ---------------------------------------------------------------------------

def test_plan_fold_requires_full_batch():
    # 23 条历史：窗口外 5 条 < 6，不折
    assert cp.plan_fold(_hist(23), upto=0) == []
    # 24 条：窗口外 6 条 = 6，折前 6 条
    plan = cp.plan_fold(_hist(24), upto=0)
    assert [m.id for m in plan] == [1, 2, 3, 4, 5, 6]


def test_plan_fold_incremental_with_cursor():
    # 攒批语义：游标=6 后新增 2 条（历史 7..26）→ 窗口外只有 2 条，不折（约 3 轮才付一次摘要调用）
    assert cp.plan_fold(_hist(20, start=7), upto=6) == []
    # 再长 4 条（历史 7..30）→ 窗口外 6 条，折 7..12
    plan = cp.plan_fold(_hist(24, start=7), upto=6)
    assert [m.id for m in plan] == [7, 8, 9, 10, 11, 12]
    # 游标=12、历史 13..30（18 条）：恰好填满窗口，没有可折的
    assert cp.plan_fold(_hist(18, start=13), upto=12) == []


def test_plan_fold_never_touches_recent_window():
    hist = _hist(40)
    plan = cp.plan_fold(hist, upto=0)
    assert max(m.id for m in plan) == len(plan)          # 折叠段是头部连续区
    assert len(hist) - len(plan) == cp.RECENT_KEEP       # 窗口条数不动


# ---------------------------------------------------------------------------
# 视图渲染
# ---------------------------------------------------------------------------

def test_render_view_without_summary():
    view = cp.render_view(None, [_m(1, "user", "你好")])
    assert view == [{"role": "user", "content": "你好"}]


def test_render_view_puts_summary_block_first():
    view = cp.render_view("早期摘要", [_m(9, "user", "最近的问题")])
    assert len(view) == 2
    assert view[0]["role"] == "system"
    assert cp.SUMMARY_HEADER in view[0]["content"] and "早期摘要" in view[0]["content"]
    assert view[1] == {"role": "user", "content": "最近的问题"}


# ---------------------------------------------------------------------------
# 数字抽取与召回率：摘要的质量闸
# ---------------------------------------------------------------------------

def test_extract_numbers_skips_non_facts():
    # MA20/Q3/T+5 这类标识符里的数字不是事实
    assert cp.extract_numbers("跌破 MA20 和 Q3 拐点，参考 T+5 表现") == []
    # 第 3 条这类小整数不算重要数字
    assert cp.extract_numbers("看第 3 条和第 5 条") == []


def test_extract_numbers_keeps_facts():
    got = cp.extract_numbers("成本 1485.75，仓位 20%，目标 1800，持有到 2027 年 4 月")
    assert got == ["1485.75", "20", "1800", "2027", "4"]


def test_number_recall_full_when_nothing_significant():
    assert cp.number_recall("随便聊聊天气", "今天天气不错") == (1.0, [])


def test_number_recall_detects_loss():
    source = "我的持仓成本是 1485.75，一共 200 股，止损线 -8%"
    # 全保留
    recall, missing = cp.number_recall(source, "成本 1485.75，200 股，止损 -8%")
    assert recall == 1.0 and missing == []
    # 丢了成本价
    recall, missing = cp.number_recall(source, "持仓 200 股，止损 8%")
    assert recall < 1.0 and "1485.75" in missing


def test_number_recall_tolerates_rounding():
    # 摘要四舍五入到 1485.8 或 1486 都算保留
    assert cp.number_recall("成本 1485.75 元", "成本约 1485.8 元")[0] == 1.0
    assert cp.number_recall("成本 1485.75 元", "成本约 1486 元")[0] == 1.0


# ---------------------------------------------------------------------------
# 摘要生成：召回率不达标带缺失清单重试；两次取较优
# ---------------------------------------------------------------------------

def test_summarize_retries_on_missing_numbers(monkeypatch):
    calls = {"n": 0}
    prompts: list[str] = []

    class U:
        prompt_tokens = 100
        completion_tokens = 50
        total_tokens = 150

    async def fake_complete(prompt):
        calls["n"] += 1
        prompts.append(prompt)
        if calls["n"] == 1:
            return "持仓若干股。", U(), 123     # 丢了 1485.75
        return "成本 1485.75，持仓 200 股。", U(), 456

    monkeypatch.setattr(cp, "complete", fake_complete)
    text, attempts = asyncio.run(
        cp.summarize_text("", [_m(1, "user", "我的持仓成本是 1485.75，一共 200 股")])
    )
    assert calls["n"] == 2                      # 重试了一次
    assert "1485.75" in text
    assert len(attempts) == 2 and attempts[0]["recall"] < 1.0
    assert "1485.75" in prompts[1]              # 第二次带着缺失清单


def test_summarize_takes_better_of_two(monkeypatch):
    class U:
        prompt_tokens = None
        completion_tokens = None
        total_tokens = None

    async def fake_complete(prompt):
        if "上一版漏掉" in prompt:
            return "成本 1485.75，200 股。", U(), 1     # 重试后补上了
        return "只有 200 股。", U(), 1

    monkeypatch.setattr(cp, "complete", fake_complete)
    text, attempts = asyncio.run(
        cp.summarize_text("", [_m(1, "user", "成本 1485.75，一共 200 股")])
    )
    assert "1485.75" in text and len(attempts) == 2


def test_summarize_empty_output_scores_zero_and_retries(monkeypatch):
    calls = {"n": 0}

    class U:
        prompt_tokens = None
        completion_tokens = None
        total_tokens = None

    async def fake_complete(prompt):
        calls["n"] += 1
        if calls["n"] == 1:
            return "", U(), 1
        return "成本 1485.75。", U(), 1

    monkeypatch.setattr(cp, "complete", fake_complete)
    text, _ = asyncio.run(
        cp.summarize_text("", [_m(1, "user", "成本 1485.75")])
    )
    assert calls["n"] == 2 and text == "成本 1485.75。"


def test_summarize_one_call_when_recall_ok(monkeypatch):
    calls = {"n": 0}

    class U:
        prompt_tokens = None
        completion_tokens = None
        total_tokens = None

    async def fake_complete(prompt):
        calls["n"] += 1
        return "成本 1485.75。", U(), 1

    monkeypatch.setattr(cp, "complete", fake_complete)
    _, attempts = asyncio.run(
        cp.summarize_text("", [_m(1, "user", "成本 1485.75")])
    )
    assert calls["n"] == 1 and attempts[0]["recall"] == 1.0
