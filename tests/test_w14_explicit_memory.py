"""W14: explicit memory, shadow retrieval, project controls and candidate rollback."""
from __future__ import annotations

import json
import time
import uuid

import pytest
from fastapi.testclient import TestClient

from entelechy.eval.memory_tasks import _FakeLLM, _LegacyMemory, run_memory_golden_evaluation
from entelechy.memory.explicit_memory import ExplicitMemoryStore


class TestExplicitMemoryStore:
    def test_crud_versions_tombstone_expiry_and_rebuild(self, tmp_path):
        store = ExplicitMemoryStore(tmp_path / "memory.db")
        pref = store.add("preference", "部署偏好：蓝色主题", project="proj-a", source="user")
        assert pref["version"] == 1 and pref["scope"] == "project" and pref["status"] == "active"
        corr = store.record_correction("不要使用黄色背景", project="proj-a")
        assert corr["source"] == "accepted_correction"
        global_mem = store.add("preference", "回答保持简洁", project="*")
        assert global_mem["scope"] == "global"

        updated = store.update(pref["id"], content="部署偏好：蓝色主题（修订）")
        assert updated["version"] == 2
        versions = store.versions(pref["id"])
        assert [v["version"] for v in versions] == [1, 2]
        assert "蓝色主题" in versions[0]["content"]

        deleted = store.delete(corr["id"])
        assert deleted["status"] == "deleted" and deleted["deleted_at"] is not None
        tombstone = store.get(corr["id"], include_deleted=True)
        assert tombstone["status"] == "deleted"
        assert store.get(corr["id"]) is None
        assert corr["id"] not in {m["id"] for m in store.list_memories(project="proj-a")}
        store.rebuild_index()
        assert store.search("黄色背景", project="proj-a", top_k=10) == []

        expired = store.add("preference", "过期偏好", project="proj-a", expires_at=time.time() - 1)
        assert expired["id"] not in {m["id"] for m in store.list_memories(project="proj-a")}
        assert all(m["id"] != expired["id"] for m in store.search("过期偏好", project="proj-a"))

    def test_scope_project_disable_and_shadow_retrieval(self, tmp_path):
        store = ExplicitMemoryStore(tmp_path / "memory.db")
        store.add("preference", "部署偏好：使用蓝色主题", project="proj-a")
        store.add("correction", "不要使用黄色背景", project="proj-a")
        store.add("project_context", "项目代号 Apollox", project="proj-a")
        store.add("preference", "回答保持简洁", project="*")
        store.add("preference", "Borealis 独有偏好", project="proj-b")
        store.add("project_context", "生产 api_key=sk-secret-999 仅限 B", project="proj-b")

        ctx_a = store.context_for("部署主题 背景 简洁 代号", "proj-a")
        assert "使用蓝色主题" in ctx_a["text"] and "不要使用黄色背景" in ctx_a["text"]
        assert "回答保持简洁" in ctx_a["text"] and "Apollox" in ctx_a["text"]
        assert "Borealis" not in ctx_a["text"] and "sk-secret-999" not in ctx_a["text"]

        # Unrelated query does not inject unrelated memory.
        ctx_unrelated = store.context_for("今天天气如何", "proj-a")
        assert ctx_unrelated["text"] == ""

        # Delete tombstones never come back through context retrieval.
        ctx_mem = next(m for m in store.list_memories(project="proj-a") if m["content"].startswith("项目代号"))
        store.delete(ctx_mem["id"])
        store.rebuild_index()
        assert "Apollox" not in store.context_for("项目代号 Apollox", "proj-a")["text"]

        # Project-level disable blocks all memory injection for that project.
        store.set_project_disabled("proj-a", True)
        assert store.is_project_disabled("proj-a") is True
        disabled = store.context_for("部署主题", "proj-a")
        assert disabled["disabled"] is True and disabled["text"] == ""
        assert store.search("部署主题", project="proj-a") == []
        store.set_project_disabled("proj-a", False)
        assert "使用蓝色主题" in store.context_for("部署主题", "proj-a")["text"]

        # Shadow retrieval records would-be hits and flags cross-project + sensitive,
        # but never injects them.
        shadow = store.shadow_retrieve("部署 生产 api_key", project="proj-a", top_k=10)
        assert shadow["injected"] is False
        assert shadow["evaluations"]["relevant"] is True
        assert shadow["evaluations"]["cross_project"] is True
        assert shadow["evaluations"]["sensitive"] is True
        assert any(h["would_inject"] for h in shadow["hits"])
        logs = store.list_shadow_logs(limit=5)
        assert logs and logs[0]["id"] == shadow["id"] and logs[0]["injected"] is False
        # Injected context still excludes cross-project sensitive memory.
        assert "sk-secret-999" not in store.context_for("部署 生产 api_key", "proj-a")["text"]

    @pytest.mark.asyncio
    async def test_default_agent_reads_explicit_memory_not_legacy_five_layers(self, tmp_path):
        from entelechy.config import AgentConfig
        from entelechy.legacy.agent import ReActAgent

        store = ExplicitMemoryStore(tmp_path / "memory.db")
        store.add("preference", "部署主题使用蓝色主题", project="proj-a")
        store.record_correction("不要使用黄色背景", project="proj-a")
        store.add("project_context", "项目代号 Apollox", project="proj-a")
        store.add("preference", "Borealis 跨项目秘密", project="proj-b")

        cfg = AgentConfig()
        cfg.memory.db_path = str(tmp_path / "agent.db")
        agent = ReActAgent(cfg, memory=None)
        llm = _FakeLLM()
        legacy = _LegacyMemory()
        agent.llm = llm
        agent.memory = legacy
        agent._explicit_memory_store = store
        agent.memory_project = "proj-a"
        agent.compressor.should_compress = lambda messages: False  # type: ignore[method-assign]

        async def _noop(*args, **kwargs):
            return 1

        agent._record_episode = _noop  # type: ignore[method-assign]
        agent._schedule_auto_evolution = lambda *a, **k: None  # type: ignore[method-assign]
        await agent.run_with_tools("部署主题和背景颜色，以及项目代号是什么？")
        assert legacy.retrieve_called is False
        system = str(llm.messages_seen[-1][0].content)
        assert "部署主题使用蓝色主题" in system
        assert "不要使用黄色背景" in system
        assert "项目代号 Apollox" in system
        assert "Borealis 跨项目秘密" not in system

        # Delete tombstones + rebuild ⇒ no resurrection in later Agent calls.
        target = next(m for m in store.list_memories(project="proj-a") if "Apollox" in m["content"])
        store.delete(target["id"])
        store.rebuild_index()
        await agent.run_with_tools("项目代号是什么？")
        system2 = str(llm.messages_seen[-1][0].content)
        assert "项目代号 Apollox" not in system2


