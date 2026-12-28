"""Regression: routing/light profiles must inherit provider base URLs and defaults."""
from __future__ import annotations

from types import SimpleNamespace

from entelechy.config import AgentConfig, LLMConfig, PROVIDER_PRESETS, RouterProfileConfig
from entelechy.core.session_runtime import build_model_router
from entelechy.models.llm_adapter import Message
from entelechy.models.model_router import TaskType


def test_llm_config_fills_provider_preset_base_url():
    cfg = LLMConfig(provider="deepseek", model="deepseek-chat", api_key="test-key")
    assert cfg.base_url == PROVIDER_PRESETS["deepseek"]["base_url"]
    dots = LLMConfig(provider="dots", model="dots3-note-prev", api_key="test-key")
    assert dots.base_url == PROVIDER_PRESETS["dots"]["base_url"]
    explicit = LLMConfig(
        provider="deepseek", model="deepseek-chat", api_key="k",
        base_url="https://proxy.internal/v1",
    )
    assert explicit.base_url == "https://proxy.internal/v1"


def test_router_profile_adapter_gets_provider_base_url_and_chat_default_route():
    cfg = AgentConfig()
    cfg.llm = LLMConfig(
        provider="deepseek", model="deepseek-flash", api_key="main-key",
        base_url="https://api.deepseek.com/v1",
    )
    cfg.routing.enabled = True
    cfg.routing.profiles = [
        RouterProfileConfig(
            name="deepseek-chat", provider="deepseek", model="deepseek-chat",
            priority=1, task_types=["chat"],
        )
    ]
    cfg.routing.routing = {"chat": "default", "reasoning": "default", "code": "default"}
    cfg.routing.light_profile = "deepseek-chat"
    default_adapter = SimpleNamespace(context_window=1_048_576)
    router = build_model_router(cfg, default_adapter)
    assert router is not None
    profile = router._profiles["deepseek-chat"]  # noqa: SLF001
    assert profile.adapter.cfg.base_url == "https://api.deepseek.com/v1"
    decision = router.route([Message(role="user", content="make ppt")], task_type=TaskType.CHAT)
    assert decision is not None and decision.profile.name == "default"
    assert "deepseek-chat" in decision.fallback_chain


def test_router_profile_uses_custom_main_base_url_when_same_provider():
    cfg = AgentConfig()
    cfg.llm = LLMConfig(
        provider="deepseek", model="deepseek-flash", api_key="main-key",
        base_url="https://custom.deepseek-proxy.local/v1",
    )
    cfg.routing.enabled = True
    cfg.routing.profiles = [
        RouterProfileConfig(name="light", provider="deepseek", model="deepseek-chat")
    ]
    cfg.routing.routing = {}
    cfg.routing.light_profile = "light"
    router = build_model_router(cfg, SimpleNamespace(context_window=9000))
    assert router._profiles["light"].adapter.cfg.base_url == "https://custom.deepseek-proxy.local/v1"
