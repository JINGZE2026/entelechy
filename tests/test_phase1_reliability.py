"""Phase 1 reliability regressions: transient retries and approval TTL."""
from __future__ import annotations

import time

import pytest

from entelechy.config import AgentConfig
from entelechy.core.approval_service import ApprovalService
from entelechy.core.executor import Executor
from entelechy.core.model_gateway import ModelResponse
from entelechy.core.permissions import PermissionManager, PermissionMode
from entelechy.core.run_store import RunStore
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
from entelechy.tools import register_builtin_tools
from entelechy.tools.registry import ToolRegistry


class _Gateway:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    async def complete(self, messages, tools=None):
        item = self.responses[self.calls]
        self.calls += 1
        if isinstance(item, BaseException):
            raise item
        return item


def _runner(tmp_path, responses, *, retries=1):
    cfg = AgentConfig(workspace=str(tmp_path), llm={"api_key": "dummy"})
    registry = ToolRegistry(cfg.tools)
    register_builtin_tools(registry)
    executor = Executor(registry, cfg)
    executor.set_permission_manager(
        PermissionManager(mode=PermissionMode.SUGGEST, workspace=str(tmp_path))
    )
    gateway = _Gateway(responses)
    runner = NativeAgentRunner(
        store=RunStore(tmp_path / "phase1.db"),
        gateway=gateway,
        executor=executor,
        policy=AgentRuntimePolicy(
            max_iterations=4,
            max_tool_calls=5,
            enable_planning=False,
            enable_rubric_gate=False,
            enable_learning_loop=False,
            compress_at_tokens=0,
            model_call_retries=retries,
        ),
        worker_id="phase1-test",
        context={"workspace": str(tmp_path), "workspace_trusted": True},
    )
    return runner, gateway


@pytest.mark.asyncio
async def test_transient_connection_error_is_retried(tmp_path):
    runner, gateway = _runner(
        tmp_path,
        [ConnectionError("transient reset"), ModelResponse(content="recovered")],
    )

    result = await runner.run("retry me", session_id="phase1")

    assert result.status == "succeeded"
    assert result.answer == "recovered"
    assert gateway.calls == 2


@pytest.mark.asyncio
async def test_non_retryable_error_is_not_retried(tmp_path):
    runner, gateway = _runner(
        tmp_path,
        [RuntimeError("bad request"), ModelResponse(content="must not be called")],
    )

    result = await runner.run("do not retry", session_id="phase1")

    assert result.status == "failed"
    assert "模型调用失败" in (result.error or "")
    assert gateway.calls == 1


def test_approval_service_sets_a_default_ttl(tmp_path):
    store = RunStore(tmp_path / "phase1.db")
    run = store.create_run(session_id="s1", spec={"task": "write"})
    store.add_run_message(run["run_id"], "s1", "user", "write")
    claimed = store.claim_run(run["run_id"], "worker-1")
    assert claimed is not None
    batch = store.commit_assistant_batch(
        run["run_id"],
        "calling",
        [{"id": "call1", "name": "file_write", "arguments": {"path": "a.txt", "content": "x"}}],
        iteration=1,
        fence_token=claimed["fence_token"],
    )
    service = ApprovalService(store)
    before = time.time()
    approval = service.request(
        run["run_id"],
        batch["invocations"][0]["invocation_id"],
        workspace=str(tmp_path),
    )

    assert approval["expires_at"] is not None
    assert approval["expires_at"] > before + 1700
    assert approval["expires_at"] <= before + 1810


@pytest.mark.asyncio
async def test_code_execute_fails_closed_without_os_sandbox(monkeypatch):
    from entelechy.core.sandbox import Sandbox
    from entelechy.tools.code_execute import code_execute

    monkeypatch.setenv("ENTELECHY_FORCE_SANDBOX_UNAVAILABLE", "1")
    # Docker may be available on CI runners; simulate a host with no OS backend.
    monkeypatch.setattr(Sandbox, "_check_docker", lambda self: False)
    result = await code_execute("print('must not run')")

    assert result["success"] is False
    assert "Sandbox unavailable" in result["stderr"]
    assert result["isolation_integrity"] == "partial"
