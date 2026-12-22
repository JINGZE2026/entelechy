"""W13b: safe test execution, baseline/post comparison, diff review and G07/G08."""
from __future__ import annotations

import shlex
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from entelechy.code import agent as code_agent_module
from entelechy.code.agent import CodeAgent, _find_python, _parse_test_command
from entelechy.eval.code_tasks import run_code_golden_evaluation


def _git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True)


def _repo(tmp_path, name="repo", files=None):
    repo = tmp_path / name
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "tests@example.com")
    _git(repo, "config", "user.name", "Tests")
    files = files or {
        "app.py": "def answer():\n    return 42\n",
        "test_app.py": (
            "import unittest\nfrom app import answer\n\n"
            "class TestApp(unittest.TestCase):\n"
            "    def test_answer(self):\n        self.assertEqual(answer(), 42)\n"
        ),
    }
    for rel, content in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    return repo


class TestSafeTestCommand:
    def test_parse_and_restrict_test_command(self, tmp_path):
        assert _parse_test_command("python -m pytest -q") == ["python", "-m", "pytest", "-q"]
        assert _parse_test_command(["python3", "-m", "unittest", "discover", "-v"])[:3] == [
            "python3", "-m", "unittest",
        ]
        for bad in [
            "python -m pytest; rm -rf /",
            "python -m pytest && curl http://x",
            "bash -c 'echo hi'",
            "rm -rf .",
            "sh -c whoami",
            "python -m pytest | tee out",
        ]:
            with pytest.raises(ValueError):
                _parse_test_command(bad)

    @pytest.mark.asyncio
    async def test_create_session_rejects_unsafe_test_command(self, tmp_path):
        repo = _repo(tmp_path)
        agent = CodeAgent(root=str(tmp_path / "sessions"))
        with pytest.raises(ValueError):
            await agent.create_session(str(repo), "x", test_command="python -m pytest; whoami")
        with pytest.raises(ValueError):
            await agent.create_session(str(repo), "x", test_command="curl http://example.com")
        session = await agent.create_session(
            str(repo), "x", test_command="python -m unittest discover -v"
        )
        assert session.test_command == "python -m unittest discover -v"


class TestDiffReviewAndCommit:
    @pytest.mark.asyncio
    async def test_new_file_reject_undo_and_local_commit_without_push(self, tmp_path):
        repo = _repo(tmp_path)
        agent = CodeAgent(root=str(tmp_path / "sessions"))
        session = await agent.create_session(str(repo), "fix answer")
        wt = session.worktree_path

        # Create an untracked new file and modify a tracked file.
        (repo / ".entelechy-worktrees" / session.id / "new_feature.py").write_text(
            "VALUE = 1\n", encoding="utf-8"
        )
        (repo / ".entelechy-worktrees" / session.id / "app.py").write_text(
            "def answer():\n    return 7\n", encoding="utf-8"
        )
        diff = agent.get_diff(session.id)
        assert diff["ok"] is True
        names = {f["name"] for f in diff["files"]}
        assert {"app.py", "new_feature.py"} <= names
        new_entry = next(f for f in diff["files"] if f["name"] == "new_feature.py")
        assert new_entry["added"] == 1 and new_entry["removed"] == 0
        assert "new_feature.py" in (diff["raw"] or "")

        # Reject the new file: it is removed from the worktree.
        rejected = await agent.decide_diff_file(session.id, "new_feature.py", "reject")
        assert rejected["success"] is True
        assert not (repo / ".entelechy-worktrees" / session.id / "new_feature.py").exists()
        assert "new_feature.py" not in {f["name"] for f in agent.get_diff(session.id)["files"]}

        # Undo the tracked file: restored to the base version.
        undone = await agent.decide_diff_file(session.id, "app.py", "undo")
        assert undone["success"] is True
        assert "return 42" in (repo / ".entelechy-worktrees" / session.id / "app.py").read_text()
        assert agent.get_diff(session.id)["files"] == []

        # Apply a new change, accept it, then optionally commit locally only.
        (repo / ".entelechy-worktrees" / session.id / "app.py").write_text(
            "def answer():\n    return 43\n", encoding="utf-8"
        )
        accepted = await agent.decide_diff_file(session.id, "app.py", "accept")
        assert accepted["decision"] == "accept"
        committed = await agent.commit_local(session.id, message="fix answer to 43")
        assert committed["success"] is True, committed
        assert committed["branch"] == session.branch
        assert "app.py" in committed["files"]
        commit_log = _git(repo, "worktree", "list").stdout
        assert str(repo / ".entelechy-worktrees" / session.id) in commit_log
        # Local commit exists on the session branch; main working tree is untouched.
        assert "return 42" in (repo / "app.py").read_text(encoding="utf-8")
        sha = _git(repo, "rev-parse", session.branch).stdout.strip()
        assert sha == committed["commit"]
        subject = _git(repo, "log", "-1", "--format=%s", session.branch).stdout.strip()
        assert subject == "fix answer to 43"
        # No push / PR happened by default.
        assert _git(repo, "remote").stdout.strip() == ""
        refreshed = agent.get(session.id)
        assert refreshed.pr_url is None
        assert refreshed.local_commit and refreshed.local_commit["sha"] == sha
        assert "未 push" in refreshed.local_commit["note"]


