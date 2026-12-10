"""结果加权召回（losses_first）：亏损 / 违纪交易的教训在召回时加权。

纯函数算权重；查库只做一次 IN 查询。权重是**有界乘数**（1.0 ~ 1.30），
语义相似度仍是主导——不让一条陈年亏损教训压过当前问题最相关的记忆。

两个信号分别各加一档：
- 违纪：这笔交易命中了任何规则（`hits` 非空）——教训值得反复提醒；
- 亏损：T+5 收益为负（有后验数据时）——「亏钱的那次」比「赚钱的那次」更该被想起。

没有关联交易（ref_trade_id 为空）或查不到交易时一律 1.0，不猜。
"""

from __future__ import annotations

import os
from collections.abc import Sequence

from database import session
from models import TradeLog, TradeOutcome

__all__ = ["OUTCOME_BOOST", "MAX_OUTCOME_BOOST", "outcome_factor", "load_outcome_factors"]

OUTCOME_BOOST = float(os.getenv("MEMORY_OUTCOME_BOOST", "0.15"))
MAX_OUTCOME_BOOST = 0.30


def outcome_factor(*, violated: bool, ret_t5: float | None) -> float:
    """有界乘数：违纪 +1 档，亏损 +1 档，封顶 +0.30。"""
    boost = 0.0
    if violated:
        boost += OUTCOME_BOOST
    if ret_t5 is not None and ret_t5 < 0:
        boost += OUTCOME_BOOST
    return 1.0 + min(boost, MAX_OUTCOME_BOOST)


def load_outcome_factors(trade_ids: Sequence[int]) -> dict[int, float]:
    """按交易 id 批量查结果权重；查不到的行不返回（调用方按 1.0 兜底）。"""
    ids = sorted({int(tid) for tid in trade_ids if tid})
    if not ids:
        return {}
    with session() as s:
        rows = (
            s.query(TradeLog.id, TradeLog.hits, TradeOutcome.ret_t5)
            .outerjoin(TradeOutcome, TradeOutcome.trade_log_id == TradeLog.id)
            .filter(TradeLog.id.in_(ids))
            .all()
        )
    return {
        trade_id: outcome_factor(
            violated=bool(hits),
            ret_t5=None if ret_t5 is None else float(ret_t5),
        )
        for trade_id, hits, ret_t5 in rows
    }