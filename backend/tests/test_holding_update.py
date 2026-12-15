"""持仓同步的纯函数测试：不连库、不联网。"""

from tools.record_trade import plan_holding_update


def test_buy_creates_when_no_position():
    p = plan_holding_update(0, 0.0, "buy", 10.0, 100)
    assert p["action"] == "created"
    assert p["quantity"] == 100
    assert p["cost_price"] == 10.0


def test_buy_weighted_average_cost():
    p = plan_holding_update(100, 10.0, "buy", 20.0, 100)
    assert p["action"] == "increased"
    assert p["quantity"] == 200
    assert p["cost_price"] == 15.0        # (100*10 + 100*20) / 200


def test_sell_reduces_and_keeps_cost():
    p = plan_holding_update(300, 12.5, "sell", 20.0, 100)
    assert p["action"] == "reduced"
    assert p["quantity"] == 200
    assert p["cost_price"] == 12.5        # 移动平均成本法：卖出不改成本


def test_sell_closes_at_zero():
    p = plan_holding_update(100, 12.5, "sell", 20.0, 100)
    assert p["action"] == "closed"
    assert p["quantity"] == 0
    assert p["oversold"] is False


def test_sell_oversell_is_flagged():
    p = plan_holding_update(50, 12.5, "sell", 20.0, 100)
    assert p["action"] == "closed"
    assert p["quantity"] == 0
    assert p["oversold"] is True


def test_apply_holding_update_imports_model_in_own_scope(monkeypatch):
    """回归：辅助函数必须自己导入 Holding。

    之前 Holding 只在 record_trade() 里局部导入，确认时辅助函数抛
    NameError: name 'Holding' is not defined。用假 models 模块隔离，不碰数据库。
    """
    import sys
    import types

    from tools import record_trade as rt

    fake_models = types.ModuleType("models")

    class FakeHolding:
        def __init__(self, **kw):
            self.__dict__.update(kw)

    fake_models.Holding = FakeHolding
    monkeypatch.setitem(sys.modules, "models", fake_models)

    class FakeQuery:
        def filter_by(self, **kw):
            return self

        def first(self):
            return None

    class FakeSession:
        def __init__(self):
            self.added = []

        def query(self, model):
            return FakeQuery()

        def add(self, obj):
            self.added.append(obj)

    s = FakeSession()
    plan = rt._apply_holding_update(s, 1, "300502", "新易盛", "buy", 201.0, 100)
    assert plan["action"] == "created"
    assert plan["quantity"] == 100
    assert len(s.added) == 1

def test_holding_open_since_resets_after_clear_and_rebuy():
    from datetime import datetime
    from tools.record_trade import holding_open_since

    t1 = datetime(2026, 1, 1, 10)
    t2 = datetime(2026, 1, 5, 10)
    t3 = datetime(2026, 2, 1, 10)
    assert holding_open_since([(t1, "buy", 100), (t2, "sell", 100), (t3, "buy", 200)]) == t3
    assert holding_open_since([(t1, "buy", 100), (t2, "sell", 50)]) == t1
    assert holding_open_since([(t1, "buy", 100), (t2, "sell", 100)]) is None