class TestBaselineAndFailureAnalysis:
    @pytest.mark.asyncio
    async def test_baseline_vs_post_change_separates_new_and_existing_failures(self, tmp_path):
        repo = _repo(
            tmp_path,
            files={
                "app.py": "def value():\n    return 1\n",
                "test_app.py": (
                    "import unittest\nfrom app import value\n\n"
                    "class TestApp(unittest.TestCase):\n"
                    "    def test_known_issue(self):\n        self.assertEqual(value(), 0)\n"
                    "    def test_feature(self):\n        self.assertEqual(value(), 1)\n"
                ),
            },
        )
        agent = CodeAgent(root=str(tmp_path / "sessions"))
        py = _find_python(str(repo))
        cmd = f"{shlex.quote(py)} -m unittest discover -v"
        session = await agent.create_session(str(repo), "fix known issue", test_command=cmd)

        baseline = await agent.verify_baseline(session.id)
        assert baseline["ran"] is True and baseline["success"] is False
        baseline_failed = set(baseline["failed_tests"])
        assert any("test_known_issue" in name for name in baseline_failed)
        assert not any("test_feature" in name for name in baseline_failed)

        # Introduce a new failure while the old failure remains.
        (repo / ".entelechy-worktrees" / session.id / "app.py").write_text(
            "def value():\n    return 2\n", encoding="utf-8"
        )
        post = await agent.verify(session.id)
        analysis = post["failure_analysis"]
        assert post["success"] is False
        assert any("test_feature" in n for n in analysis["new_failures"])
        assert any("test_known_issue" in n for n in analysis["existing_failures"])
        assert analysis["has_new_failures"] is True
        current = agent.get(session.id)
        assert current.status == "test_failed"
        assert current.termination_reason == "test_failed"
        assert current.user_accepted is None

        # Restore: only the pre-existing failure remains; not mislabeled as new.
        (repo / ".entelechy-worktrees" / session.id / "app.py").write_text(
            "def value():\n    return 1\n", encoding="utf-8"
        )
        only_old = await agent.verify(session.id)
        old_analysis = only_old["failure_analysis"]
        assert only_old["success"] is False
        assert old_analysis["new_failures"] == []
        assert any("test_known_issue" in n for n in old_analysis["existing_failures"])
        current = agent.get(session.id)
        assert current.status == "test_failed"
        assert current.termination_reason == "baseline_failures_remaining"
        assert current.user_accepted is None

    @pytest.mark.asyncio
    async def test_repair_loop_is_capped_and_termination_reason_visible(self, tmp_path, monkeypatch):
        repo = _repo(tmp_path)
        agent = CodeAgent(root=str(tmp_path / "sessions"))
        py = _find_python(str(repo))
        cmd = f"{shlex.quote(py)} -m unittest discover -v"
        session = await agent.create_session(str(repo), "break things", test_command=cmd)

        async def fake_llm_available():
            return True

        monkeypatch.setattr(code_agent_module, "_llm_available", fake_llm_available)

        calls = {"count": 0}

        class _FakeProc:
            returncode = 0

            async def communicate(self):
                return b"", None

        async def fake_exec(*args, **kwargs):
            calls["count"] += 1
            # Simulate an implementation process that modifies the worktree and
            # records "implemented" in the session JSON each round.
            (repo / ".entelechy-worktrees" / session.id / "app.py").write_text(
                f"def answer():\n    return {100 + calls['count']}\n", encoding="utf-8"
            )
            session_file = next(Path(a) for a in args if str(a).endswith(".json"))
            data = code_agent_module.json.loads(session_file.read_text(encoding="utf-8"))
            data["status"] = "implemented"
            session_file.write_text(json_dumps(data), encoding="utf-8")
            return _FakeProc()

        import json as _json

        def json_dumps(data):
            return _json.dumps(data, default=str)

        monkeypatch.setattr(code_agent_module.asyncio, "create_subprocess_exec", fake_exec)

        async def fake_verify(sid):
            current = agent.get(sid)
            analysis = {
                "baseline_available": False,
                "baseline_failed": [],
                "post_failed": ["test_app.TestApp.test_answer"],
                "new_failures": ["test_app.TestApp.test_answer"],
                "existing_failures": [],
                "fixed_failures": [],
                "has_new_failures": True,
            }
            res = {
                "ran": True,
                "success": False,
                "phase": "post_change",
                "exit_code": 1,
                "output": "FAIL: test_answer (test_app.TestApp)",
                "failure_analysis": analysis,
                "new_failures": analysis["new_failures"],
                "existing_failures": [],
                "has_new_failures": True,
            }
            current.test_result = res
            current.status = "test_failed"
            current.termination_reason = "test_failed"
            agent._save(current)
            return res

        monkeypatch.setattr(agent, "verify", fake_verify)
        result = await agent.run(session.id, max_fix_attempts=2)
        assert calls["count"] == 3  # initial implementation + 2 repair rounds
        assert result.repair_attempts == 2
        assert result.status == "test_failed"
        assert result.termination_reason == "test_failed"
        assert result.error and "新增失败" in result.error
        assert result.user_accepted is None


