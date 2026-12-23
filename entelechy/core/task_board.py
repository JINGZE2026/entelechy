"""P1-4: 共享任务列表（多代理 Kanban 语义，SQLite 持久化于 RunStore 同库）。

借 Hermes Durable Kanban / Claude Agent Teams 共享任务列表：
父代理与子代理通过同一个任务板协作——添加任务、认领（claim）、更新状态、
完成（complete），状态流转可审计，跨进程持久化。
"""
from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS agent_task_board (
    task_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    owner TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_task_board_session ON agent_task_board(session_id, updated_at);
"""

VALID_STATUSES = {"pending", "in_progress", "blocked", "done", "cancelled"}


class SharedTaskBoard:
    """SQLite-backed shared task board for parent/child agents."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(Path(db_path).expanduser())
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=15000")
        return conn

    @staticmethod
    def _decode(row: sqlite3.Row | None) -> dict[str, Any] | None:
        return dict(row) if row is not None else None

    def add(self, *, title: str, session_id: str = "", detail: str = "", owner: str = "", status: str = "pending") -> dict[str, Any]:
        if not str(title or "").strip():
            raise ValueError("title is required")
        if status not in VALID_STATUSES:
            raise ValueError(f"invalid status: {status}")
        task_id = "task_" + uuid.uuid4().hex[:10]
        now = time.time()
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    "INSERT INTO agent_task_board (task_id, session_id, title, detail, status, owner, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (task_id, session_id, str(title)[:200], str(detail or "")[:2000], status, str(owner or "")[:80], now, now),
                )
        return self.get(task_id)  # type: ignore[return-value]

    def get(self, task_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM agent_task_board WHERE task_id = ?", (task_id,)).fetchone()
        return self._decode(row)

    def list(self, *, session_id: str | None = None, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        sql = "SELECT * FROM agent_task_board"
        clauses: list[str] = []
        params: list[Any] = []
        if session_id:
            clauses.append("session_id = ?")
            params.append(session_id)
        if status:
            clauses.append("status = ?")
            params.append(status)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY updated_at DESC LIMIT ?"
        params.append(max(1, int(limit)))
        with self._connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [self._decode(r) for r in rows if r is not None]  # type: ignore[misc]

    def update(
        self,
        task_id: str,
        *,
        status: str | None = None,
        owner: str | None = None,
        detail: str | None = None,
        title: str | None = None,
    ) -> dict[str, Any] | None:
        if status is not None and status not in VALID_STATUSES:
            raise ValueError(f"invalid status: {status}")
        fields: dict[str, Any] = {"updated_at": time.time()}
        if status is not None:
            fields["status"] = status
        if owner is not None:
            fields["owner"] = str(owner)[:80]
        if detail is not None:
            fields["detail"] = str(detail)[:2000]
        if title is not None:
            fields["title"] = str(title)[:200]
        cols = ", ".join(f"{k} = ?" for k in fields)
        with self._lock:
            with self._connect() as conn:
                cur = conn.execute(
                    f"UPDATE agent_task_board SET {cols} WHERE task_id = ?",
                    (*fields.values(), task_id),
                )
                if cur.rowcount == 0:
                    return None
        return self.get(task_id)

    def claim(self, task_id: str, owner: str) -> dict[str, Any] | None:
        return self.update(task_id, status="in_progress", owner=owner)

    def complete(self, task_id: str, *, detail: str | None = None) -> dict[str, Any] | None:
        return self.update(task_id, status="done", detail=detail)
