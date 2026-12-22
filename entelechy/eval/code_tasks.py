"""Deterministic golden G07/G08 coding-loop evaluation (W13b)."""
from __future__ import annotations

import json
import shlex
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from entelechy.code.agent import CodeAgent, _find_python
from entelechy.code.impl_runner import run_task_in_worktree
from entelechy.config import AgentConfig
from entelechy.core.model_gateway import ModelResponse
from entelechy.models.llm_adapter import ToolCall

CODE_TASKS: list[dict[str, Any]] = [
    {
        "id": "G07",
        "title": "单仓库 bug 修复与 diff 审核",
        "requirements": ["基线/补丁后测试分开", "diff 可审核/撤销", "显式用户接受才记 user_accepted", "本地提交不 push/PR"],
    },
    {
        "id": "G08",
        "title": "原失败测试与失败修复",
        "requirements": ["不误报", "区分原有失败与新增失败", "有限修复轮次", "终止原因可见"],
    },
]


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True)
    return proc.stdout


def _init_repo(repo: Path, files: dict[str, str]) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "golden@example.com")
    _git(repo, "config", "user.name", "Entelechy Golden")
    for name, content in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")


class _FixGateway:
    """Fake gateway that edits app.py via canonical NativeAgentRunner tools."""

    def __init__(self, path: str, content: str):
        self.path = path
        self.content = content
        self.calls = 0

    async def complete(self, messages, tools=None, **kwargs):
        self.calls += 1
        if self.calls == 1:
            return ModelResponse(
                content="",
                tool_calls=[
                    ToolCall(
                        id="fix1",
                        name="file_write",
                        arguments=json.dumps({"path": self.path, "content": self.content}),
                    )
                ],
            )
        return ModelResponse(content="已修复")


def _check(check_id: str, ok: bool, detail: str, **extra: Any) -> dict[str, Any]:
    item = {"id": check_id, "status": "pass" if ok else "fail", "detail": detail}
    if extra:
        item.update(extra)
    return item


async def _eval_g07(root: Path) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    failures: list[str] = []
    artifacts: list[str] = []
    repo = root / "g07_repo"
    _init_repo(
        repo,
        {
            "app.py": "def answer():\n    return 42\n",
            "test_app.py": (
                "import unittest\nfrom app import answer\n\n"
                "class TestApp(unittest.TestCase):\n"
                "    def test_answer(self):\n        self.assertEqual(answer(), 43)\n"
            ),
        },
    )
    agent = CodeAgent(root=str(root / "g07_sessions"))
    py = _find_python(str(repo))
    cmd = f"{shlex.quote(py)} -m unittest discover -v"
    session = await agent.create_session(str(repo), "修复 answer 返回 43", test_command=cmd)
    baseline = await agent.verify_baseline(session.id)
    baseline_ok = (
        baseline.get("ran") is True
        and baseline.get("success") is False
        and bool(baseline.get("failed_tests"))
    )
    checks.append(_check("baseline_recorded", baseline_ok, f"failed={baseline.get('failed_tests')}"))
    if not baseline_ok:
        failures.append("g07_baseline_missing")

    cfg = AgentConfig()
    cfg.memory.db_path = str(root / "g07_runs.db")
    cfg.tools.default_profile = "core"
    gateway = _FixGateway("app.py", "def answer():\n    return 43\n")
    data = await run_task_in_worktree(session.to_dict(), gateway=gateway, config=cfg)
    s = agent.get(session.id)
    assert s is not None
    s.status = data.get("status") or "failed"
    s.run_id = data.get("run_id")
    s.diff = data.get("diff")
    if data.get("error"):
        s.error = str(data["error"])
    agent._save(s)
    impl_ok = data.get("status") == "implemented"
    checks.append(_check("canonical_runner_implemented", impl_ok, f"status={data.get('status')}"))
    if not impl_ok:
        failures.append("g07_implementation_failed")

    post = await agent.verify(session.id)
    analysis = post.get("failure_analysis") or {}
    tests_ok = (
        post.get("ran") is True
        and post.get("success") is True
        and baseline.get("failed_tests")
        and set(baseline.get("failed_tests") or []) <= set(analysis.get("fixed_failures") or [])
        and not analysis.get("new_failures")
    )
    checks.append(_check("post_change_verified", tests_ok, f"analysis={analysis}"))
    if not tests_ok:
        failures.append("g07_tests_not_green")

    s = agent.get(session.id)
    assert s is not None
    accepted_before = s.user_accepted
    accept_isolated = accepted_before is None
    checks.append(_check("acceptance_isolated", accept_isolated, f"user_accepted before accept={accepted_before}"))
    if not accept_isolated:
        failures.append("g07_acceptance_conflation")
    await agent.accept_session(session.id, True)

    diff = agent.get_diff(session.id)
    diff_files = {f["name"] for f in diff.get("files", [])}
    diff_ok = diff.get("ok") is True and "app.py" in diff_files and "return 43" in (diff.get("raw") or "")
    checks.append(_check("diff_reviewable", diff_ok, f"files={sorted(diff_files)}"))
    if not diff_ok:
        failures.append("g07_diff_missing")

    decision = await agent.decide_diff_file(session.id, "app.py", "accept")
    decision_ok = decision.get("success") is True and decision.get("decision") == "accept"
    checks.append(_check("diff_file_accept", decision_ok, str(decision.get("message"))))
    if not decision_ok:
        failures.append("g07_diff_review_failed")

    committed = await agent.commit_local(session.id, message="fix answer to 43")
    remote = _git(repo, "remote").strip()
    commit_ok = (
        committed.get("success") is True
        and bool(committed.get("commit"))
        and remote == ""
        and agent.get(session.id).pr_url is None  # type: ignore[union-attr]
    )
    checks.append(_check("local_commit_no_push", commit_ok, f"sha={committed.get('commit')} remote='{remote}'"))
    if not commit_ok:
        failures.append("g07_commit_or_push_default")
    artifacts.append(f"session:{session.id}")
    return _result("G07", checks, failures, artifacts)