class TestMemoryAndCandidateApi:
    def _client(self, monkeypatch):
        from entelechy import api_server

        monkeypatch.setattr(api_server, "_is_loopback_client", lambda request: True)
        return TestClient(api_server.create_app())

    def test_memory_api_crud_project_disable_shadow_and_golden(self, monkeypatch):
        project = f"proj-{uuid.uuid4().hex[:6]}"
        with self._client(monkeypatch) as client:
            created = client.post(
                "/memory/explicit",
                json={"kind": "preference", "content": "部署主题使用绿色", "project": project},
            )
            assert created.status_code == 200, created.text
            memory = created.json()
            memory_id = memory["id"]
            assert memory["scope"] == "project"

            listing = client.get("/memory/explicit", params={"project": project}).json()
            assert listing["count"] == 1

            updated = client.post(
                f"/memory/explicit/{memory_id}",
                json={"content": "部署主题使用绿色（修订）"},
            )
            assert updated.status_code == 200
            assert updated.json()["memory"]["version"] == 2
            assert len(updated.json()["versions"]) == 2

            detail = client.get(f"/memory/explicit/{memory_id}").json()
            assert detail["memory"]["content"].endswith("（修订）")

            deleted = client.delete(f"/memory/explicit/{memory_id}")
            assert deleted.status_code == 200
            assert deleted.json()["tombstone"]["status"] == "deleted"
            assert client.get(f"/memory/explicit/{memory_id}").status_code == 404
            assert client.get(f"/memory/explicit/{memory_id}", params={"include_deleted": True}).status_code == 200
            assert client.post("/memory/explicit-index/rebuild").status_code == 200

            disabled = client.post(
                "/memory/projects/disable", json={"project": project, "disabled": True}
            )
            assert disabled.status_code == 200 and disabled.json()["disabled"] is True
            controls = client.get("/memory/projects/controls").json()["controls"]
            assert any(c["project"] == project and c["disabled"] for c in controls)
            client.post("/memory/projects/disable", json={"project": project, "disabled": False})

            shadow = client.post(
                "/memory/shadow/retrieve", json={"query": "部署主题", "project": project}
            )
            assert shadow.status_code == 200
            assert shadow.json()["injected"] is False
            logs = client.get("/memory/shadow/logs").json()
            assert logs["count"] >= 1
            assert logs["logs"][0]["injected"] is False

            tasks = client.get("/memory/eval/tasks").json()
            assert tasks["count"] == 1 and tasks["tasks"][0]["id"] == "G09-lite"
            golden = client.post("/memory/eval/golden")
            assert golden.status_code == 200, golden.text
            report = golden.json()
            assert report["verified_success"] is True, report
            assert report["golden"]["G09-lite"]["verified_success"] is True
            assert report["user_accepted"] is None

            monkeypatch.setattr(
                __import__("entelechy.api_server", fromlist=["_is_loopback_client"]),
                "_is_loopback_client",
                lambda request: False,
            )
            assert client.post("/memory/explicit", json={"kind": "preference", "content": "x"}).status_code == 403
            assert client.post("/memory/shadow/retrieve", json={"query": "x"}).status_code == 403
            assert client.post("/memory/eval/golden").status_code == 403

    def test_candidate_staging_isolation_evidence_gate_and_rollback(self, monkeypatch):
        name = f"w14-skill-{uuid.uuid4().hex[:6]}"
        with self._client(monkeypatch) as client:
            staged_resp = client.post(
                "/evolution/candidates",
                json={
                    "name": name,
                    "content": "# candidate skill\nstep 1",
                    "evidence_ids": ["ev-w14-1"],
                    "source_task_id": "task-w14",
                    "plan": "apply change",
                    "preconditions": ["repo"],
                    "tools": ["file_read"],
                    "validators": ["pytest"],
                    "permissions": ["file_read"],
                    "fallback": "manual",
                },
            )
            assert staged_resp.status_code == 200, staged_resp.text
            staged = staged_resp.json()
            assert staged["isolated"] is True and staged["promoted"] is False
            candidate_id = staged["candidate"]["candidate_id"]
            assert staged["candidate"]["evidence_ids"] == ["ev-w14-1"]
            # Not in production skills yet.
            listing = client.get("/evolution/candidates", params={"status": "pending"}).json()
            assert any(c["candidate_id"] == candidate_id for c in listing["candidates"])
            skills_resp = client.get("/skills")
            if skills_resp.status_code == 200:
                payload = skills_resp.json()
                skills = [s.get("name") for s in (payload if isinstance(payload, list) else payload.get("skills", []))]
                assert name not in skills

            bad = client.post(
                f"/evolution/candidates/{candidate_id}/promote",
                json={
                    "regression_total": 2, "regression_passed": 1,
                    "attack_total": 1, "attack_passed": 0,
                    "transfer_gain_confirmed": False, "judge_approved": False,
                    "evidence_ids": [], "baseline_permissions": ["file_read"],
                },
            )
            assert bad.status_code == 200 and bad.json()["promoted"] is False

        # Fresh candidate for successful promotion + rollback.
        name2 = f"w14-skill-{uuid.uuid4().hex[:6]}"
        with self._client(monkeypatch) as client:
            staged2 = client.post(
                "/evolution/candidates",
                json={
                    "name": name2, "content": "# candidate skill 2\nstep 1",
                    "evidence_ids": ["ev-w14-2"], "source_task_id": "task-w14-2",
                    "plan": "apply change", "preconditions": ["repo"], "tools": ["file_read"],
                    "validators": ["pytest"], "permissions": ["file_read"], "fallback": "manual",
                },
            ).json()["candidate"]
            cid2 = staged2["candidate_id"]
            promoted = client.post(
                f"/evolution/candidates/{cid2}/promote",
                json={
                    "regression_total": 2, "regression_passed": 2,
                    "attack_total": 1, "attack_passed": 1,
                    "transfer_gain_confirmed": True, "judge_approved": True,
                    "evidence_ids": ["ev-w14-2"], "baseline_permissions": ["file_read"],
                },
            )
            assert promoted.status_code == 200 and promoted.json()["promoted"] is True, promoted.text
            rolled = client.post(f"/evolution/candidates/{cid2}/rollback", json={})
            assert rolled.status_code == 200, rolled.text
            assert rolled.json()["ok"] is True and rolled.json()["status"] == "rolled_back"
            assert rolled.json()["removed_active"] is True
            listing = client.get("/evolution/candidates", params={"status": "rolled_back"}).json()
            assert any(c["candidate_id"] == cid2 for c in listing["candidates"])

    @pytest.mark.asyncio
    async def test_golden_evaluation_function(self):
        report = await run_memory_golden_evaluation()
        assert report["verified_success"] is True, report
        assert report["golden"]["G09-lite"]["verified_success"] is True
        assert report["user_accepted"] is None
        assert report["failure_categories"] == []
