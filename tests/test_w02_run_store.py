"""W02 contract tests: RunStore, Session ownership and task/run reconciliation."""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from entelechy.core.run_store import (
    ApprovalConflictError,
    RunConflictError,
    RunStore,
    reconcile_task_run,
)
from entelechy.memory.session_manager import SessionManager
from entelechy.tasks.store import TaskStore


class TestSchemaAndSessionOwnership:
    def test_legacy_messages_and_run_messages_merge_in_order(self, tmp_path):
        db = tmp_path / "entelechy.db"
        sm = SessionManager(db)
        sid = sm.create_session("legacy")
        sm.add_message(sid, "user", "old question")
        sm.add_message(sid, "assistant", "old answer")

        store = RunStore(db)
        run = store.create_run(session_id=sid, spec={"task": "new task"})
        store.add_run_message(run["run_id"], sid, "user", "new question")
        store.add_run_message(run["run_id"], sid, "assistant", "new answer")

        messages = sm.get_messages(sid, limit=10)
        assert [(m.role, m.content) for m in messages] == [
            ("user", "old question"),
            ("assistant", "old answer"),
            ("user", "new question"),
            ("assistant", "new answer"),
        ]
        assert sm.get_session(sid).message_count == 4
        # New path must not write legacy session_messages.
        with sm._get_conn() as conn:
            legacy_count = conn.execute(
                "SELECT COUNT(*) FROM session_messages WHERE session_id = ?", (sid,)
            ).fetchone()[0]
        assert legacy_count == 2

    def test_get_messages_returns_recent_window_and_excludes_current_run(self, tmp_path):
        db = tmp_path / "entelechy.db"
        sm = SessionManager(db)
        sid = sm.create_session("recent")
        for i in range(3):
            sm.add_message(sid, "user", f"legacy-{i}")
        store = RunStore(db)
        old_run = store.create_run(session_id=sid)
        store.add_run_message(old_run["run_id"], sid, "user", "canon-old-q")
        store.add_run_message(old_run["run_id"], sid, "assistant", "canon-old-a")
        new_run = store.create_run(session_id=sid)
        store.add_run_message(new_run["run_id"], sid, "user", "canon-new-q")
        store.add_run_message(new_run["run_id"], sid, "assistant", "canon-new-a")

        recent = sm.get_messages(sid, limit=2)
        assert [m.content for m in recent] == ["canon-new-q", "canon-new-a"]

        prior = sm.get_messages(sid, limit=20, exclude_run_id=new_run["run_id"])
        contents = [m.content for m in prior]
        assert "canon-new-q" not in contents and "canon-new-a" not in contents
        assert "canon-old-q" in contents and "canon-old-a" in contents
        assert "legacy-0" in contents and "legacy-2" in contents

    def test_recover_sessions_from_run_messages_only(self, tmp_path):
        db = tmp_path / "entelechy.db"
        store = RunStore(db)
        run = store.create_run(session_id="orphan-session")
        store.add_run_message(run["run_id"], "orphan-session", "user", "hello orphan")

        sm = SessionManager(db)
        recovered = sm.recover_sessions()
        assert recovered >= 1
        session = sm.get_session("orphan-session")
        assert session is not None
        assert session.message_count == 1

    def test_delete_session_cleans_run_tables(self, tmp_path):
        db = tmp_path / "entelechy.db"
        sm = SessionManager(db)
        sid = sm.create_session("to delete")
        store = RunStore(db)
        run = store.create_run(session_id=sid)
        store.add_run_message(run["run_id"], sid, "user", "bye")
        inv = store.create_tool_invocation(run["run_id"], "file_write", {"path": "x"})
        store.create_approval(inv["invocation_id"])

        assert sm.delete_session(sid) is True
        assert sm.get_session(sid) is None
        assert store.get_run(run["run_id"]) is None
        assert store.get_transcript(run["run_id"]) == []
        assert store.list_tool_invocations(run["run_id"]) == []
        assert store.get_events(run["run_id"]) == []


