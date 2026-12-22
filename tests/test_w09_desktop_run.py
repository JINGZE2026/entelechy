"""W09 desktop Run/SSE/approval integration tests (no Tauri/Playwright required)."""
from __future__ import annotations

import json
import time
import uuid

import pytest
from fastapi.testclient import TestClient

from entelechy.config import AgentConfig
from entelechy.core.executor import Executor
from entelechy.core.model_gateway import ModelResponse
from entelechy.core.run_store import RunStore
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
from entelechy.core.workspace_trust import WorkspaceTrustStore
from entelechy.models.llm_adapter import ToolCall
from entelechy.tools import register_builtin_tools
from entelechy.tools.registry import ToolRegistry


def _parse_sse(text: str) -> list[dict]:
    events = []
    for block in text.split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data:"):
                try:
                    events.append(json.loads(line[5:].strip()))
                except json.JSONDecodeError:
                    pass
    return events


def _wait_run(client, run_id: str, target: set[str], timeout: float = 5.0) -> dict:
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        resp = client.get(f"/runs/{run_id}")
        assert resp.status_code == 200
        last = resp.json()["run"]
        if last["status"] in target:
            return last
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} did not reach {target}, last={last}")


def _build_registry_and_executor(tmp_path):
    cfg = AgentConfig()
    cfg.workspace = str(tmp_path)
    registry = ToolRegistry(cfg.tools)
    register_builtin_tools(registry)

    @registry.register(
        name="read_data",
        description="read deterministic data",
        parameters={"type": "object", "properties": {}},
        read_only=True,
        side_effect_scope="read",
        requires_confirm=False,
        idempotency_support=True,
    )
    async def _read_data(context=None):
        return {"ok": True}

    executor = Executor(registry, cfg)
    return cfg, registry, executor


class _FakeGateway:
    def __init__(self, first_calls, final_answer="任务完成"):
        self.first_calls = first_calls
        self.final_answer = final_answer
        self.calls = 0
        self.messages_seen = []

    async def complete(self, messages, tools=None):
        self.messages_seen.append(list(messages))
        self.calls += 1
        if self.calls == 1:
            return ModelResponse(content="", tool_calls=self.first_calls)
        return ModelResponse(content=self.final_answer)


def _install_factory(api_server, monkeypatch, store, tmp_path, gateway, executor, session_id):
    def factory(*, run_id, session_id, folder="", auto_confirm=False):
        return NativeAgentRunner(
            store=store,
            gateway=gateway,
            executor=executor,
            policy=AgentRuntimePolicy(max_tool_calls=20),
            worker_id=f"test-worker-{uuid.uuid4().hex[:6]}",
            context={
                "workspace": str(tmp_path),
                "workspace_trusted": True,
                "session_id": session_id,
            },
        )

    monkeypatch.setitem(api_server._api_state, "runner_factory", factory)


