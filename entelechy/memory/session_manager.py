"""Session management for persistent conversations."""
from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)


@dataclass
class SessionMessage:
    """A single message in a session."""

    role: str
    content: str
    timestamp: str


@dataclass
class Session:
    """A chat session."""

    id: str
    title: str
    created_at: str
    updated_at: str
    message_count: int
    project: str = "default"
    folder: str = ""  # local workspace directory (mirrors Codex's "source folder")


class SessionManager:
    """Manages persistent chat sessions in SQLite."""

    def __init__(self, db_path: str | Path = "entelechy.db") -> None:
        self.db_path = str(db_path)
        self._ensure_tables()
        # Enable WAL mode for better concurrent write support
        self._set_wal_mode()

    def _get_conn(self) -> sqlite3.Connection:
        """Get a new SQLite connection with thread-safety settings."""
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _set_wal_mode(self) -> None:
        """Ensure WAL mode is enabled on the database."""
        try:
            with self._get_conn() as conn:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA busy_timeout=5000")
        except Exception:
            pass

    def _ensure_tables(self) -> None:
        """Create sessions, legacy messages and RunStore tables if needed."""
        from entelechy.core.run_store import ensure_run_schema

        with self._get_conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    message_count INTEGER DEFAULT 0
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS session_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_session_messages_session_id
                ON session_messages(session_id)
                """
            )
            # Migrate: add project column to sessions (folder grouping).
            try:
                conn.execute(
                    "ALTER TABLE sessions ADD COLUMN project TEXT NOT NULL DEFAULT 'default'"
                )
            except Exception:
                pass  # column already exists
            # Migrate: add folder column (local source directory, Codex parity).
            try:
                conn.execute(
                    "ALTER TABLE sessions ADD COLUMN folder TEXT NOT NULL DEFAULT ''"
                )
            except Exception:
                pass
            # Migrate: add summary column (claude-mem style session summaries —
            # generated at session end, injected into the next session).
            try:
                conn.execute("ALTER TABLE sessions ADD COLUMN summary TEXT")
            except Exception:
                pass
            # W02: execution tables live in the same authoritative DB.
            ensure_run_schema(conn)
            conn.commit()

    def create_session(self, title: str | None = None, project: str = "default", folder: str = "") -> str:
        """Create a new session and return its ID."""
        session_id = str(uuid.uuid4())[:8]
        # Timezone-aware ISO so the client's `new Date()` renders the CORRECT
        # local time. (Previously naive UTC made every message time show 8h off.)
        now = datetime.now().astimezone().isoformat()
        title = title or f"Session {now[:19]}"
        project = (project or "default").strip() or "default"
        folder = (folder or "").strip()
        from entelechy.core.run_store import db_write_lock

        with db_write_lock(self.db_path), self._get_conn() as conn:
            conn.execute(
                "INSERT INTO sessions (id, title, created_at, updated_at, message_count, project, folder) VALUES (?, ?, ?, ?, 0, ?, ?)",
                (session_id, title, now, now, project, folder),
            )
            conn.commit()
        return session_id

    def recover_sessions(self) -> int:
        """Create session rows for any session_id that has messages but no row.

        Recovers history that was written before session-row creation was wired
        (e.g. messages persisted under a session_id that was never registered),
        so the sidebar can show the user's real past conversations instead of a
        permanently empty list.
        """
        try:
            from entelechy.core.run_store import db_write_lock

            with db_write_lock(self.db_path), self._get_conn() as conn:
                rows = conn.execute(
                    "SELECT DISTINCT session_id FROM session_messages "
                    "WHERE session_id NOT IN (SELECT id FROM sessions) "
                    "UNION SELECT DISTINCT session_id FROM run_messages "
                    "WHERE session_id NOT IN (SELECT id FROM sessions)"
                ).fetchall()
                for (sid,) in rows:
                    legacy = conn.execute(
                        "SELECT role, content, timestamp FROM session_messages "
                        "WHERE session_id = ? ORDER BY id ASC",
                        (sid,),
                    ).fetchall()
                    canonical = conn.execute(
                        "SELECT role, content, created_at FROM run_messages "
                        "WHERE session_id = ? ORDER BY id ASC",
                        (sid,),
                    ).fetchall()
                    msgs = [tuple(m) for m in legacy] + [tuple(m) for m in canonical]
                    if not msgs:
                        continue
                    if legacy and canonical:
                        msgs.sort(key=lambda m: str(m[2] or ""))
                    first_user = next((m for m in msgs if m[0] == "user"), msgs[0])
                    title = (first_user[1] or "")[:30] or f"Session {sid}"
                    created = msgs[0][2]
                    updated = msgs[-1][2]
                    conn.execute(
                        "INSERT OR IGNORE INTO sessions "
                        "(id, title, created_at, updated_at, message_count) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (sid, title, created, updated, len(msgs)),
                    )
                conn.commit()
                return len(rows)
        except Exception:
            return 0
        return 0

    def get_session(self, session_id: str) -> Session | None:
        """Get session metadata."""
        with self._get_conn() as conn:
            row = conn.execute(
                "SELECT id, title, created_at, updated_at, message_count, project, folder FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
        if row is None:
            return None
        return Session(*row)

    def list_sessions(self, limit: int = 200) -> list[Session]:
        """List recent sessions, newest first."""
        self.recover_sessions()
        with self._get_conn() as conn:
            rows = conn.execute(
                "SELECT id, title, created_at, updated_at, message_count, project, folder FROM sessions ORDER BY updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [Session(*row) for row in rows]

    def list_projects(self) -> list[str]:
        """Return distinct project (folder) names, ordered by recency."""
        with self._get_conn() as conn:
            rows = conn.execute(
                "SELECT project, MAX(updated_at) AS m FROM sessions GROUP BY project ORDER BY m DESC"
            ).fetchall()
        return [r[0] for r in rows if r[0]]

    def delete_session(self, session_id: str) -> bool:
        """Delete a session and all its messages.

        Messages must be removed explicitly: the connection does not enable
        SQLite foreign-key cascade, so deleting the session row alone leaves
        orphaned session_messages that `recover_sessions()` would resurrect on
        the next list — making the delete appear to do nothing in the UI.
        """
        from entelechy.core.run_store import RunStore, db_write_lock

        with db_write_lock(self.db_path):
            try:
                RunStore(self.db_path).delete_session_runs(session_id)
            except Exception:
                pass
            with self._get_conn() as conn:
                conn.execute(
                    "DELETE FROM session_messages WHERE session_id = ?", (session_id,)
                )
                cursor = conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
                conn.commit()
            return cursor.rowcount > 0

    def add_message(self, session_id: str, role: str, content: str) -> None:
        """Add a message to a session (legacy path until Run runner is wired)."""
        # Timezone-aware ISO — see create_session() note about naive UTC.
        now = datetime.now().astimezone().isoformat()
        from entelechy.core.run_store import db_write_lock

        with db_write_lock(self.db_path), self._get_conn() as conn:
            conn.execute(
                "INSERT INTO session_messages (session_id, role, content, timestamp) VALUES (?, ?, ?, ?)",
                (session_id, role, content, now),
            )
            conn.execute(
                "UPDATE sessions SET updated_at = ?, message_count = message_count + 1 WHERE id = ?",
                (now, session_id),
            )
            conn.commit()

    def add_run_message(
        self,
        run_id: str,
        session_id: str,
        role: str,
        content: str,
        *,
        tool_call_id: str | None = None,
        invocation_id: str | None = None,
        message_id: str | None = None,
    ) -> dict:
        """Append a canonical message to ``run_messages`` (new run path)."""
        from entelechy.core.run_store import RunStore

        return RunStore(self.db_path).add_run_message(
            run_id,
            session_id,
            role,
            content,
            tool_call_id=tool_call_id,
            invocation_id=invocation_id,
            message_id=message_id,
        )

    def get_messages(
        self,
        session_id: str,
        limit: int = 100,
        *,
        exclude_run_id: str | None = None,
    ) -> list[SessionMessage]:
        """Get messages for a session, oldest first.

        New runs write only ``run_messages``. Historical sessions still live
        in ``session_messages``; both are read and merged chronologically so no
        history disappears during the W02 transition.

        ``limit`` keeps the most recent N messages (not the oldest N) because
        callers restore recent conversational context. ``exclude_run_id`` lets
        the canonical runner build "prior turns" without double-counting the
        current run's own transcript.
        """
        with self._get_conn() as conn:
            legacy = conn.execute(
                "SELECT role, content, timestamp FROM session_messages WHERE session_id = ? ORDER BY id ASC",
                (session_id,),
            ).fetchall()
            if exclude_run_id:
                canonical = conn.execute(
                    "SELECT role, content, created_at FROM run_messages WHERE session_id = ? AND run_id != ? ORDER BY id ASC",
                    (session_id, exclude_run_id),
                ).fetchall()
            else:
                canonical = conn.execute(
                    "SELECT role, content, created_at FROM run_messages WHERE session_id = ? ORDER BY id ASC",
                    (session_id,),
                ).fetchall()
        rows = [tuple(row) for row in legacy] + [tuple(row) for row in canonical]
        if legacy and canonical:
            rows.sort(key=lambda row: str(row[2] or ""))
        if limit and int(limit) > 0:
            rows = rows[-int(limit):]
        return [SessionMessage(*row) for row in rows]

    def get_recent_context(self, session_id: str, max_messages: int = 10) -> list[dict]:
        """Get recent messages as dicts for LLM context injection.

        When the session has a generated summary (claude-mem style), the
        summary is injected as the first context block so a continuation
        session knows what was decided/delivered before.
        """
        msgs = self.get_messages(session_id)
        if len(msgs) > max_messages:
            msgs = msgs[-max_messages:]
        ctx = [{"role": m.role, "content": m.content} for m in msgs]
        summary = self.get_summary(session_id)
        if summary:
            ctx.insert(0, {"role": "system", "content": f"【上次会话摘要】\n{summary}"})
        return ctx

    # ------------------------------------------------------------------
    # Session summaries (claude-mem style lifecycle hook)
    # ------------------------------------------------------------------

    def get_summary(self, session_id: str) -> str:
        """Return the stored summary for a session ("" if none)."""
        try:
            with self._get_conn() as conn:
                row = conn.execute(
                    "SELECT summary FROM sessions WHERE id = ?", (session_id,)
                ).fetchone()
            return (row[0] if row and row[0] else "").strip()
        except Exception:
            return ""

    def set_summary(self, session_id: str, summary: str) -> None:
        """Persist a summary for a session."""
        try:
            with self._get_conn() as conn:
                conn.execute(
                    "UPDATE sessions SET summary = ? WHERE id = ?",
                    (summary.strip(), session_id),
                )
                conn.commit()
        except Exception:
            pass

    async def summarize_session(
        self,
        session_id: str,
        llm,
        max_messages: int = 40,
    ) -> str:
        """Generate a structured summary of a session via the LLM.

        claude-mem-style lifecycle hook: captures what the user asked, what
        the agent decided/delivered, and what remains open — so a later
        session can continue seamlessly. Non-fatal: on any failure the
        session simply keeps its previous summary (or none).

        Returns the summary text ("" on failure).
        """
        msgs = self.get_messages(session_id)
        if not msgs:
            return ""
        recent = msgs[-max_messages:]
        transcript = "\n".join(
            f"[{m.role}] {m.content[:500]}" for m in recent
        )
        if len(transcript) > 12000:
            transcript = transcript[-12000:]

        prompt = (
            "请为以下对话会话生成结构化中文摘要，控制在 150 字以内，包含：\n"
            "1) 用户目标（一句话）\n"
            "2) 关键决策/产出（含生成的文件、结论）\n"
            "3) 未完成或待续事项（若无写“无”）\n\n"
            "对话内容：\n" + transcript
        )
        try:
            from entelechy.models.llm_adapter import Message

            resp = await llm.chat(
                [Message(role="user", content=prompt)],
                temperature=0.2,
                max_tokens=400,
            )
            summary = getattr(resp, "content", "") or ""
            summary = summary.strip()
            if summary:
                self.set_summary(session_id, summary)
            return summary
        except Exception as exc:
            logger.warning("Session summarization failed (%s): %s", session_id, exc)
            return ""

    def update_title(self, session_id: str, title: str) -> None:
        """Update session title."""
        with self._get_conn() as conn:
            conn.execute(
                "UPDATE sessions SET title = ? WHERE id = ?",
                (title, session_id),
            )
            conn.commit()
