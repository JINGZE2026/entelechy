"""Phase 1 tests for config, llm_adapter, and tool registry."""
from __future__ import annotations

import os
import pytest
from pathlib import Path

from entelechy.config import AgentConfig, LLMConfig, MemoryConfig
from entelechy.models.llm_adapter import LLMAdapter, Message
from entelechy.tools.registry import ToolRegistry
from entelechy.tools import register_builtin_tools


# ---- Config Tests ----

class TestConfig:
    def test_default_config(self):
        cfg = AgentConfig()
        assert cfg.llm.provider == "openai"
        assert cfg.llm.model == "gpt-4o-mini"
        assert cfg.memory.working_window == 10
        assert cfg.evolution.complexity_threshold == 0.6

    def test_config_from_env(self):
        # Temporarily clear other env keys to isolate the test
        other_keys = [
            "KIMI_API_KEY", "ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY",
            "DASHSCOPE_API_KEY", "ZHIPU_API_KEY", "AZURE_OPENAI_API_KEY",
            "MINIMAX_API_KEY", "ARK_API_KEY",
        ]
        saved: dict[str, str] = {}
        for k in other_keys:
            if k in os.environ:
                saved[k] = os.environ.pop(k)
        os.environ["OPENAI_API_KEY"] = "test-key-123"
        try:
            cfg = AgentConfig.from_env()
            assert cfg.llm.api_key == "test-key-123"
        finally:
            del os.environ["OPENAI_API_KEY"]
            for k, v in saved.items():
                os.environ[k] = v

    def test_memory_config_validation(self):
        with pytest.raises(ValueError):
            MemoryConfig(working_window=0)


# ---- LLM Adapter Tests ----

class TestLLMAdapter:
    @pytest.mark.asyncio
    async def test_adapter_init(self):
        cfg = AgentConfig()
        adapter = LLMAdapter(cfg)
        assert adapter.cfg.provider == "openai"
        await adapter.close()

    @pytest.mark.asyncio
    async def test_message_creation(self):
        msg = Message(role="user", content="hello")
        assert msg.role == "user"
        assert msg.content == "hello"

    @pytest.mark.asyncio
    async def test_judge_parse(self):
        cfg = AgentConfig()
        adapter = LLMAdapter(cfg)
        # We mock the chat response by patching
        import json
        from unittest.mock import AsyncMock, patch

        mock_resp = type("R", (), {
            "content": json.dumps({"score": 8.5, "reasoning": "good"})
        })()
        with patch.object(adapter, "chat", new=AsyncMock(return_value=mock_resp)):
            result = await adapter.judge("test prompt")
            assert result["score"] == 8.5
            assert result["reasoning"] == "good"
        await adapter.close()


# ---- Tool Registry Tests ----

class TestToolRegistry:
    def test_register_and_get(self):
        cfg = AgentConfig()
        registry = ToolRegistry(cfg.tools)

        @registry.register(
            name="test_tool",
            description="A test tool",
            parameters={"type": "object", "properties": {"x": {"type": "integer"}}},
        )
        async def test_tool(x: int, context=None):
            return {"result": x * 2}

        spec = registry.get("test_tool")
        assert spec.name == "test_tool"
        assert "x" in spec.parameters["properties"]

    def test_register_builtin_tools(self):
        cfg = AgentConfig()
        registry = ToolRegistry(cfg.tools)
        register_builtin_tools(registry)
        tools = registry.list_tools()
        names = {t.name for t in tools}
        assert "web_search" in names
        assert "file_read" in names
        assert "file_write" in names
        assert "code_execute" in names
        assert "file_list" in names

    @pytest.mark.asyncio
    async def test_tool_execution(self):
        cfg = AgentConfig()
        registry = ToolRegistry(cfg.tools)

        @registry.register(
            name="echo",
            description="Echo input",
            parameters={"type": "object", "properties": {"msg": {"type": "string"}}},
        )
        async def echo(msg: str, context=None):
            return msg

        result = await registry.execute("echo", {"msg": "hello"})
        assert result["success"] is True
        assert result["result"] == "hello"

    @pytest.mark.asyncio
    async def test_tool_confirmation_guardrail(self):
        cfg = AgentConfig()
        registry = ToolRegistry(cfg.tools)

        @registry.register(
            name="dangerous",
            description="Dangerous tool",
            requires_confirm=True,
            parameters={"type": "object", "properties": {}},
        )
        async def dangerous(context=None):
            return "boom"

        result = await registry.execute("dangerous", {})
        assert result["success"] is False
        assert result.get("requires_confirmation") is True
