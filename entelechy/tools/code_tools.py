"""Agent-facing code-agent tools (P2-1).

Expose the isolated-worktree programming loop to the agent so it can, on a user's
behalf, scaffold a feature branch, implement a change, run the test suite, and
open a PR — all without ever touching the user's working tree or main branch.
"""
from __future__ import annotations

from typing import Any

from entelechy.code.agent import get_code_agent


def _session_view(sid: str) -> dict[str, Any]:
    s = get_code_agent().get(sid)
    if s is None:
        return {"ok": False, "error": f"会话不存在：{sid}"}
    d = s.to_dict()
    d["ok"] = True
    return d


async def code_session_create(
    repo_path: str, task: str, base_branch: str = "main", name: str = ""
) -> dict[str, Any]:
    """Create an isolated git worktree for a coding task (branch entelechy/<id>)."""
    try:
        s = await get_code_agent().create_session(
            repo_path=repo_path, task=task, base_branch=base_branch, name=name or None
        )
        return {"ok": True, "session_id": s.id, "branch": s.branch, "worktree": s.worktree_path}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


async def code_session_run(session_id: str) -> dict[str, Any]:
    """Implement the task inside the worktree using the ReAct agent, then verify tests."""
    try:
        s = await get_code_agent().run(session_id)
        return {
            "ok": True,
            "status": s.status,
            "test_result": s.test_result,
            "error": s.error,
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


async def code_session_verify(session_id: str) -> dict[str, Any]:
    """Run the project's test suite against the worktree and gate on green."""
    try:
        res = await get_code_agent().verify(session_id)
        return {"ok": True, **res}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


async def code_session_pr(session_id: str, title: str = "", body: str = "") -> dict[str, Any]:
    """Open a pull request for the worktree branch (uses gh, or returns commands)."""
    try:
        return await get_code_agent().open_pr(session_id, title=title or None, body=body or None)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


async def code_session_list() -> dict[str, Any]:
    """List all code sessions and their statuses."""
    items = [s.to_dict() for s in get_code_agent().list_sessions()]
    return {"ok": True, "count": len(items), "sessions": items}


async def code_session_cleanup(session_id: str) -> dict[str, Any]:
    """Remove the worktree, delete the feature branch, and drop the session."""
    try:
        return await get_code_agent().cleanup(session_id)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}
