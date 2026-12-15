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
