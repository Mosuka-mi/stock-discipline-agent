"""周报沉淀：把 build_weekly 的统计结果转成一条可入库的复盘结论。

纯函数，不连库、不联网。刻意不调模型：
- 结论要成为长期记忆，必须可核对、可复现；
- 叙事归 postmortem 的 LLM，周报只做确定性汇总。
"""

from __future__ import annotations

from datetime import date

__all__ = ["build_weekly_reflection"]


def _pct(value) -> str:
    return f"{value:+.1f}%" if value is not None else "—"


def build_weekly_reflection(report: dict, min_sample: int = 5) -> str:
    """report 是 services.weekly_report.build_weekly 的输出。

    返回一句数据化结论；空周返回空字符串（调用方不写记忆）。
    样本不足时明确写「不评估/不下结论」，绝不把 n 很小的均值写成规律。
    """
    week = report.get("week") or {}
    start = week.get("start") or ""
    try:
        iso = date.fromisoformat(start).isocalendar()
        label = f"{iso.year}-W{iso.week:02d}"
    except (TypeError, ValueError):
        label = start or "本周"

    count = report.get("count") or {}
    total = int(count.get("total") or 0)
    if total == 0:
        return ""

    comp = report.get("compliance") or {}
    clean = comp.get("clean")
    if clean is None:
        clean = comp.get("ok") or 0
    warn_only = int(comp.get("warn_only") or 0)
    violation_hits = comp.get("violation_hits")
    if violation_hits is None:
        violation_hits = comp.get("violation") or 0
    rate = comp.get("clean_rate_pct")
    if rate is None:
        rate = comp.get("rate_pct")

    if comp.get("insufficient_sample"):
        parts = [
            f"{label} 共 {total} 笔（买 {count.get('buy', 0)} / 卖 {count.get('sell', 0)}）",
            f"零命中 {clean} 笔、仅提示级 {warn_only} 笔、含硬性违规 {violation_hits} 笔；"
            f"样本不足 {min_sample} 笔，不评估合规率",
        ]
    else:
        parts = [
            f"{label} 共 {total} 笔（买 {count.get('buy', 0)} / 卖 {count.get('sell', 0)}）",
            f"零命中 {clean} 笔、仅提示级 {warn_only} 笔、含硬性违规 {violation_hits} 笔"
            f"（零命中合规率 {rate}%）",
        ]

    top_rules = report.get("top_rules") or []
    if top_rules:
        rules_text = "、".join(f"{r['rule']}×{r['count']}" for r in top_rules[:3])
        parts.append(f"主要命中：{rules_text}")

    outcome = report.get("outcome") or {}
    ok_stats, bad_stats = outcome.get("ok"), outcome.get("bad")
    if ok_stats and bad_stats:
        contrast = (
            f"合规组 T+5 均值 {_pct(ok_stats.get('mean_ret_t5'))}（n={ok_stats.get('n')}）"
            f" vs 违规组 {_pct(bad_stats.get('mean_ret_t5'))}（n={bad_stats.get('n')}）"
        )
        if not outcome.get("comparable"):
            contrast += "，样本不足，仅记录不下结论"
        parts.append(contrast)

    worst = report.get("worst_trade")
    if worst:
        name = f" {worst.get('name')}" if worst.get("name") else ""
        parts.append(
            f"本周最大回撤 {worst.get('code')}{name}"
            f"（max_dd_5 {_pct(worst.get('max_dd_5'))}）"
        )

    pending = int(report.get("pending") or 0)
    if pending:
        parts.append(f"另有 {pending} 笔 T+5 窗口未满")

    return "；".join(parts) + "。"