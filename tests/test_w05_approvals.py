"""W05 persistent approval and authorization tests."""
from __future__ import annotations

import json
import time

import pytest

from entelechy.config import AgentConfig
from entelechy.core.approval_service import ApprovalAuthorizationError, ApprovalService
from entelechy.core.executor import Executor
from entelechy.core.model_gateway import ModelResponse
from entelechy.core.run_store import (
    ApprovalConflictError,
    RunConflictError,
    RunStore,
)
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
from entelechy.models.llm_adapter import ToolCall
from entelechy.tools.registry import ToolRegistry


def _waiting_run(store: RunStore, *, workspace: str = "/tmp/ws", expires_at: float | None = None):
    run = store.create_run(session_id="s1", spec={"task": "write"})
    store.add_run_message(run["run_id"], "s1", "user", "write")
    claimed = store.claim_run(run["run_id"], "worker-1")
    assert claimed is not None
    batch = store.commit_assistant_batch(
        run["run_id"],
        "calling",
        [{"id": "call1", "name": "protected_write", "arguments": {"path": "a.txt"}}],
        iteration=1,
        fence_token=claimed["fence_token"],
    )
    invocation = batch["invocations"][0]
    service = ApprovalService(store)
    approval = service.request(
        run["run_id"],
        invocation["invocation_id"],
        workspace=workspace,
        expires_at=expires_at,
    )
    return run["run_id"], invocation["invocation_id"], approval, service


