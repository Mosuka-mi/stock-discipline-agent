"""Phase 1 回归测试：通用 LLM/Embedding/Search 解耦、Zero-LLM 安全导入、示例 CSV 与启动韧性。"""
from __future__ import annotations

import asyncio
import importlib
from pathlib import Path

from services import llm_config
from services.statement_import import parse_statement
from tools import web_search as ws_mod


def _clear_llm_envs(monkeypatch):
    for key in (
        "LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL",
        "OPENAI_API_KEY", "OPENAI_BASE_URL",
        "EMBEDDING_API_KEY", "EMBEDDING_BASE_URL", "EMBEDDING_MODEL",
        "SEARCH_PROVIDER", "SEARCH_MODEL", "TAVILY_API_KEY",
        "Qwen_API_KEY", "Qwen_CHAT_BASE_URL",
        "Qwen_EMBEDDING_API_KEY", "Qwen_EMBEDDING_BASE_URL",
        "Qwen_WORKSPACE", "Qwen_REGION", "MODEL",
    ):
        monkeypatch.delenv(key, raising=False)


def test_llm_config_zero_llm_mode_never_crashes(monkeypatch):
    _clear_llm_envs(monkeypatch)
    assert llm_config.is_llm_configured() is False
    assert llm_config.is_embedding_configured() is False
    assert llm_config.create_chat_client() is None
    assert llm_config.create_embedding_client() is None
    assert llm_config.search_provider() == "none"
    assert llm_config.chat_model() == llm_config.DEFAULT_CHAT_MODEL
    assert llm_config.embedding_model() == llm_config.DEFAULT_EMBEDDING_MODEL


def test_llm_config_prefers_standard_env_over_legacy_qwen(monkeypatch):
    _clear_llm_envs(monkeypatch)
    monkeypatch.setenv("Qwen_API_KEY", "legacy-key")
    monkeypatch.setenv("Qwen_CHAT_BASE_URL", "https://legacy.example/v1/")
    monkeypatch.setenv("MODEL", "legacy-model")
    assert llm_config.chat_api_key() == "legacy-key"
    assert llm_config.chat_base_url() == "https://legacy.example/v1"
    assert llm_config.chat_model() == "legacy-model"

    monkeypatch.setenv("LLM_API_KEY", "std-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.deepseek.com/v1/")
    monkeypatch.setenv("LLM_MODEL", "deepseek-chat")
    assert llm_config.chat_api_key() == "std-key"
    assert llm_config.chat_base_url() == "https://api.deepseek.com/v1"
    assert llm_config.chat_model() == "deepseek-chat"
    assert llm_config.embedding_api_key() == "std-key"
    assert llm_config.embedding_base_url() == "https://api.deepseek.com/v1"


def test_embedding_base_url_strips_trailing_embeddings(monkeypatch):
    _clear_llm_envs(monkeypatch)
    monkeypatch.setenv("EMBEDDING_BASE_URL", "https://gateway.example/v1/embeddings/")
    assert llm_config.embedding_base_url() == "https://gateway.example/v1"


def test_search_provider_auto_resolution(monkeypatch):
    _clear_llm_envs(monkeypatch)
    assert llm_config.search_provider() == "none"

    monkeypatch.setenv("Qwen_API_KEY", "k")
    monkeypatch.setenv("Qwen_WORKSPACE", "ws-1")
    assert llm_config.search_provider() == "dashscope"

    monkeypatch.setenv("TAVILY_API_KEY", "tvly-123")
    assert llm_config.search_provider() == "tavily"

    monkeypatch.setenv("SEARCH_PROVIDER", "none")
    assert llm_config.search_provider() == "none"


def test_web_search_degrades_gracefully_when_unconfigured(monkeypatch):
    _clear_llm_envs(monkeypatch)
    res = asyncio.run(ws_mod.web_search("贵州茅台最新公告"))
    assert "error" in res
    assert "TAVILY_API_KEY" in res["error"]


def test_web_search_tavily_provider_normalizes_sources(monkeypatch):
    _clear_llm_envs(monkeypatch)
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test")

    import services.search_cache as sc

    monkeypatch.setattr(sc, "get_cached", lambda key: None)
    monkeypatch.setattr(sc, "get_semantic_cached", lambda vec, q: None)
    monkeypatch.setattr(sc, "put_cache", lambda *a, **kw: None)

    async def fake_tavily(query: str):
        return (
            "贵州茅台发布公告 [🔗](https://example.com/a)",
            [{"ref": 1, "site": "example.com", "title": "公告", "url": "https://example.com/a"}],
        )

    monkeypatch.setattr(ws_mod, "_search_tavily", fake_tavily)
    res = asyncio.run(ws_mod.web_search("贵州茅台公告"))
    assert res["provider"] == "tavily"
    assert res["cached"] is False
    assert res["search_count"] == 1
    assert res["searches"][0]["sources"][0]["url"] == "https://example.com/a"


def test_main_import_does_not_connect_to_db(monkeypatch):
    """验证 import main 不再在模块顶层连库，避免 DB 未就绪时进程直接崩溃。"""
    import database

    def boom():
        raise AssertionError("import main 期间不应访问数据库")

    monkeypatch.setattr(database, "session", boom)
    import main as main_mod

    importlib.reload(main_mod)
    assert main_mod.app is not None


def test_sample_trades_csv_parses_cleanly():
    csv_path = Path(__file__).resolve().parents[2] / "examples" / "sample_trades.csv"
    assert csv_path.exists(), "缺少 examples/sample_trades.csv"
    parsed = parse_statement(csv_path.read_text(encoding="utf-8"))
    assert parsed["ok"] is True
    assert parsed["errors"] == []
    assert parsed["valid_rows"] == 9
    assert {r["code"] for r in parsed["rows"]} == {"000001", "600036", "600519", "002594"}
