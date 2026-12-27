"""周报聚合：把一周的流水 + 后验收益算成一份统计。

刻意保持纯函数：入参是已经查好的列表，出参是可直接序列化的 dict。
不查库、不联网，所以边界（空周、样本不足、窗口未满）都能离线测。

三条口径必须先说清，否则数字会骗人：
1. 「合规 vs 违规」的收益对照只统计买入笔——卖出笔的 ret_t5 含义是
   「卖出之后股价怎么走」，和买入持有收益不是一回事，混在一起求平均是错的；
2. 合规按「零命中」定义（hits 为空 = clean，任意命中 = violated）。
   verdict=ok 仍可能包含 warn/note 级命中（如单独命中 chase_top 15 分 → 85 分），
   用 verdict 分组会把追高交易当成合规组；
3. 任一组样本少于 min_sample 时不给对照结论，只给明细。
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta

from services.near_miss import build_near_miss
from services.report_labels import (
    DEFAULT_CATEGORY_BUDGET,
    DEFAULT_CATEGORY_BUDGET_BY_VERSION,
    RULE_CATEGORY,
    RULE_CATEGORY_BY_VERSION,
    RULE_LABELS,
    RULE_ORDER,
    hit_level,
    rule_label,
    rule_level,
)

DEFAULT_MIN_SAMPLE = 5


def _day(ts) -> date:
    if isinstance(ts, datetime):
        return ts.date()
    if isinstance(ts, date):
        return ts
    return datetime.fromisoformat(str(ts)).date()


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 2) if values else None


def _hits(row: dict) -> list[dict]:
    return row.get("hits") or []


def _row_kind(row: dict) -> str:
    """把一笔交易按命中级别分类：clean / warn_only / violation_hit。"""
    hits = _hits(row)
    if not hits:
        return "clean"
    if any(hit_level(h) == "violation" for h in hits):
        return "violation_hit"
    return "warn_only"


def _group_stats(rows: list[dict]) -> dict | None:
    """一组交易的收益概览；没有 T+5 样本时返回 None（与旧口径保持一致）。"""
    rets = [r["ret_t5"] for r in rows if r.get("ret_t5") is not None]
    if not rets:
        return None

    rets1 = [r["ret_t1"] for r in rows if r.get("ret_t1") is not None]
    rets3 = [r["ret_t3"] for r in rows if r.get("ret_t3") is not None]
    rets20 = [r["ret_t20"] for r in rows if r.get("ret_t20") is not None]
    excess = [r["excess_t5"] for r in rows if r.get("excess_t5") is not None]
    dds = [r["max_dd_5"] for r in rows if r.get("max_dd_5") is not None]

    return {
        "n": len(rets),
        "n_rows": len(rows),
        "mean_ret_t5": _mean(rets),
        # ret_t5 恰好为 0 不算赢：持平既没赚也没亏，计入胜率会虚高
        "win_rate_pct": round(sum(1 for r in rets if r > 0) / len(rets) * 100, 1),
        "n_ret_t1": len(rets1),
        "mean_ret_t1": _mean(rets1),
        "n_ret_t3": len(rets3),
        "mean_ret_t3": _mean(rets3),
        "n_ret_t20": len(rets20),
        "mean_ret_t20": _mean(rets20),
        "win_rate_t20_pct": (
            round(sum(1 for r in rets20 if r > 0) / len(rets20) * 100, 1)
            if rets20 else None
        ),
        "n_excess_t5": len(excess),
        "mean_excess_t5": _mean(excess),
        "win_rate_excess_t5_pct": (
            round(sum(1 for r in excess if r > 0) / len(excess) * 100, 1)
            if excess else None
        ),
        "n_max_dd_5": len(dds),
        "mean_max_dd_5": _mean(dds),
    }


def _score_stats(rows: list[dict]) -> dict:
    scores = [int(r["score"]) for r in rows if r.get("score") is not None]
    if not scores:
        return {"mean": None, "min": None, "max": None}
    return {
        "mean": round(sum(scores) / len(scores), 1),
        "min": min(scores),
        "max": max(scores),
    }


def _row_budgets(row: dict) -> dict[str, int]:
    """从流水的阈值快照取分类预算；老流水没有快照时按 ruleset_version 退回默认值。"""
    rv = str(row.get("ruleset_version") or "v1")
    budgets = dict(DEFAULT_CATEGORY_BUDGET_BY_VERSION.get(rv, DEFAULT_CATEGORY_BUDGET))
    thresholds = row.get("thresholds") or {}
    if isinstance(thresholds, dict):
        for key, value in thresholds.items():
            if isinstance(key, str) and key.startswith("budget_"):
                try:
                    budgets[key[len("budget_"):]] = int(value)
                except (TypeError, ValueError):
                    continue
    return budgets


def _row_applied_penalty(row: dict) -> int:
    """实际扣分（按类别预算封顶后），优先用流水里冻结的 category_penalty。"""
    frozen = row.get("category_penalty")
    if isinstance(frozen, dict) and frozen:
        return sum(int(v or 0) for v in frozen.values())

    hits = _hits(row)
    if not hits:
        return 0
    budgets = _row_budgets(row)
    rv = str(row.get("ruleset_version") or "v1")
    cat_map = RULE_CATEGORY_BY_VERSION.get(rv, RULE_CATEGORY)
    by_category: dict[str, int] = {}
    for h in hits:
        rule = str(h.get("rule") or "")
        category = cat_map.get(rule, "other")
        by_category[category] = by_category.get(category, 0) + int(h.get("penalty") or 0)
    applied = 0
    for category, penalty in by_category.items():
        cap = budgets.get(category)
        applied += min(penalty, cap) if cap is not None else penalty
    return applied


def _sell_stats(rows: list[dict]) -> dict:
    """卖出笔单独统计：T+5 是「卖出之后股价怎么走」（卖飞 vs 避损）。"""
    sells = [r for r in rows if r.get("side") == "sell"]
    rets = [r["ret_t5"] for r in sells if r.get("ret_t5") is not None]
    pnls = [float(r["pnl_pct"]) for r in sells if r.get("pnl_pct") is not None]
    holds = [int(r["hold_days"]) for r in sells if r.get("hold_days") is not None]
    up = sum(1 for r in rets if r > 0)
    down = sum(1 for r in rets if r < 0)
    return {
        "n": len(sells),
        "n_outcome": len(rets),
        "n_pending_t5": len(sells) - len(rets),
        "mean_post_sell_ret_t5": _mean(rets),
        # 卖后股价上涨 = 卖飞；卖后下跌 = 避损
        "post_sell_up_count": up,
        "post_sell_down_count": down,
        "post_sell_up_pct": round(up / len(rets) * 100, 1) if rets else None,
        "post_sell_down_pct": round(down / len(rets) * 100, 1) if rets else None,
        "n_pnl": len(pnls),
        "mean_pnl_pct": _mean(pnls),
        "win_rate_pnl_pct": (
            round(sum(1 for p in pnls if p > 0) / len(pnls) * 100, 1) if pnls else None
        ),
        "n_hold_days": len(holds),
        "mean_hold_days": round(sum(holds) / len(holds), 1) if holds else None,
    }


def _best_worst(rows: list[dict]) -> tuple[dict | None, dict | None]:
    """最好/最差一笔只在买入笔里选：卖出笔的 T+5 / max_dd_5 语义不同。"""
    buys = [r for r in rows if r.get("side") == "buy"]
    best = None
    ret_buys = [r for r in buys if r.get("ret_t5") is not None]
    if ret_buys:
        b = max(ret_buys, key=lambda r: r["ret_t5"])
        best = {
            "code": b.get("code"),
            "name": b.get("name"),
            "ret_t5": b["ret_t5"],
            "excess_t5": b.get("excess_t5"),
            "verdict": b.get("verdict"),
        }
    worst = None
    dd_buys = [r for r in buys if r.get("max_dd_5") is not None]
    if dd_buys:
        w = min(dd_buys, key=lambda r: r["max_dd_5"])
        worst = {
            "code": w.get("code"),
            "name": w.get("name"),
            "max_dd_5": w["max_dd_5"],
            "verdict": w.get("verdict"),
        }
    return best, worst


def _policy_summary(rows: list[dict]) -> dict:
    versions = sorted({r["policy_version"] for r in rows if r.get("policy_version") is not None})
    hashes = sorted({str(r["policy_hash"]) for r in rows if r.get("policy_hash")})
    rulesets = sorted({str(r["ruleset_version"]) for r in rows if r.get("ruleset_version")})
    return {
        "policy_versions": versions,
        "policy_hashes": hashes,
        "mixed_policy": len(versions) > 1 or len(rulesets) > 1,
        "policy_version_missing": sum(1 for r in rows if r.get("policy_version") is None),
        "ruleset_versions": rulesets,
    }


def _rule_coverage(rows: list[dict]) -> tuple[list[dict], int, int]:
    """规则留痕覆盖度：区分「通过」「不适用」与「因缺数据未参与判定」。

    返回 (coverage, missing_rule_audit, unmeasured_total)。
    优先消费 RuleAudit.status；无 status 字段的旧数据回退 actual/limit 判定。
    """
    stats: dict[str, dict] = {}
    missing_audit = 0
    for row in rows:
        audit = row.get("rule_audit")
        if not audit:
            missing_audit += 1
            continue
        for entry in audit:
            rule = entry.get("rule")
            if not rule:
                continue
            item = stats.setdefault(rule, {
                "rule": rule,
                "label": rule_label(rule),
                "level": rule_level(rule),
                "hits": 0,
                "readings": 0,
                "unmeasured": 0,
            })
            status = entry.get("status")
            if status == "hit":
                item["hits"] += 1
            elif status == "pass":
                item["readings"] += 1
            elif status == "skipped":
                item["unmeasured"] += 1
            elif status == "not_applicable":
                continue
            elif entry.get("outcome") == "hit":
                item["hits"] += 1
            elif entry.get("actual") is not None and entry.get("limit") is not None:
                item["readings"] += 1
            else:
                item["unmeasured"] += 1
    order = {rule: index for index, rule in enumerate(RULE_ORDER)}
    coverage = sorted(
        stats.values(),
        key=lambda item: (order.get(item["rule"], len(order)), item["rule"]),
    )
    unmeasured_total = sum(item["unmeasured"] for item in coverage)
    return coverage, missing_audit, unmeasured_total


def _near_miss(rows: list[dict]) -> dict:
    audit_rows = [
        {
            "id": r.get("id"),
            "ts": r.get("ts"),
            "code": r.get("code"),
            "rule_audit": r.get("rule_audit") or [],
        }
        for r in rows
    ]
    return build_near_miss(audit_rows)


def _pending_summary(rows: list[dict]) -> tuple[int, int, int, str | None]:
    pending = sum(1 for r in rows if r.get("ret_t5") is None)
    pending_t20 = sum(1 for r in rows if r.get("ret_t20") is None)
    not_computed = sum(1 for r in rows if r.get("outcome_computed") is False)
    updated = [str(r["outcome_computed_at"]) for r in rows if r.get("outcome_computed_at")]
    return pending, pending_t20, not_computed, max(updated) if updated else None


def _outcome_summary(rows: list[dict], min_sample: int) -> dict:
    """零命中 vs 任意命中（仅买入笔）。ok/bad 是旧字段名，语义已改为 clean/violated。"""
    buys = [r for r in rows if r.get("side") == "buy"]
    ok_stats = _group_stats([r for r in buys if not _hits(r)])
    bad_stats = _group_stats([r for r in buys if _hits(r)])
    comparable = bool(
        ok_stats and bad_stats
        and ok_stats["n"] >= min_sample and bad_stats["n"] >= min_sample
    )
    bench_pairs = [
        r for r in buys
        if r.get("ret_t5") is not None and r.get("bench_ret_t5") is not None
    ]
    bench_rets = [r["bench_ret_t5"] for r in bench_pairs]
    excess = [r["excess_t5"] for r in buys if r.get("excess_t5") is not None]
    return {
        "grouping": "zero_hit",
        "ok": ok_stats,
        "bad": bad_stats,
        "clean": ok_stats,
        "violated": bad_stats,
        "bench_mean_ret_t5": _mean(bench_rets),
        "bench_mean_excess_t5": _mean(excess),
        "bench_n": len(bench_rets),
        "comparable": comparable,
    }


def _compliance_summary(rows: list[dict], min_sample: int) -> dict:
    ok_rows = [r for r in rows if r.get("verdict") == "ok"]
    risky_rows = [r for r in rows if r.get("verdict") == "risky"]
    violation_rows = [r for r in rows if r.get("verdict") == "violation"]
    kinds = Counter(_row_kind(r) for r in rows)
    clean = kinds.get("clean", 0)
    warn_only = kinds.get("warn_only", 0)
    violation_hits = kinds.get("violation_hit", 0)
    total = len(rows)
    return {
        "ok": len(ok_rows),
        "risky": len(risky_rows),
        "violation": len(violation_rows),
        # rate_pct 保留旧语义（verdict=ok 占比）；真正的「零命中」看 clean_rate_pct
        "rate_pct": round(len(ok_rows) / total * 100, 1) if total else None,
        "verdict_rate_pct": round(len(ok_rows) / total * 100, 1) if total else None,
        "clean": clean,
        "warn_only": warn_only,
        "violation_hits": violation_hits,
        "clean_rate_pct": round(clean / total * 100, 1) if total else None,
        "insufficient_sample": total < min_sample,
    }


def _top_rules(rows: list[dict]) -> tuple[list[dict], int, int]:
    counter: Counter[str] = Counter()
    penalty_sum: Counter[str] = Counter()
    levels: dict[str, str] = {}
    for r in rows:
        for h in _hits(r):
            rule = h.get("rule")
            if not rule:
                continue
            counter[rule] += 1
            penalty_sum[rule] += int(h.get("penalty") or 0)
            levels[rule] = hit_level(h)
    top_rules = [
        {
            "rule": rule,
            "label": rule_label(rule),
            "level": levels.get(rule) or rule_level(rule),
            "count": n,
            "penalty_sum": penalty_sum[rule],
        }
        for rule, n in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    return top_rules, sum(counter.values()), sum(penalty_sum.values())


def _data_gaps(
    *,
    rows: list[dict],
    compliance: dict,
    pending: int,
    pending_t20: int,
    not_computed: int,
    min_sample: int,
    outcome: dict,
    policy: dict,
    missing_audit: int,
    unmeasured_total: int,
    demo_count: int,
    unit: str,
) -> list[str]:
    gaps: list[str] = []
    if pending:
        gaps.append(f"{pending} 笔交易的 T+5 尚未满窗口。")
    if not_computed:
        gaps.append(f"{not_computed} 笔交易尚未计算后验收益，请先刷新后验收益。")
    if pending_t20:
        gaps.append(f"{pending_t20} 笔交易的 T+20 尚未满窗口。")
    if compliance.get("insufficient_sample"):
        gaps.append(f"{unit}样本不足（少于 {min_sample} 笔），合规率与收益对照仅作参考。")
    if rows and not outcome.get("comparable"):
        gaps.append(f"合规组与违规组样本未同时达到 {min_sample} 笔，收益对照仅作明细。")
    if policy.get("mixed_policy"):
        versions = "、".join(f"v{v}" for v in policy.get("policy_versions") or [])
        rulesets = "、".join(policy.get("ruleset_versions") or [])
        if len(policy.get("ruleset_versions") or []) > 1:
            gaps.append(
                f"{unit}跨规则集版本（{rulesets}）"
                + (f"与策略版本（{versions}）" if versions else "")
                + "，评分与合规率不可直接比较。"
            )
        else:
            gaps.append(
                f"{unit}跨 {len(policy.get('policy_versions') or [])} 个策略版本（{versions}），评分与合规率不可直接比较。"
            )
    if policy.get("policy_version_missing"):
        gaps.append(f"{policy['policy_version_missing']} 笔流水缺少策略版本记录。")
    if missing_audit:
        gaps.append(f"{missing_audit} 笔流水没有规则留痕（rule_audit），规则覆盖度不完整。")
    if unmeasured_total:
        gaps.append(f"{unmeasured_total} 笔次规则因缺少数据未参与判定，零命中不等于全部规则通过。")
    if demo_count:
        gaps.append(f"{unit}包含 {demo_count} 笔 [演示] 模拟交易：行情真实、决策为模拟。")
    return gaps


def _by_day(rows: list[dict], week_start: date) -> list[dict]:
    out = []
    for i in range(7):
        day = week_start + timedelta(days=i)
        same = [r for r in rows if _day(r["ts"]) == day]
        out.append({
            "date": day.isoformat(),
            "weekday": day.isoweekday(),
            "total": len(same),
            "buy": sum(1 for r in same if r.get("side") == "buy"),
            "sell": sum(1 for r in same if r.get("side") == "sell"),
            "flagged": sum(1 for r in same if r.get("verdict") != "ok"),
            "clean": sum(1 for r in same if not _hits(r)),
        })
    return out


def _by_stock(rows: list[dict]) -> list[dict]:
    groups: dict[str, dict] = {}
    for r in rows:
        code = r.get("code") or "?"
        item = groups.setdefault(code, {
            "code": code, "name": r.get("name"), "count": 0,
            "flagged": 0, "clean": 0, "penalty_sum": 0,
        })
        item["count"] += 1
        if r.get("verdict") != "ok":
            item["flagged"] += 1
        if not _hits(r):
            item["clean"] += 1
        item["penalty_sum"] += sum(int(h.get("penalty") or 0) for h in _hits(r))
    return sorted(groups.values(), key=lambda x: (-x["count"], x["code"]))


def _empty_common(rows: list[dict], min_sample: int) -> dict:
    """空周/空月共用的新字段默认值。"""
    policy = _policy_summary(rows)
    coverage, missing_audit, unmeasured_total = _rule_coverage(rows)
    return {
        "compliance": {
            "ok": 0, "risky": 0, "violation": 0, "rate_pct": None,
            "verdict_rate_pct": None, "clean": 0, "warn_only": 0,
            "violation_hits": 0, "clean_rate_pct": None,
            "insufficient_sample": True,
        },
        "outcome": {
            "grouping": "zero_hit", "ok": None, "bad": None,
            "clean": None, "violated": None, "bench_mean_ret_t5": None,
            "bench_mean_excess_t5": None, "bench_n": 0, "comparable": False,
        },
        "pending": 0, "pending_t20": 0, "not_computed": 0,
        "outcome_updated_at": None,
        "best_trade": None, "worst_trade": None,
        "sell_side": _sell_stats(rows),
        "top_rules": [], "hits_total": 0, "penalty_total": 0,
        "raw_penalty_total": 0, "applied_penalty_total": 0,
        "rule_coverage": coverage,
        "missing_rule_audit": missing_audit,
        "unmeasured_total": unmeasured_total,
        "near_miss": _near_miss(rows),
        "policy_versions": policy["policy_versions"],
        "policy_hashes": policy["policy_hashes"],
        "mixed_policy": policy["mixed_policy"],
        "policy_version_missing": policy["policy_version_missing"],
        "ruleset_versions": policy["ruleset_versions"],
        "demo_count": 0,
        "data_gaps": [],
        "rule_labels": RULE_LABELS,
    }


def build_weekly(
    trades: list[dict],
    week_start: date,
    min_sample: int = DEFAULT_MIN_SAMPLE,
) -> dict:
    """trades 每项需含：ts / code / name / side / verdict / hits / ret_t5(可 None) /
    bench_ret_t5(可 None) / max_dd_5(可 None) / window_complete(可 None)。

    可选增强字段（由 trade_rows.to_weekly_row 提供）：id / rule_audit /
    policy_version / thresholds / category_penalty / ret_t1/t3/t20 / excess_t5 /
    outcome_computed / outcome_computed_at。
    """
    week_end = week_start + timedelta(days=6)
    rows = [t for t in trades if week_start <= _day(t["ts"]) <= week_end]

    if not rows:
        return {
            "week": {"start": week_start.isoformat(), "end": week_end.isoformat(),
                     "iso_week": week_start.isocalendar()[1]},
            "count": {"total": 0, "buy": 0, "sell": 0},
            "score": {"mean": None, "min": None, "max": None},
            "by_day": _by_day(rows, week_start),
            "by_stock": [],
            **_empty_common(rows, min_sample),
        }

    compliance = _compliance_summary(rows, min_sample)
    outcome = _outcome_summary(rows, min_sample)
    top_rules, hits_total, penalty_total = _top_rules(rows)
    applied_penalty_total = sum(_row_applied_penalty(r) for r in rows)
    best, worst = _best_worst(rows)
    pending, pending_t20, not_computed, updated_at = _pending_summary(rows)
    policy = _policy_summary(rows)
    coverage, missing_audit, unmeasured_total = _rule_coverage(rows)
    demo_count = sum(
        1 for r in rows if str(r.get("reason") or "").startswith("[演示]")
    )
    data_gaps = _data_gaps(
        rows=rows, compliance=compliance, pending=pending, pending_t20=pending_t20,
        not_computed=not_computed, min_sample=min_sample, outcome=outcome,
        policy=policy, missing_audit=missing_audit,
        unmeasured_total=unmeasured_total, demo_count=demo_count, unit="本周",
    )

    return {
        "week": {"start": week_start.isoformat(), "end": week_end.isoformat(),
                 "iso_week": week_start.isocalendar()[1]},
        "count": {
            "total": len(rows),
            "buy": sum(1 for r in rows if r.get("side") == "buy"),
            "sell": sum(1 for r in rows if r.get("side") == "sell"),
        },
        "compliance": compliance,
        "top_rules": top_rules,
        "outcome": outcome,
        "pending": pending,
        "pending_t20": pending_t20,
        "not_computed": not_computed,
        "outcome_updated_at": updated_at,
        "best_trade": best,
        "worst_trade": worst,
        "sell_side": _sell_stats(rows),
        "score": _score_stats(rows),
        "by_day": _by_day(rows, week_start),
        "by_stock": _by_stock(rows),
        "hits_total": hits_total,
        "penalty_total": penalty_total,
        "raw_penalty_total": penalty_total,
        "applied_penalty_total": applied_penalty_total,
        "rule_coverage": coverage,
        "missing_rule_audit": missing_audit,
        "unmeasured_total": unmeasured_total,
        "near_miss": _near_miss(rows),
        "policy_versions": policy["policy_versions"],
        "policy_hashes": policy["policy_hashes"],
        "mixed_policy": policy["mixed_policy"],
        "policy_version_missing": policy["policy_version_missing"],
        "ruleset_versions": policy["ruleset_versions"],
        "demo_count": demo_count,
        "data_gaps": data_gaps,
        "rule_labels": RULE_LABELS,
    }
