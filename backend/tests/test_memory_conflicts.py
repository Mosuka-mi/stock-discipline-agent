"""记忆冲突判定的纯函数/编排测试：不连库、不联网。"""

import asyncio

from services import memory_conflicts as mc


def test_parse_supersede_filters_dedupes_and_caps():
    text = '{"supersede": [3, 3, 99, "7", 8, 9, 10], "reason": "投资风格改变"}'
    # 99 不在候选里被丢弃；3 去重；最多保留 3 条
    assert mc.parse_supersede(text, {3, 7, 8, 9, 10}) == [3, 7, 8]


def test_parse_supersede_handles_fences_and_garbage():
    assert mc.parse_supersede('```json\n{"supersede":[2]}\n```', {2}) == [2]
    assert mc.parse_supersede("模型胡言乱语", {2}) == []
    assert mc.parse_supersede('{"supersede": "2"}', {2}) == []
    assert mc.parse_supersede('{"supersede":[null]}', {2}) == []


def test_build_prompt_lists_candidates():
    prompt = mc.build_prompt(
        "用户开始投入成长股",
        [{"id": 3, "content": "用户只买蓝筹股", "category": "preference"}],
    )
    assert "用户开始投入成长股" in prompt
    assert "[3]" in prompt and "用户只买蓝筹股" in prompt


def test_find_superseded_returns_only_marked(monkeypatch):
    candidates = [
        {"id": 3, "content": "用户只买蓝筹股", "category": "preference", "dist": 0.3},
        {"id": 4, "content": "用户偏好低波动", "category": "preference", "dist": 0.4},
    ]
    monkeypatch.setattr(mc, "_candidates", lambda *a, **k: candidates)

    async def fake_ask(prompt, user_id=None):
        return '{"supersede": [3], "reason": "投资风格改变"}'

    monkeypatch.setattr(mc, "_ask_model", fake_ask)
    out = asyncio.run(mc.find_superseded(1, "用户开始投入成长股", [0.1] * 1024))
    assert [x["id"] for x in out] == [3]


def test_find_superseded_bad_output_keeps_all(monkeypatch):
    monkeypatch.setattr(
        mc, "_candidates",
        lambda *a, **k: [{"id": 3, "content": "x", "category": "fact", "dist": 0.3}],
    )

    async def fake_ask(prompt, user_id=None):
        return "不是 JSON"

    monkeypatch.setattr(mc, "_ask_model", fake_ask)
    assert asyncio.run(mc.find_superseded(1, "新记忆", [0.1] * 1024)) == []


def test_find_superseded_falls_back_to_recent_when_no_vector(monkeypatch):
    recent = [{"id": 5, "content": "用户只买蓝筹股", "category": "preference", "dist": None}]
    monkeypatch.setattr(mc, "_recent_candidates", lambda *a, **k: recent)

    async def fake_ask(prompt, user_id=None):
        return '{"supersede": [5], "reason": "投资风格改变"}'

    monkeypatch.setattr(mc, "_ask_model", fake_ask)
    out = asyncio.run(mc.find_superseded(1, "用户开始投入成长股", None, "preference"))
    assert [x["id"] for x in out] == [5]


def test_find_superseded_llm_error_keeps_all(monkeypatch):
    monkeypatch.setattr(
        mc, "_candidates",
        lambda *a, **k: [{"id": 3, "content": "x", "category": "fact", "dist": 0.3}],
    )

    async def boom(prompt, user_id=None):
        raise RuntimeError("timeout")

    monkeypatch.setattr(mc, "_ask_model", boom)
    assert asyncio.run(mc.find_superseded(1, "新记忆", [0.1] * 1024)) == []