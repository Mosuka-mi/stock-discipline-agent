"""历史视图组装的纯函数测试：不连库、不联网。"""

from services.history import HistoryMsg, current_question, is_visible, to_view


def _m(id_, role, content, status="completed"):
    return HistoryMsg(id=id_, role=role, content=content, status=status)


def test_user_messages_always_visible():
    assert is_visible("user", None, "问题")
    assert is_visible("user", "failed", "问题")   # 失败的是答复，问题本身真实发生过


def test_assistant_completed_visible():
    assert is_visible("assistant", "completed", "回答")


def test_assistant_failed_invisible_even_with_text():
    # 兜底文案/报错尾巴不能当正常回答喂回模型，也不能进摘要
    assert not is_visible("assistant", "failed", "抱歉，这一轮没有生成有效回答，请重试一次。")
    assert not is_visible("assistant", "failed", "模型响应超时，请稍后重试。\n\n[生成中断：…]")


def test_assistant_streaming_invisible():
    # 僵尸消息（进程崩了没写终态）不该进历史
    assert not is_visible("assistant", "streaming", "半截内容")


def test_assistant_interrupted_visible_only_with_content():
    # 主动停止/断流留下的半截是用户看到过的内容，之后说"继续"要接得上
    assert is_visible("assistant", "interrupted", "前半段内容")
    assert not is_visible("assistant", "interrupted", "")
    assert not is_visible("assistant", "interrupted", "   ")


def test_to_view_strips_metadata():
    rows = [_m(1, "user", "你好"), _m(2, "assistant", "你好，请问…")]
    assert to_view(rows) == [
        {"role": "user", "content": "你好"},
        {"role": "assistant", "content": "你好，请问…"},
    ]


def test_current_question_prefers_content_field():
    # 新版前端只发 content
    assert current_question({"content": "茅台现在多少钱"}) == "茅台现在多少钱"


def test_current_question_falls_back_to_last_message():
    # 旧客户端 / 评测脚本发 messages 列表：只取最后一条，历史不采用
    payload = {"messages": [
        {"role": "user", "content": "第一问"},
        {"role": "assistant", "content": "第一答"},
        {"role": "user", "content": "第二问"},
    ]}
    assert current_question(payload) == "第二问"


def test_current_question_empty_payloads():
    assert current_question({}) == ""
    assert current_question({"messages": []}) == ""
    assert current_question({"messages": [{"role": "assistant", "content": "x"}]}) == ""
