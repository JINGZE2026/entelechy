"""SQLite-backed durable task queue.

The queue is intentionally small and synchronous: every operation is a short
transaction, which keeps it usable from the asyncio loop via ``to_thread`` and
from restart recovery code without a second service.

States: ``queued -> running -> paused -> succeeded / failed / cancelled``.
``running`` rows left behind by a killed process are moved back to ``queued``
by :meth:`TaskStore.recover_running`.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Iterable, Optional

TERMINAL_STATES = {"succeeded", "failed", "cancelled"}
ACTIVE_STATES = {"queued", "running", "paused"}


class TaskStore:
    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_db()

    # ------------------------------------------------------------------
    # connection
    # ------------------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=15, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=15000")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY,
                    type TEXT NOT NULL,
                    payload TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'queued',
                    attempts INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL DEFAULT 3,
                    checkpoint TEXT,
                    result TEXT,
                    error TEXT,
                    priority INTEGER NOT NULL DEFAULT 0,
                    depends_on TEXT NOT NULL DEFAULT '[]',
                    progress REAL,
                    current_step TEXT,
                    idempotency_key TEXT,
                    run_after REAL,
                    started_at REAL,
                    finished_at REAL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    events TEXT NOT NULL DEFAULT '[]',
                    meta TEXT NOT NULL DEFAULT '{}',
                    run_id TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_tasks_status_priority
                    ON tasks(status, priority DESC, created_at ASC);
                CREATE UNIQUE INDEX IF NOT EXISTS idx_tasks_idempotency
                    ON tasks(idempotency_key) WHERE idempotency_key IS NOT NULL;
                """
            )
            # W02 migration: link a durable queue task to its execution run.
            try:
                conn.execute("ALTER TABLE tasks ADD COLUMN run_id TEXT")
            except sqlite3.OperationalError:
                pass  # column already exists
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_tasks_run ON tasks(run_id)"
            )

    # ------------------------------------------------------------------
    # writes
    # ------------------------------------------------------------------
    def enqueue(
        self,
        task_type: str,
        payload: dict[str, Any] | None = None,
        *,
        task_id: str | None = None,
        idempotency_key: str | None = None,
        max_attempts: int = 3,
        priority: int = 0,
        run_after: float | None = None,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = time.time()
        task_id = task_id or "task_" + uuid.uuid4().hex[:16]
        with self._lock, self._connect() as conn:
            if idempotency_key:
                existing = conn.execute(
                    "SELECT * FROM tasks WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()
                if existing is not None:
                    return self._row(existing)
            conn.execute(
                """
                INSERT INTO tasks (
                    task_id, type, payload, status, attempts, max_attempts,
                    priority, idempotency_key, run_after, created_at, updated_at,
                    meta
                ) VALUES (?, ?, ?, 'queued', 0, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    task_type,
                    json.dumps(payload or {}, ensure_ascii=False),
                    max(0, int(max_attempts)),
                    int(priority),
                    idempotency_key,
                    run_after if run_after is not None else now,
                    now,
                    now,
                    json.dumps(meta or {}, ensure_ascii=False),
                ),
            )
            row = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        return self._row(row)

    def upsert(self, record: dict[str, Any], events: Iterable[dict[str, Any]] | None = None) -> None:
        """Create or fully update a task row (used by BackgroundTaskManager)."""
        now = time.time()
        task_id = str(record["task_id"])
        payload = record.get("payload") or {}
        meta = record.get("meta") or {}
        if events is None:
            events = record.get("events") or []
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO tasks (
                    task_id, type, payload, status, attempts, max_attempts,
                    checkpoint, result, error, priority, depends_on, progress,
                    current_step, idempotency_key, started_at, finished_at,
                    created_at, updated_at, events, meta
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    type=excluded.type,
                    payload=excluded.payload,
                    status=excluded.status,
                    attempts=excluded.attempts,
                    max_attempts=excluded.max_attempts,
                    checkpoint=excluded.checkpoint,
                    result=excluded.result,
                    error=excluded.error,
                    priority=excluded.priority,
                    depends_on=excluded.depends_on,
                    progress=excluded.progress,
                    current_step=excluded.current_step,
                    idempotency_key=excluded.idempotency_key,
                    started_at=excluded.started_at,
                    finished_at=excluded.finished_at,
                    updated_at=excluded.updated_at,
                    events=excluded.events,
                    meta=excluded.meta
                """,
                (
                    task_id,
                    str(record.get("type") or "agent_task"),
                    json.dumps(payload, ensure_ascii=False),
                    str(record.get("status") or "queued"),
                    int(record.get("attempts") or 0),
                    int(record.get("max_attempts") or 1),
                    record.get("checkpoint"),
                    record.get("result"),
                    record.get("error"),
                    int(record.get("priority") or 0),
                    json.dumps(record.get("depends_on") or [], ensure_ascii=False),
                    record.get("progress"),
                    record.get("current_step"),
                    record.get("idempotency_key"),
                    record.get("started_at"),
                    record.get("finished_at"),
                    float(record.get("created_at") or now),
                    float(record.get("updated_at") or now),
                    json.dumps(list(events or []), ensure_ascii=False),
                    json.dumps(meta, ensure_ascii=False),
                ),
            )

    def upsert_many(self, records: Iterable[dict[str, Any]]) -> None:
        for record in records:
            self.upsert(record)

    def update_status(self, task_id: str, status: str, **fields: Any) -> Optional[dict[str, Any]]:
        allowed = {
            "result", "error", "checkpoint", "progress", "current_step",
            "finished_at", "started_at", "attempts", "priority", "run_id",
        }
        sets = ["status = ?", "updated_at = ?"]
        values: list[Any] = [status, time.time()]
        for key, value in fields.items():
            if key in allowed:
                sets.append(f"{key} = ?")
                values.append(value)
        with self._lock, self._connect() as conn:
            conn.execute(
                f"UPDATE tasks SET {', '.join(sets)} WHERE task_id = ?",
                (*values, task_id),
            )
            row = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        return self._row(row) if row is not None else None

    def retry(self, task_id: str) -> Optional[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE tasks SET status='queued', attempts=0, error=NULL,
                    result=NULL, finished_at=NULL, updated_at=?
                WHERE task_id=? AND status IN ('failed','cancelled')
                """,
                (time.time(), task_id),
            )
            row = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        return self._row(row) if row is not None else None

    def cancel(self, task_id: str) -> Optional[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE tasks SET status='cancelled', finished_at=?, updated_at=?
                WHERE task_id=? AND status IN ('queued','running','paused')
                """,
                (time.time(), time.time(), task_id),
            )
            row = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        return self._row(row) if row is not None else None

    def delete(self, task_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM tasks WHERE task_id = ?", (task_id,))
        return cur.rowcount > 0

    def link_run(self, task_id: str, run_id: str) -> Optional[dict[str, Any]]:
        """Associate a queue task with its execution run (W02)."""
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE tasks SET run_id = ?, updated_at = ? WHERE task_id = ?",
                (run_id, time.time(), task_id),
            )
            row = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        return self._row(row) if row is not None else None

    def get_by_run_id(self, run_id: str) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM tasks WHERE run_id = ? ORDER BY created_at DESC LIMIT 1",
                (run_id,),
            ).fetchone()
        return self._row(row) if row is not None else None

    def recover_running(self) -> int:
        """Move interrupted ``running`` rows back to ``queued``.

        Rows that already exhausted their attempt budget become ``failed`` so
        they do not loop forever.
        """
        now = time.time()
        with self._lock, self._connect() as conn:
            exhausted = conn.execute(
                """
                UPDATE tasks SET status='failed', error=COALESCE(error, '进程中断且重试次数已耗尽'),
                    finished_at=?, updated_at=?
                WHERE status='running' AND attempts >= max_attempts
                """,
                (now, now),
            ).rowcount
            recovered = conn.execute(
                """
                UPDATE tasks SET status='queued', error=COALESCE(error, '进程重启，等待恢复'),
                    started_at=NULL, updated_at=?
                WHERE status='running' AND attempts < max_attempts
                """,
                (now,),
            ).rowcount
        return exhausted + recovered

    def recover_orphans(self) -> int:
        return self.recover_running()

    # ------------------------------------------------------------------
    # reads
    # ------------------------------------------------------------------
    def get(self, task_id: str, *, include_events: bool = True) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        if row is None:
            return None
        record = self._row(row)
        if not include_events:
            record.pop("events", None)
        return record

    def list(
        self,
        *,
        status: str | None = None,
        limit: int = 200,
        include_events: bool = False,
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM tasks"
        params: list[Any] = []
        if status:
            sql += " WHERE status = ?"
            params.append(status)
        sql += " ORDER BY updated_at DESC LIMIT ?"
        params.append(max(1, int(limit)))
        with self._connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        records = [self._row(row) for row in rows]
        if not include_events:
            for record in records:
                record.pop("events", None)
                record.pop("payload", None)
        return records

    def stats(self) -> dict[str, Any]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM tasks GROUP BY status"
            ).fetchall()
            recent = conn.execute(
                """
                SELECT task_id, type, status, updated_at FROM tasks
                WHERE status IN ('succeeded','failed')
                ORDER BY updated_at DESC LIMIT 1
                """
            ).fetchone()
        counts = {str(row["status"]): int(row["cnt"]) for row in rows}
        return {
            "total": sum(counts.values()),
            "counts": counts,
            "running": counts.get("running", 0),
            "queued": counts.get("queued", 0),
            "paused": counts.get("paused", 0),
            "failed": counts.get("failed", 0),
            "recent": self._row(recent) if recent is not None else None,
        }

    # ------------------------------------------------------------------
    # migration
    # ------------------------------------------------------------------
    def migrate_legacy_json(self, json_path: str | Path) -> int:
        """Import a legacy ``background_tasks.json`` once, without overwriting."""
        path = Path(json_path)
        if not path.is_file() or self.stats()["total"] > 0:
            return 0
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return 0
        records = payload.get("tasks", []) if isinstance(payload, dict) else payload
        histories = payload.get("histories", {}) if isinstance(payload, dict) else {}
        imported = 0
        for raw in records if isinstance(records, list) else []:
            if not isinstance(raw, dict) or not raw.get("id"):
                continue
            task = self.from_background_record(raw, histories.get(str(raw.get("id", "")), []))
            self.upsert(task)
            imported += 1
        return imported

    @staticmethod
    def from_background_record(raw: dict[str, Any], events: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        state = str(raw.get("state") or "queued")
        if state == "running":
            state = "queued"
        return {
            "task_id": str(raw["id"]),
            "type": "agent_task",
            "payload": {
                "session_id": raw.get("session_id", "default"),
                "title": raw.get("title", "后台任务"),
                "prompt": raw.get("prompt", ""),
                "depth": raw.get("depth", 0),
            },
            "status": state,
            "attempts": int(raw.get("attempts", 0)),
            "max_attempts": max(1, int(raw.get("max_retries", 1)) + 1),
            "checkpoint": raw.get("checkpoint_id"),
            "result": raw.get("result"),
            "error": raw.get("error"),
            "priority": int(raw.get("priority", 0)),
            "depends_on": [str(dep) for dep in raw.get("depends_on", []) if dep],
            "progress": raw.get("progress"),
            "current_step": raw.get("current_step"),
            "created_at": float(raw.get("created_at", time.time())),
            "updated_at": float(raw.get("updated_at", time.time())),
            "finished_at": raw.get("finished_at"),
            "events": events or [],
            "meta": {"event_seq": int(raw.get("event_seq", 0))},
        }

    @staticmethod
    def _row(row: sqlite3.Row | None) -> dict[str, Any]:
        if row is None:
            return {}
        record = dict(row)
        for key in ("payload", "depends_on", "events", "meta"):
            if key in record and isinstance(record[key], str):
                try:
                    record[key] = json.loads(record[key])
                except ValueError:
                    record[key] = {} if key in ("payload", "meta") else []
        return record