class TestRunStateMachine:
    def test_create_claim_and_atomic_events(self, tmp_path):
        store = RunStore(tmp_path / "entelechy.db")
        run = store.create_run(session_id="s1")
        assert run["status"] == "queued"
        assert run["state_version"] == 0
        events = store.get_events(run["run_id"])
        assert [e["type"] for e in events] == ["run.created"]
        assert events[0]["seq"] == 1

        claimed = store.claim_run(run["run_id"], "worker-1", lease_seconds=30)
        assert claimed is not None
        assert claimed["status"] == "running"
        assert claimed["fence_token"] == 1
        assert claimed["lease_owner"] == "worker-1"
        assert store.claim_run(run["run_id"], "worker-2") is None

        done = store.transition_run(
            run["run_id"],
            "succeeded",
            fence_token=1,
            expected_state_version=claimed["state_version"],
            fields={"result": {"answer": "ok"}},
        )
        assert done["status"] == "succeeded"
        assert done["result"] == {"answer": "ok"}
        events = store.get_events(run["run_id"])
        assert [e["type"] for e in events] == ["run.created", "run.claimed", "run.succeeded"]
        assert [e["seq"] for e in events] == [1, 2, 3]
        assert store.get_events(run["run_id"], after_seq=2)[0]["seq"] == 3

    def test_cas_and_fence_reject_stale_writes_without_events(self, tmp_path):
        store = RunStore(tmp_path / "entelechy.db")
        run = store.create_run(session_id="s1")
        claimed = store.claim_run(run["run_id"], "w1")
        assert claimed is not None
        before = len(store.get_events(run["run_id"]))

        with pytest.raises(RunConflictError):
            store.transition_run(run["run_id"], "succeeded", expected_state_version=0, fence_token=1)
        with pytest.raises(RunConflictError):
            store.transition_run(run["run_id"], "succeeded", expected_state_version=claimed["state_version"], fence_token=999)
        with pytest.raises(RunConflictError):
            store.transition_run(run["run_id"], "queued", fence_token=1)

        assert store.get_run(run["run_id"])["status"] == "running"
        assert len(store.get_events(run["run_id"])) == before

    def test_heartbeat_and_lease_recovery(self, tmp_path):
        store = RunStore(tmp_path / "entelechy.db")
        run = store.create_run(session_id="s1")
        claimed = store.claim_run(run["run_id"], "w1", lease_seconds=0.05)
        assert claimed is not None
        fence = claimed["fence_token"]
        assert store.heartbeat_run(run["run_id"], "w1", fence, lease_seconds=5) is True
        assert store.heartbeat_run(run["run_id"], "w1", fence + 1) is False

        # Expire the lease manually and recover.
        with store._connect() as conn:
            conn.execute(
                "UPDATE agent_runs SET lease_expires_at = ? WHERE run_id = ?",
                (time.time() - 10, run["run_id"]),
            )
        assert store.recover_interrupted_runs() == [run["run_id"]]
        recovered = store.get_run(run["run_id"])
        assert recovered["status"] == "queued"
        assert recovered["fence_token"] == fence + 1
        assert recovered["lease_owner"] is None
        assert store.get_events(run["run_id"])[-1]["type"] == "run.recovered"

    def test_cancel_semantics_and_waiting_approval_survives_recovery(self, tmp_path):
        store = RunStore(tmp_path / "entelechy.db")
        queued = store.create_run(session_id="s1")
        cancelled = store.cancel_run(queued["run_id"], reason="test_cancel")
        assert cancelled["status"] == "cancelled"
        assert store.get_events(queued["run_id"])[-1]["type"] == "run.cancelled"

        running = store.create_run(session_id="s1")
        claimed = store.claim_run(running["run_id"], "w1")
        assert claimed is not None
        cancelled_running = store.cancel_run(running["run_id"])
        assert cancelled_running["status"] == "cancelling"
        assert cancelled_running["cancel_requested"] is True
        store.recover_interrupted_runs()
        assert store.get_run(running["run_id"])["status"] == "cancelled"

        waiting = store.create_run(session_id="s1")
        claimed2 = store.claim_run(waiting["run_id"], "w1")
        assert claimed2 is not None
        store.transition_run(waiting["run_id"], "waiting_approval", fence_token=claimed2["fence_token"])
        store.recover_interrupted_runs()
        assert store.get_run(waiting["run_id"])["status"] == "waiting_approval"


class TestToolsAndApprovals:
    def test_tool_invocation_lifecycle_and_approval_once(self, tmp_path):
        store = RunStore(tmp_path / "entelechy.db")
        run = store.create_run(session_id="s1")
        inv = store.create_tool_invocation(
            run["run_id"],
            "file_write",
            {"path": "a.txt"},
            iteration=1,
            ordinal=1,
            side_effect_class="workspace_write",
        )
        assert inv["status"] == "proposed"
        waiting = store.transition_tool_invocation(inv["invocation_id"], "waiting_approval")
        assert waiting["status"] == "waiting_approval"

        approval = store.create_approval(inv["invocation_id"], workspace="/tmp/ws")
        assert approval["decision"] is None
        decided = store.decide_approval(approval["request_id"], "allowed_once", authorizer="local-ui")
        assert decided["decision"] == "allowed_once"
        with pytest.raises(ApprovalConflictError):
            store.decide_approval(approval["request_id"], "denied", authorizer="remote")
        consumed = store.consume_approval(approval["request_id"], invocation_id=inv["invocation_id"])
        assert consumed["consumed_at"] is not None
        with pytest.raises(ApprovalConflictError):
            store.consume_approval(approval["request_id"])

        ready = store.transition_tool_invocation(inv["invocation_id"], "ready", approval_id=approval["request_id"])
        executing = store.transition_tool_invocation(inv["invocation_id"], "executing")
        assert executing["attempts"] == 1
        done = store.transition_tool_invocation(
            inv["invocation_id"],
            "succeeded",
            result_preview={"ok": True},
            result_ref="file:///result.json",
        )
        assert done["status"] == "succeeded"
        events = [e["type"] for e in store.get_events(run["run_id"])]
        assert events.count("approval.decided") == 1
        assert events.count("approval.consumed") == 1
        assert "tool.succeeded" in events

    def test_stale_tool_state_version_rejected(self, tmp_path):
        store = RunStore(tmp_path / "entelechy.db")
        run = store.create_run(session_id="s1")
        inv = store.create_tool_invocation(run["run_id"], "shell_execute", {"command": "echo hi"})
        with pytest.raises(RunConflictError):
            store.transition_tool_invocation(
                inv["invocation_id"], "ready", expected_state_version=99
            )


