"""持久任务队列与后台常驻的回归测试。"""

from __future__ import annotations

import asyncio
import json
import time

import pytest

from entelechy.tasks.store import TaskStore


@pytest.fixture()
def store(tmp_path):
    return TaskStore(tmp_path / "tasks.db")


def _record(task_id="t1", status="queued", attempts=0, max_attempts=1):
    now = time.time()
    return {
        "task_id": task_id, "type": "agent_task", "payload": {"prompt": "hi"},
        "status": status, "attempts": attempts, "max_attempts": max_attempts,
        "created_at": now, "updated_at": now,
    }


class TestTaskStore:
    def test_enqueue_is_idempotent(self, store):
        first = store.enqueue("agent_task", {"prompt": "x"}, idempotency_key="same")
        second = store.enqueue("agent_task", {"prompt": "x"}, idempotency_key="same")
        assert first["task_id"] == second["task_id"]
        assert store.stats()["total"] == 1

    def test_terminal_and_retry(self, store):
        task = store.enqueue("agent_task", {"prompt": "x"})
        assert store.update_status(task["task_id"], "running")["status"] == "running"
        assert store.update_status(task["task_id"], "failed", error="boom")["status"] == "failed"
        retried = store.retry(task["task_id"])
        assert retried["status"] == "queued"
        assert retried["error"] is None
        assert store.cancel(task["task_id"])["status"] == "cancelled"

    def test_recover_running_requeues_or_fails(self, store):
        store.upsert(_record("retry", status="running", attempts=1, max_attempts=2))
        store.upsert(_record("exhausted", status="running", attempts=1, max_attempts=1))
        assert store.stats()["running"] == 2
        assert store.recover_running() == 2
        assert store.get("retry")["status"] == "queued"
        assert store.get("exhausted")["status"] == "failed"

    def test_stats_and_recent(self, store):
        store.upsert(_record("ok", status="succeeded"))
        store.upsert(_record("bad", status="failed"))
        stats = store.stats()
        assert stats["counts"] == {"succeeded": 1, "failed": 1}
        assert stats["recent"]["task_id"] in {"ok", "bad"}

    def test_legacy_json_migration(self, tmp_path):
        legacy = tmp_path / "background_tasks.json"
        legacy.write_text(json.dumps({
            "tasks": [{
                "id": "legacy-1", "session_id": "s", "title": "旧任务",
                "prompt": "migrate", "state": "succeeded", "created_at": 1,
                "updated_at": 2, "attempts": 1, "max_retries": 0,
            }],
            "histories": {"legacy-1": [{"type": "answer", "seq": 1}]},
        }), encoding="utf-8")
        db = TaskStore(tmp_path / "background_tasks.db")
        assert db.migrate_legacy_json(legacy) == 1
        record = db.get("legacy-1")
        assert record["status"] == "succeeded"
        assert record["events"][0]["type"] == "answer"


class TestBackgroundTaskManagerSQLite:
    @pytest.mark.asyncio
    async def test_state_and_events_survive_restart(self, tmp_path):
        from entelechy.core.background_tasks import BackgroundTaskManager

        class Agent:
            async def run_stream(self, prompt):
                yield '{"type":"answer","content":"done"}'

            async def close(self):
                return None

        async def factory():
            return Agent()

        state_path = tmp_path / "background_tasks.json"
        manager = BackgroundTaskManager(agent_factory=factory, state_path=state_path)
        task = manager.spawn("s", "persist sqlite", max_retries=0)
        while task.state != "succeeded":
            await asyncio.sleep(0.005)
        assert (tmp_path / "background_tasks.db").is_file()

        restored = BackgroundTaskManager(state_path=state_path)
        loaded = restored.get(task.id)
        assert loaded is not None and loaded.state == "succeeded"
        assert any(e.get("type") == "answer" for e in restored.replay(task.id))
        await manager.shutdown()
        await restored.shutdown()


class TestDaemonConfig:
    def test_plist_marks_daemon_and_logs(self, tmp_path, monkeypatch):
        from entelechy import daemon

        monkeypatch.setenv("HOME", str(tmp_path))
        plist = daemon.build_plist(19999)
        assert plist["Label"] == "ai.entelechy.backend"
        assert plist["RunAtLoad"] is True
        assert plist["KeepAlive"] is True
        assert plist["EnvironmentVariables"]["ENTELECHY_DAEMON"] == "1"
        args = plist["ProgramArguments"]
        assert "--daemon" in args and "19999" in args
        assert "backend.out.log" in plist["StandardOutPath"]

    def test_status_contract(self):
        from entelechy.daemon import daemon_status

        status = daemon_status(19099)
        for key in ("supported", "installed", "loaded", "running", "active", "port"):
            assert key in status


class TestQueueAPI:
    def test_stats_endpoint(self, tmp_path, monkeypatch):
        from fastapi.testclient import TestClient
        from entelechy.api_server import create_app

        monkeypatch.setenv("ENTELECHY_CONFIG_DIR", str(tmp_path / "config"))
        with TestClient(create_app()) as client:
            response = client.get("/tasks/queue/stats")
            assert response.status_code == 200
            assert "active" in response.json()

            daemon = client.get("/daemon/status")
            assert daemon.status_code == 200
            assert daemon.json()["port"] == 18755
