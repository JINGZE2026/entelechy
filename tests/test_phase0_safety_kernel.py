"""Phase 0 execution-safety regressions.

These tests intentionally execute the real built-in tools through the canonical
NativeAgentRunner/Executor path.  Classify-only tests missed the previous
FULL_AUTO/project-allow/AUTO_EDIT handshake bugs.
"""
from __future__ import annotations

import importlib
import json
import sys
from types import SimpleNamespace

import pytest

from entelechy.config import AgentConfig
from entelechy.core.executor import Executor
from entelechy.core.model_gateway import ModelResponse
from entelechy.core.permissions import PermissionManager, PermissionMode
from entelechy.core.run_store import RunStore
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
from entelechy.core.workspace_trust import WorkspaceTrustStore
from entelechy.models.llm_adapter import ToolCall
from entelechy.tools import register_builtin_tools
from entelechy.tools.registry import ToolRegistry


class _ScriptedGateway:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    async def complete(self, messages, tools=None):
        response = self.responses[self.calls]
        self.calls += 1
        return response


def _write_call(path: str = "phase0.txt", content: str = "ok") -> ModelResponse:
    return ModelResponse(
        content="calling",
        tool_calls=[
            ToolCall(
                id="phase0-call",
                name="file_write",
                arguments=json.dumps({"path": path, "content": content}),
            )
        ],
    )


def _make_runner(tmp_path, mode: PermissionMode, responses):
    cfg = AgentConfig(workspace=str(tmp_path), llm={"api_key": "dummy"})
    registry = ToolRegistry(cfg.tools)
    register_builtin_tools(registry)
    executor = Executor(registry, cfg)
    permissions = PermissionManager(mode=mode, workspace=str(tmp_path))
    executor.set_permission_manager(permissions)
    store = RunStore(tmp_path / "phase0.db")
    policy = AgentRuntimePolicy(
        max_iterations=6,
        max_tool_calls=10,
        enable_planning=False,
        enable_rubric_gate=False,
        enable_learning_loop=False,
        compress_at_tokens=0,
    )
    runner = NativeAgentRunner(
        store=store,
        gateway=_ScriptedGateway(responses),
        executor=executor,
        policy=policy,
        worker_id="phase0-test",
        context={
            "workspace": str(tmp_path),
            "workspace_trusted": True,
            "session_id": "phase0-test",
        },
    )
    return runner, executor, permissions


@pytest.mark.asyncio
async def test_full_auto_executes_real_file_write(tmp_path):
    runner, _, _ = _make_runner(
        tmp_path,
        PermissionMode.FULL_AUTO,
        [_write_call(), ModelResponse(content="done")],
    )

    result = await runner.run("write phase0.txt", session_id="phase0-test")

    assert result.status == "succeeded"
    assert result.tool_calls[0]["status"] == "succeeded"
    assert (tmp_path / "phase0.txt").read_text(encoding="utf-8") == "ok"
    assert runner.approvals.pending() == []


@pytest.mark.asyncio
async def test_project_allow_executes_real_file_write_without_approval(tmp_path):
    runner, _, permissions = _make_runner(
        tmp_path,
        PermissionMode.SUGGEST,
        [_write_call(), ModelResponse(content="done")],
    )
    permissions.allow_tool("file_write")

    result = await runner.run("write phase0.txt", session_id="phase0-test")

    assert result.status == "succeeded"
    assert result.tool_calls[0]["status"] == "succeeded"
    assert (tmp_path / "phase0.txt").read_text(encoding="utf-8") == "ok"
    assert runner.approvals.pending() == []


