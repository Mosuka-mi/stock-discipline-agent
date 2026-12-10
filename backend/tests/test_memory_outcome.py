"""结果加权召回的纯函数测试：两个信号各一档、封顶、无信号不猜。"""

import pytest

from services.memory_outcome import MAX_OUTCOME_BOOST, OUTCOME_BOOST, outcome_factor


def test_no_signal_is_neutral():
    assert outcome_factor(violated=False, ret_t5=None) == 1.0
    assert outcome_factor(violated=False, ret_t5=3.2) == 1.0


def test_each_signal_boosts_one_step():
    assert outcome_factor(violated=True, ret_t5=None) == pytest.approx(1.0 + OUTCOME_BOOST)
    assert outcome_factor(violated=False, ret_t5=-1.5) == pytest.approx(1.0 + OUTCOME_BOOST)


def test_flat_loser_still_counts_as_loss():
    """ret_t5 恰好为 0 不算亏损，负的才算。"""
    assert outcome_factor(violated=False, ret_t5=0.0) == 1.0
    assert outcome_factor(violated=False, ret_t5=-0.01) == pytest.approx(1.0 + OUTCOME_BOOST)


def test_both_signals_capped():
    assert outcome_factor(violated=True, ret_t5=-2.0) == pytest.approx(1.0 + MAX_OUTCOME_BOOST)