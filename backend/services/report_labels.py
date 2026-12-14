"""报告展示用的人话标签。

规则 id 是稳定契约，不直接给用户看；周报/月报、前端 chips 和模型
叙事里提到规则时，一律用这里的中文名。
"""

from __future__ import annotations

RULE_LABELS: dict[str, str] = {
    "chase_day_surge": "追当日暴涨",
    "far_above_ma20": "偏离20日线过大",
    "far_above_year_line": "偏离年线过大",
    "chase_top": "追在日内高点",
    "over_position": "单票仓位超限",
    "overtrade": "单日交易过多",
    "panic_sell": "恐慌卖出",
    "late_stop_loss": "拖延止损",
    "revenge_trade": "卖出后反手买回",
    "no_reason": "交易理由缺失",
}


def rule_label(rule: str) -> str:
    return RULE_LABELS.get(rule, rule)
