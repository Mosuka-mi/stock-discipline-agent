"""工具调用指纹：同一工具 + 规范化实参 → 同一个 sha256。

放在 service 层是为了能被纯函数测试覆盖，不依赖 chat 路由。
"""
from __future__ import annotations

import hashlib
import json


def canonical_arguments(raw: str | None) -> str:
    """解析 JSON 后按 sort_keys 重新序列化；非法 JSON 原样返回。

    这样模型把 {"a":1,"b":2} 写成 { "b": 2, "a": 1 } 不会被误判为两次调用。
    """
    text = raw or ""
    try:
        parsed = json.loads(text)
    except Exception:
        return text
    try:
        return json.dumps(parsed, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except Exception:
        return text


def tool_fingerprint(name: str, raw_arguments: str | None) -> str:
    canonical = canonical_arguments(raw_arguments)
    return hashlib.sha256(f"{name}|{canonical}".encode("utf-8")).hexdigest()
