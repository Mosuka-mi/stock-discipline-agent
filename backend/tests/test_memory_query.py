"""ContextVector 的纯函数测试：跟进问题带前文、超长丢更早的、当前问题永远保留。"""

from services.memory_query import build_memory_query, last_user_messages


def test_question_only_when_no_history():
    assert build_memory_query("茅台怎么样？") == "茅台怎么样？"


def test_follow_up_includes_recent_messages():
    assert build_memory_query("那它呢？", ["我想问茅台", "茅台最近怎么样"]) == (
        "我想问茅台\n茅台最近怎么样\n那它呢？"
    )


def test_duplicate_tail_is_not_repeated():
    assert build_memory_query("茅台怎么样？", ["茅台怎么样？"]) == "茅台怎么样？"


def test_blank_history_ignored():
    assert build_memory_query("问题", ["", "  ", None]) == "问题"


def test_long_history_drops_oldest_but_keeps_question():
    query = build_memory_query("当前问题", ["甲" * 10, "乙" * 10, "丙" * 10], max_chars=30)
    assert query.endswith("当前问题")
    assert "甲" * 10 not in query
    assert "丙" * 10 in query


def test_last_user_messages_filters_roles_and_limit():
    view = [
        {"role": "user", "content": "一"},
        {"role": "assistant", "content": "答"},
        {"role": "user", "content": "二"},
        {"role": "user", "content": None},
    ]
    assert last_user_messages(view, 2) == ["一", "二"]
    assert last_user_messages(view, 1) == ["二"]
    assert last_user_messages(view, 0) == []

def test_build_memory_query_includes_summary_when_present():
    from services.memory_query import build_memory_query

    text = build_memory_query("那它呢", ["我偏好低波动"], summary="用户长期只买蓝筹股")
    assert "用户长期只买蓝筹股" in text
    assert "我偏好低波动" in text
    assert text.endswith("那它呢")


def test_build_memory_query_summary_kept_even_without_recent_messages():
    from services.memory_query import build_memory_query

    text = build_memory_query("继续", [], summary="之前讨论过贵州茅台的成本")
    assert "贵州茅台" in text and text.endswith("继续")