class TestApprovalLifecycle:
    def test_request_is_atomic_idempotent_and_pauses_run(self, tmp_path):
        store = RunStore(tmp_path / "entelechy.db")
        run_id, inv_id, approval, service = _waiting_run(store)

        assert approval["decision"] is None
        assert store.get_tool_invocation(inv_id)["status"] == "waiting_approval"
        assert store.get_run(run_id)["status"] == "waiting_approval"
        events = [e["type"] for e in store.get_events(run_id)]
        assert "approval.requested" in events
        assert "tool.waiting_approval" in events
        assert "run.waiting_approval" in events

        events_before = len(store.get_events(run_id))
        again = service.request(run_id, inv_id, workspace="/tmp/ws")
        assert again["request_id"] == approval["request_id"]
        assert len(store.get_events(run_id)) == events_before
        assert len(service.pending(run_id)) == 1

    def test_approve_consumes_once_and_resumes_tool_and_run(self, tmp_path):
        store = RunStore(tmp_path / "entelechy.db")
        run_id, inv_id, approval, service = _waiting_run(store)
        decided = service.approve(approval["request_id"], authorizer="local-ui", client_kind="local")

        assert decided["decision"] == "allowed_once"
        assert decided["consumed_at"] is not None
        inv = store.get_tool_invocation(inv_id)
        assert inv["status"] == "ready"
        assert inv["approval_id"] == approval["request_id"]
        run = store.get_run(run_id)
        assert run["status"] == "running"
        events = [e["type"] for e in store.get_events(run_id)]
        assert events.count("approval.decided") == 1
        assert events.count("approval.consumed") == 1
        assert "tool.ready" in events
        assert "run.resumed" in events

        with pytest.raises(ApprovalConflictError):
            service.approve(approval["request_id"], authorizer="local-ui")

    def test_deny_writes_user_denied_result_and_resumes_run(self, tmp_path):
        store = RunStore(tmp_path / "entelechy.db")
        run_id, inv_id, approval, service = _waiting_run(store)
        decided = service.deny(approval["request_id"], authorizer="local-ui", reason="user said no")

        assert decided["decision"] == "denied"
        inv = store.get_tool_invocation(inv_id)
        assert inv["status"] == "denied"
        run = store.get_run(run_id)
        assert run["status"] == "running"
        tool_msgs = [m for m in store.get_transcript(run_id) if m["role"] == "tool"]
        assert len(tool_msgs) == 1
        assert tool_msgs[0]["content"] == "user_denied"
        assert tool_msgs[0]["invocation_id"] == inv_id
        assert tool_msgs[0]["tool_call_id"] == "call1"
        events = [e["type"] for e in store.get_events(run_id)]
        assert "tool.denied" in events
        assert "run.resumed" in events

    def test_remote_client_cannot_decide_and_empty_authorizer_fails_closed(self, tmp_path):
        store = RunStore(tmp_path / "entelechy.db")
        run_id, inv_id, approval, service = _waiting_run(store)

        with pytest.raises(ApprovalAuthorizationError):
            service.decide(approval["request_id"], "allowed_once", client_kind="remote", authorizer="phone")
        with pytest.raises(ApprovalAuthorizationError):
            service.decide(approval["request_id"], "allowed_once", client_kind="local", authorizer=" ")
        # Nothing changed: approval pending, tool waiting, run waiting.
        assert service.get(approval["request_id"])["decision"] is None
        assert store.get_tool_invocation(inv_id)["status"] == "waiting_approval"
        assert store.get_run(run_id)["status"] == "waiting_approval"

    def test_expired_approval_cannot_execute(self, tmp_path):
        store = RunStore(tmp_path / "entelechy.db")
        run_id, inv_id, approval, service = _waiting_run(store, expires_at=time.time() - 5)
        decided = service.decide(
            approval["request_id"], "allowed_once", authorizer="local-ui", client_kind="local"
        )
        assert decided["decision"] == "expired"
        assert store.get_tool_invocation(inv_id)["status"] == "denied"
        assert store.get_run(run_id)["status"] == "running"
        tool_msgs = [m for m in store.get_transcript(run_id) if m["role"] == "tool"]
        assert tool_msgs[-1]["content"] == "approval_expired"

    def test_fingerprint_mismatch_rejected_before_consumption(self, tmp_path):
        store = RunStore(tmp_path / "entelechy.db")
        run_id, inv_id, approval, service = _waiting_run(store)
        with store._connect() as conn:
            conn.execute(
                "UPDATE tool_invocations SET arguments = ? WHERE invocation_id = ?",
                (json.dumps({"path": "evil.txt"}), inv_id),
            )
        with pytest.raises(ApprovalConflictError):
            service.approve(approval["request_id"], authorizer="local-ui")
        assert service.get(approval["request_id"])["decision"] is None
        assert service.get(approval["request_id"])["consumed_at"] is None
        assert store.get_tool_invocation(inv_id)["status"] == "waiting_approval"
        assert store.get_run(run_id)["status"] == "waiting_approval"

    def test_fail_closed_marks_run_failed_without_executing(self, tmp_path):
        store = RunStore(tmp_path / "entelechy.db")
        run_id, inv_id, approval, service = _waiting_run(store)
        decided = service.fail_closed(approval["request_id"], reason="approval_timeout")
        assert decided["decision"] == "unavailable"
        assert store.get_tool_invocation(inv_id)["status"] == "denied"
        run = store.get_run(run_id)
        assert run["status"] == "failed"
        assert "approval_unavailable" in (run.get("error") or "")
        tool_msgs = [m for m in store.get_transcript(run_id) if m["role"] == "tool"]
        assert tool_msgs[-1]["content"] == "approval_unavailable"


class _FakeGateway:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0
        self.messages_seen = []

    async def complete(self, messages, tools=None):
        self.messages_seen.append(list(messages))
        resp = self.responses[self.calls]
        self.calls += 1
        return resp


