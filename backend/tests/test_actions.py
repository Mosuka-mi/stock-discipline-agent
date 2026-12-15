"""写操作提案的格式预校验与幂等键相关纯函数测试。"""

from services.actions import validate_proposal


def test_validate_record_trade_ok():
    assert validate_proposal("record_trade", {
        "code": "600519", "side": "buy", "price": 10.5, "qty": 100,
        "position_pct_after": 20,
    }) is None


def test_validate_record_trade_rejects_bad_fields():
    assert "6 位" in validate_proposal("record_trade", {"code": "60051", "side": "buy", "price": 1, "qty": 1})
    assert "side" in validate_proposal("record_trade", {"code": "600519", "side": "hold", "price": 1, "qty": 1})
    assert "price" in validate_proposal("record_trade", {"code": "600519", "side": "buy", "price": 0, "qty": 1})
    assert "position" in validate_proposal("record_trade", {
        "code": "600519", "side": "buy", "price": 1, "qty": 1, "position_pct_after": 120,
    })


def test_validate_remember_and_forget():
    assert validate_proposal("remember", {"content": "偏好低波动", "category": "preference"}) is None
    assert "不能为空" in validate_proposal("remember", {"content": " ", "category": "preference"})
    assert "category" in validate_proposal("remember", {"content": "x", "category": "bad"})
    assert validate_proposal("forget_memory", {"memory_id": 3}) is None
    assert "memory_id" in validate_proposal("forget_memory", {"memory_id": "x"})


def test_idempotency_key_canonical_and_scoped_by_client_msg():
    from services.actions import idempotency_key

    a = {"code": "600519", "side": "buy", "price": 10.0, "qty": 100}
    b = {"qty": 100, "side": "buy", "price": 10.0, "code": "600519"}
    assert idempotency_key("record_trade", a, "msg-1") == idempotency_key("record_trade", b, "msg-1")
    # 同一条用户消息的重试复用同一提案
    assert idempotency_key("record_trade", a, "msg-1") == idempotency_key("record_trade", a, "msg-1")
    # 新消息（不同 client_msg_id）允许买入同参数的另一笔
    assert idempotency_key("record_trade", a, "msg-1") != idempotency_key("record_trade", a, "msg-2")
    # 不同工具不冲突
    assert idempotency_key("record_trade", a, "msg-1") != idempotency_key("remember", a, "msg-1")