class TestDesktopTaskStream:
    def test_task_stream_decoupled_from_disconnect(self, tmp_path, monkeypatch):
        from entelechy import api_server

        class _SlowGateway:
            async def complete(self, messages, tools=None):
                import asyncio
                await asyncio.sleep(0.2)
                return ModelResponse(content="done after disconnect")

        class _DummyExecutor:
            registry = None

            class config:
                workspace = str(tmp_path)

            async def execute_tool(self, *args, **kwargs):
                raise AssertionError("no tools expected")

        session_id = f"w09-disconnect-{uuid.uuid4().hex[:6]}"
        monkeypatch.setattr(api_server, "_is_loopback_client", lambda r: True)
        with TestClient(api_server.create_app()) as client:
            store = api_server._api_state["run_store"]
            _install_factory(
                api_server, monkeypatch, store, tmp_path, _SlowGateway(), _DummyExecutor(), session_id
            )
            with client.stream(
                "POST", "/task/stream", json={"task": "stream test", "session_id": session_id}
            ) as resp:
                assert resp.status_code == 200
                run_id = None
                for line in resp.iter_lines():
                    if line.startswith("data:"):
                        evt = json.loads(line[5:].strip())
                        run_id = evt.get("run_id")
                        if run_id:
                            break
                assert run_id
            # Disconnect happened; the Run must still finish independently.
            final = _wait_run(client, run_id, {"succeeded", "failed", "cancelled"})
            assert final["status"] == "succeeded"
            detail = client.get(f"/runs/{run_id}").json()
            assert any(
                m["role"] == "assistant" and m["content"] == "done after disconnect"
                for m in detail["transcript"]
            )

    def test_six_tools_plus_one_approval_write_file(self, tmp_path, monkeypatch):
        from entelechy import api_server

        cfg, registry, executor = _build_registry_and_executor(tmp_path)
        target = tmp_path / "approved_output.txt"
        calls = [
            ToolCall(id=f"r{i}", name="read_data", arguments="{}") for i in range(5)
        ] + [
            ToolCall(
                id="write1",
                name="file_write",
                arguments=json.dumps({"path": str(target), "content": "approved-write"}),
            )
        ]
        gateway = _FakeGateway(calls, final_answer="任务完成")
        session_id = f"w09-golden-{uuid.uuid4().hex[:6]}"
        monkeypatch.setattr(api_server, "_is_loopback_client", lambda r: True)
        with TestClient(api_server.create_app()) as client:
            store = api_server._api_state["run_store"]
            _install_factory(api_server, monkeypatch, store, tmp_path, gateway, executor, session_id)
            resp = client.post(
                "/task/stream",
                json={"task": "run six tools and write file", "session_id": session_id, "folder": str(tmp_path)},
            )
            assert resp.status_code == 200
            events = _parse_sse(resp.text)
            auth_events = [
                e for e in events
                if e.get("type") == "phase" and e.get("requires_confirmation") and e.get("request_id")
            ]
            assert len(auth_events) == 1
            auth = auth_events[0]
            run_id = auth["run_id"]
            assert auth["tool"] == "file_write"
            assert auth["arguments"]["path"] == str(target)

            run = store.get_run(run_id)
            assert run["status"] == "waiting_approval"
            assert not target.exists()
            # 5 read tools succeeded; file_write is waiting for approval.
            invocations = store.list_tool_invocations(run_id)
            assert len(invocations) == 6
            assert [i["status"] for i in invocations] == ["succeeded"] * 5 + ["waiting_approval"]

            pending = client.get("/approvals/pending", params={"session_id": session_id}).json()
            assert pending["count"] == 1
            pending_item = pending["approvals"][0]
            assert pending_item["request_id"] == auth["request_id"]
            assert pending_item["run_status"] == "waiting_approval"
            assert pending_item["arguments"]["path"] == str(target)

            approve = client.post(
                "/permissions/approve",
                json={
                    "request_id": auth["request_id"],
                    "decision": "allowed_once",
                    "authorizer": "local-ui",
                },
            )
            assert approve.status_code == 200
            assert approve.json()["decision"] == "allowed_once"
            assert approve.json()["run_id"] == run_id

            final = _wait_run(client, run_id, {"succeeded", "failed", "cancelled"})
            assert final["status"] == "succeeded"
            assert target.read_text(encoding="utf-8") == "approved-write"
            assert gateway.calls == 2
            detail = client.get(f"/runs/{run_id}").json()
            assert [i["status"] for i in detail["invocations"]] == ["succeeded"] * 6
            assert any(m["role"] == "assistant" and m["content"] == "任务完成" for m in detail["transcript"])
            tool_msgs = [m for m in detail["transcript"] if m["role"] == "tool"]
            assert len(tool_msgs) == 6
            # The second model call saw all six tool results.
            assert sum(1 for m in gateway.messages_seen[1] if getattr(m, "role", "") == "tool") == 6

            legacy = client.get(f"/runs/{run_id}/events?format=legacy&follow=false")
            legacy_events = _parse_sse(legacy.text)
            assert any(e.get("type") == "answer" and e.get("content") == "任务完成" for e in legacy_events)
            assert legacy_events[-1]["type"] == "done"

    def test_deny_approval_resumes_with_user_denied(self, tmp_path, monkeypatch):
        from entelechy import api_server

        cfg, registry, executor = _build_registry_and_executor(tmp_path)
        target = tmp_path / "should_not_exist.txt"
        gateway = _FakeGateway(
            [ToolCall(id="write1", name="file_write", arguments=json.dumps({"path": str(target), "content": "no"}))],
            final_answer="已拒绝写入",
        )
        session_id = f"w09-deny-{uuid.uuid4().hex[:6]}"
        monkeypatch.setattr(api_server, "_is_loopback_client", lambda r: True)
        with TestClient(api_server.create_app()) as client:
            store = api_server._api_state["run_store"]
            _install_factory(api_server, monkeypatch, store, tmp_path, gateway, executor, session_id)
            resp = client.post("/task/stream", json={"task": "write file", "session_id": session_id})
            events = _parse_sse(resp.text)
            auth = next(e for e in events if e.get("request_id"))
            run_id = auth["run_id"]
            assert store.get_run(run_id)["status"] == "waiting_approval"
            denied = client.post(
                "/permissions/approve",
                json={"request_id": auth["request_id"], "decision": "denied", "authorizer": "local-ui"},
            )
            assert denied.status_code == 200
            final = _wait_run(client, run_id, {"succeeded", "failed", "cancelled"})
            assert final["status"] == "succeeded"
            assert not target.exists()
            detail = client.get(f"/runs/{run_id}").json()
            tool_msgs = [m for m in detail["transcript"] if m["role"] == "tool"]
            assert tool_msgs[-1]["content"] == "user_denied"
            assert any(m["role"] == "assistant" and m["content"] == "已拒绝写入" for m in detail["transcript"])

    def test_existing_run_subscription_replays_without_new_task(self, tmp_path, monkeypatch):
        from entelechy import api_server

        monkeypatch.setattr(api_server, "_is_loopback_client", lambda r: True)
        with TestClient(api_server.create_app()) as client:
            store: RunStore = api_server._api_state["run_store"]
            run = store.create_run(session_id="existing-session", kind="native_agent")
            store.add_run_message(run["run_id"], "existing-session", "user", "old task")
            store.claim_run(run["run_id"], "seed")
            store.finish_run(
                run["run_id"],
                status="succeeded",
                result={"answer": "replay answer"},
                fence_token=1,
                assistant_message={"content": "replay answer"},
            )
            api_server._api_state["run_tasks"] = {}
            resp = client.post("/task/stream", json={"task": "", "run_id": run["run_id"]})
            assert resp.status_code == 200
            events = _parse_sse(resp.text)
            assert any(e.get("type") == "answer" and e.get("content") == "replay answer" for e in events)
            assert events[-1]["type"] == "done"
            assert run["run_id"] not in api_server._api_state.get("run_tasks", {})

    def test_relative_file_write_approval_uses_session_workspace(self, tmp_path, monkeypatch):
        from entelechy import api_server
        from entelechy.core.permissions import PermissionManager, PermissionMode

        cfg, registry, executor = _build_registry_and_executor(tmp_path)
        executor.set_permission_manager(
            PermissionManager(mode=PermissionMode.SUGGEST, workspace=str(tmp_path))
        )
        gateway = _FakeGateway(
            [ToolCall(id="w1", name="file_write", arguments=json.dumps({"path": "rel.txt", "content": "rel-ok"}))],
            final_answer="相对路径写入完成",
        )
        session_id = f"w09-rel-{uuid.uuid4().hex[:6]}"
        monkeypatch.setattr(api_server, "_is_loopback_client", lambda r: True)
        with TestClient(api_server.create_app()) as client:
            store = api_server._api_state["run_store"]
            _install_factory(api_server, monkeypatch, store, tmp_path, gateway, executor, session_id)
            resp = client.post(
                "/task/stream",
                json={"task": "write relative file", "session_id": session_id, "folder": str(tmp_path)},
            )
            events = _parse_sse(resp.text)
            auth = next(e for e in events if e.get("request_id"))
            assert auth["tool"] == "file_write"
            assert not (tmp_path / "rel.txt").exists()
            approve = client.post(
                "/permissions/approve",
                json={"request_id": auth["request_id"], "decision": "allowed_once", "authorizer": "local-ui"},
            )
            assert approve.status_code == 200
            final = _wait_run(client, auth["run_id"], {"succeeded", "failed", "cancelled"})
            assert final["status"] == "succeeded"
            assert (tmp_path / "rel.txt").read_text(encoding="utf-8") == "rel-ok"
