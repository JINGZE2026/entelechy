"""P2 regressions: tool contract coverage after builtin-tools split."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from entelechy.config import AgentConfig
from entelechy.core.model_gateway import ModelResponse
from entelechy.tools import register_builtin_tools
from entelechy.tools.registry import ToolRegistry


@pytest.mark.asyncio
async def test_run_native_task_does_not_touch_legacy_react_agent(tmp_path, monkeypatch):
    import entelechy.legacy.agent as legacy_agent
    from entelechy.core.native_task import run_native_task

    def _forbidden(*_args, **_kwargs):
        raise AssertionError("legacy ReActAgent must not be used by native task callers")

    monkeypatch.setattr(legacy_agent, "ReActAgent", _forbidden)

    class _Gateway:
        async def complete(self, messages, tools=None):
            return ModelResponse(content="native-done")

    cfg = AgentConfig(
        workspace=str(tmp_path),
        memory={"db_path": str(tmp_path / "native-task.db")},
        llm={"api_key": "dummy"},
    )
    result = await run_native_task(
        cfg, "say hi", gateway=_Gateway(), max_iterations=2, max_tool_calls=2
    )
    assert result.answer == "native-done"
    assert result.iterations >= 1


@pytest.mark.asyncio
async def test_native_agent_serves_cli_web_gateway_surface_without_legacy(tmp_path, monkeypatch):
    from entelechy.core.native_agent import NativeAgent
    from entelechy.models.llm_adapter import LLMResponse

    cfg = AgentConfig(
        workspace=str(tmp_path),
        memory={"db_path": str(tmp_path / "native-agent.db")},
        llm={"api_key": "dummy"},
    )
    agent = NativeAgent(cfg)
    assert agent.use_native_tools is True
    assert agent.gateway_registry is not None
    assert agent.planner is not None
    assert agent._needs_tools("帮我分析这个文件") is True
    assert agent._needs_tools("你好") is False

    async def fake_chat(messages, **kwargs):
        return LLMResponse(content="hello from native")

    monkeypatch.setattr(agent.llm, "chat", fake_chat)
    chunks = [chunk async for chunk in agent.chat_stream("hi")]
    assert "".join(chunks) == "hello from native"
    result = await agent.run_with_tools("do it")
    assert result.answer == "hello from native"
    await agent.close()


def test_architecture_guard_enforces_legacy_facade_boundary():
    root = Path(__file__).resolve().parents[1]
    proc = subprocess.run(
        [sys.executable, str(root / "scripts" / "architecture_guard.py")],
        capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "ARCHITECTURE_GUARD_OK" in proc.stdout
    assert "legacy_importers=2" in proc.stdout
    assert "compat_importers=0" in proc.stdout


def _registry() -> ToolRegistry:
    registry = ToolRegistry(AgentConfig().tools)
    register_builtin_tools(registry)
    return registry


def test_every_builtin_tool_has_complete_contract_fields():
    registry = _registry()
    tools = registry.list_tools()
    assert len(tools) >= 80
    for spec in tools:
        assert isinstance(spec.output_schema, dict), spec.name
        assert spec.output_schema.get("type") == "object", spec.name
        assert isinstance(spec.path_fields, tuple), spec.name
        if spec.read_only:
            assert callable(spec.is_concurrency_safe), spec.name


def test_path_fields_are_derived_and_explicit_overrides_are_preserved():
    registry = _registry()
    by_name = {spec.name: spec for spec in registry.list_tools()}
    # Explicit contract map wins over schema auto-derivation.
    assert by_name["make_chart"].path_fields == ("data_path", "filename")
    assert by_name["duckdb_query"].path_fields == ("sources",)
    assert by_name["extract_archive"].path_fields == ("archive_path", "extract_to")
    # Auto-derived from parameters for standard path tools.
    assert "path" in by_name["file_write"].path_fields
    assert "path" in by_name["file_read"].path_fields
    # Tools without filesystem arguments stay empty (not undefined).
    assert by_name["web_fetch"].path_fields == ()


def test_process_and_network_tools_are_marked_cancelable():
    registry = _registry()
    by_name = {spec.name: spec for spec in registry.list_tools()}
    assert by_name["shell_execute"].cancelable is True
    assert by_name["browser_navigate"].cancelable is True
    # Pure read-only local tools are concurrency-safe predicates.
    assert callable(by_name["file_read"].is_concurrency_safe)
    assert by_name["file_read"].is_concurrency_safe({}) is True
