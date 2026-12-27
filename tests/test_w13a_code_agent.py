"""W13a: CodeAgent unified Runner, worktree isolation, index API and context retrieval."""
from __future__ import annotations

import json
import subprocess

import pytest
from fastapi.testclient import TestClient

from entelechy.code import agent as code_agent_module
from entelechy.code.agent import CodeAgent
from entelechy.code.impl_runner import run_task_in_worktree
from entelechy.config import AgentConfig
from entelechy.core.code_indexer import CodeIndexer
from entelechy.core.model_gateway import ModelResponse
from entelechy.core.run_store import RunStore
from entelechy.models.llm_adapter import ToolCall


def _git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True)


def _repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "tests@example.com")
    _git(repo, "config", "user.name", "Entelechy Tests")
    (repo / "app.py").write_text("def answer():\n    return 42\n", encoding="utf-8")
    (repo / "test_app.py").write_text(
        "from app import answer\n\ndef test_answer():\n    assert answer() == 42\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    return repo


class TestCodeIndexerAndApi:
    def test_context_retrieval_tokenizes_natural_language_query(self, tmp_path):
        repo = _repo(tmp_path)
        indexer = CodeIndexer(str(repo))
        stats = indexer.index_repository(force=True)
        assert stats["total_files"] >= 2
        contexts = indexer.get_context_for_query("change answer function in app.py", max_files=5)
        assert contexts
        paths = {item["path"] for item in contexts}
        assert "app.py" in paths
        app_overview = next(item for item in contexts if item["path"] == "app.py")
        assert any(sym["name"] == "answer" for sym in app_overview["symbols"])
        # Symbol search still works for direct names.
        results = indexer.search_symbols("answer", limit=5)
        assert any(r.symbol.file_path == "app.py" for r in results)

    def test_index_api_works_without_agent_pool_and_exposes_context(self, tmp_path):
        from entelechy import api_server

        repo = _repo(tmp_path)
        with TestClient(api_server.create_app()) as client:
            response = client.post("/index", json={"folder": str(repo)})
            assert response.status_code == 200, response.text
            data = response.json()
            assert data["ok"] is True
            assert data["workspace"] == str(repo.resolve())
            assert data["stats"]["total_files"] >= 2
            assert data["overview"]["total_symbols"] >= 1

            search = client.get("/index/search", params={"q": "answer", "folder": str(repo), "limit": 5})
            assert search.status_code == 200
            results = search.json()["results"]
            assert any(item["file"] == "app.py" and item["name"] == "answer" for item in results)

            context = client.get(
                "/index/context",
                params={"query": "change answer in app.py", "folder": str(repo), "max_files": 3},
            )
            assert context.status_code == 200
            ctx_data = context.json()
            assert ctx_data["ok"] is True
            assert any(item["path"] == "app.py" for item in ctx_data["files"])

            # Missing folder is a clear 400, not a crash.
            missing = client.post("/index", json={"folder": str(tmp_path / "nope")})
            assert missing.status_code == 400


class _FakeGateway:
    def __init__(self):
        self.calls = 0
        self.messages_seen: list[list] = []

    async def complete(self, messages, tools=None, **kwargs):
        self.calls += 1
        self.messages_seen.append(list(messages))
        if self.calls == 1:
            return ModelResponse(
                content="",
                tool_calls=[
                    ToolCall(id="r1", name="file_read", arguments=json.dumps({"path": "app.py"})),
                    ToolCall(
                        id="w1",
                        name="file_write",
                        arguments=json.dumps(
                            {"path": "app.py", "content": "def answer():\n    return 43\n"}
                        ),
                    ),
                ],
            )
        return ModelResponse(content="已将 answer 更新为 43")


class TestCodeAgentUnifiedRunner:
    @pytest.mark.asyncio
    async def test_run_task_in_worktree_uses_canonical_runner_and_approval(self, tmp_path):
        repo = _repo(tmp_path)
        code_agent = CodeAgent(root=str(tmp_path / "sessions"))
        session = await code_agent.create_session(str(repo), "change answer function in app.py")
        worktree = session.worktree_path
        data = session.to_dict()

        cfg = AgentConfig()
        cfg.memory.db_path = str(tmp_path / "code_runs.db")
        cfg.tools.default_profile = "core"
        gateway = _FakeGateway()
        data = await run_task_in_worktree(data, gateway=gateway, config=cfg)

        assert data["status"] == "implemented", data
        assert data["termination_reason"] == "succeeded"
        assert data["run_id"].startswith("run_")
        assert "app.py" in (data.get("context_files") or [])
        # The isolated worktree got the edit; the base repo did not.
        assert "return 43" in (repo / ".entelechy-worktrees" / session.id / "app.py").read_text(encoding="utf-8")
        assert "return 42" in (repo / "app.py").read_text(encoding="utf-8")

        # Native runner recorded the run and tool invocations. After the first
        # read, content is untrusted, so the file_write goes through the
        # canonical approval lifecycle and is auto-approved by impl_runner.
        store = RunStore(cfg.memory.db_path)
        run = store.get_run(data["run_id"])
        assert run["status"] == "succeeded"
        assert run["spec"]["code_session_id"] == session.id
        invocations = store.list_tool_invocations(data["run_id"])
        assert [i["tool_name"] for i in invocations] == ["file_read", "file_write"]
        assert all(i["status"] == "succeeded" for i in invocations)
        approvals = store.list_approvals(data["run_id"])
        assert len(approvals) == 1
        assert approvals[0]["tool_name"] == "file_write"
        assert approvals[0]["decision"] == "allowed_once"
        # The model saw indexed context for the repository.
        first_user = next(m for m in gateway.messages_seen[0] if m.role == "user")
        assert "仓库索引检索上下文" in str(first_user.content)
        assert "app.py" in str(first_user.content)

    @pytest.mark.asyncio
    async def test_code_agent_records_termination_reason_when_llm_unavailable(self, monkeypatch, tmp_path):
        repo = _repo(tmp_path)
        agent = CodeAgent(root=str(tmp_path / "sessions"))
        session = await agent.create_session(str(repo), "change answer")

        async def no_llm():
            return False

        monkeypatch.setattr(code_agent_module, "_llm_available", no_llm)
        result = await agent.run(session.id)
        assert result.status == "needs_llm"
        assert result.termination_reason == "needs_llm"
        # Baseline test result is still surfaced.
        assert result.test_result and result.test_result["ran"] is True
        payload = result.to_dict()
        assert payload["termination_reason"] == "needs_llm"
        assert "run_id" in payload
