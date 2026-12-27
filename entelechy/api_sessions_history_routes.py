"""Suggestions, session history, projects and session deletion routes.

Extracted from api_server.create_app; registered at the same position in the
route table so FastAPI path-matching order is preserved.
"""
from __future__ import annotations

from fastapi import FastAPI

from entelechy.api_server import (
    MessageItem,
    SessionItem,
)

def register_sessions_history_routes(app: FastAPI, *, Any, HTTPException, SessionManager, _api_state, _get_or_create_run_store, json, logger) -> None:
    @app.get("/history", response_model=list[SessionItem])
    async def list_sessions(limit: int = 200):
        session_mgr: SessionManager = _api_state["session_mgr"]
        sessions = session_mgr.list_sessions(limit=limit)
        return [
            SessionItem(
                id=s.id,
                title=s.title,
                message_count=s.message_count,
                created_at=s.created_at,
                updated_at=s.updated_at,
                project=s.project,
                folder=s.folder,
            )
            for s in sessions
        ]

    @app.get("/projects")
    async def list_projects():
        session_mgr: SessionManager = _api_state["session_mgr"]
        return {"projects": session_mgr.list_projects()}

    @app.get("/sessions/{session_id}/runs")
    async def get_session_runs(session_id: str, limit: int = 50):
        """Canonical run projection for replaying tools/approvals/phases."""
        from entelechy.core.session_replay import project_session_runs

        store = _get_or_create_run_store()
        return project_session_runs(store, session_id, limit=limit)

    @app.get("/sessions/{session_id}", response_model=list[MessageItem])
    async def get_session_messages(session_id: str, limit: int = 100):
        session_mgr: SessionManager = _api_state["session_mgr"]
        msgs = session_mgr.get_messages(session_id, limit=limit)
        if not msgs:
            raise HTTPException(status_code=404, detail="Session not found or empty")
        items = [MessageItem(role=m.role, content=m.content, timestamp=m.timestamp) for m in msgs]
        # C5: attach persisted deliverable cards to the matching final answer.
        try:
            store = _get_or_create_run_store()
            runs = store.list_runs(session_id=session_id, status="succeeded", limit=50)
            by_answer: dict[str, list[dict[str, Any]]] = {}
            for run in runs:
                res = run.get("result")
                if isinstance(res, str):
                    try:
                        res = json.loads(res)
                    except Exception:  # noqa: BLE001
                        res = {}
                if not isinstance(res, dict):
                    continue
                dels = res.get("deliverables")
                if not isinstance(dels, list) or not dels:
                    continue
                key = str(res.get("answer") or "").strip()[:120]
                if key:
                    by_answer[key] = dels
            if by_answer:
                for item in reversed(items):
                    if item.role != "assistant":
                        continue
                    key = item.content.strip()[:120]
                    if key in by_answer:
                        item.deliverables = by_answer[key]
                        break
        except Exception:  # noqa: BLE001
            logger.debug("session deliverables lookup skipped", exc_info=True)
        return items

    @app.delete("/sessions/{session_id}")
    async def delete_session(session_id: str):
        session_mgr: SessionManager = _api_state["session_mgr"]
        deleted = bool(session_mgr.delete_session(session_id))
        # Also clean up any legacy SessionPersistence artifact for this id.
        try:
            from entelechy.core.session_persistence import SessionPersistence

            if SessionPersistence().delete_session(session_id):
                deleted = True
        except Exception:
            pass
        return {"deleted": deleted, "session_id": session_id}
