"""PolicyResolver contract tests: one authoritative effect/permission decision."""
from __future__ import annotations

import pytest

from entelechy.config import AgentConfig
from entelechy.core.execution_policy import PolicyResolver
from entelechy.core.executor import Executor
from entelechy.core.hard_harness import HardHarness
from entelechy.core.permissions import (
    ActionType,
    PermissionManager,
    PermissionMode,
    PermissionRule,
)
from entelechy.tools import register_builtin_tools
from entelechy.tools.registry import ToolRegistry


def _resolver(tmp_path):
    cfg = AgentConfig(workspace=str(tmp_path), llm={"api_key": "dummy"})
    registry = ToolRegistry(cfg.tools)
    register_builtin_tools(registry)
    return PolicyResolver(registry, cfg, HardHarness()), cfg, registry


def test_policy_resolver_maps_file_write_effect_and_mode(tmp_path):
    resolver, cfg, _ = _resolver(tmp_path)
    ctx = {"workspace": str(tmp_path), "workspace_trusted": True}
    args = {"path": "a.txt", "content": "x"}

    auto = resolver.resolve(
        "file_write", args, ctx,
        PermissionManager(mode=PermissionMode.AUTO_EDIT, workspace=str(tmp_path)),
    )
    full = resolver.resolve(
        "file_write", args, ctx,
        PermissionManager(mode=PermissionMode.FULL_AUTO, workspace=str(tmp_path)),
    )
    plan = resolver.resolve(
        "file_write", args, ctx,
        PermissionManager(mode=PermissionMode.PLAN, workspace=str(tmp_path)),
    )

    assert auto.allowed is True and auto.requires_confirmation is False
    assert auto.effect == ActionType.FILE_WRITE
    assert auto.sandbox_requirement == "workspace"
    assert full.allowed is True and full.requires_confirmation is False
    assert plan.allowed is False and plan.source == "permission"
    assert plan.code == "permission_denied"


def test_policy_resolver_requires_confirmation_for_analysis_in_auto_edit(tmp_path):
    resolver, _, _ = _resolver(tmp_path)
    decision = resolver.resolve(
        "run_python_analysis",
        {"code": "print(1)"},
        {"workspace": str(tmp_path), "workspace_trusted": True},
        PermissionManager(mode=PermissionMode.AUTO_EDIT, workspace=str(tmp_path)),
    )

    assert decision.allowed is True
    assert decision.requires_confirmation is True
    assert decision.effect == ActionType.CODE_EXEC
    assert decision.sandbox_requirement == "sandbox"
    assert decision.to_dict()["code"] == "permission_confirmation"


def test_policy_resolver_unknown_tool_contract(tmp_path):
    resolver, _, _ = _resolver(tmp_path)
    decision = resolver.resolve("no_such_tool", {}, {}, None)

    assert decision.allowed is False
    assert decision.code == "tool_not_found"
    assert decision.source == "registry"
    assert decision.to_dict() == {
        "allowed": False,
        "requires_confirmation": False,
        "code": "tool_not_found",
        "reason": "Tool 'no_such_tool' not found in registry",
        "source": "registry",
    }


def test_executor_classify_delegates_to_policy_resolver(tmp_path):
    cfg = AgentConfig(workspace=str(tmp_path), llm={"api_key": "dummy"})
    registry = ToolRegistry(cfg.tools)
    register_builtin_tools(registry)
    executor = Executor(registry, cfg)
    manager = PermissionManager(mode=PermissionMode.SUGGEST, workspace=str(tmp_path))
    executor.set_permission_manager(manager)

    decision = executor.classify_call(
        "file_write",
        {"path": "a.txt", "content": "x"},
        {"workspace": str(tmp_path), "workspace_trusted": True},
    )

    assert isinstance(executor.policy_resolver, PolicyResolver)
    assert decision["allowed"] is True
    assert decision["requires_confirmation"] is True


def test_tool_contract_path_fields_feed_hard_harness(tmp_path):
    cfg = AgentConfig(workspace=str(tmp_path), llm={"api_key": "dummy"})
    registry = ToolRegistry(cfg.tools)
    register_builtin_tools(registry)
    spec = registry.get("make_chart")
    paths = HardHarness()._collect_paths(
        {"data_path": str(tmp_path / "data.csv"), "filename": "/outside/chart.html"},
        spec,
    )

    assert "filename" in spec.path_fields
    assert "data_path" in spec.path_fields
    assert "/outside/chart.html" in paths


@pytest.mark.asyncio
async def test_one_shot_rule_is_consumed_only_at_dispatch(tmp_path):
    cfg = AgentConfig(workspace=str(tmp_path), llm={"api_key": "dummy"})
    registry = ToolRegistry(cfg.tools)
    register_builtin_tools(registry)
    executor = Executor(registry, cfg)
    manager = PermissionManager(mode=PermissionMode.SUGGEST, workspace=str(tmp_path))
    executor.set_permission_manager(manager)
    manager.add_rule(PermissionRule(
        ActionType.FILE_WRITE, "*.html", allowed=True,
        requires_confirmation=False, description="allow once", one_shot=True,
    ))
    (tmp_path / "data.csv").write_text("cat,value\nA,1\nB,2\n", encoding="utf-8")
    args = {
        "data_path": str(tmp_path / "data.csv"),
        "x": "cat", "y": "value", "filename": "once.html", "output": "html",
    }
    ctx = {"workspace": str(tmp_path), "workspace_trusted": True}

    assert executor.classify_call("make_chart", args, ctx)["requires_confirmation"] is False
    assert executor.classify_call("make_chart", args, ctx)["requires_confirmation"] is False
    first = await executor.execute_tool("make_chart", args, context=ctx)
    second = await executor.execute_tool("make_chart", args, context=ctx)

    assert first.success is True
    assert second.success is False
    assert "requires explicit user confirmation" in (second.error or "")
    assert executor.classify_call("make_chart", args, ctx)["requires_confirmation"] is True
