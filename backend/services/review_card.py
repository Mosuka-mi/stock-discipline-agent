"""可验证复盘卡：把一笔交易的证据、策略指纹与审计链证明汇成一页。

纯函数：入参是 TradeLog.to_dict() 的结果与证明信息，不查库不联网。
Markdown 可直接复制/导出，也可以从结构化字段重新排版。
"""
from __future__ import annotations

from typing import Any

from services.report_labels import LEVEL_LABELS, rule_label
from trade_discipline.near_miss import proximity

VERDICT_LABELS = {"ok": "合规", "risky": "警示", "violation": "违规"}
NEAR_MISS_BAND = 0.20


def _fmt(value, suffix: str = "") -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        text = f"{value:g}"
    else:
        text = str(value)
    return f"{text}{suffix}"


def _near_misses(rule_audit: list[dict] | None) -> list[dict]:
    out = []
    for entry in rule_audit or []:
        if entry.get("outcome") != "pass":
            continue
        near = proximity(entry.get("rule"), entry.get("actual"), entry.get("limit"))
        if near is None or near < 1.0 - NEAR_MISS_BAND:
            continue
        out.append({
            "rule": entry["rule"],
            "label": rule_label(entry["rule"]),
            "actual": entry.get("actual"),
            "limit": entry.get("limit"),
            "proximity": round(near, 4),
        })
    out.sort(key=lambda x: (-x["proximity"], x["rule"]))
    return out


def _proof_markdown(proof: dict[str, Any]) -> list[str]:
    lines = ["## 可验证性"]
    lines.append(
        f"- 策略版本：v{proof.get('policy_version') if proof.get('policy_version') is not None else '—'}"
        f" · 策略指纹：`{proof.get('policy_hash') or '—'}`"
    )
    lines.append(f"- 规则集版本：{proof.get('ruleset_version') or '—'}")
    if proof.get("audit_seq") is None:
        lines.append("- 审计链：这笔流水未入链（历史遗留或未执行回填）")
    else:
        lines.append(
            f"- 审计链序号：#{proof['audit_seq']} · 记录哈希：`{proof.get('record_hash') or '—'}`"
        )
        consistent = proof.get("self_consistent")
        lines.append(
            "- 本笔自校验："
            + ("通过（记录哈希与冻结字段一致）" if consistent else "未通过（记录哈希与冻结字段不一致）")
        )
        if proof.get("chain_verified"):
            lines.append(f"- 整链校验：通过（已检查 {proof.get('checked_count')} 条）")
        else:
            reason = proof.get("chain_reason") or (
                f"第一条断链在第 {proof.get('first_break_at')} 条"
                if proof.get("first_break_at") else "整链校验未通过"
            )
            lines.append(f"- 整链校验：未通过（{reason}）")
    return lines


def build_trade_card(trade: dict[str, Any], *, proof: dict[str, Any] | None = None) -> dict[str, Any]:
    """交易流水 → 复盘卡（结构化字段 + Markdown）。"""
    proof = dict(proof or {})
    for key in ("policy_version", "policy_hash", "ruleset_version"):
        proof.setdefault(key, trade.get(key))

    hits = trade.get("hits") or []
    near = _near_misses(trade.get("rule_audit"))
    side_label = "买入" if trade.get("side") == "buy" else "卖出"
    verdict = trade.get("verdict") or ""
    verdict_label = VERDICT_LABELS.get(verdict, verdict or "—")
    ts = trade.get("ts") or "—"
    raw_penalty = trade.get("raw_penalty")
    if raw_penalty is None:
        raw_penalty = sum(int(h.get("penalty") or 0) for h in hits)

    snapshot_line = (
        f"快照 {_fmt(trade.get('snapshot_date') or ts[:10])}："
        f"当日涨跌 {_fmt(trade.get('day_change'), '%')} · "
        f"距 MA20 {_fmt(trade.get('ma20_dev'), '%')} · "
        f"日内 {_fmt(trade.get('day_low'))}~{_fmt(trade.get('day_high'))}"
    )
    position_line = (
        f"{_fmt(trade.get('price'))} 元 × {_fmt(trade.get('qty'))} 股 · "
        f"仓位 {_fmt(trade.get('position_pct_after'), '%')}"
    )
    if trade.get("pnl_pct") is not None or trade.get("hold_days") is not None:
        position_line += (
            f" · 盈亏 {_fmt(trade.get('pnl_pct'), '%')} · 持有 {_fmt(trade.get('hold_days'), ' 天')}"
        )

    md: list[str] = []
    md.append("# 交易纪律复盘卡")
    md.append("")
    md.append(f"**{trade.get('name') or ''} {trade.get('code') or ''} · {side_label}**  {ts}")
    md.append("")
    md.append(f"评分 **{trade.get('score')}/100**（{verdict_label}） · 原始扣分 {_fmt(raw_penalty)}")
    md.append("")
    md.append(f"- {position_line}")
    md.append(f"- {snapshot_line}")
    if trade.get("reason"):
        md.append(f"- 下单理由：{trade['reason']}")
    md.append("")
    md.append("## 命中规则")
    if not hits:
        md.append("没有命中任何纪律规则。")
    else:
        for h in hits:
            level = LEVEL_LABELS.get(h.get("level") or "", h.get("level") or "")
            md.append(
                f"- **{rule_label(h.get('rule', ''))}** `{h.get('rule')}`"
                f"（{level}，-{h.get('penalty')}）：{h.get('evidence')}"
            )
            if h.get("advice"):
                md.append(f"  - 建议：{h['advice']}")
    if near:
        md.append("")
        md.append("## 通过但接近阈值")
        for n in near[:5]:
            md.append(
                f"- {n['label']}：实际 {_fmt(n['actual'])} / 阈值 {_fmt(n['limit'])}"
                f"（接近度 {round(n['proximity'] * 100)}%）"
            )
    md.append("")
    md.extend(_proof_markdown(proof))

    return {
        "trade_id": trade.get("id"),
        "code": trade.get("code"),
        "name": trade.get("name"),
        "side": trade.get("side"),
        "ts": ts,
        "price": trade.get("price"),
        "qty": trade.get("qty"),
        "reason": trade.get("reason"),
        "score": trade.get("score"),
        "verdict": verdict,
        "verdict_label": verdict_label,
        "raw_penalty": raw_penalty,
        "snapshot_date": trade.get("snapshot_date") or (ts[:10] if ts else None),
        "day_change": trade.get("day_change"),
        "ma20_dev": trade.get("ma20_dev"),
        "day_high": trade.get("day_high"),
        "day_low": trade.get("day_low"),
        "position_pct_after": trade.get("position_pct_after"),
        "pnl_pct": trade.get("pnl_pct"),
        "hold_days": trade.get("hold_days"),
        "hits": hits,
        "near_misses": near,
        "proof": proof,
        "markdown": "\n".join(md),
    }
