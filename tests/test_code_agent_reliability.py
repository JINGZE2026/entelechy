"""Reliability gates for CodeAgent delivery."""

from __future__ import annotations

import subprocess
import json

import pytest

from entelechy.code.agent import CodeAgent
from entelechy.code import agent as code_agent_module
from entelechy.code.agent import CodeSession


def _git(repo, *args):
    return subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=True
    )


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


@pytest.mark.asyncio
async def test_verify_captures_worktree_fingerprint(tmp_path):
    repo = _repo(tmp_path)
    agent = CodeAgent(root=str(tmp_path / "sessions"))
    session = await agent.create_session(str(repo), "change answer")
    worktree = session.worktree_path
    with open(f"{worktree}/app.py", "w", encoding="utf-8") as fh:
        fh.write("def answer():\n    return 42\n\n# changed\n")

    result = await agent.verify(session.id)

    assert result["success"] is True
    assert result["worktree_fingerprint"]
    assert (agent.get(session.id) or session).status == "verified"


@pytest.mark.asyncio
async def test_open_pr_rejects_changes_after_verification(tmp_path):
    repo = _repo(tmp_path)
    agent = CodeAgent(root=str(tmp_path / "sessions"))
    session = await agent.create_session(str(repo), "change answer")
    path = repo / ".entelechy-worktrees" / session.id / "app.py"
    path.write_text("def answer():\n    return 42\n\n# verified\n", encoding="utf-8")
    assert (await agent.verify(session.id))["success"] is True

    path.write_text("def answer():\n    return 0\n", encoding="utf-8")
    result = await agent.open_pr(session.id)

    assert result["success"] is False
    assert "重新 verify" in result["message"]


@pytest.mark.asyncio
async def test_open_pr_requires_green_test_gate(tmp_path):
    repo = _repo(tmp_path)
    agent = CodeAgent(root=str(tmp_path / "sessions"))
    session = await agent.create_session(str(repo), "change answer")
    path = repo / ".entelechy-worktrees" / session.id / "app.py"
    path.write_text("def answer():\n    return 0\n", encoding="utf-8")

    result = await agent.open_pr(session.id)

    assert result["success"] is False
    assert "verify" in result["message"]


@pytest.mark.asyncio
async def test_run_uses_test_output_for_automatic_repair(monkeypatch, tmp_path):
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    _git(worktree, "init", "-b", "main")
    _git(worktree, "config", "user.email", "tests@example.com")
    _git(worktree, "config", "user.name", "Entelechy Tests")
    (worktree / "app.py").write_text("value = 0\n", encoding="utf-8")
    _git(worktree, "add", ".")
    _git(worktree, "commit", "-m", "initial")

    agent = CodeAgent(root=str(tmp_path / "sessions"))
    session = CodeSession(
        id="repair",
        repo_path=str(worktree),
        task="make tests pass",
        base_branch="main",
        branch="entelechy/repair",
        worktree_path=str(worktree),
    )
    agent._save(session)

    async def llm_available():
        return True

    calls = {"impl": 0, "verify": 0, "saw_failure": False}

    class FakeProcess:
        returncode = 0

        async def communicate(self):
            calls["impl"] += 1
            data = json.loads(agent._path(session.id).read_text(encoding="utf-8"))
            if calls["impl"] == 2:
                calls["saw_failure"] = "assert 0 == 1" in (data.get("repair_context") or "")
            (worktree / "app.py").write_text(
                f"value = {calls['impl']}\n", encoding="utf-8"
            )
            data["status"] = "implemented"
            agent._path(session.id).write_text(json.dumps(data), encoding="utf-8")
            return b"ok", b""

    async def fake_spawn(*args, **kwargs):
        return FakeProcess()

    async def fake_verify(sid):
        calls["verify"] += 1
        current = agent.get(sid)
        success = calls["verify"] == 2
        current.test_result = {
            "ran": True,
            "success": success,
            "output": "assert 0 == 1" if not success else "1 passed",
        }
        current.status = "verified" if success else "test_failed"
        agent._save(current)
        return current.test_result

    monkeypatch.setattr(code_agent_module, "_llm_available", llm_available)
    monkeypatch.setattr(code_agent_module.asyncio, "create_subprocess_exec", fake_spawn)
    monkeypatch.setattr(agent, "verify", fake_verify)

    result = await agent.run(session.id, max_fix_attempts=2)

    assert result.status == "verified"
    assert result.repair_attempts == 1
    assert calls == {"impl": 2, "verify": 2, "saw_failure": True}