class TestConcurrency:
    def test_concurrent_events_and_messages_are_contiguous(self, tmp_path):
        store = RunStore(tmp_path / "entelechy.db")
        run = store.create_run(session_id="s1")
        run_id = run["run_id"]

        def worker(i: int) -> None:
            local = RunStore(tmp_path / "entelechy.db")
            for j in range(10):
                local.append_event(run_id, "test.tick", {"i": i, "j": j})
                local.add_run_message(run_id, "s1", "user", f"m-{i}-{j}")

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(worker, range(8)))

        events = store.get_events(run_id, limit=1000)
        seqs = [e["seq"] for e in events]
        # run.created + 80 test.tick + 80 message.appended (event-sourced
        # messages) = 161 events, contiguous seq.
        assert seqs == list(range(1, 162))
        assert sum(1 for e in events if e["type"] == "message.appended") == 80
        transcript = store.get_transcript(run_id)
        assert [m["seq"] for m in transcript] == list(range(1, 81))

    def test_concurrent_claim_only_one_winner(self, tmp_path):
        db = tmp_path / "entelechy.db"
        store = RunStore(db)
        run = store.create_run(session_id="s1")
        barrier = threading.Barrier(6)

        def claim(i: int):
            local = RunStore(db)
            barrier.wait()
            return local.claim_run(run["run_id"], f"worker-{i}")

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(claim, range(6)))
        winners = [r for r in results if r is not None]
        assert len(winners) == 1
        assert store.get_run(run["run_id"])["status"] == "running"


class TestTaskRunReconciliation:
    def test_reconcile_creates_missing_run_for_active_task(self, tmp_path):
        task_store = TaskStore(tmp_path / "tasks.db")
        run_store = RunStore(tmp_path / "entelechy.db")
        task = task_store.enqueue("agent_task", {"session_id": "s1", "prompt": "do work"})

        result = reconcile_task_run(task_store, run_store, task["task_id"])
        assert result["action"] == "run_created"
        linked_task = task_store.get(task["task_id"])
        run = run_store.get_run(linked_task["run_id"])
        assert run is not None
        assert run["task_id"] == task["task_id"]
        assert reconcile_task_run(task_store, run_store, task["task_id"])["action"] == "none"

    def test_reconcile_syncs_terminal_run_to_task(self, tmp_path):
        task_store = TaskStore(tmp_path / "tasks.db")
        run_store = RunStore(tmp_path / "entelechy.db")
        task = task_store.enqueue("agent_task", {"session_id": "s1", "prompt": "do work"})
        task_store.update_status(task["task_id"], "running")
        run = run_store.create_run(session_id="s1", task_id=task["task_id"])
        task_store.link_run(task["task_id"], run["run_id"])
        claimed = run_store.claim_run(run["run_id"], "w1")
        assert claimed is not None
        run_store.transition_run(
            run["run_id"], "succeeded", fence_token=claimed["fence_token"], fields={"result": "done"}
        )

        result = reconcile_task_run(task_store, run_store, task["task_id"])
        assert result["action"] == "task_synced"
        updated = task_store.get(task["task_id"])
        assert updated["status"] == "succeeded"
        assert updated["result"] == "done"

    def test_reconcile_cancelled_task_cancels_active_run(self, tmp_path):
        task_store = TaskStore(tmp_path / "tasks.db")
        run_store = RunStore(tmp_path / "entelechy.db")
        task = task_store.enqueue("agent_task", {"session_id": "s1", "prompt": "do work"})
        task_store.update_status(task["task_id"], "running")
        run = run_store.create_run(session_id="s1", task_id=task["task_id"])
        task_store.link_run(task["task_id"], run["run_id"])
        claimed = run_store.claim_run(run["run_id"], "w1")
        assert claimed is not None
        task_store.update_status(task["task_id"], "cancelled")

        result = reconcile_task_run(task_store, run_store, task["task_id"])
        assert result["action"] == "run_cancelled"
        assert run_store.get_run(run["run_id"])["status"] == "cancelling"
