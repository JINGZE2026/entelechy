"""Session persistence and embedding-index routes.

Extracted from api_server.create_app; registered at the same position in the
route table so FastAPI path-matching order is preserved.
"""
from __future__ import annotations

from fastapi import FastAPI

def register_session_persistence_routes(app: FastAPI, *, _agent_pool) -> None:
    # ------------------------------------------------------------------
    # Session Persistence API
    # ------------------------------------------------------------------

    @app.get("/sessions")
    async def list_sessions():
        """List all saved sessions."""
        from entelechy.core.session_persistence import SessionPersistence
        persist = SessionPersistence()
        sessions = persist.list_sessions()
        return {
            "sessions": [
                {
                    "id": s.session_id,
                    "updated_at": s.updated_at,
                    "message_count": s.message_count,
                    "model": s.model,
                    "provider": s.provider,
                    "tags": s.tags,
                }
                for s in sessions
            ]
        }

    @app.post("/sessions/{session_id}/save")
    async def save_session(session_id: str):
        """Save current agent state to a session."""
        from entelechy.core.session_persistence import SessionPersistence
        pool = _agent_pool()
        if not pool:
            return {"error": "No active agent"}
        agent = next(iter(pool.values()))
        persist = SessionPersistence()
        messages = SessionPersistence.serialize_messages(agent._conversation_history)
        config_snap = {
            "model": agent.llm.cfg.model,
            "provider": agent.llm.cfg.provider,
        }
        path = persist.save_session(session_id, messages, config_snapshot=config_snap)
        return {"saved": True, "session_id": session_id, "path": path}

    # ------------------------------------------------------------------
    # Embedding Index API
    # ------------------------------------------------------------------

    @app.post("/memory/embeddings/rebuild")
    async def rebuild_embedding_index():
        """Rebuild the embedding index from all episodes."""
        pool = _agent_pool()
        if not pool:
            return {"error": "No active agent"}
        agent = next(iter(pool.values()))
        if agent.memory is None:
            return {"error": "No memory system configured"}
        from entelechy.memory.embedding import create_embedding_provider
        provider = create_embedding_provider(provider="sparse")
        from entelechy.memory.embedding import EmbeddingIndex
        index = EmbeddingIndex(agent.memory.episodic.db_path, provider)
        # Fetch all episodes
        try:
            import sqlite3
            with sqlite3.connect(agent.memory.episodic.db_path) as conn:
                rows = conn.execute("SELECT id, query || '\n' || response FROM episodes").fetchall()
            count = await index.rebuild_index([(r[0], r[1]) for r in rows])
            return {"indexed": count, "dimension": provider.dimension}
        except Exception as exc:
            return {"error": str(exc)}
