"""P3 memory productization: retention cleanup, hard delete, project access."""
from __future__ import annotations

import sqlite3
import time

from fastapi.testclient import TestClient

from entelechy.memory.explicit_memory import ExplicitMemoryStore


def _age_tombstone(store: ExplicitMemoryStore, memory_id: str, age_seconds: float) -> None:
    old = time.time() - age_seconds
    with sqlite3.connect(str(store.db_path)) as conn:
        conn.execute(
            "UPDATE explicit_memories SET deleted_at = ?, updated_at = ? WHERE id = ?",
            (old, old, memory_id),
        )
        conn.commit()


def test_purge_expired_removes_old_tombstones_and_expired_active(tmp_path):
    store = ExplicitMemoryStore(tmp_path / "memory.db")

    old_tomb = store.add("preference", "旧删除记忆", project="proj-a")
    store.delete(old_tomb["id"])
    _age_tombstone(store, old_tomb["id"], 40 * 86400)

    fresh_tomb = store.add("preference", "新删除记忆", project="proj-a")
    store.delete(fresh_tomb["id"])

    expired = store.add(
        "project_context", "已过期记忆", project="proj-a", expires_at=time.time() - 40 * 86400
    )
    fresh = store.add("preference", "仍然有效的记忆", project="proj-a")

    result = store.purge_expired(30)
    assert result["retention_days"] == 30
    assert result["purged"] == 2
    assert result["tombstones"] == 1
    assert result["expired"] == 1

    assert store.get(old_tomb["id"], include_deleted=True) is None
    assert store.versions(old_tomb["id"]) == []
    assert store.get(expired["id"], include_deleted=True) is None
    # Fresh tombstone stays until it ages out; active memory untouched.
    assert store.get(fresh_tomb["id"], include_deleted=True)["status"] == "deleted"
    assert store.get(fresh["id"])["content"] == "仍然有效的记忆"


def test_memory_product_api_hard_delete_retention_and_project_access(tmp_path, monkeypatch):
    from entelechy import api_server

    store = ExplicitMemoryStore(tmp_path / "api-memory.db")
    monkeypatch.setattr(api_server, "_get_explicit_memory_store", lambda: store)
    monkeypatch.setattr(api_server, "_is_loopback_client", lambda request: True)

    with TestClient(api_server.create_app()) as client:
        # retention policy defaults
        policy = client.get("/memory/retention/policy")
        assert policy.status_code == 200
        assert policy.json()["explicit_retention_days"] == 90

        # create + hard delete
        created = client.post(
            "/memory/explicit",
            json={"kind": "preference", "content": "彻底删除测试", "project": "/tmp/proj-x"},
        )
        assert created.status_code == 200
        memory_id = created.json()["id"]
        purged = client.delete(f"/memory/explicit/{memory_id}", params={"hard": "true"})
        assert purged.status_code == 200
        assert purged.json()["hard"] is True and purged.json()["purged"] is True
        assert client.get(f"/memory/explicit/{memory_id}", params={"include_deleted": "true"}).status_code == 404
        assert store.versions(memory_id) == []

        # cross-project access toggle (explicit opt-out / opt-in)
        project = "/tmp/project-alpha"
        state = client.get("/memory/projects/access", params={"project": project}).json()
        assert state["allowed"] is True and state["disabled"] is False
        denied = client.post(
            "/memory/projects/access", json={"project": project, "allowed": False}
        )
        assert denied.status_code == 200 and denied.json()["allowed"] is False
        assert client.get("/memory/projects/access", params={"project": project}).json()["allowed"] is False
        allowed = client.post(
            "/memory/projects/access", json={"project": project, "allowed": True}
        )
        assert allowed.status_code == 200 and allowed.json()["allowed"] is True

        # retention cleanup endpoint purges aged tombstone
        item = store.add("preference", "待清理", project=project)
        store.delete(item["id"])
        _age_tombstone(store, item["id"], 10 * 86400)
        cleanup = client.post("/memory/retention/cleanup", json={"days": 5})
        assert cleanup.status_code == 200
        body = cleanup.json()
        assert body["ok"] is True and body["purged"] >= 1
        assert store.get(item["id"], include_deleted=True) is None