@pytest.mark.asyncio
async def test_auto_edit_executes_file_write_but_asks_for_process_and_network(tmp_path):
    runner, executor, _ = _make_runner(
        tmp_path,
        PermissionMode.AUTO_EDIT,
        [_write_call(), ModelResponse(content="done")],
    )
    ctx = {"workspace": str(tmp_path), "workspace_trusted": True}

    result = await runner.run("write phase0.txt", session_id="phase0-test")

    assert result.status == "succeeded"
    assert (tmp_path / "phase0.txt").read_text(encoding="utf-8") == "ok"
    assert executor.classify_call("run_python_analysis", {"code": "print(1)"}, ctx)[
        "requires_confirmation"
    ] is True
    assert executor.classify_call(
        "browser_interact",
        {"action": "submit_form", "form_selector": "form", "form_data": {"a": "b"}},
        ctx,
    )["requires_confirmation"] is True
    assert executor.classify_call("web_fetch", {"url": "https://example.com"}, ctx)[
        "requires_confirmation"
    ] is True


def test_auto_edit_denies_make_chart_write_outside_workspace(tmp_path):
    cfg = AgentConfig(workspace=str(tmp_path), llm={"api_key": "dummy"})
    registry = ToolRegistry(cfg.tools)
    register_builtin_tools(registry)
    executor = Executor(registry, cfg)
    executor.set_permission_manager(
        PermissionManager(mode=PermissionMode.AUTO_EDIT, workspace=str(tmp_path))
    )
    # Use a location outside both the workspace and the system temp dir
    # (tmp_path.parent is still inside TMPDIR on Linux CI).
    from pathlib import Path

    outside = Path("/var/tmp") / f"phase0-chart-outside-{tmp_path.name}.html"

    decision = executor.classify_call(
        "make_chart",
        {
            "data_path": str(tmp_path / "data.csv"),
            "x": "x",
            "y": "y",
            "filename": str(outside),
        },
        {"workspace": str(tmp_path), "workspace_trusted": True},
    )

    assert decision["allowed"] is False
    assert decision["code"] in {"path_outside_workspace", "permission_denied"}


def test_make_chart_rejects_external_data_source(tmp_path):
    from entelechy.tools.data_viz import make_chart

    outside = tmp_path.parent / "phase0-external.csv"
    outside.write_text("x,y\n1,2\n", encoding="utf-8")
    try:
        result = make_chart(
            data_path=str(outside),
            x="x",
            y="y",
            filename="inside.png",
            workspace=str(tmp_path),
        )
    finally:
        outside.unlink(missing_ok=True)

    assert result["success"] is False
    assert "工作区" in result["error"]


def test_duckdb_query_rejects_external_sources(tmp_path):
    from entelechy.tools.data_sql import query_data_sql

    outside = tmp_path.parent / "phase0-external.json"
    outside.write_text('{"secret":"outside"}', encoding="utf-8")
    try:
        result = query_data_sql(
            "SELECT * FROM secret",
            sources={"secret": str(outside)},
            workspace=str(tmp_path),
        )
    finally:
        outside.unlink(missing_ok=True)

    assert result["success"] is False
    assert "工作区" in result["error"]


@pytest.mark.asyncio
async def test_run_python_analysis_rejects_external_input_data(tmp_path, monkeypatch):
    from entelechy.tools import document_gen

    monkeypatch.setattr(document_gen, "get_generated_dir", lambda: tmp_path)
    code_execute_module = importlib.import_module("entelechy.tools.code_execute")
    monkeypatch.setattr(
        code_execute_module, "_resolve_python_cmd", lambda: sys.executable
    )
    outside = tmp_path.parent / "phase0-external.csv"
    outside.write_text("a,b\n1,2\n", encoding="utf-8")
    try:
        result = await document_gen.run_python_analysis(
            "print('should not run')",
            filename="phase0_input",
            input_data=str(outside),
            context={"workspace": str(tmp_path), "session_id": "phase0-input"},
        )
    finally:
        outside.unlink(missing_ok=True)

    assert result["success"] is False
    assert "input_data" in result["error"]


def test_plan_denies_browser_interact(tmp_path):
    cfg = AgentConfig(workspace=str(tmp_path), llm={"api_key": "dummy"})
    registry = ToolRegistry(cfg.tools)
    register_builtin_tools(registry)
    executor = Executor(registry, cfg)
    executor.set_permission_manager(
        PermissionManager(mode=PermissionMode.PLAN, workspace=str(tmp_path))
    )

    decision = executor.classify_call(
        "browser_interact",
        {"action": "click", "selector": "button"},
        {"workspace": str(tmp_path), "workspace_trusted": True},
    )

    assert decision["allowed"] is False
    assert decision["code"] == "permission_denied"


