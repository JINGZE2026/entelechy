"""W08 cancellation, pause/resume, recovery matrix, fencing and concurrency tests."""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from entelechy.config import AgentConfig
from entelechy.core.executor import Executor
from entelechy.core.model_gateway import ModelResponse
from entelechy.core.run_store import RunConflictError, RunStore
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
from entelechy.models.llm_adapter import ToolCall
from entelechy.tools.registry import ToolRegistry


class _Gateway:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    async def complete(self, messages, tools=None):
        resp = self.responses[self.calls]
        self.calls += 1
        return resp() if callable(resp) else resp


def _five_tools(n=2):
    return [ToolCall(id=f"c{i}", name="tool", arguments="{}") for i in range(n)]


def _expire_lease(store: RunStore, run_id: str) -> None:
    with store._connect() as conn:
        conn.execute(
            "UPDATE agent_runs SET lease_expires_at = ? WHERE run_id = ?",
            (time.time() - 10, run_id),
        )


def _runner(tmp_path, store, gateway, executor, **kwargs):
    return NativeAgentRunner(
        store=store,
        gateway=gateway,
        executor=executor,
        policy=AgentRuntimePolicy(max_tool_calls=20),
        **kwargs,
    )


class TestCancellation:
    def test_cancel_persists_flag_and_cancels_pending_tools(self, tmp_path):
        store = RunStore(tmp_path / "entelechy.db")
        run = store.create_run(session_id="s1")
        store.claim_run(run["run_id"], "w1")
        batch = store.commit_assistant_batch(
            run["run_id"], "", [{"id": "c1", "name": "demo", "arguments": {}},
                                {"id": "c2", "name": "demo", "arguments": {}}],
            iteration=1, fence_token=1,
        )
        cancelled = store.cancel_run(run["run_id"], reason="user_cancel")
        assert cancelled["status"] == "cancelling"
        assert cancelled["cancel_requested"] == 1
        statuses = [i["status"] for i in store.list_tool_invocations(run["run_id"])]
        assert statuses == ["cancelled", "cancelled"]
        events = [e["type"] for e in store.get_events(run["run_id"])]
        assert "run.cancel_requested" in events
        assert events.count("tool.cancelled") == 2

    @pytest.mark.asyncio
    async def test_runner_cancel_after_model_batch_never_executes_tools(self, tmp_path):
        cfg = AgentConfig()
        cfg.workspace = str(tmp_path)
        registry = ToolRegistry(cfg.tools)
        calls = {"n": 0}

        @registry.register(
            name="tool", description="x", parameters={"type": "object", "properties": {}},
            read_only=False, side_effect_scope="state_write", requires_confirm=False,
        )
        async def _tool(context=None):
            calls["n"] += 1
            return "ok"

        executor = Executor(registry, cfg)
        store = RunStore(tmp_path / "entelechy.db")

        def _cancel_after_batch(event):
            if event["type"] == "model.tool_batch":
                store.cancel_run(event["run_id"], reason="cancel_before_side_effects")

        runner = _runner(
            tmp_path, store, _Gateway([ModelResponse(content="", tool_calls=_five_tools(2))]),
            executor, on_event=_cancel_after_batch, worker_id="w1",
            context={"workspace": str(tmp_path), "workspace_trusted": True},
        )
        result = await runner.run("cancel me", session_id="s1")
        assert result.status == "cancelled"
        assert calls["n"] == 0
        statuses = [i["status"] for i in store.list_tool_invocations(result.run_id)]
        assert statuses == ["cancelled", "cancelled"]

    @pytest.mark.asyncio
    async def test_cancel_during_non_idempotent_execution_marks_unknown(self, tmp_path):
        cfg = AgentConfig()
        cfg.workspace = str(tmp_path)
        registry = ToolRegistry(cfg.tools)
        store = RunStore(tmp_path / "entelechy.db")
        calls = {"n": 0}

        @registry.register(
            name="side_effect_tool", description="x", parameters={"type": "object", "properties": {}},
            read_only=False, side_effect_scope="state_write", requires_confirm=False,
            idempotency_support=False,
        )
        async def _side_effect(context=None):
            calls["n"] += 1
            store.cancel_run(context["run_id"], reason="cancel_during_execution")
            return {"applied": True}

        executor = Executor(registry, cfg)
        gateway = _Gateway([
            ModelResponse(content="", tool_calls=[
                ToolCall(id="c1", name="side_effect_tool", arguments="{}")
            ]),
        ])
        runner = _runner(
            tmp_path, store, gateway, executor, worker_id="w1",
            context={"workspace": str(tmp_path), "workspace_trusted": True},
        )
        result = await runner.run("side effect", session_id="s1")
        assert result.status == "cancelled"
        assert calls["n"] == 1
        inv = store.list_tool_invocations(result.run_id)[0]
        assert inv["status"] == "unknown"
        assert inv["error"] == "unknown_after_cancel"
        tool_msgs = [m for m in store.get_transcript(result.run_id) if m["role"] == "tool"]
        assert tool_msgs and tool_msgs[-1]["content"].startswith("unknown:")
        events = [e["type"] for e in store.get_events(result.run_id)]
        assert "tool.unknown" in events
        assert "run.cancelled" in events

    @pytest.mark.asyncio
    async def test_cancel_during_idempotent_execution_keeps_result(self, tmp_path):
        cfg = AgentConfig()
        cfg.workspace = str(tmp_path)
        registry = ToolRegistry(cfg.tools)
        store = RunStore(tmp_path / "entelechy.db")

        @registry.register(
            name="read_tool", description="x", parameters={"type": "object", "properties": {}},
            read_only=True, side_effect_scope="read", requires_confirm=False,
            idempotency_support=True,
        )
        async def _read(context=None):
            store.cancel_run(context["run_id"], reason="cancel_race")
            return "known-result"

        executor = Executor(registry, cfg)
        runner = _runner(
            tmp_path, store,
            _Gateway([ModelResponse(content="", tool_calls=[
                ToolCall(id="c1", name="read_tool", arguments="{}")
            ])]),
            executor, worker_id="w1",
            context={"workspace": str(tmp_path), "workspace_trusted": True},
        )
        result = await runner.run("read", session_id="s1")
        assert result.status == "cancelled"
        inv = store.list_tool_invocations(result.run_id)[0]
        assert inv["status"] == "succeeded"
        tool_msgs = [m for m in store.get_transcript(result.run_id) if m["role"] == "tool"]
        assert tool_msgs[-1]["content"] == "known-result"


