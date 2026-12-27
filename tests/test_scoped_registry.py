"""Scoped tool registry contract tests."""
from __future__ import annotations

import pytest

from entelechy.config import AgentConfig
from entelechy.tools import register_builtin_tools
from entelechy.tools.registry import ScopedToolRegistry, ToolRegistry


def _registry(tmp_path):
    cfg = AgentConfig(workspace=str(tmp_path), llm={"api_key": "dummy"})
    registry = ToolRegistry(cfg.tools)
    register_builtin_tools(registry)
    return registry


def test_scoped_registry_only_lists_and_resolves_allowed_tools(tmp_path):
    registry = _registry(tmp_path)
    scoped = registry.scoped({"file_read", "file_write"})

    assert isinstance(scoped, ScopedToolRegistry)
    assert {tool.name for tool in scoped.list_tools()} == {"file_read", "file_write"}
    assert {item["function"]["name"] for item in scoped.to_openai_functions()} == {
        "file_read", "file_write",
    }
    assert scoped.profile_stats("core")["count"] == 2
    with pytest.raises(KeyError):
        scoped.get("shell_execute")


def test_scoped_registry_denies_out_of_scope_execute(tmp_path):
    import asyncio

    registry = _registry(tmp_path)
    scoped = registry.scoped({"file_read"})
    result = asyncio.run(scoped.execute("shell_execute", {"command": "echo no"}))

    assert result["success"] is False
    assert "outside this agent's scope" in (result["error"] or "")
