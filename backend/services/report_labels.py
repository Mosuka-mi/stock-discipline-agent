"""报告展示用的人话标签与规则元信息。

规则 id 是稳定契约，不直接给用户看；周报/月报、前端 chips 和模型
叙事里提到规则时，一律用这里的中文名。

RULE_LEVEL / RULE_CATEGORY 是评分库 trade_discipline.rules 的轻量镜像：
报告层只吃库里冻结的 hits / thresholds，不重新跑评分，但需要按「命中级别」
和「扣分类别」做分组统计。新增规则时两处都要登记（有测试守着报告口径）。
"""

from __future__ import annotations

from typing import Any

RULE_LABELS: dict[str, str] = {
    "chase_day_surge": "追当日暴涨",
    "far_above_ma20": "偏离20日线过大",
    "far_above_year_line": "偏离年线过大",
    "chase_top": "追在日内高点",
    "over_position": "单票仓位超限",
    "overtrade": "单日交易过多",
    "panic_sell": "恐慌卖出",
    "late_stop_loss": "拖延止损",
    "severe_stop_loss": "严重止损失控",
    "revenge_trade": "卖出后反手买回",
    "no_reason": "交易理由缺失",
    "averaging_down": "左侧亏损补仓",
    "over_total_position": "总仓位超限",
    "over_sector_position": "板块仓位超限",
    "plan_price_deviation": "偏离计划价追单",
}

# 与 trade_discipline.rules_v2 的规则注册顺序一致：报告里的规则覆盖表按此排序
RULE_ORDER: tuple[str, ...] = (
    "chase_day_surge",
    "far_above_ma20",
    "far_above_year_line",
    "panic_sell",
    "chase_top",
    "over_position",
    "late_stop_loss",
    "severe_stop_loss",
    "revenge_trade",
    "overtrade",
    "no_reason",
    "averaging_down",
    "over_total_position",
    "over_sector_position",
    "plan_price_deviation",
)

# 命中级别（按 v2 默认口径；实际报告优先使用冻结在 hit 里的 level）
RULE_LEVELS: dict[str, str] = {
    "chase_day_surge": "warn",
    "far_above_ma20": "warn",
    "far_above_year_line": "warn",
    "panic_sell": "violation",
    "chase_top": "warn",
    "over_position": "violation",
    "late_stop_loss": "violation",
    "severe_stop_loss": "violation",
    "revenge_trade": "violation",
    "overtrade": "warn",
    "no_reason": "note",
    "averaging_down": "violation",
    "over_total_position": "violation",
    "over_sector_position": "warn",
    "plan_price_deviation": "warn",
}

# 命中的扣分类别（默认 v2；v1 历史流水通过 RULE_CATEGORY_BY_VERSION["v1"] 读取）
RULE_CATEGORY_V1: dict[str, str] = {
    "chase_day_surge": "chase",
    "far_above_ma20": "chase",
    "far_above_year_line": "chase",
    "chase_top": "chase",
    "over_position": "position",
    "overtrade": "position",
    "panic_sell": "exit",
    "late_stop_loss": "exit",
    "revenge_trade": "behavior",
    "no_reason": "record",
}

RULE_CATEGORY: dict[str, str] = {
    "chase_day_surge": "chase",
    "far_above_ma20": "chase",
    "far_above_year_line": "chase",
    "chase_top": "chase",
    "plan_price_deviation": "chase",
    "over_position": "position",
    "averaging_down": "position",
    "over_total_position": "position",
    "over_sector_position": "position",
    "panic_sell": "exit",
    "late_stop_loss": "exit",
    "severe_stop_loss": "exit",
    "revenge_trade": "behavior",
    "overtrade": "behavior",
    "no_reason": "record",
}

RULE_CATEGORY_BY_VERSION: dict[str, dict[str, str]] = {
    "v1": RULE_CATEGORY_V1,
    "v2": RULE_CATEGORY,
}

# 默认分类预算（与 trade_discipline.schema 保持一致）
DEFAULT_CATEGORY_BUDGET_V1: dict[str, int] = {
    "chase": 30,
    "position": 25,
    "exit": 25,
    "behavior": 25,
    "record": 5,
}

DEFAULT_CATEGORY_BUDGET: dict[str, int] = {
    "chase": 30,
    "position": 35,
    "exit": 45,
    "behavior": 35,
    "record": 5,
}

DEFAULT_CATEGORY_BUDGET_BY_VERSION: dict[str, dict[str, int]] = {
    "v1": DEFAULT_CATEGORY_BUDGET_V1,
    "v2": DEFAULT_CATEGORY_BUDGET,
}

LEVEL_LABELS: dict[str, str] = {
    "violation": "硬性违规",
    "warn": "提示级",
    "note": "提醒级",
}


def rule_label(rule: str) -> str:
    return RULE_LABELS.get(rule, rule)


def hit_level(hit: dict[str, Any]) -> str:
    """取一条命中的级别；旧流水缺 level 字段时按规则表兜底（未知规则按 violation 保守处理）。"""
    level = hit.get("level")
    if level:
        return str(level)
    return RULE_LEVELS.get(str(hit.get("rule") or ""), "violation")


def rule_level(rule: str) -> str:
    return RULE_LEVELS.get(rule, "violation")