class TestPauseResume:
    @pytest.mark.asyncio
    async def test_pause_at_safe_commit_point_and_resume_same_run(self, tmp_path):
        cfg = AgentConfig()
        cfg.workspace = str(tmp_path)
        registry = ToolRegistry(cfg.tools)
        store = RunStore(tmp_path / "entelechy.db")
        calls = {"n": 0}

        @registry.register(
            name="tool", description="x", parameters={"type": "object", "properties": {}},
            read_only=True, side_effect_scope="read", requires_confirm=False,
            idempotency_support=True,
        )
        async def _tool(context=None):
            calls["n"] += 1
            if calls["n"] == 1:
                store.request_pause(context["run_id"], reason="pause_after_first")
            return {"step": calls["n"]}

        executor = Executor(registry, cfg)
        gateway = _Gateway([
            ModelResponse(content="", tool_calls=_five_tools(2)),
            ModelResponse(content="finished"),
        ])
        runner = _runner(
            tmp_path, store, gateway, executor, worker_id="w1",
            context={"workspace": str(tmp_path), "workspace_trusted": True},
        )
        paused = await runner.run("two steps", session_id="s1")
        assert paused.status == "paused"
        assert calls["n"] == 1
        invs = store.list_tool_invocations(paused.run_id)
        assert [i["status"] for i in invs] == ["succeeded", "proposed"]
        assert gateway.calls == 1
        events_before = store.get_events(paused.run_id)
        assert any(e["type"] == "run.pause_requested" for e in events_before)
        assert any(e["type"] == "run.paused" for e in events_before)
        assert not any(
            e["type"] == "tool.executing" and e["payload"].get("invocation_id") == invs[1]["invocation_id"]
            for e in events_before
        )

        resumed_run = store.resume_run(paused.run_id)
        assert resumed_run["status"] == "queued"
        result = await runner.resume(paused.run_id)
        assert result.status == "succeeded"
        assert result.answer == "finished"
        assert result.run_id == paused.run_id
        assert calls["n"] == 2
        assert [i["status"] for i in store.list_tool_invocations(paused.run_id)] == ["succeeded", "succeeded"]
        assert gateway.calls == 2
        all_events = store.get_events(paused.run_id)
        seqs = [e["seq"] for e in all_events]
        assert seqs == list(range(1, len(seqs) + 1))
        assert [e["type"] for e in all_events].count("run.resumed") == 1
        # First tool result must not be replayed/duplicated.
        tool_msgs = [m for m in store.get_transcript(paused.run_id) if m["role"] == "tool"]
        assert len(tool_msgs) == 2
        assert len({m["tool_call_id"] for m in tool_msgs}) == 2

    @pytest.mark.asyncio
    async def test_pause_requested_during_model_call_pauses_before_tools(self, tmp_path):
        cfg = AgentConfig()
        cfg.workspace = str(tmp_path)
        registry = ToolRegistry(cfg.tools)
        store = RunStore(tmp_path / "entelechy.db")
        calls = {"n": 0}

        @registry.register(
            name="tool", description="x", parameters={"type": "object", "properties": {}},
            read_only=True, side_effect_scope="read", requires_confirm=False,
            idempotency_support=True,
        )
        async def _tool(context=None):
            calls["n"] += 1
            return "ok"

        executor = Executor(registry, cfg)
        run_id = "run_pause_model"

        def _pause_then_call():
            store.request_pause(run_id, reason="pause_in_flight")
            return ModelResponse(content="", tool_calls=_five_tools(1))

        gateway = _Gateway([_pause_then_call, ModelResponse(content="finished")])
        runner = _runner(
            tmp_path, store, gateway, executor, worker_id="w1",
            context={"workspace": str(tmp_path), "workspace_trusted": True},
        )
        paused = await runner.run("pause in model", session_id="s1", run_id=run_id)
        assert paused.status == "paused"
        assert calls["n"] == 0
        assert [i["status"] for i in store.list_tool_invocations(run_id)] == ["proposed"]
        assert gateway.calls == 1

        store.resume_run(run_id)
        result = await runner.resume(run_id)
        assert result.status == "succeeded"
        assert calls["n"] == 1
        assert gateway.calls == 2

    def test_pause_queued_run_is_immediate_and_resume_requeues(self, tmp_path):
        store = RunStore(tmp_path / "entelechy.db")
        run = store.create_run(session_id="s1")
        paused = store.request_pause(run["run_id"])
        assert paused["status"] == "paused"
        resumed = store.resume_run(run["run_id"])
        assert resumed["status"] == "queued"