class TestGoldenCodeEvaluation:
    @pytest.mark.asyncio
    async def test_golden_g07_g08_function_and_api(self, monkeypatch):
        report = await run_code_golden_evaluation()
        assert report["verified_success"] is True, report
        assert report["golden"]["G07"]["verified_success"] is True, report["golden"]["G07"]
        assert report["golden"]["G08"]["verified_success"] is True, report["golden"]["G08"]
        assert report["summary"]["passed"] == 2 and report["summary"]["failed"] == 0
        assert report["user_accepted"] is None
        assert report["failure_categories"] == []
        assert report["suite"]["task_count"] == 2

        from entelechy import api_server

        monkeypatch.setattr(api_server, "_is_loopback_client", lambda request: True)
        with TestClient(api_server.create_app()) as client:
            tasks = client.get("/code/eval/tasks").json()
            assert tasks["count"] == 2
            assert {t["id"] for t in tasks["tasks"]} == {"G07", "G08"}
            resp = client.post("/code/eval/golden")
            assert resp.status_code == 200, resp.text
            api_report = resp.json()
            assert api_report["verified_success"] is True, api_report
            assert api_report["golden"]["G07"]["verified_success"] is True
            assert api_report["golden"]["G08"]["verified_success"] is True

            monkeypatch.setattr(api_server, "_is_loopback_client", lambda request: False)
            assert client.post("/code/eval/golden").status_code == 403
