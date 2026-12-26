"""AI 周报/月报共用的输出护栏。

只做三件事：解析 JSON、拦截越界表述、核对数字是否来自输入。
不联网、不查库，周报和月报各自保留字段与 prompt。
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

DISCLAIMER = "本报告由规则统计与模型叙事生成，不构成投资建议；行情与评分均可追溯。"

ADVICE = re.compile(
    r"(?:建议|应当|应该|务必|推荐)[^。；\n]{0,8}?(?:买入|卖出|加仓|减仓|清仓|抄底|追高|目标价|止损价)"
    r"|目标价|止损价"
)

# 前面不是数字/字母时才把 '-' 当负号：日期 2026-09-07 里的 -09 不是数字 -9
NUMBER = re.compile(r"(?<![\dA-Za-z])-?\d+(?:\.\d+)?")


def display_report(report: dict) -> dict:
    """喂模型前把内部规则 id 换成中文标签，避免模型复述 chase_top 这类变量名。"""
    out = {k: v for k, v in report.items() if k != "rule_labels"}
    if "top_rules" in out:
        out["top_rules"] = [
            {
                "label": r.get("label") or r.get("rule"),
                "count": r.get("count"),
                "penalty_sum": r.get("penalty_sum"),
            }
            for r in out["top_rules"] or []
        ]
    return out


def extract_json(text: str) -> dict:
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE)
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型输出里没有 JSON 对象")
    try:
        payload = json.loads(raw[start:end + 1])
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON 无法解析：{exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("顶层必须是对象")
    return payload


def norm_number(token: str) -> str:
    token = token.strip().replace(",", "").replace("%", "").replace("+", "")
    try:
        value = float(token)
    except ValueError:
        return token
    if value == int(value):
        return str(int(value))
    return f"{value:.4f}".rstrip("0").rstrip(".")


def allowed_numbers(*payloads: Any) -> set[str]:
    """输入里出现过的数字 + 输入数字两两的和/差/均值。

    后者用于环比差值（本周 70 - 上周 5 = 多 65 分）。日期里的 2026-09-07
    不会被拆成负数；0~31 等序数/星期整数直接放行。
    """
    allowed: set[str] = set()
    for payload in payloads:
        blob = json.dumps(payload, ensure_ascii=False, default=str)
        allowed |= {norm_number(x) for x in NUMBER.findall(blob)}

    values = []
    for token in allowed:
        try:
            values.append(float(token))
        except ValueError:
            continue
    derived: set[str] = set()
    for i, a in enumerate(values):
        for b in values[i + 1:]:
            derived.add(norm_number(str(a + b)))
            derived.add(norm_number(str(a - b)))
            derived.add(norm_number(str(b - a)))
            derived.add(norm_number(str(round((a + b) / 2, 4))))
    allowed |= derived

    allowed |= {str(i) for i in range(0, 32)}
    allowed |= {"100", "250", "20", "10", "5", "3"}
    return allowed


def check_texts(payload: dict, fields: tuple[str, ...], report: dict, trades: list[dict],
                prev_report: dict | None = None) -> None:
    """共用校验：不给买卖建议，数字必须来自输入（含上月/上周与简单差值）。"""
    for field in fields:
        value = payload[field]
        texts = [value] if isinstance(value, str) else value
        for item in texts:
            if ADVICE.search(item):
                raise ValueError(f"{field} 含买卖建议/目标价，违反边界")

    allowed = allowed_numbers(report, trades, prev_report)
    for field in fields:
        value = payload[field]
        texts = [value] if isinstance(value, str) else value
        for item in texts:
            for token in NUMBER.findall(item):
                if norm_number(token) not in allowed:
                    raise ValueError(f"{field} 出现输入里没有的数字 {token}")


_client = None


def get_client():
    global _client
    if _client is None:
        from services.llm_config import create_chat_client

        _client = create_chat_client()
    if _client is None:
        raise RuntimeError("LLM 未配置（请设置 LLM_API_KEY 或 OPENAI_API_KEY）")
    return _client
