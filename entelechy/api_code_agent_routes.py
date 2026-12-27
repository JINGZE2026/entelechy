"""Code Agent worktree session routes and OTEL trace export.

Extracted from api_server.create_app; registered at the same position in the
route table so FastAPI path-matching order is preserved.
"""
from __future__ import annotations

from fastapi import FastAPI

import entelechy.api_server as _api_server

def _is_loopback_client(*args, **kwargs):
    return _api_server._is_loopback_client(*args, **kwargs)

from entelechy.code.agent import CodeAgent
from fastapi import Request

from entelechy.api_server import (
    DiffDecisionRequest,
)

def register_code_agent_routes(app: FastAPI, *, HTTPException, _agent_pool, _api_state, get_code_agent) -> None:
    # ------------------------------------------------------------------
    # Code Agent — isolated worktrees + test-gated implementation + PR/CI (P2-1)
    # ------------------------------------------------------------------
    def _code_agent() -> CodeAgent:
        return _api_state.get("code_agent") or get_code_agent()

    @app.get("/code/sessions")
    async def list_code_sessions():
        """List all code sessions."""
        agent: CodeAgent = _code_agent()
        items = [s.to_dict() for s in agent.list_sessions()]
        return {"count": len(items), "sessions": items}

    @app.post("/code/session")
    async def create_code_session(payload: dict):
        """Create an isolated git worktree for a coding task."""
        repo_path = (payload or {}).get("repo_path")
        task = (payload or {}).get("task")
        if not repo_path or not task:
            raise HTTPException(status_code=400, detail="missing 'repo_path' or 'task'")
        try:
            s = await _code_agent().create_session(
                repo_path=repo_path,
                task=task,
                base_branch=(payload or {}).get("base_branch", "main"),
                name=(payload or {}).get("name"),
                test_command=(payload or {}).get("test_command"),
            )
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=str(exc))
        return s.to_dict()

    @app.get("/code/{session_id}")
    async def get_code_session(session_id: str):
        s = _code_agent().get(session_id)
        if s is None:
            raise HTTPException(status_code=404, detail="session not found")
        return s.to_dict()

    @app.post("/code/{session_id}/run")
    async def run_code_session(session_id: str, payload: dict | None = None):
        try:
            data = payload or {}
            timeout = max(30, min(int(data.get("timeout", 600)), 1800))
            max_fix_attempts = max(0, min(int(data.get("max_fix_attempts", 2)), 5))
            s = await _code_agent().run(
                session_id,
                timeout=timeout,
                max_fix_attempts=max_fix_attempts,
            )
        except KeyError:
            raise HTTPException(status_code=404, detail="session not found")
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="timeout/max_fix_attempts must be numeric")
        return s.to_dict()

    @app.post("/code/{session_id}/verify")
    async def verify_code_session(session_id: str):
        try:
            res = await _code_agent().verify(session_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="session not found")
        return res

    @app.post("/code/{session_id}/baseline")
    async def baseline_code_session(session_id: str):
        """Run baseline tests on the base branch in a clean temporary worktree."""
        try:
            return await _code_agent().verify_baseline(session_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="session not found")

    @app.post("/code/{session_id}/commit")
    async def commit_code_session(session_id: str, payload: dict | None = None):
        """Optional local-only commit on the session branch (never pushes/opens PR)."""
        try:
            return await _code_agent().commit_local(
                session_id, message=(payload or {}).get("message")
            )
        except KeyError:
            raise HTTPException(status_code=404, detail="session not found")

    @app.post("/code/{session_id}/accept")
    async def accept_code_session(session_id: str, payload: dict | None = None):
        """Record explicit user acceptance separately from automated verification."""
        try:
            return await _code_agent().accept_session(
                session_id, accepted=bool((payload or {}).get("accepted", True))
            )
        except KeyError:
            raise HTTPException(status_code=404, detail="session not found")

    @app.post("/code/{session_id}/pr")
    async def pr_code_session(session_id: str, payload: dict | None = None):
        try:
            return await _code_agent().open_pr(
                session_id,
                title=(payload or {}).get("title"),
                body=(payload or {}).get("body"),
            )
        except KeyError:
            raise HTTPException(status_code=404, detail="session not found")

    @app.post("/code/{session_id}/ci")
    async def ci_code_session(session_id: str):
        try:
            return await _code_agent().ci_status(session_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="session not found")

    @app.get("/code/{session_id}/diff")
    async def code_session_diff(session_id: str):
        """Full git diff of the session's worktree vs base (for the workbench)."""
        try:
            return _code_agent().get_diff(session_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="session not found")

    @app.post("/code/{session_id}/diff/decision")
    async def code_diff_decision(session_id: str, req: DiffDecisionRequest):
        """Apply a file-level diff decision in the isolated worktree."""
        try:
            return await _code_agent().decide_diff_file(session_id, req.file, req.decision)
        except KeyError:
            raise HTTPException(status_code=404, detail="session not found")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/code/{session_id}/cleanup")
    async def cleanup_code_session(session_id: str):
        try:
            return await _code_agent().cleanup(session_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="session not found")

    @app.post("/code/{session_id}/reset")
    async def reset_code_session(session_id: str):
        """Discard changes in a code session worktree but keep the session."""
        try:
            return await _code_agent().reset(session_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="session not found")

    @app.get("/code/eval/tasks")
    async def code_eval_tasks():
        """Return the fixed G07/G08 coding-loop task catalog (W13b)."""
        from entelechy.eval.code_tasks import CODE_TASKS

        return {"count": len(CODE_TASKS), "tasks": [dict(t) for t in CODE_TASKS]}

    @app.post("/code/eval/golden")
    async def code_eval_golden(request: Request):
        """Run deterministic G07/G08 golden evaluation."""
        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="code evaluation requires a local client")
        from entelechy.eval.code_tasks import run_code_golden_evaluation

        return await run_code_golden_evaluation()

    @app.get("/trace/otel")
    async def export_trace_otel(endpoint: str | None = None):
        """Export trace in OpenTelemetry format."""
        pool = _agent_pool()
        if not pool:
            return {"error": "No active sessions"}
        agent = next(iter(pool.values()))
        return agent.tracer.export_otel(endpoint)