class TestRecoveryAndFencing:
    def test_recovery_non_idempotent_executing_becomes_unknown_and_manual_reconcile(self, tmp_path):
        store = RunStore(tmp_path / "entelechy.db")
        run = store.create_run(session_id="s1")
        store.claim_run(run["run_id"], "w-old")
        batch = store.commit_assistant_batch(
            run["run_id"], "", [{"id": "c1", "name": "demo", "arguments": {},
                                 "idempotency_support": False}],
            iteration=1, fence_token=1,
        )
        inv_id = batch["invocations"][0]["invocation_id"]
        store.transition_tool_invocation(inv_id, "ready")
        store.transition_tool_invocation(inv_id, "executing")
        _expire_lease(store, run["run_id"])

        recovered = store.recover_interrupted_runs()
        assert recovered == [run["run_id"]]
        assert store.get_run(run["run_id"])["status"] == "queued"
        inv = store.get_tool_invocation(inv_id)
        assert inv["status"] == "unknown"
        assert inv["error"] == "unknown_after_worker_crash"
        tool_msgs = [m for m in store.get_transcript(run["run_id"]) if m["role"] == "tool"]
        assert len(tool_msgs) == 1
        assert tool_msgs[0]["content"].startswith("unknown:")
        events = [e["type"] for e in store.get_events(run["run_id"])]
        assert "run.recovered" in events and "tool.unknown" in events

        # Old worker's late commits are rejected by fence/state checks.
        with pytest.raises(RunConflictError):
            store.complete_tool_invocation(inv_id, success=True, result="late", fence_token=1)
        with pytest.raises(RunConflictError):
            store.transition_run(run["run_id"], "succeeded", fence_token=1)
        claimed = store.claim_run(run["run_id"], "w-new")
        assert claimed is not None
        with pytest.raises(RunConflictError):
            store.commit_assistant_batch(
                run["run_id"], "", [{"id": "c9", "name": "demo", "arguments": {}}],
                iteration=2, fence_token=1,
            )

        reconciled = store.resolve_unknown_invocation(
            inv_id, outcome="failed", error="verified not applied", operator="ops"
        )
        assert reconciled["status"] == "failed"
        assert any(e["type"] == "tool.reconciled" for e in store.get_events(run["run_id"]))

    def test_recovery_idempotent_executing_requeues_ready(self, tmp_path):
        store = RunStore(tmp_path / "entelechy.db")
        run = store.create_run(session_id="s1")
        store.claim_run(run["run_id"], "w-old")
        batch = store.commit_assistant_batch(
            run["run_id"], "", [{"id": "c1", "name": "read_tool", "arguments": {},
                                 "idempotency_support": True}],
            iteration=1, fence_token=1,
        )
        inv_id = batch["invocations"][0]["invocation_id"]
        store.transition_tool_invocation(inv_id, "ready")
        store.transition_tool_invocation(inv_id, "executing")
        _expire_lease(store, run["run_id"])

        assert store.recover_interrupted_runs() == [run["run_id"]]
        assert store.get_run(run["run_id"])["status"] == "queued"
        inv = store.get_tool_invocation(inv_id)
        assert inv["status"] == "ready"
        assert inv["idempotency_support"] == 1
        assert store.idempotency_key(run["run_id"], inv_id) == f"{run['run_id']}:{inv_id}"
        events = [e["type"] for e in store.get_events(run["run_id"])]
        assert "tool.recovered_ready" in events
        assert "tool.unknown" not in events

    def test_recovery_preserves_waiting_approval_pending_and_paused(self, tmp_path):
        store = RunStore(tmp_path / "entelechy.db")
        # Waiting approval run
        wait_run = store.create_run(session_id="s1")
        store.claim_run(wait_run["run_id"], "w1")
        batch = store.commit_assistant_batch(
            wait_run["run_id"], "",
            [{"id": "c1", "name": "protected", "arguments": {}}],
            iteration=1, fence_token=1,
        )
        inv_id = batch["invocations"][0]["invocation_id"]
        approval = store.request_approval(wait_run["run_id"], inv_id)
        # Pending unexecuted tools on an expired running run
        pending_run = store.create_run(session_id="s2")
        store.claim_run(pending_run["run_id"], "w1")
        store.commit_assistant_batch(
            pending_run["run_id"], "",
            [{"id": "c1", "name": "demo", "arguments": {}}],
            iteration=1, fence_token=1,
        )
        _expire_lease(store, pending_run["run_id"])
        # Paused run
        paused_run = store.create_run(session_id="s3")
        store.request_pause(paused_run["run_id"])

        recovered = store.recover_interrupted_runs()
        assert recovered == [pending_run["run_id"]]
        assert store.get_run(wait_run["run_id"])["status"] == "waiting_approval"
        assert store.get_approval(approval["request_id"])["decision"] is None
        assert store.get_tool_invocation(inv_id)["status"] == "waiting_approval"
        assert store.get_run(pending_run["run_id"])["status"] == "queued"
        assert [i["status"] for i in store.list_tool_invocations(pending_run["run_id"])] == ["proposed"]
        assert store.get_run(paused_run["run_id"])["status"] == "paused"

    def test_recovery_cancelling_marks_non_idempotent_unknown(self, tmp_path):
        store = RunStore(tmp_path / "entelechy.db")
        run = store.create_run(session_id="s1")
        store.claim_run(run["run_id"], "w1")
        batch = store.commit_assistant_batch(
            run["run_id"], "",
            [
                {"id": "c1", "name": "side_effect", "arguments": {}, "idempotency_support": False},
                {"id": "c2", "name": "pending", "arguments": {}, "idempotency_support": False},
            ],
            iteration=1, fence_token=1,
        )
        inv1, inv2 = [i["invocation_id"] for i in batch["invocations"]]
        store.transition_tool_invocation(inv1, "ready")
        store.transition_tool_invocation(inv1, "executing")
        store.cancel_run(run["run_id"], reason="stop")
        assert store.get_run(run["run_id"])["status"] == "cancelling"
        assert store.get_tool_invocation(inv2)["status"] == "cancelled"

        store.recover_interrupted_runs()
        assert store.get_run(run["run_id"])["status"] == "cancelled"
        assert store.get_tool_invocation(inv1)["status"] == "unknown"
        assert store.get_tool_invocation(inv2)["status"] == "cancelled"
        events = [e["type"] for e in store.get_events(run["run_id"])]
        assert "tool.unknown" in events and "run.cancelled" in events

    def test_concurrent_claim_single_winner_and_old_fence_rejected(self, tmp_path):
        store = RunStore(tmp_path / "entelechy.db")
        run = store.create_run(session_id="s1")

        def _claim(i):
            return store.claim_run(run["run_id"], f"worker-{i}")

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(_claim, range(8)))
        winners = [r for r in results if r is not None]
        assert len(winners) == 1
        old_claim = winners[0]
        assert old_claim["fence_token"] == 1

        _expire_lease(store, run["run_id"])
        assert store.recover_interrupted_runs() == [run["run_id"]]
        new_claim = store.claim_run(run["run_id"], "worker-new")
        assert new_claim is not None
        assert new_claim["fence_token"] == 3

        assert store.heartbeat_run(run["run_id"], old_claim["lease_owner"], 1) is False
        with pytest.raises(RunConflictError):
            store.transition_run(run["run_id"], "failed", fence_token=1, fields={"error": "late"})
        # New fence can commit normally.
        batch = store.commit_assistant_batch(
            run["run_id"], "", [{"id": "c1", "name": "demo", "arguments": {}}],
            iteration=1, fence_token=new_claim["fence_token"],
        )
        assert len(batch["invocations"]) == 1

    @pytest.mark.asyncio
    async def test_idempotent_tool_receives_deterministic_idempotency_key(self, tmp_path):
        cfg = AgentConfig()
        cfg.workspace = str(tmp_path)
        registry = ToolRegistry(cfg.tools)
        store = RunStore(tmp_path / "entelechy.db")
        seen = {}

        @registry.register(
            name="read_data", description="read", parameters={"type": "object", "properties": {}},
            read_only=True, side_effect_scope="read", requires_confirm=False,
            idempotency_support=True,
        )
        async def _read(context=None):
            seen["key"] = context.get("idempotency_key")
            return "ok"

        executor = Executor(registry, cfg)
        gateway = _Gateway([
            ModelResponse(content="", tool_calls=[
                ToolCall(id="c1", name="read_data", arguments="{}")
            ]),
            ModelResponse(content="done"),
        ])
        runner = _runner(
            tmp_path, store, gateway, executor, worker_id="w1",
            context={"workspace": str(tmp_path), "workspace_trusted": True},
        )
        result = await runner.run("read", session_id="s1")
        assert result.status == "succeeded"
        inv = store.list_tool_invocations(result.run_id)[0]
        assert seen["key"] == f"{result.run_id}:{inv['invocation_id']}"
        assert inv["idempotency_support"] == 1