def test_project_allow_is_workspace_scoped_and_survives_trust_updates(tmp_path):
    store = WorkspaceTrustStore(tmp_path / "trust.json")
    alpha = tmp_path / "alpha"
    beta = tmp_path / "beta"

    store.allow_tool(alpha, "file_write")
    store.trust(alpha)

    assert store.allowed_tools(alpha) == {"file_write"}
    assert store.allowed_tools(beta) == set()
    assert store.is_trusted(alpha) is True
    assert store.allowed_tools(alpha) == {"file_write"}

    store.untrust(alpha)
    assert store.is_trusted(alpha) is False
    assert store.allowed_tools(alpha) == {"file_write"}


@pytest.mark.asyncio
async def test_run_python_analysis_refuses_partial_sandbox(tmp_path, monkeypatch):
    from entelechy.tools import document_gen

    monkeypatch.setattr(document_gen, "get_generated_dir", lambda: tmp_path)
    code_execute_module = importlib.import_module("entelechy.tools.code_execute")
    monkeypatch.setattr(
        code_execute_module,
        "_resolve_python_cmd",
        lambda: sys.executable,
    )
    monkeypatch.setattr(
        "entelechy.core.sandbox.Sandbox.isolation_report",
        lambda self, workspace=None: {"integrity": "partial"},
    )

    async def _must_not_execute(*args, **kwargs):
        raise AssertionError("sandbox.execute must not be called without full isolation")

    monkeypatch.setattr("entelechy.core.sandbox.Sandbox.execute", _must_not_execute)

    result = await document_gen.run_python_analysis(
        "print('should not run')",
        filename="phase0_partial",
        context={"workspace": str(tmp_path), "session_id": "phase0-partial"},
    )

    assert result["success"] is False
    assert "沙箱不可用" in result["error"]
    assert result["isolation_integrity"] == "partial"


@pytest.mark.asyncio
async def test_run_python_analysis_routes_through_sandbox_without_host_secrets(
    tmp_path, monkeypatch
):
    from entelechy.tools import document_gen

    monkeypatch.setattr(document_gen, "get_generated_dir", lambda: tmp_path)
    code_execute_module = importlib.import_module("entelechy.tools.code_execute")
    monkeypatch.setattr(
        code_execute_module,
        "_resolve_python_cmd",
        lambda: sys.executable,
    )
    monkeypatch.setenv("AUDIT_SECRET_TOKEN", "phase0-must-not-leak")
    monkeypatch.setattr(
        "entelechy.core.sandbox.Sandbox.isolation_report",
        lambda self, workspace=None: {"integrity": "full", "backend": "test"},
    )
    captured = {}

    async def _fake_execute(self, command, cwd=None, env=None, timeout=None):
        captured.update(command=command, cwd=cwd, env=dict(env or {}), timeout=timeout)
        return SimpleNamespace(
            stdout="SANDBOX_OK\n",
            stderr="",
            exit_code=0,
            timed_out=False,
            isolation={"integrity": "full", "backend": "test"},
        )

    monkeypatch.setattr("entelechy.core.sandbox.Sandbox.execute", _fake_execute)

    result = await document_gen.run_python_analysis(
        "print('never executed in this unit test')",
        filename="phase0_sandbox",
        context={"workspace": str(tmp_path), "session_id": "phase0-sandbox"},
    )

    assert result["success"] is True
    assert "SANDBOX_OK" in result["stdout"]
    assert result["sandbox"]["integrity"] == "full"
    assert captured["cwd"] == str(tmp_path)
    assert "AUDIT_SECRET_TOKEN" not in captured["env"]
    assert captured["env"]["HOME"] == str(tmp_path)
    assert "phase0_sandbox" in captured["command"]