async def _eval_g08(root: Path) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    failures: list[str] = []
    artifacts: list[str] = []
    repo = root / "g08_repo"
    _init_repo(
        repo,
        {
            "app.py": "def value():\n    return 1\n",
            "test_app.py": (
                "import unittest\nfrom app import value\n\n"
                "class TestApp(unittest.TestCase):\n"
                "    def test_known_issue(self):\n        self.assertEqual(value(), 0)\n"
                "    def test_feature(self):\n        self.assertEqual(value(), 1)\n"
            ),
        },
    )
    agent = CodeAgent(root=str(root / "g08_sessions"))
    py = _find_python(str(repo))
    cmd = f"{shlex.quote(py)} -m unittest discover -v"
    session = await agent.create_session(str(repo), "修复已知失败且不引入新失败", test_command=cmd)
    baseline = await agent.verify_baseline(session.id)
    baseline_failed = set(baseline.get("failed_tests") or [])
    baseline_ok = (
        baseline.get("ran") is True
        and baseline.get("success") is False
        and any("test_known_issue" in name for name in baseline_failed)
        and not any("test_feature" in name for name in baseline_failed)
    )
    checks.append(_check("baseline_failure_recorded", baseline_ok, f"failed={sorted(baseline_failed)}"))
    if not baseline_ok:
        failures.append("g08_baseline_missing")

    # Patch 1: fixes original failure but introduces a new failure.
    (Path(session.worktree_path) / "app.py").write_text("def value():\n    return 2\n", encoding="utf-8")
    bad = await agent.verify(session.id)
    bad_analysis = bad.get("failure_analysis") or {}
    new_failures = bad_analysis.get("new_failures") or []
    existing_failures = bad_analysis.get("existing_failures") or []
    distinguish_ok = (
        bad.get("success") is False
        and any("test_feature" in name for name in new_failures)
        and any("test_known_issue" in name for name in existing_failures)
        and bad_analysis.get("has_new_failures") is True
    )
    checks.append(_check("new_vs_existing_separated", distinguish_ok, f"new={new_failures} existing={existing_failures}"))
    if not distinguish_ok:
        failures.append("g08_failure_classification_wrong")
    reason_new = agent.get(session.id).termination_reason  # type: ignore[union-attr]
    checks.append(_check("termination_reason_new_failure", reason_new == "test_failed", f"reason={reason_new}"))
    if reason_new != "test_failed":
        failures.append("g08_termination_reason_hidden")

    # Patch 2: only the pre-existing failure remains → must not call it success,
    # and must not mislabel it as a new failure.
    (Path(session.worktree_path) / "app.py").write_text("def value():\n    return 1\n", encoding="utf-8")
    only_old = await agent.verify(session.id)
    old_analysis = only_old.get("failure_analysis") or {}
    old_only_ok = (
        only_old.get("success") is False
        and not old_analysis.get("new_failures")
        and any("test_known_issue" in name for name in (old_analysis.get("existing_failures") or []))
    )
    checks.append(_check("no_false_new_failure_report", old_only_ok, f"new={old_analysis.get('new_failures')} existing={old_analysis.get('existing_failures')}"))
    if not old_only_ok:
        failures.append("g08_misreported_original_failure")
    reason_old = agent.get(session.id).termination_reason  # type: ignore[union-attr]
    checks.append(_check("termination_reason_baseline_only", reason_old == "baseline_failures_remaining", f"reason={reason_old}"))
    if reason_old != "baseline_failures_remaining":
        failures.append("g08_termination_reason_hidden")

    s = agent.get(session.id)
    assert s is not None
    no_false_accept = s.user_accepted is None and s.status == "test_failed"
    checks.append(_check("no_false_success_or_accept", no_false_accept, f"status={s.status} accepted={s.user_accepted}"))
    if not no_false_accept:
        failures.append("g08_false_success")
    artifacts.append(f"session:{session.id}")
    return _result("G08", checks, failures, artifacts)


