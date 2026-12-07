"""端到端冒烟：合成数据必须能走通「评分 → 收益 → 分位 → 组合 → 周报」。

它不验证业务对错（那由各模块自己的测试负责），只保证接线没断、字段对得上。
接真实数据前，这条测试就是「链路可用」的证据。
"""

from scripts.demo_pipeline import build_demo


def test_demo_runs_end_to_end():
    demo = build_demo()

    # 评分：一周 10 笔，3 合规 / 3 违规买入 / 4 卖出
    week = demo["weekly"]
    assert week["count"] == {"total": 10, "buy": 6, "sell": 4}
    assert week["compliance"]["ok"] == 3
    assert week["compliance"]["violation"] == 3
    assert week["compliance"]["rate_pct"] == 30.0

    # 后验收益：所有交易都拿到了 T+5，且基准对齐成功
    assert week["pending"] == 0
    assert week["outcome"]["bench_mean_ret_t5"] is not None
    assert week["outcome"]["comparable"] is True
    assert week["outcome"]["ok"]["n"] == week["outcome"]["bad"]["n"] == 3

    # 历史分位与组合上下文都拿到了可用样本
    assert demo["percentile"]["sufficient"] is True
    assert demo["percentile"]["position_pct_after"]["rank"] >= 1
    assert demo["portfolio"]["concentration"]["positions"] == 4
    assert len(demo["portfolio"]["correlation"]) == 3


def test_demo_shows_category_budget():
    """被选中的那笔必须体现「原始扣分 > 实际扣分」，否则分类预算等于没接上。"""
    demo = build_demo()
    focus = demo["focus"]

    assert focus["raw_penalty"] == 75
    assert focus["raw_penalty"] > 100 - focus["score"]
    assert focus["category_penalty"] == {"chase": 30, "position": 25, "record": 5}
    assert focus["score"] == 100 - 60


def test_demo_is_deterministic():
    assert build_demo()["weekly"] == build_demo()["weekly"]
    assert build_demo()["rows"] == build_demo()["rows"]