class TestRunControlApi:
    def test_cancel_pause_resume_endpoints(self, tmp_path):
        from fastapi.testclient import TestClient
        from entelechy import api_server

        store = RunStore(tmp_path / "entelechy.db")
        previous = api_server._api_state.get("run_store")
        api_server._api_state["run_store"] = store
        try:
            client = TestClient(api_server.create_app())
            run = store.create_run(session_id="s1")
            response = client.post(f"/runs/{run['run_id']}/pause")
            assert response.status_code == 200
            assert response.json()["status"] == "paused"
            response = client.post(f"/runs/{run['run_id']}/resume")
            assert response.status_code == 200
            assert response.json()["status"] == "queued"
            response = client.post(f"/runs/{run['run_id']}/cancel", json={"reason": "api_cancel"})
            assert response.status_code == 200
            assert response.json()["status"] == "cancelled"
            assert client.post("/runs/nope/cancel").status_code == 404
            assert client.post(f"/runs/{run['run_id']}/resume").status_code == 409
        finally:
            if previous is None:
                api_server._api_state.pop("run_store", None)
            else:
                api_server._api_state["run_store"] = previous

    def test_resume_endpoint_schedules_canonical_runner_same_run(self, tmp_path, monkeypatch):
        from fastapi.testclient import TestClient
        from entelechy import api_server

        store = RunStore(tmp_path / "entelechy.db")
        previous = api_server._api_state.get("run_store")
        api_server._api_state["run_store"] = store
        calls = []

        async def fake_ensure(run_id, session_id, folder="", auto_confirm=False):
            calls.append({
                "run_id": run_id,
                "session_id": session_id,
                "folder": folder,
                "auto_confirm": auto_confirm,
            })
            return None

        monkeypatch.setattr(api_server, "_ensure_run_task", fake_ensure)
        try:
            client = TestClient(api_server.create_app())
            run = store.create_run(
                session_id="s_resume",
                kind="native_agent",
                spec={"task": "resume me", "folder": str(tmp_path)},
            )
            store.request_pause(run["run_id"], reason="test")
            response = client.post(f"/runs/{run['run_id']}/resume")
            assert response.status_code == 200
            assert response.json()["status"] == "queued"
            assert len(calls) == 1
            assert calls[0]["run_id"] == run["run_id"]
            assert calls[0]["session_id"] == "s_resume"
            assert calls[0]["folder"] == str(tmp_path)
            assert calls[0]["auto_confirm"] is False
        finally:
            if previous is None:
                api_server._api_state.pop("run_store", None)
            else:
                api_server._api_state["run_store"] = previous
