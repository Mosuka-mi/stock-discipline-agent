"""统一的 LLM / Embedding / 联网搜索配置解析（OpenAI-compatible 优先，向后兼容旧 Qwen_* 变量）。

设计目标：
1. 任意 OpenAI 兼容网关开箱即用（DeepSeek / OpenAI / 公共 DashScope / Ollama）；
2. 未配置任何 API Key 时进入 Zero-LLM 模式：模块导入不崩溃，盘前预检、交割单导入、
   规则评分、复盘卡、审计链、持仓与行情直连等纯确定性能力全部可用；
3. 完全向后兼容旧 `.env` 中的 Qwen_API_KEY / Qwen_CHAT_BASE_URL / Qwen_EMBEDDING_* / MODEL。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

# 独立运行时也能加载 backend/.env；若主进程已加载则无副作用
load_dotenv(Path(__file__).resolve().parents[1] / ".env")

DEFAULT_CHAT_MODEL = "qwen-plus"
DEFAULT_EMBEDDING_MODEL = "text-embedding-v4"


def _first_env(*names: str) -> str:
    for name in names:
        val = (os.getenv(name) or "").strip()
        if val:
            return val
    return ""


def chat_api_key() -> str:
    """聊天模型 API Key：LLM_API_KEY > OPENAI_API_KEY > Qwen_API_KEY。"""
    return _first_env("LLM_API_KEY", "OPENAI_API_KEY", "Qwen_API_KEY")


def chat_base_url() -> str | None:
    """聊天模型 Base URL：LLM_BASE_URL > OPENAI_BASE_URL > Qwen_CHAT_BASE_URL。"""
    val = _first_env("LLM_BASE_URL", "OPENAI_BASE_URL", "Qwen_CHAT_BASE_URL")
    return val.rstrip("/") if val else None


def chat_model(default: str = DEFAULT_CHAT_MODEL) -> str:
    """聊天模型名：LLM_MODEL > MODEL > 默认值。"""
    return _first_env("LLM_MODEL", "MODEL") or default


def embedding_api_key() -> str:
    """Embedding API Key：EMBEDDING_API_KEY > Qwen_EMBEDDING_API_KEY > 聊天 Key。"""
    return _first_env("EMBEDDING_API_KEY", "Qwen_EMBEDDING_API_KEY") or chat_api_key()


def embedding_base_url() -> str | None:
    """Embedding Base URL（自动剥离尾部 /embeddings，避免 SDK 拼出双路径）。"""
    base = _first_env("EMBEDDING_BASE_URL", "Qwen_EMBEDDING_BASE_URL") or (chat_base_url() or "")
    base = base.rstrip("/")
    if base.endswith("/embeddings"):
        base = base[: -len("/embeddings")]
    return base or None


def embedding_model(default: str = DEFAULT_EMBEDDING_MODEL) -> str:
    """Embedding 模型名（需输出 1024 维，与 pgvector Vector(1024) 对齐）。"""
    return _first_env("EMBEDDING_MODEL") or default


def is_llm_configured() -> bool:
    """是否具备调用聊天模型所需的最小配置。"""
    return bool(chat_api_key())


def is_embedding_configured() -> bool:
    """是否具备调用 Embedding 所需的最小配置。"""
    return bool(embedding_api_key())


def search_provider() -> str:
    """解析联网搜索提供方：'tavily' | 'dashscope' | 'none'。

    可通过 SEARCH_PROVIDER 显式指定（auto/tavily/dashscope/none）：
    - auto（默认）：优先 TAVILY_API_KEY；否则若配置了 Qwen_WORKSPACE + API Key 则用 dashscope；
      都没有则返回 none（优雅降级，不阻塞启动）。
    """
    explicit = _first_env("SEARCH_PROVIDER").lower()
    if explicit in ("none", "off", "disabled", "0"):
        return "none"
    if explicit == "tavily":
        return "tavily" if _first_env("TAVILY_API_KEY") else "none"
    if explicit == "dashscope":
        has_ds = bool(_first_env("Qwen_WORKSPACE") and _first_env("Qwen_API_KEY", "LLM_API_KEY"))
        return "dashscope" if has_ds else "none"

    if _first_env("TAVILY_API_KEY"):
        return "tavily"
    if _first_env("Qwen_WORKSPACE") and _first_env("Qwen_API_KEY", "LLM_API_KEY"):
        return "dashscope"
    return "none"


def search_model() -> str:
    """DashScope 搜索模型名：SEARCH_MODEL > 聊天模型名。"""
    return _first_env("SEARCH_MODEL") or chat_model()


def create_chat_client(*, timeout: Any = None, max_retries: int = 2):
    """构造 OpenAI-compatible 异步客户端；未配置 Key 时返回 None（Zero-LLM 模式不抛错）。"""
    api_key = chat_api_key()
    if not api_key:
        return None
    from openai import AsyncOpenAI

    kwargs: dict[str, Any] = {
        "api_key": api_key,
        "max_retries": max_retries,
    }
    base_url = chat_base_url()
    if base_url:
        kwargs["base_url"] = base_url
    if timeout is not None:
        kwargs["timeout"] = timeout
    return AsyncOpenAI(**kwargs)


def create_embedding_client():
    """构造 Embedding 异步客户端；未配置 Key 时返回 None。"""
    api_key = embedding_api_key()
    if not api_key:
        return None
    from openai import AsyncOpenAI

    kwargs: dict[str, Any] = {"api_key": api_key}
    base_url = embedding_base_url()
    if base_url:
        kwargs["base_url"] = base_url
    return AsyncOpenAI(**kwargs)