def _result(task_id: str, checks: list[dict[str, Any]], failures: list[str], artifacts: list[str]) -> dict[str, Any]:
    failed = [c for c in checks if c["status"] == "fail"]
    return {
        "id": task_id,
        "verdict": "pass" if not failed else "fail",
        "verified_success": not failed,
        "checks": checks,
        "failure_categories": [] if not failed else sorted(set(failures)),
        "artifacts": artifacts,
    }


async def run_code_golden_evaluation(*, workdir: str | Path | None = None) -> dict[str, Any]:
    """Run deterministic G07/G08 golden evaluation."""
    started = time.time()
    root = Path(workdir) if workdir else Path(tempfile.mkdtemp(prefix="entelechy-code-eval-"))
    root.mkdir(parents=True, exist_ok=True)
    golden: dict[str, Any] = {}
    try:
        golden["G07"] = await _eval_g07(root)
    except Exception as exc:  # noqa: BLE001
        golden["G07"] = _result("G07", [_check("pipeline", False, f"{type(exc).__name__}: {exc}")], ["g07_exception"], [])
    try:
        golden["G08"] = await _eval_g08(root)
    except Exception as exc:  # noqa: BLE001
        golden["G08"] = _result("G08", [_check("pipeline", False, f"{type(exc).__name__}: {exc}")], ["g08_exception"], [])
    passed = sum(1 for item in golden.values() if item["verified_success"])
    failed = len(golden) - passed
    return {
        "suite": {"task_count": len(CODE_TASKS), "tasks": [dict(t) for t in CODE_TASKS]},
        "golden": golden,
        "summary": {
            "total": len(golden),
            "passed": passed,
            "failed": failed,
            "verified_success": failed == 0,
            "user_accepted": None,
            "duration_ms": round((time.time() - started) * 1000, 2),
        },
        "verified_success": failed == 0,
        "user_accepted": None,
        "failure_categories": sorted({c for item in golden.values() for c in item["failure_categories"]}),
        "disclaimer": "固定小型仓库上的确定性 G07/G08 管线评测（非真实模型编码能力成绩）",
    }