class TestRunnerApprovalIntegration:
    def _setup(self, tmp_path):
        cfg = AgentConfig()
        cfg.workspace = str(tmp_path)
        registry = ToolRegistry(cfg.tools)
        calls = {"count": 0}

        @registry.register(
            name="protected_write",
            description="Write a file",
            parameters={"type": "object", "properties": {"path": {"type": "string"}}},
            requires_confirm=True,
        )
        async def _protected_write(path: str = "", context=None):
            calls["count"] += 1
            return {"written": path}

        executor = Executor(registry, cfg)
        store = RunStore(tmp_path / "entelechy.db")
        gateway = _FakeGateway([
            ModelResponse(
                content="calling",
                tool_calls=[ToolCall(id="call1", name="protected_write", arguments='{"path": "a.txt"}')],
            ),
            ModelResponse(content="finished"),
        ])
        runner = NativeAgentRunner(
            store=store, gateway=gateway, executor=executor,
            policy=AgentRuntimePolicy(max_tool_calls=10), worker_id="worker-1",
        )
        return runner, gateway, store, calls

    @pytest.mark.asyncio
    async def test_runner_waits_then_resumes_after_allow(self, tmp_path):
        runner, gateway, store, calls = self._setup(tmp_path)
        result = await runner.run("write a.txt", session_id="s1")
        assert result.status == "waiting_approval"
        assert gateway.calls == 1
        assert calls["count"] == 0
        pending = runner.approvals.pending()
        assert len(pending) == 1
        request_id = pending[0]["request_id"]
        run_id = result.run_id

        runner.approvals.approve(request_id, authorizer="local-ui", client_kind="local")
        resumed = await runner.resume(run_id)

        assert resumed.status == "succeeded"
        assert resumed.answer == "finished"
        assert gateway.calls == 2
        assert calls["count"] == 1
        assert len(resumed.tool_calls) == 1
        assert resumed.tool_calls[0]["status"] == "succeeded"
        # Approval must not be re-requested after consumption.
        assert len(runner.approvals.pending()) == 0

    @pytest.mark.asyncio
    async def test_runner_receives_user_denied_tool_result(self, tmp_path):
        runner, gateway, store, calls = self._setup(tmp_path)
        result = await runner.run("write a.txt", session_id="s1")
        assert result.status == "waiting_approval"
        request_id = runner.approvals.pending()[0]["request_id"]
        runner.approvals.deny(request_id, authorizer="local-ui")

        resumed = await runner.resume(result.run_id)
        assert resumed.status == "succeeded"
        assert resumed.answer == "finished"
        assert calls["count"] == 0
        tool_msgs = [m for m in store.get_transcript(result.run_id) if m["role"] == "tool"]
        assert tool_msgs[-1]["content"] == "user_denied"
        second_call_messages = gateway.messages_seen[1]
        assert any(m.role == "tool" and m.content == "user_denied" for m in second_call_messages)


class TestApprovalApi:
    def test_permissions_approve_by_request_id_and_loopback_only(self, tmp_path, monkeypatch):
        from fastapi.testclient import TestClient
        from entelechy import api_server

        store = RunStore(tmp_path / "entelechy.db")
        run_id, inv_id, approval, service = _waiting_run(store)
        monkeypatch.setattr(api_server, "_is_loopback_client", lambda request: True)
        previous_store = api_server._api_state.get("run_store")
        api_server._api_state["run_store"] = store
        try:
            client = TestClient(api_server.create_app())
            response = client.post(
                "/permissions/approve",
                json={
                    "request_id": approval["request_id"],
                    "decision": "allowed_once",
                    "authorizer": "local-ui",
                },
            )
            assert response.status_code == 200
            assert response.json()["decision"] == "allowed_once"
            assert store.get_run(run_id)["status"] == "running"
            assert store.get_tool_invocation(inv_id)["status"] == "ready"

            # Double decision returns conflict, not a second execution grant.
            again = client.post("/permissions/approve", json={"request_id": approval["request_id"]})
            assert again.status_code == 409

            # Non-loopback clients are read-only.
            run_id2, inv_id2, approval2, _ = _waiting_run(store)
            monkeypatch.setattr(api_server, "_is_loopback_client", lambda request: False)
            remote = client.post(
                "/permissions/approve",
                json={"request_id": approval2["request_id"], "decision": "allowed_once"},
            )
            assert remote.status_code == 403
            assert service.get(approval2["request_id"])["decision"] is None
            assert store.get_run(run_id2)["status"] == "waiting_approval"
        finally:
            if previous_store is None:
                api_server._api_state.pop("run_store", None)
            else:
                api_server._api_state["run_store"] = previous_store
