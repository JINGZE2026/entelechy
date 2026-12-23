"""SQLite-backed execution RunStore (v2 M1/W02).

Owns the authoritative execution state in ``entelechy.db``:

- ``agent_runs``          run status, policy/budget snapshots, lease/fence
- ``run_messages``        canonical transcript for new runs
- ``tool_invocations``    per-tool-call state, fingerprint and side effects
- ``approvals``           request fingerprint + one-shot decisions
- ``run_events``          append-only committed events, atomic with state writes

All writes for one database file are serialized through a process-wide
``RLock``; each state transition + its event commit in a single SQLite
transaction.  WAL + busy_timeout permit concurrent readers.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

TERMINAL_RUN_STATES = {"succeeded", "failed", "cancelled"}
TERMINAL_TOOL_STATES = {"succeeded", "failed", "denied", "cancelled", "unknown"}

RUN_TRANSITIONS: dict[str, set[str]] = {
    "queued": {"running", "paused", "cancelled", "failed"},
    "running": {"succeeded", "failed", "waiting_approval", "paused", "cancelling", "budget_exceeded"},
    "waiting_approval": {"running", "cancelled", "failed"},
    "paused": {"queued", "cancelled"},
    "cancelling": {"cancelled", "failed"},
    "budget_exceeded": {"running", "queued", "failed", "cancelled"},
    "succeeded": set(),
    "failed": set(),
    "cancelled": set(),
}

TOOL_TRANSITIONS: dict[str, set[str]] = {
    "proposed": {"ready", "waiting_approval", "cancelled"},
    "ready": {"executing", "waiting_approval", "cancelled"},
    "waiting_approval": {"ready", "denied", "cancelled"},
    "executing": {"succeeded", "failed", "unknown"},
    "unknown": {"ready", "failed", "succeeded"},
    "succeeded": set(),
    "failed": set(),
    "denied": set(),
    "cancelled": set(),
}

APPROVAL_DECISIONS = {"allowed_once", "denied", "expired", "unavailable"}

_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


class RunStoreError(Exception):
    """Base error for RunStore operations."""


class RunNotFoundError(RunStoreError, KeyError):
    """Raised when a run, invocation or approval does not exist."""


class RunConflictError(RunStoreError):
    """Raised when a CAS/fence/state-transition precondition fails."""


class ApprovalConflictError(RunConflictError):
    """Raised when an approval was already decided or consumed."""


def db_write_lock(db_path: str | Path) -> threading.RLock:
    """Return the shared single-writer lock for ``db_path``."""
    key = str(Path(db_path).expanduser().resolve())
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _LOCKS[key] = lock
        return lock


def params_fingerprint(
    tool_name: str,
    arguments: dict[str, Any] | None,
    *,
    workspace: str = "",
    policy_revision: int = 1,
    tool_version: str = "1",
) -> str:
    """Stable fingerprint for a proposed tool invocation / approval."""
    payload = {
        "tool_name": tool_name,
        "arguments": arguments or {},
        "workspace": workspace,
        "policy_revision": int(policy_revision),
        "tool_version": str(tool_version),
    }
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def ensure_run_schema(conn: sqlite3.Connection) -> None:
    """Create RunStore tables on an existing connection (idempotent)."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS agent_runs (
            run_id TEXT PRIMARY KEY,
            task_id TEXT,
            session_id TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'task',
            status TEXT NOT NULL DEFAULT 'queued',
            engine_version TEXT NOT NULL DEFAULT 'v2',
            state_version INTEGER NOT NULL DEFAULT 0,
            spec TEXT NOT NULL DEFAULT '{}',
            policy_revision INTEGER NOT NULL DEFAULT 1,
            policy TEXT NOT NULL DEFAULT '{}',
            budget TEXT NOT NULL DEFAULT '{}',
            cancel_requested INTEGER NOT NULL DEFAULT 0,
            pause_requested INTEGER NOT NULL DEFAULT 0,
            lease_owner TEXT,
            lease_expires_at REAL,
            fence_token INTEGER NOT NULL DEFAULT 0,
            result TEXT,
            termination_reason TEXT,
            error TEXT,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            started_at REAL,
            finished_at REAL
        );
        CREATE INDEX IF NOT EXISTS idx_agent_runs_session
            ON agent_runs(session_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_agent_runs_status
            ON agent_runs(status, updated_at);
        CREATE INDEX IF NOT EXISTS idx_agent_runs_task
            ON agent_runs(task_id);

        CREATE TABLE IF NOT EXISTS run_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL,
            session_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            tool_call_id TEXT,
            invocation_id TEXT,
            message_id TEXT,
            tool_calls TEXT,
            created_at TEXT NOT NULL,
            UNIQUE(run_id, seq)
        );
        CREATE INDEX IF NOT EXISTS idx_run_messages_session
            ON run_messages(session_id, id);
        CREATE INDEX IF NOT EXISTS idx_run_messages_run
            ON run_messages(run_id, seq);

        CREATE TABLE IF NOT EXISTS tool_invocations (
            invocation_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            provider_call_id TEXT,
            iteration INTEGER NOT NULL DEFAULT 0,
            ordinal INTEGER NOT NULL DEFAULT 0,
            tool_name TEXT NOT NULL,
            tool_version TEXT NOT NULL DEFAULT '1',
            arguments TEXT NOT NULL DEFAULT '{}',
            params_fingerprint TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'proposed',
            side_effect_class TEXT NOT NULL DEFAULT 'unknown',
            idempotency_support INTEGER NOT NULL DEFAULT 0,
            attempts INTEGER NOT NULL DEFAULT 0,
            state_version INTEGER NOT NULL DEFAULT 0,
            approval_id TEXT,
            result_ref TEXT,
            result_preview TEXT,
            error TEXT,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            started_at REAL,
            finished_at REAL
        );
        CREATE INDEX IF NOT EXISTS idx_tool_invocations_run
            ON tool_invocations(run_id, iteration, ordinal);

        CREATE TABLE IF NOT EXISTS approvals (
            request_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            invocation_id TEXT NOT NULL,
            tool_name TEXT NOT NULL,
            params_fingerprint TEXT NOT NULL DEFAULT '',
            workspace TEXT NOT NULL DEFAULT '',
            policy_revision INTEGER NOT NULL DEFAULT 1,
            decision TEXT,
            scope TEXT NOT NULL DEFAULT 'once',
            authorizer TEXT,
            expires_at REAL,
            consumed_at REAL,
            created_at REAL NOT NULL,
            decided_at REAL
        );
        CREATE INDEX IF NOT EXISTS idx_approvals_invocation
            ON approvals(invocation_id);

        CREATE TABLE IF NOT EXISTS run_events (
            run_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            event_id TEXT NOT NULL UNIQUE,
            type TEXT NOT NULL,
            schema_version INTEGER NOT NULL DEFAULT 1,
            payload TEXT NOT NULL DEFAULT '{}',
            created_at REAL NOT NULL,
            PRIMARY KEY (run_id, seq)
        );
        CREATE INDEX IF NOT EXISTS idx_run_events_run
            ON run_events(run_id, seq);

        CREATE TABLE IF NOT EXISTS run_store_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        INSERT OR IGNORE INTO run_store_meta(key, value)
            VALUES ('schema_version', '1');
        """
    )
    # W04 migration: persist assistant tool_calls for canonical resume.
    try:
        conn.execute("ALTER TABLE run_messages ADD COLUMN tool_calls TEXT")
    except sqlite3.OperationalError:
        pass
    # W08 migrations: pause flag and tool idempotency metadata.
    for ddl in (
        "ALTER TABLE agent_runs ADD COLUMN pause_requested INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE tool_invocations ADD COLUMN idempotency_support INTEGER NOT NULL DEFAULT 0",
    ):
        try:
            conn.execute(ddl)
        except sqlite3.OperationalError:
            pass
    conn.execute(
        "INSERT OR REPLACE INTO run_store_meta(key, value) VALUES ('schema_version', '3')"
    )


class RunStore:
    """Authoritative SQLite execution store (extends ``entelechy.db``)."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path).expanduser()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = db_write_lock(self.db_path)
        self._ensure_schema()

    # ------------------------------------------------------------------
    # connection / transaction
    # ------------------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=15000")
        return conn

    def _ensure_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                ensure_run_schema(conn)
            finally:
                conn.close()

    @contextmanager
    def _tx(self):
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                yield conn
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # decoding helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _json(value: Any, default: Any) -> Any:
        if value is None:
            return default
        if isinstance(value, (dict, list, int, float, bool)):
            return value
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _dumps(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, default=str)

    @classmethod
    def _decode_run(cls, row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        data = dict(row)
        for key in ("spec", "policy", "budget"):
            data[key] = cls._json(data.get(key), {})
        if data.get("result") is not None:
            data["result"] = cls._json(data["result"], data["result"])
        data["cancel_requested"] = bool(data.get("cancel_requested"))
        return data

    @classmethod
    def _decode_tool(cls, row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        data = dict(row)
        data["arguments"] = cls._json(data.get("arguments"), {})
        if data.get("result_preview") is not None:
            data["result_preview"] = cls._json(data["result_preview"], data["result_preview"])
        return data

    @classmethod
    def _decode_approval(cls, row: sqlite3.Row | None) -> dict[str, Any] | None:
        return dict(row) if row is not None else None

    @classmethod
    def _decode_event(cls, row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        data = dict(row)
        data["payload"] = cls._json(data.get("payload"), {})
        return data

    @classmethod
    def _decode_message(cls, row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        data = dict(row)
        if data.get("tool_calls") is not None:
            data["tool_calls"] = cls._json(data["tool_calls"], [])
        return data

    def _insert_message(
        self,
        conn: sqlite3.Connection,
        *,
        run_id: str,
        session_id: str,
        role: str,
        content: str,
        tool_call_id: str | None = None,
        invocation_id: str | None = None,
        message_id: str | None = None,
        tool_calls: list[dict[str, Any]] | None = None,
        created_at: str | None = None,
    ) -> int:
        from entelechy.core.session_events import message_event_payload
        from entelechy.security.redaction import redact_text, redact_value

        ts = created_at or datetime.now().astimezone().isoformat()
        content = redact_text(content or "")
        safe_tool_calls = redact_value(tool_calls) if tool_calls else None
        seq_row = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) FROM run_messages WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        seq = int(seq_row[0]) + 1
        cur = conn.execute(
            """
            INSERT INTO run_messages (
                run_id, session_id, seq, role, content,
                tool_call_id, invocation_id, message_id, tool_calls, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                session_id,
                seq,
                role,
                content,
                tool_call_id,
                invocation_id,
                message_id,
                json.dumps(safe_tool_calls, ensure_ascii=False, default=str) if safe_tool_calls else None,
                ts,
            ),
        )
        # P0-2: message events are the single source of truth; run_messages is a
        # projection rebuilt from these events (rewind / fork replay them).
        self._append_event(
            conn,
            run_id,
            "message.appended",
            message_event_payload(
                message_id=message_id,
                role=role,
                content=content,
                tool_call_id=tool_call_id,
                invocation_id=invocation_id,
                tool_calls=safe_tool_calls,
                created_at=ts,
            ),
        )
        return int(cur.lastrowid)

    @staticmethod
    def _sync_session(conn: sqlite3.Connection, session_id: str, content: str, ts: str) -> None:
        sec = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='sessions'"
        ).fetchone()
        if sec is None:
            return
        conn.execute(
            "INSERT OR IGNORE INTO sessions (id, title, created_at, updated_at, message_count, project, folder) "
            "VALUES (?, ?, ?, ?, 0, 'default', '')",
            (session_id, (content or f"Session {session_id}")[:30], ts, ts),
        )
        conn.execute(
            "UPDATE sessions SET updated_at = ?, message_count = "
            "(SELECT COUNT(*) FROM session_messages WHERE session_id = ?) + "
            "(SELECT COUNT(*) FROM run_messages WHERE session_id = ?) WHERE id = ?",
            (ts, session_id, session_id, session_id),
        )

    @staticmethod
    def _append_event(
        conn: sqlite3.Connection,
        run_id: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> int:
        row = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) FROM run_events WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        from entelechy.security.redaction import redact_value

        seq = int(row[0]) + 1
        safe_payload = redact_value(payload or {})
        conn.execute(
            "INSERT INTO run_events (run_id, seq, event_id, type, schema_version, payload, created_at) "
            "VALUES (?, ?, ?, ?, 1, ?, ?)",
            (
                run_id,
                seq,
                f"evt_{uuid.uuid4().hex}",
                event_type,
                json.dumps(safe_payload, ensure_ascii=False, default=str),
                time.time(),
            ),
        )
        return seq

    # ------------------------------------------------------------------
    # runs
    # ------------------------------------------------------------------
    def create_run(
        self,
        *,
        session_id: str,
        task_id: str | None = None,
        kind: str = "task",
        spec: dict[str, Any] | None = None,
        policy: dict[str, Any] | None = None,
        budget: dict[str, Any] | None = None,
        run_id: str | None = None,
        engine_version: str = "v2",
        status: str = "queued",
    ) -> dict[str, Any]:
        """Create a run and its ``run.created`` event atomically."""
        if not session_id:
            raise ValueError("session_id is required")
        if status not in RUN_TRANSITIONS:
            raise ValueError(f"unknown run status: {status}")
        run_id = run_id or "run_" + uuid.uuid4().hex[:16]
        now = time.time()
        from entelechy.security.redaction import redact_value

        spec = redact_value(spec) if spec is not None else {}
        policy = redact_value(policy) if policy is not None else {}
        budget = redact_value(budget) if budget is not None else {}
        with self._tx() as conn:
            existing = conn.execute(
                "SELECT run_id FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if existing is not None:
                raise RunConflictError(f"run already exists: {run_id}")
            conn.execute(
                """
                INSERT INTO agent_runs (
                    run_id, task_id, session_id, kind, status, engine_version,
                    state_version, spec, policy_revision, policy, budget,
                    cancel_requested, fence_token, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 0, ?, 1, ?, ?, 0, 0, ?, ?)
                """,
                (
                    run_id,
                    task_id,
                    session_id,
                    kind,
                    status,
                    engine_version,
                    self._dumps(spec or {}),
                    self._dumps(policy or {}),
                    self._dumps(budget or {}),
                    now,
                    now,
                ),
            )
            self._append_event(
                conn,
                run_id,
                "run.created",
                {"status": status, "session_id": session_id, "task_id": task_id, "kind": kind},
            )
            row = conn.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
        return self._decode_run(row)  # type: ignore[return-value]

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
        return self._decode_run(row)

    def get_run_by_task(self, task_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM agent_runs WHERE task_id = ? ORDER BY created_at DESC LIMIT 1",
                (task_id,),
            ).fetchone()
        return self._decode_run(row)

    def list_runs(
        self,
        *,
        session_id: str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM agent_runs"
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
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(max(1, int(limit)))
        with self._connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [self._decode_run(row) for row in rows if row is not None]  # type: ignore[misc]

    def link_task(self, run_id: str, task_id: str) -> dict[str, Any]:
        with self._tx() as conn:
            row = conn.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if row is None:
                raise RunNotFoundError(run_id)
            conn.execute(
                "UPDATE agent_runs SET task_id = ?, updated_at = ? WHERE run_id = ?",
                (task_id, time.time(), run_id),
            )
            self._append_event(conn, run_id, "run.task_linked", {"task_id": task_id})
            row = conn.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
        return self._decode_run(row)  # type: ignore[return-value]

    def transition_run(
        self,
        run_id: str,
        new_status: str,
        *,
        expected_state_version: int | None = None,
        fence_token: int | None = None,
        fields: dict[str, Any] | None = None,
        event_type: str | None = None,
        event_payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Validate and apply a run transition + event in one transaction."""
        allowed_fields = {
            "result": True,
            "error": False,
            "termination_reason": False,
            "policy_revision": False,
            "policy": True,
            "budget": True,
            "cancel_requested": False,
            "lease_owner": False,
            "lease_expires_at": False,
            "started_at": False,
            "finished_at": False,
        }
        now = time.time()
        with self._tx() as conn:
            row = conn.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if row is None:
                raise RunNotFoundError(run_id)
            current = row["status"]
            if expected_state_version is not None and int(row["state_version"]) != int(expected_state_version):
                raise RunConflictError(
                    f"state_version mismatch for {run_id}: expected {expected_state_version}, got {row['state_version']}"
                )
            if fence_token is not None and int(row["fence_token"]) != int(fence_token):
                raise RunConflictError(
                    f"stale fence_token for {run_id}: expected {fence_token}, got {row['fence_token']}"
                )
            if new_status not in RUN_TRANSITIONS.get(current, set()):
                raise RunConflictError(f"invalid run transition {current} -> {new_status}")

            sets = ["status = ?", "state_version = state_version + 1", "updated_at = ?"]
            values: list[Any] = [new_status, now]
            for key, value in (fields or {}).items():
                if key not in allowed_fields:
                    continue
                if allowed_fields[key] and value is not None:
                    value = self._dumps(value)
                sets.append(f"{key} = ?")
                values.append(value)
            if new_status in TERMINAL_RUN_STATES and not (fields or {}).get("finished_at"):
                sets.append("finished_at = ?")
                values.append(now)
            values.append(run_id)
            conn.execute(
                f"UPDATE agent_runs SET {', '.join(sets)} WHERE run_id = ?",
                tuple(values),
            )
            payload = {"from": current, "to": new_status}
            if event_payload:
                payload.update(event_payload)
            self._append_event(conn, run_id, event_type or f"run.{new_status}", payload)
            updated = conn.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
        return self._decode_run(updated)  # type: ignore[return-value]

    def finish_run(
        self,
        run_id: str,
        *,
        status: str,
        result: Any = None,
        error: str | None = None,
        termination_reason: str | None = None,
        fence_token: int | None = None,
        expected_state_version: int | None = None,
        assistant_message: dict[str, Any] | None = None,
        extra_events: list[dict[str, Any]] | None = None,
        event_payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Atomically commit a terminal run status + final assistant message."""
        if status not in TERMINAL_RUN_STATES:
            raise ValueError(f"finish_run status must be terminal, got {status}")
        from entelechy.security.redaction import redact_text, redact_value

        result = redact_value(result) if result is not None else None
        error = redact_text(error) if error is not None else None
        now = time.time()
        ts = datetime.now().astimezone().isoformat()
        with self._tx() as conn:
            row = conn.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if row is None:
                raise RunNotFoundError(run_id)
            current = row["status"]
            if status not in RUN_TRANSITIONS.get(current, set()):
                raise RunConflictError(f"invalid run transition {current} -> {status}")
            if fence_token is not None and int(row["fence_token"]) != int(fence_token):
                raise RunConflictError(f"stale fence_token for {run_id}")
            if expected_state_version is not None and int(row["state_version"]) != int(expected_state_version):
                raise RunConflictError("state_version mismatch")

            final_message = None
            if assistant_message is not None:
                content = str(assistant_message.get("content", ""))
                msg_id = self._insert_message(
                    conn,
                    run_id=run_id,
                    session_id=row["session_id"],
                    role="assistant",
                    content=content,
                    message_id=assistant_message.get("message_id") or f"msg_{uuid.uuid4().hex[:16]}",
                    tool_calls=assistant_message.get("tool_calls"),
                    created_at=ts,
                )
                self._sync_session(conn, row["session_id"], content, ts)
                final_message = conn.execute(
                    "SELECT * FROM run_messages WHERE id = ?", (msg_id,)
                ).fetchone()

            for ev in extra_events or []:
                self._append_event(conn, run_id, str(ev.get("type") or "run.event"), ev.get("payload") or {})

            conn.execute(
                """
                UPDATE agent_runs SET status = ?, state_version = state_version + 1,
                    updated_at = ?, finished_at = ?, result = ?, error = ?,
                    termination_reason = ?
                WHERE run_id = ?
                """,
                (
                    status,
                    now,
                    now,
                    self._dumps(result) if result is not None else None,
                    error,
                    termination_reason or error,
                    run_id,
                ),
            )
            payload = {"from": current, "to": status}
            if event_payload:
                payload.update(event_payload)
            self._append_event(conn, run_id, f"run.{status}", payload)
            updated = conn.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
        decoded = self._decode_run(updated)  # type: ignore[assignment]
        decoded["final_message"] = self._decode_message(final_message)  # type: ignore[index]
        return decoded  # type: ignore[return-value]

    def claim_run(
        self,
        run_id: str,
        worker_id: str,
        *,
        lease_seconds: float = 30.0,
        expected_state_version: int | None = None,
    ) -> dict[str, Any] | None:
        """Atomically claim a queued run, incrementing fence_token."""
        now = time.time()
        with self._tx() as conn:
            row = conn.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if row is None:
                raise RunNotFoundError(run_id)
            if row["status"] != "queued":
                return None
            if expected_state_version is not None and int(row["state_version"]) != int(expected_state_version):
                raise RunConflictError("state_version mismatch")
            new_state = int(row["state_version"]) + 1
            new_fence = int(row["fence_token"]) + 1
            conn.execute(
                """
                UPDATE agent_runs SET status = 'running', state_version = ?,
                    fence_token = ?, lease_owner = ?, lease_expires_at = ?,
                    started_at = COALESCE(started_at, ?), updated_at = ?
                WHERE run_id = ? AND status = 'queued' AND state_version = ?
                """,
                (
                    new_state,
                    new_fence,
                    worker_id,
                    now + lease_seconds,
                    now,
                    now,
                    run_id,
                    int(row["state_version"]),
                ),
            )
            self._append_event(
                conn,
                run_id,
                "run.claimed",
                {"worker_id": worker_id, "fence_token": new_fence, "lease_expires_at": now + lease_seconds},
            )
            updated = conn.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
        return self._decode_run(updated)

    def acquire_run_lease(
        self,
        run_id: str,
        worker_id: str,
        *,
        lease_seconds: float = 30.0,
        expected_state_version: int | None = None,
    ) -> dict[str, Any] | None:
        """Acquire a lease for a running/unleased run and fence older workers."""
        now = time.time()
        with self._tx() as conn:
            row = conn.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if row is None:
                raise RunNotFoundError(run_id)
            if row["status"] != "running":
                return None
            if expected_state_version is not None and int(row["state_version"]) != int(expected_state_version):
                raise RunConflictError("state_version mismatch")
            owner = row["lease_owner"]
            expires = row["lease_expires_at"]
            if owner and owner != worker_id and expires is not None and float(expires) >= now:
                return None
            new_fence = int(row["fence_token"]) + 1
            conn.execute(
                "UPDATE agent_runs SET fence_token = ?, lease_owner = ?, lease_expires_at = ?, "
                "state_version = state_version + 1, updated_at = ? WHERE run_id = ?",
                (new_fence, worker_id, now + lease_seconds, now, run_id),
            )
            self._append_event(
                conn, run_id, "run.lease_acquired",
                {"worker_id": worker_id, "fence_token": new_fence, "lease_expires_at": now + lease_seconds},
            )
            updated = conn.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
        return self._decode_run(updated)  # type: ignore[return-value]

    def heartbeat_run(
        self,
        run_id: str,
        worker_id: str,
        fence_token: int,
        *,
        lease_seconds: float = 30.0,
    ) -> bool:
        now = time.time()
        with self._tx() as conn:
            cur = conn.execute(
                """
                UPDATE agent_runs SET lease_expires_at = ?, updated_at = ?
                WHERE run_id = ? AND status = 'running'
                  AND lease_owner = ? AND fence_token = ?
                """,
                (now + lease_seconds, now, run_id, worker_id, int(fence_token)),
            )
            return cur.rowcount > 0

    def cancel_run(self, run_id: str, reason: str = "user_cancelled") -> dict[str, Any]:
        """Persist cancellation, stop pending side effects, and cancel when idle."""
        now = time.time()
        with self._tx() as conn:
            row = conn.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if row is None:
                raise RunNotFoundError(run_id)
            current = row["status"]
            if current in TERMINAL_RUN_STATES:
                return self._decode_run(row)  # type: ignore[return-value]

            # No new side effects may start: cancel all non-executing pending tools.
            pending = conn.execute(
                "SELECT * FROM tool_invocations WHERE run_id = ? "
                "AND status IN ('proposed', 'ready', 'waiting_approval')",
                (run_id,),
            ).fetchall()
            for inv in pending:
                conn.execute(
                    "UPDATE tool_invocations SET status = 'cancelled', error = ?, "
                    "state_version = state_version + 1, updated_at = ?, finished_at = ? "
                    "WHERE invocation_id = ?",
                    (reason, now, now, inv["invocation_id"]),
                )
                self._append_event(
                    conn, run_id, "tool.cancelled",
                    {
                        "invocation_id": inv["invocation_id"],
                        "tool_name": inv["tool_name"],
                        "from": inv["status"],
                        "to": "cancelled",
                        "reason": reason,
                    },
                )
            pending_approvals = conn.execute(
                "SELECT request_id FROM approvals WHERE run_id = ? AND decision IS NULL",
                (run_id,),
            ).fetchall()
            if pending_approvals:
                conn.execute(
                    "UPDATE approvals SET decision = 'unavailable', authorizer = 'system', "
                    "decided_at = ? WHERE run_id = ? AND decision IS NULL",
                    (now, run_id),
                )
                self._append_event(
                    conn, run_id, "approval.decided",
                    {"decision": "unavailable", "authorizer": "system", "reason": reason},
                )

            if current == "running":
                conn.execute(
                    "UPDATE agent_runs SET cancel_requested = 1, status = 'cancelling', "
                    "state_version = state_version + 1, updated_at = ? WHERE run_id = ?",
                    (now, run_id),
                )
                self._append_event(conn, run_id, "run.cancel_requested", {"reason": reason})
            else:
                conn.execute(
                    "UPDATE agent_runs SET cancel_requested = 1, status = 'cancelled', "
                    "pause_requested = 0, state_version = state_version + 1, "
                    "termination_reason = ?, lease_owner = NULL, lease_expires_at = NULL, "
                    "finished_at = ?, updated_at = ? WHERE run_id = ?",
                    (reason, now, now, run_id),
                )
                self._append_event(
                    conn, run_id, "run.cancelled", {"from": current, "to": "cancelled", "reason": reason}
                )
            updated = conn.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
        return self._decode_run(updated)  # type: ignore[return-value]

    def request_pause(self, run_id: str, reason: str = "user_pause") -> dict[str, Any]:
        """Persist a pause request; runner pauses at the next safe commit point."""
        now = time.time()
        with self._tx() as conn:
            row = conn.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if row is None:
                raise RunNotFoundError(run_id)
            current = row["status"]
            if current in TERMINAL_RUN_STATES or current in {"paused", "cancelling"}:
                return self._decode_run(row)  # type: ignore[return-value]
            if current == "queued":
                conn.execute(
                    "UPDATE agent_runs SET status = 'paused', pause_requested = 0, "
                    "state_version = state_version + 1, updated_at = ? WHERE run_id = ?",
                    (now, run_id),
                )
                self._append_event(
                    conn, run_id, "run.paused",
                    {"from": current, "to": "paused", "reason": reason},
                )
            elif not int(row["pause_requested"] or 0):
                conn.execute(
                    "UPDATE agent_runs SET pause_requested = 1, state_version = state_version + 1, "
                    "updated_at = ? WHERE run_id = ?",
                    (now, run_id),
                )
                self._append_event(conn, run_id, "run.pause_requested", {"reason": reason})
            updated = conn.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
        return self._decode_run(updated)  # type: ignore[return-value]

    def pause_run(
        self,
        run_id: str,
        *,
        fence_token: int | None = None,
        worker_id: str | None = None,
        reason: str = "user_pause",
    ) -> dict[str, Any]:
        """Apply a pending pause at a safe commit point (running -> paused)."""
        now = time.time()
        with self._tx() as conn:
            row = conn.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if row is None:
                raise RunNotFoundError(run_id)
            current = row["status"]
            if current == "paused":
                return self._decode_run(row)  # type: ignore[return-value]
            if current not in {"running", "queued"}:
                raise RunConflictError(f"cannot pause run {run_id} in status {current}")
            if fence_token is not None and int(row["fence_token"]) != int(fence_token):
                raise RunConflictError(f"stale fence_token while pausing {run_id}")
            if worker_id is not None and row["lease_owner"] and row["lease_owner"] != worker_id:
                raise RunConflictError(f"stale worker while pausing {run_id}")
            conn.execute(
                "UPDATE agent_runs SET status = 'paused', pause_requested = 0, "
                "lease_owner = NULL, lease_expires_at = NULL, state_version = state_version + 1, "
                "updated_at = ? WHERE run_id = ?",
                (now, run_id),
            )
            self._append_event(
                conn, run_id, "run.paused",
                {"from": current, "to": "paused", "reason": reason},
            )
            updated = conn.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
        return self._decode_run(updated)  # type: ignore[return-value]

    def resume_run(self, run_id: str) -> dict[str, Any]:
        """Resume a paused / budget-exceeded run, preserving the same Run/event seq."""
        now = time.time()
        with self._tx() as conn:
            row = conn.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if row is None:
                raise RunNotFoundError(run_id)
            current = row["status"]
            if current == "queued":
                return self._decode_run(row)  # type: ignore[return-value]
            if current not in {"paused", "budget_exceeded"}:
                raise RunConflictError(f"cannot resume run {run_id} in status {current}")
            conn.execute(
                "UPDATE agent_runs SET status = 'queued', pause_requested = 0, "
                "lease_owner = NULL, lease_expires_at = NULL, state_version = state_version + 1, "
                "updated_at = ? WHERE run_id = ?",
                (now, run_id),
            )
            self._append_event(
                conn, run_id, "run.resumed",
                {"from": current, "to": "queued"},
            )
            updated = conn.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
        return self._decode_run(updated)  # type: ignore[return-value]

    def recover_interrupted_runs(self, *, now: float | None = None) -> list[str]:
        """Recover expired workers: idempotent tools retry, non-idempotent -> unknown.

        Waiting-approval and paused runs are left untouched so approval waits and
        explicit pauses survive restarts.
        """
        now = now if now is not None else time.time()
        ts = datetime.now().astimezone().isoformat()
        recovered: list[str] = []

        def _settle_executing(conn: sqlite3.Connection, run_row: sqlite3.Row, *, on_cancel: bool) -> None:
            run_id = run_row["run_id"]
            session_id = run_row["session_id"]
            executing = conn.execute(
                "SELECT * FROM tool_invocations WHERE run_id = ? AND status = 'executing'",
                (run_id,),
            ).fetchall()
            for inv in executing:
                inv_id = inv["invocation_id"]
                if int(inv["idempotency_support"] or 0):
                    target = "cancelled" if on_cancel else "ready"
                    error = "cancelled" if on_cancel else None
                    conn.execute(
                        "UPDATE tool_invocations SET status = ?, error = ?, finished_at = ?, "
                        "state_version = state_version + 1, updated_at = ? WHERE invocation_id = ?",
                        (target, error, now if on_cancel else None, now, inv_id),
                    )
                    self._append_event(
                        conn, run_id, f"tool.{'cancelled' if on_cancel else 'recovered_ready'}",
                        {
                            "invocation_id": inv_id,
                            "tool_name": inv["tool_name"],
                            "from": "executing",
                            "to": target,
                        },
                    )
                    continue
                error = "unknown_after_cancel" if on_cancel else "unknown_after_worker_crash"
                content = "unknown: tool execution result requires manual verification"
                conn.execute(
                    "UPDATE tool_invocations SET status = 'unknown', error = ?, finished_at = ?, "
                    "state_version = state_version + 1, updated_at = ? WHERE invocation_id = ?",
                    (error, now, now, inv_id),
                )
                message_id = f"msg_{uuid.uuid4().hex[:16]}"
                self._insert_message(
                    conn,
                    run_id=run_id,
                    session_id=session_id,
                    role="tool",
                    content=content,
                    tool_call_id=inv["provider_call_id"] or inv_id,
                    invocation_id=inv_id,
                    message_id=message_id,
                    created_at=ts,
                )
                self._sync_session(conn, session_id, content, ts)
                self._append_event(
                    conn, run_id, "tool.unknown",
                    {
                        "invocation_id": inv_id,
                        "tool_name": inv["tool_name"],
                        "from": "executing",
                        "to": "unknown",
                        "reason": error,
                        "message_id": message_id,
                    },
                )

        with self._tx() as conn:
            rows = conn.execute(
                """
                SELECT * FROM agent_runs
                WHERE status = 'running'
                  AND (lease_expires_at IS NULL OR lease_expires_at < ?)
                """,
                (now,),
            ).fetchall()
            for row in rows:
                run_id = row["run_id"]
                old_fence = int(row["fence_token"])
                _settle_executing(conn, row, on_cancel=False)
                conn.execute(
                    """
                    UPDATE agent_runs SET status = 'queued', lease_owner = NULL,
                        lease_expires_at = NULL, fence_token = fence_token + 1,
                        state_version = state_version + 1, updated_at = ?
                    WHERE run_id = ? AND status = 'running' AND fence_token = ?
                    """,
                    (now, run_id, old_fence),
                )
                self._append_event(
                    conn,
                    run_id,
                    "run.recovered",
                    {"from": "running", "to": "queued", "stale_fence_token": old_fence, "new_fence_token": old_fence + 1},
                )
                recovered.append(run_id)

            cancelling = conn.execute(
                "SELECT * FROM agent_runs WHERE status = 'cancelling' AND cancel_requested = 1"
            ).fetchall()
            for row in cancelling:
                run_id = row["run_id"]
                pending = conn.execute(
                    "SELECT * FROM tool_invocations WHERE run_id = ? "
                    "AND status IN ('proposed', 'ready', 'waiting_approval')",
                    (run_id,),
                ).fetchall()
                for inv in pending:
                    conn.execute(
                        "UPDATE tool_invocations SET status = 'cancelled', error = 'cancelled', "
                        "finished_at = ?, state_version = state_version + 1, updated_at = ? "
                        "WHERE invocation_id = ?",
                        (now, now, inv["invocation_id"]),
                    )
                    self._append_event(
                        conn, run_id, "tool.cancelled",
                        {
                            "invocation_id": inv["invocation_id"],
                            "tool_name": inv["tool_name"],
                            "from": inv["status"],
                            "to": "cancelled",
                        },
                    )
                _settle_executing(conn, row, on_cancel=True)
                conn.execute(
                    "UPDATE approvals SET decision = 'unavailable', authorizer = 'system', "
                    "decided_at = ? WHERE run_id = ? AND decision IS NULL",
                    (now, run_id),
                )
                conn.execute(
                    "UPDATE agent_runs SET status = 'cancelled', state_version = state_version + 1, "
                    "termination_reason = COALESCE(termination_reason, 'user_cancelled'), "
                    "finished_at = COALESCE(finished_at, ?), updated_at = ? WHERE run_id = ?",
                    (now, now, run_id),
                )
                self._append_event(conn, run_id, "run.cancelled", {"from": "cancelling", "to": "cancelled"})
        return recovered

    def append_event(
        self,
        run_id: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
        *,
        expected_state_version: int | None = None,
    ) -> dict[str, Any]:
        with self._tx() as conn:
            row = conn.execute(
                "SELECT state_version FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if row is None:
                raise RunNotFoundError(run_id)
            if expected_state_version is not None and int(row["state_version"]) != int(expected_state_version):
                raise RunConflictError("state_version mismatch")
            seq = self._append_event(conn, run_id, event_type, payload)
            event = conn.execute(
                "SELECT * FROM run_events WHERE run_id = ? AND seq = ?",
                (run_id, seq),
            ).fetchone()
        return self._decode_event(event)  # type: ignore[return-value]

    def get_events(self, run_id: str, *, after_seq: int = 0, limit: int = 500) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM run_events WHERE run_id = ? AND seq > ? ORDER BY seq ASC LIMIT ?",
                (run_id, int(after_seq), max(1, int(limit))),
            ).fetchall()
        return [self._decode_event(row) for row in rows if row is not None]  # type: ignore[misc]

    def get_latest_seq(self, run_id: str) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(seq), 0) FROM run_events WHERE run_id = ?",
                (run_id,),
            ).fetchone()
        return int(row[0]) if row else 0

    # ------------------------------------------------------------------
    # canonical run transcript
    # ------------------------------------------------------------------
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
        tool_calls: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Append one canonical transcript message for a run.

        This is the only write path for new runs; it never writes the legacy
        ``session_messages`` table.
        """
        now_dt = datetime.now().astimezone().isoformat()
        with self._tx() as conn:
            run = conn.execute(
                "SELECT run_id FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if run is None:
                raise RunNotFoundError(run_id)
            msg_id = self._insert_message(
                conn,
                run_id=run_id,
                session_id=session_id,
                role=role,
                content=content,
                tool_call_id=tool_call_id,
                invocation_id=invocation_id,
                message_id=message_id,
                tool_calls=tool_calls,
                created_at=now_dt,
            )
            self._sync_session(conn, session_id, content, now_dt)
            msg = conn.execute(
                "SELECT * FROM run_messages WHERE id = ?", (msg_id,)
            ).fetchone()
        return self._decode_message(msg)  # type: ignore[return-value]

    def get_transcript(self, run_id: str, *, limit: int | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM run_messages WHERE run_id = ? ORDER BY seq ASC"
        params: list[Any] = [run_id]
        if limit is not None:
            sql += " LIMIT ?"
            params.append(max(1, int(limit)))
        with self._connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [self._decode_message(row) for row in rows if row is not None]  # type: ignore[misc]

    def list_session_run_messages(self, session_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM run_messages WHERE session_id = ? ORDER BY id ASC",
                (session_id,),
            ).fetchall()
        return [self._decode_message(row) for row in rows if row is not None]  # type: ignore[misc]

    # ------------------------------------------------------------------
    # P0-2 event-sourced messages: derive / rebuild / checkpoint / rewind / fork
    # ------------------------------------------------------------------
    def derive_messages(
        self, run_id: str, *, upto_seq: int | None = None
    ) -> list[dict[str, Any]]:
        """Rebuild the canonical message list from the event log.

        Falls back to the ``run_messages`` projection for legacy runs created
        before ``message.appended`` events existed.
        """
        from entelechy.core.session_events import derive_messages_from_events, has_message_events

        events = self.get_events(run_id, limit=1_000_000)
        if has_message_events(events):
            return derive_messages_from_events(events, upto_seq=upto_seq)
        rows = self.get_transcript(run_id)
        out: list[dict[str, Any]] = []
        for idx, row in enumerate(rows, start=1):
            out.append({
                "seq": idx,
                "message_id": row.get("message_id"),
                "role": row.get("role") or "user",
                "content": row.get("content") or "",
                "tool_call_id": row.get("tool_call_id"),
                "invocation_id": row.get("invocation_id"),
                "tool_calls": row.get("tool_calls") or [],
                "created_at": row.get("created_at") or "",
            })
        return out

    def _rebuild_messages_projection_conn(
        self, conn: sqlite3.Connection, run_id: str, session_id: str
    ) -> None:
        from entelechy.core.session_events import derive_messages_from_events, has_message_events

        event_rows = conn.execute(
            "SELECT * FROM run_events WHERE run_id = ? ORDER BY seq ASC", (run_id,)
        ).fetchall()
        events = [self._decode_event(r) for r in event_rows]
        events = [e for e in events if e is not None]
        if not has_message_events(events):
            return  # legacy run without message events: keep projection as-is
        messages = derive_messages_from_events(events)
        conn.execute("DELETE FROM run_messages WHERE run_id = ?", (run_id,))
        for idx, msg in enumerate(messages, start=1):
            tool_calls = msg.get("tool_calls") or None
            conn.execute(
                """
                INSERT INTO run_messages (
                    run_id, session_id, seq, role, content,
                    tool_call_id, invocation_id, message_id, tool_calls, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    session_id,
                    idx,
                    msg.get("role") or "user",
                    msg.get("content") or "",
                    msg.get("tool_call_id"),
                    msg.get("invocation_id"),
                    msg.get("message_id"),
                    json.dumps(tool_calls, ensure_ascii=False, default=str) if tool_calls else None,
                    msg.get("created_at") or datetime.now().astimezone().isoformat(),
                ),
            )

    def rebuild_messages_projection(self, run_id: str) -> list[dict[str, Any]]:
        """Materialize ``run_messages`` from the event log (projection rebuild)."""
        with self._tx() as conn:
            run = conn.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if run is None:
                raise RunNotFoundError(run_id)
            self._rebuild_messages_projection_conn(conn, run_id, run["session_id"])
            rows = conn.execute(
                "SELECT * FROM run_messages WHERE run_id = ? ORDER BY seq ASC", (run_id,)
            ).fetchall()
        return [self._decode_message(r) for r in rows if r is not None]  # type: ignore[misc]

    def checkpoint_run(self, run_id: str, label: str = "") -> dict[str, Any]:
        """Append a checkpoint marker event and return its address (event seq)."""
        now = time.time()
        with self._tx() as conn:
            run = conn.execute(
                "SELECT run_id FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if run is None:
                raise RunNotFoundError(run_id)
            count = conn.execute(
                "SELECT COUNT(*) FROM run_messages WHERE run_id = ?", (run_id,)
            ).fetchone()[0]
            seq = self._append_event(
                conn, run_id, "run.checkpoint",
                {"label": str(label or ""), "message_count": int(count), "created_at": now},
            )
        return {
            "checkpoint_id": f"cp_{run_id}_{seq}",
            "run_id": run_id,
            "seq": seq,
            "label": str(label or ""),
            "message_count": int(count),
            "created_at": now,
        }

    def list_checkpoints(self, run_id: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for event in self.get_events(run_id, limit=1_000_000):
            if event.get("type") != "run.checkpoint":
                continue
            payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
            out.append({
                "checkpoint_id": f"cp_{run_id}_{event['seq']}",
                "run_id": run_id,
                "seq": event["seq"],
                "label": payload.get("label") or "",
                "message_count": payload.get("message_count") or 0,
                "created_at": payload.get("created_at"),
            })
        return out

    def rewind_run(self, run_id: str, to_seq: int, *, reason: str = "") -> dict[str, Any]:
        """Event-sourced rewind: append ``run.rewound`` and rebuild projection.

        Events are never deleted; messages after ``to_seq`` disappear from the
        derived view (and from ``run_messages``), and new messages continue
        from the rewound boundary.
        """
        try:
            target = int(to_seq)
        except (TypeError, ValueError) as exc:
            raise ValueError("to_seq must be an integer event seq") from exc
        if target < 0:
            raise ValueError("to_seq must be >= 0")
        with self._tx() as conn:
            run = conn.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if run is None:
                raise RunNotFoundError(run_id)
            if run["status"] in {"running", "queued", "cancelling"}:
                raise RunConflictError(
                    f"cannot rewind active run {run_id} in status {run['status']}"
                )
            latest = int(
                conn.execute(
                    "SELECT COALESCE(MAX(seq), 0) FROM run_events WHERE run_id = ?", (run_id,)
                ).fetchone()[0]
            )
            target = min(target, latest)
            rewind_seq = self._append_event(
                conn, run_id, "run.rewound", {"to_seq": target, "reason": str(reason or "")}
            )
            self._rebuild_messages_projection_conn(conn, run_id, run["session_id"])
            rows = conn.execute(
                "SELECT * FROM run_messages WHERE run_id = ? ORDER BY seq ASC", (run_id,)
            ).fetchall()
        messages = [self._decode_message(r) for r in rows if r is not None]
        return {
            "run": self.get_run(run_id),
            "to_seq": target,
            "rewind_seq": rewind_seq,
            "messages": messages,
        }

    def fork_run(
        self,
        run_id: str,
        *,
        at_seq: int | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        """Create a new paused run that replays events up to ``at_seq``."""
        parent = self.get_run(run_id)
        if parent is None:
            raise RunNotFoundError(run_id)
        events = self.get_events(run_id, limit=1_000_000)
        if at_seq is not None:
            events = [e for e in events if int(e.get("seq") or 0) <= int(at_seq)]
        spec = dict(parent.get("spec") or {})
        spec.update({"forked_from": run_id, "forked_at_seq": at_seq})
        new_run = self.create_run(
            session_id=session_id or parent["session_id"],
            kind=parent.get("kind") or "native_agent",
            spec=spec,
            policy=parent.get("policy") or {},
            budget=parent.get("budget") or {},
            status="paused",
        )
        terminal_types = {
            "run.succeeded", "run.failed", "run.cancelled", "run.budget_exceeded",
            "run.finished", "run.paused", "run.rewound",
        }
        with self._tx() as conn:
            for event in events:
                etype = str(event.get("type") or "")
                if etype in {"run.created", *terminal_types}:
                    continue
                self._append_event(
                    conn, new_run["run_id"], etype, event.get("payload") or {}
                )
            self._append_event(
                conn,
                new_run["run_id"],
                "run.forked",
                {"parent_run_id": run_id, "forked_from_seq": at_seq},
            )
            self._rebuild_messages_projection_conn(conn, new_run["run_id"], new_run["session_id"])
            self._sync_session(
                conn, new_run["session_id"], "",
                datetime.now().astimezone().isoformat(),
            )
        return {
            "run": self.get_run(new_run["run_id"]),
            "messages": self.get_transcript(new_run["run_id"]),
            "parent_run_id": run_id,
            "forked_from_seq": at_seq,
        }

    def commit_assistant_batch(
        self,
        run_id: str,
        content: str,
        tool_calls: list[dict[str, Any]],
        *,
        iteration: int,
        message_id: str | None = None,
        fence_token: int | None = None,
        expected_state_version: int | None = None,
        model_info: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Atomically commit an assistant tool-call batch and its invocations."""
        now = time.time()
        ts = datetime.now().astimezone().isoformat()
        message_id = message_id or f"msg_{uuid.uuid4().hex[:16]}"
        with self._tx() as conn:
            run = conn.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if run is None:
                raise RunNotFoundError(run_id)
            if run["status"] != "running":
                raise RunConflictError(f"run {run_id} is {run['status']}, expected running")
            if fence_token is not None and int(run["fence_token"]) != int(fence_token):
                raise RunConflictError(f"stale fence_token for {run_id}")
            if expected_state_version is not None and int(run["state_version"]) != int(expected_state_version):
                raise RunConflictError("state_version mismatch")

            session_id = run["session_id"]
            msg_db_id = self._insert_message(
                conn,
                run_id=run_id,
                session_id=session_id,
                role="assistant",
                content=content or "",
                message_id=message_id,
                tool_calls=tool_calls,
                created_at=ts,
            )
            self._sync_session(conn, session_id, content or "", ts)
            self._append_event(
                conn,
                run_id,
                "model.response",
                {
                    "iteration": iteration,
                    "tool_call_count": len(tool_calls),
                    "message_id": message_id,
                    "model_info": model_info or {},
                },
            )
            self._append_event(
                conn,
                run_id,
                "message.assistant",
                {"message_id": message_id, "tool_call_count": len(tool_calls)},
            )

            invocations: list[dict[str, Any]] = []
            for idx, raw_tc in enumerate(tool_calls, start=1):
                tool_name = str(raw_tc.get("name") or raw_tc.get("tool") or "")
                if not tool_name:
                    raise ValueError("tool call is missing name")
                provider_call_id = raw_tc.get("id") or raw_tc.get("provider_call_id") or f"call_{iteration}_{idx}"
                raw_args = raw_tc.get("arguments", raw_tc.get("parsed_arguments", {}))
                if isinstance(raw_args, str):
                    try:
                        arguments = json.loads(raw_args) if raw_args.strip() else {}
                    except json.JSONDecodeError:
                        arguments = {"_raw": raw_args}
                elif isinstance(raw_args, dict):
                    arguments = raw_args
                else:
                    arguments = {"value": raw_args}
                from entelechy.security.redaction import redact_value

                arguments = redact_value(arguments)
                invocation_id = raw_tc.get("invocation_id") or f"{run_id}:{iteration}:{idx}"
                existing = conn.execute(
                    "SELECT invocation_id FROM tool_invocations WHERE invocation_id = ?",
                    (invocation_id,),
                ).fetchone()
                if existing is not None:
                    raise RunConflictError(f"invocation already exists: {invocation_id}")
                tool_version = str(raw_tc.get("tool_version", "1"))
                side_effect_class = str(raw_tc.get("side_effect_class", "unknown"))
                idempotency_support = 1 if raw_tc.get("idempotency_support") else 0
                fp = raw_tc.get("params_fingerprint") or params_fingerprint(
                    tool_name,
                    arguments,
                    workspace="",
                    policy_revision=int(run["policy_revision"]),
                    tool_version=tool_version,
                )
                conn.execute(
                    """
                    INSERT INTO tool_invocations (
                        invocation_id, run_id, provider_call_id, iteration, ordinal,
                        tool_name, tool_version, arguments, params_fingerprint,
                        status, side_effect_class, idempotency_support,
                        attempts, state_version, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'proposed', ?, ?, 0, 0, ?, ?)
                    """,
                    (
                        invocation_id,
                        run_id,
                        provider_call_id,
                        int(iteration),
                        idx,
                        tool_name,
                        tool_version,
                        self._dumps(arguments),
                        fp,
                        side_effect_class,
                        idempotency_support,
                        now,
                        now,
                    ),
                )
                self._append_event(
                    conn,
                    run_id,
                    "tool.proposed",
                    {
                        "invocation_id": invocation_id,
                        "provider_call_id": provider_call_id,
                        "tool_name": tool_name,
                        "arguments": arguments,
                        "iteration": iteration,
                    },
                )
                inv_row = conn.execute(
                    "SELECT * FROM tool_invocations WHERE invocation_id = ?", (invocation_id,)
                ).fetchone()
                invocations.append(self._decode_tool(inv_row))  # type: ignore[arg-type]

            conn.execute(
                "UPDATE agent_runs SET state_version = state_version + 1, updated_at = ? WHERE run_id = ?",
                (now, run_id),
            )
            msg_row = conn.execute(
                "SELECT * FROM run_messages WHERE id = ?", (msg_db_id,)
            ).fetchone()
            new_version = conn.execute(
                "SELECT state_version FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()[0]
        return {
            "message": self._decode_message(msg_row),
            "invocations": invocations,
            "state_version": int(new_version),
        }

    # ------------------------------------------------------------------
    # tool invocations
    # ------------------------------------------------------------------
    def create_tool_invocation(
        self,
        run_id: str,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        *,
        invocation_id: str | None = None,
        provider_call_id: str | None = None,
        iteration: int = 0,
        ordinal: int = 0,
        side_effect_class: str = "unknown",
        idempotency_support: bool = False,
        tool_version: str = "1",
        status: str = "proposed",
        workspace: str = "",
        policy_revision: int = 1,
    ) -> dict[str, Any]:
        if status not in TOOL_TRANSITIONS:
            raise ValueError(f"unknown tool status: {status}")
        invocation_id = invocation_id or f"{run_id}:{iteration}:{ordinal}:{uuid.uuid4().hex[:8]}"
        now = time.time()
        args = arguments or {}
        fp = params_fingerprint(
            tool_name,
            args,
            workspace=workspace,
            policy_revision=policy_revision,
            tool_version=tool_version,
        )
        with self._tx() as conn:
            run = conn.execute(
                "SELECT run_id FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if run is None:
                raise RunNotFoundError(run_id)
            existing = conn.execute(
                "SELECT invocation_id FROM tool_invocations WHERE invocation_id = ?",
                (invocation_id,),
            ).fetchone()
            if existing is not None:
                raise RunConflictError(f"invocation already exists: {invocation_id}")
            conn.execute(
                """
                INSERT INTO tool_invocations (
                    invocation_id, run_id, provider_call_id, iteration, ordinal,
                    tool_name, tool_version, arguments, params_fingerprint,
                    status, side_effect_class, idempotency_support,
                    attempts, state_version, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?)
                """,
                (
                    invocation_id,
                    run_id,
                    provider_call_id,
                    int(iteration),
                    int(ordinal),
                    tool_name,
                    str(tool_version),
                    self._dumps(args),
                    fp,
                    status,
                    side_effect_class,
                    1 if idempotency_support else 0,
                    now,
                    now,
                ),
            )
            self._append_event(
                conn,
                run_id,
                "tool.proposed",
                {"invocation_id": invocation_id, "tool_name": tool_name, "arguments": args},
            )
            row = conn.execute(
                "SELECT * FROM tool_invocations WHERE invocation_id = ?", (invocation_id,)
            ).fetchone()
        return self._decode_tool(row)  # type: ignore[return-value]

    def get_tool_invocation(self, invocation_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM tool_invocations WHERE invocation_id = ?", (invocation_id,)
            ).fetchone()
        return self._decode_tool(row)

    def list_tool_invocations(self, run_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM tool_invocations WHERE run_id = ? ORDER BY iteration ASC, ordinal ASC, created_at ASC",
                (run_id,),
            ).fetchall()
        return [self._decode_tool(row) for row in rows if row is not None]  # type: ignore[misc]

    def transition_tool_invocation(
        self,
        invocation_id: str,
        new_status: str,
        *,
        expected_state_version: int | None = None,
        result_ref: str | None = None,
        result_preview: Any = None,
        error: str | None = None,
        approval_id: str | None = None,
        event_payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = time.time()
        with self._tx() as conn:
            row = conn.execute(
                "SELECT * FROM tool_invocations WHERE invocation_id = ?", (invocation_id,)
            ).fetchone()
            if row is None:
                raise RunNotFoundError(invocation_id)
            current = row["status"]
            if expected_state_version is not None and int(row["state_version"]) != int(expected_state_version):
                raise RunConflictError("tool state_version mismatch")
            if new_status not in TOOL_TRANSITIONS.get(current, set()):
                raise RunConflictError(f"invalid tool transition {current} -> {new_status}")
            sets = ["status = ?", "state_version = state_version + 1", "updated_at = ?"]
            values: list[Any] = [new_status, now]
            if new_status == "executing":
                sets.extend(["attempts = attempts + 1", "started_at = COALESCE(started_at, ?)"])
                values.append(now)
            if new_status in TERMINAL_TOOL_STATES:
                sets.append("finished_at = ?")
                values.append(now)
            for key, value in (("result_ref", result_ref), ("error", error), ("approval_id", approval_id)):
                if value is not None:
                    sets.append(f"{key} = ?")
                    values.append(value)
            if result_preview is not None:
                sets.append("result_preview = ?")
                values.append(self._dumps(result_preview))
            values.append(invocation_id)
            conn.execute(
                f"UPDATE tool_invocations SET {', '.join(sets)} WHERE invocation_id = ?",
                tuple(values),
            )
            payload = {
                "invocation_id": invocation_id,
                "tool_name": row["tool_name"],
                "from": current,
                "to": new_status,
            }
            if event_payload:
                payload.update(event_payload)
            if result_preview is not None:
                payload["result_preview"] = result_preview
            event_type = f"tool.{new_status}"
            if event_payload and event_payload.get("event_type"):
                event_type = str(event_payload["event_type"])
            self._append_event(conn, row["run_id"], event_type, payload)
            updated = conn.execute(
                "SELECT * FROM tool_invocations WHERE invocation_id = ?", (invocation_id,)
            ).fetchone()
        return self._decode_tool(updated)  # type: ignore[return-value]

    def complete_tool_invocation(
        self,
        invocation_id: str,
        *,
        success: bool,
        result: Any = None,
        error: str | None = None,
        result_ref: str | None = None,
        fence_token: int | None = None,
        tool_content: str | None = None,
    ) -> dict[str, Any]:
        """Atomically finish an executing tool: status + tool message + event."""
        now = time.time()
        ts = datetime.now().astimezone().isoformat()
        new_status = "succeeded" if success else "failed"
        with self._tx() as conn:
            inv = conn.execute(
                "SELECT * FROM tool_invocations WHERE invocation_id = ?", (invocation_id,)
            ).fetchone()
            if inv is None:
                raise RunNotFoundError(invocation_id)
            if inv["status"] != "executing":
                raise RunConflictError(
                    f"tool {invocation_id} is {inv['status']}, expected executing"
                )
            run = conn.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (inv["run_id"],)
            ).fetchone()
            if run is None:
                raise RunNotFoundError(inv["run_id"])
            if fence_token is not None and int(run["fence_token"]) != int(fence_token):
                raise RunConflictError(f"stale fence_token for run {inv['run_id']}")

            from entelechy.security.redaction import redact_text, redact_value

            redacted_result = redact_value(result) if result is not None else None
            redacted_error = redact_text(error) if error is not None else None
            if tool_content is not None:
                content = redact_text(tool_content)
            elif success:
                if isinstance(redacted_result, str):
                    content = redacted_result
                else:
                    try:
                        content = json.dumps(redacted_result, ensure_ascii=False, default=str)
                    except (TypeError, ValueError):
                        content = str(redacted_result)
            else:
                content = f"Error: {redacted_error or 'tool execution failed'}"

            sets = [
                "status = ?",
                "state_version = state_version + 1",
                "updated_at = ?",
                "finished_at = ?",
            ]
            values: list[Any] = [new_status, now, now]
            if result_ref is not None:
                sets.append("result_ref = ?")
                values.append(result_ref)
            if success and redacted_result is not None:
                sets.append("result_preview = ?")
                values.append(self._dumps(redacted_result))
            if error is not None:
                sets.append("error = ?")
                values.append(redacted_error)
            values.append(invocation_id)
            conn.execute(
                f"UPDATE tool_invocations SET {', '.join(sets)} WHERE invocation_id = ?",
                tuple(values),
            )

            message_id = f"msg_{uuid.uuid4().hex[:16]}"
            msg_db_id = self._insert_message(
                conn,
                run_id=inv["run_id"],
                session_id=run["session_id"],
                role="tool",
                content=content,
                tool_call_id=inv["provider_call_id"] or invocation_id,
                invocation_id=invocation_id,
                message_id=message_id,
                created_at=ts,
            )
            self._sync_session(conn, run["session_id"], content, ts)
            self._append_event(
                conn,
                inv["run_id"],
                f"tool.{new_status}",
                {
                    "invocation_id": invocation_id,
                    "tool_name": inv["tool_name"],
                    "from": "executing",
                    "to": new_status,
                    "message_id": message_id,
                    "result_preview": content[:500],
                },
            )
            conn.execute(
                "UPDATE agent_runs SET updated_at = ? WHERE run_id = ?",
                (now, inv["run_id"]),
            )
            updated_inv = conn.execute(
                "SELECT * FROM tool_invocations WHERE invocation_id = ?", (invocation_id,)
            ).fetchone()
            msg_row = conn.execute(
                "SELECT * FROM run_messages WHERE id = ?", (msg_db_id,)
            ).fetchone()
        return {
            "invocation": self._decode_tool(updated_inv),
            "message": self._decode_message(msg_row),
        }

    @staticmethod
    def idempotency_key(run_id: str, invocation_id: str) -> str:
        """Deterministic idempotency key for retry-safe tools."""
        return f"{run_id}:{invocation_id}"

    def mark_tool_unknown(
        self,
        invocation_id: str,
        *,
        error: str = "unknown_after_cancel",
        fence_token: int | None = None,
        content: str = "unknown: tool execution result requires manual verification",
    ) -> dict[str, Any]:
        """Settle an executing tool as unknown (e.g. cancel raced with handler)."""
        now = time.time()
        ts = datetime.now().astimezone().isoformat()
        with self._tx() as conn:
            inv = conn.execute(
                "SELECT * FROM tool_invocations WHERE invocation_id = ?", (invocation_id,)
            ).fetchone()
            if inv is None:
                raise RunNotFoundError(invocation_id)
            if inv["status"] != "executing":
                raise RunConflictError(f"tool {invocation_id} is {inv['status']}, expected executing")
            run = conn.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (inv["run_id"],)
            ).fetchone()
            if run is None:
                raise RunNotFoundError(inv["run_id"])
            if fence_token is not None and int(run["fence_token"]) != int(fence_token):
                raise RunConflictError(f"stale fence_token for run {inv['run_id']}")
            prev_version = int(inv["state_version"])
            conn.execute(
                "UPDATE tool_invocations SET status = 'unknown', error = ?, finished_at = ?, "
                "state_version = state_version + 1, updated_at = ? WHERE invocation_id = ?",
                (error, now, now, invocation_id),
            )
            message_id = f"msg_{uuid.uuid4().hex[:16]}"
            msg_db_id = self._insert_message(
                conn,
                run_id=inv["run_id"],
                session_id=run["session_id"],
                role="tool",
                content=content,
                tool_call_id=inv["provider_call_id"] or invocation_id,
                invocation_id=invocation_id,
                message_id=message_id,
                created_at=ts,
            )
            self._sync_session(conn, run["session_id"], content, ts)
            self._append_event(
                conn, inv["run_id"], "tool.unknown",
                {
                    "invocation_id": invocation_id,
                    "tool_name": inv["tool_name"],
                    "from": "executing",
                    "to": "unknown",
                    "reason": error,
                    "message_id": message_id,
                    "state_version": prev_version + 1,
                },
            )
            updated = conn.execute(
                "SELECT * FROM tool_invocations WHERE invocation_id = ?", (invocation_id,)
            ).fetchone()
            msg_row = conn.execute(
                "SELECT * FROM run_messages WHERE id = ?", (msg_db_id,)
            ).fetchone()
        return {
            "invocation": self._decode_tool(updated),
            "message": self._decode_message(msg_row),
        }

    def resolve_unknown_invocation(
        self,
        invocation_id: str,
        *,
        outcome: str,
        result: Any = None,
        error: str | None = None,
        operator: str = "manual",
    ) -> dict[str, Any]:
        """Manually reconcile an unknown tool result to succeeded/failed."""
        if outcome not in {"succeeded", "failed"}:
            raise ValueError("outcome must be 'succeeded' or 'failed'")
        if not str(operator or "").strip():
            raise ValueError("operator is required for unknown reconciliation")
        now = time.time()
        with self._tx() as conn:
            inv = conn.execute(
                "SELECT * FROM tool_invocations WHERE invocation_id = ?", (invocation_id,)
            ).fetchone()
            if inv is None:
                raise RunNotFoundError(invocation_id)
            if inv["status"] != "unknown":
                raise RunConflictError(f"tool {invocation_id} is {inv['status']}, expected unknown")
            conn.execute(
                "UPDATE tool_invocations SET status = ?, error = ?, result_preview = ?, "
                "finished_at = COALESCE(finished_at, ?), state_version = state_version + 1, "
                "updated_at = ? WHERE invocation_id = ?",
                (
                    outcome,
                    error,
                    self._dumps(result) if result is not None else inv["result_preview"],
                    now,
                    now,
                    invocation_id,
                ),
            )
            self._append_event(
                conn, inv["run_id"], "tool.reconciled",
                {
                    "invocation_id": invocation_id,
                    "tool_name": inv["tool_name"],
                    "from": "unknown",
                    "to": outcome,
                    "operator": operator,
                },
            )
            updated = conn.execute(
                "SELECT * FROM tool_invocations WHERE invocation_id = ?", (invocation_id,)
            ).fetchone()
        return self._decode_tool(updated)  # type: ignore[return-value]

    # ------------------------------------------------------------------
    # approvals
    # ------------------------------------------------------------------
    def create_approval(
        self,
        invocation_id: str,
        *,
        request_id: str | None = None,
        workspace: str = "",
        policy_revision: int | None = None,
        scope: str = "once",
        expires_at: float | None = None,
    ) -> dict[str, Any]:
        request_id = request_id or "apr_" + uuid.uuid4().hex[:16]
        now = time.time()
        with self._tx() as conn:
            inv = conn.execute(
                "SELECT * FROM tool_invocations WHERE invocation_id = ?", (invocation_id,)
            ).fetchone()
            if inv is None:
                raise RunNotFoundError(invocation_id)
            run = conn.execute(
                "SELECT policy_revision FROM agent_runs WHERE run_id = ?", (inv["run_id"],)
            ).fetchone()
            rev = int(policy_revision if policy_revision is not None else (run["policy_revision"] if run else 1))
            fp = params_fingerprint(
                inv["tool_name"],
                self._json(inv["arguments"], {}),
                workspace=workspace,
                policy_revision=rev,
                tool_version=inv["tool_version"],
            )
            conn.execute(
                """
                INSERT INTO approvals (
                    request_id, run_id, invocation_id, tool_name, params_fingerprint,
                    workspace, policy_revision, scope, expires_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    request_id,
                    inv["run_id"],
                    invocation_id,
                    inv["tool_name"],
                    fp,
                    workspace,
                    rev,
                    scope,
                    expires_at,
                    now,
                ),
            )
            self._append_event(
                conn,
                inv["run_id"],
                "approval.requested",
                {"request_id": request_id, "invocation_id": invocation_id, "tool_name": inv["tool_name"], "fingerprint": fp},
            )
            row = conn.execute(
                "SELECT * FROM approvals WHERE request_id = ?", (request_id,)
            ).fetchone()
        return dict(row)

    def get_approval(self, request_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM approvals WHERE request_id = ?", (request_id,)
            ).fetchone()
        return self._decode_approval(row)

    def decide_approval(
        self,
        request_id: str,
        decision: str,
        authorizer: str,
        *,
        scope: str | None = None,
    ) -> dict[str, Any]:
        if decision not in APPROVAL_DECISIONS:
            raise ValueError(f"unknown approval decision: {decision}")
        now = time.time()
        with self._tx() as conn:
            row = conn.execute(
                "SELECT * FROM approvals WHERE request_id = ?", (request_id,)
            ).fetchone()
            if row is None:
                raise RunNotFoundError(request_id)
            if row["decision"] is not None or row["consumed_at"] is not None:
                raise ApprovalConflictError(f"approval already decided: {request_id}")
            effective_decision = decision
            if row["expires_at"] is not None and float(row["expires_at"]) < now and decision == "allowed_once":
                effective_decision = "expired"
            conn.execute(
                "UPDATE approvals SET decision = ?, scope = COALESCE(?, scope), authorizer = ?, decided_at = ? "
                "WHERE request_id = ? AND decision IS NULL",
                (effective_decision, scope, authorizer, now, request_id),
            )
            self._append_event(
                conn,
                row["run_id"],
                "approval.decided",
                {"request_id": request_id, "invocation_id": row["invocation_id"], "decision": effective_decision, "authorizer": authorizer},
            )
            updated = conn.execute(
                "SELECT * FROM approvals WHERE request_id = ?", (request_id,)
            ).fetchone()
        return dict(updated)

    def consume_approval(self, request_id: str, invocation_id: str | None = None) -> dict[str, Any]:
        """Consume an allowed-once approval exactly once."""
        now = time.time()
        with self._tx() as conn:
            row = conn.execute(
                "SELECT * FROM approvals WHERE request_id = ?", (request_id,)
            ).fetchone()
            if row is None:
                raise RunNotFoundError(request_id)
            if row["decision"] != "allowed_once":
                raise ApprovalConflictError(f"approval is not allowed_once: {request_id}")
            if row["consumed_at"] is not None:
                raise ApprovalConflictError(f"approval already consumed: {request_id}")
            if invocation_id is not None and row["invocation_id"] != invocation_id:
                raise ApprovalConflictError("approval invocation mismatch")
            cur = conn.execute(
                "UPDATE approvals SET consumed_at = ? WHERE request_id = ? AND consumed_at IS NULL",
                (now, request_id),
            )
            if cur.rowcount != 1:
                raise ApprovalConflictError(f"approval already consumed: {request_id}")
            self._append_event(
                conn,
                row["run_id"],
                "approval.consumed",
                {"request_id": request_id, "invocation_id": row["invocation_id"]},
            )
            updated = conn.execute(
                "SELECT * FROM approvals WHERE request_id = ?", (request_id,)
            ).fetchone()
        return dict(updated)

    def request_approval(
        self,
        run_id: str,
        invocation_id: str,
        *,
        request_id: str | None = None,
        workspace: str = "",
        policy_revision: int | None = None,
        scope: str = "once",
        expires_at: float | None = None,
    ) -> dict[str, Any]:
        """Atomically move an invocation/run to waiting_approval and create request."""
        now = time.time()
        request_id = request_id or "apr_" + uuid.uuid4().hex[:16]
        with self._tx() as conn:
            inv = conn.execute(
                "SELECT * FROM tool_invocations WHERE invocation_id = ?", (invocation_id,)
            ).fetchone()
            if inv is None:
                raise RunNotFoundError(invocation_id)
            if inv["run_id"] != run_id:
                raise RunConflictError("invocation does not belong to run")
            run = conn.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if run is None:
                raise RunNotFoundError(run_id)
            existing = conn.execute(
                "SELECT * FROM approvals WHERE invocation_id = ? AND decision IS NULL "
                "ORDER BY created_at DESC LIMIT 1",
                (invocation_id,),
            ).fetchone()
            if existing is not None:
                return dict(existing)
            if inv["status"] not in {"proposed", "ready", "waiting_approval"}:
                raise RunConflictError(
                    f"tool {invocation_id} is {inv['status']}, cannot request approval"
                )
            if run["status"] not in {"running", "waiting_approval"}:
                raise RunConflictError(f"run {run_id} is {run['status']}, cannot request approval")
            rev = int(policy_revision if policy_revision is not None else run["policy_revision"])
            fp = params_fingerprint(
                inv["tool_name"],
                self._json(inv["arguments"], {}),
                workspace=workspace,
                policy_revision=rev,
                tool_version=inv["tool_version"],
            )
            conn.execute(
                """
                INSERT INTO approvals (
                    request_id, run_id, invocation_id, tool_name, params_fingerprint,
                    workspace, policy_revision, scope, expires_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    request_id, run_id, invocation_id, inv["tool_name"], fp,
                    workspace, rev, scope, expires_at, now,
                ),
            )
            self._append_event(
                conn, run_id, "approval.requested",
                {
                    "request_id": request_id,
                    "invocation_id": invocation_id,
                    "tool_name": inv["tool_name"],
                    "fingerprint": fp,
                    "expires_at": expires_at,
                },
            )
            if inv["status"] != "waiting_approval":
                conn.execute(
                    "UPDATE tool_invocations SET status = 'waiting_approval', "
                    "state_version = state_version + 1, updated_at = ? WHERE invocation_id = ?",
                    (now, invocation_id),
                )
                self._append_event(
                    conn, run_id, "tool.waiting_approval",
                    {
                        "invocation_id": invocation_id,
                        "tool_name": inv["tool_name"],
                        "from": inv["status"],
                        "to": "waiting_approval",
                    },
                )
            if run["status"] != "waiting_approval":
                conn.execute(
                    "UPDATE agent_runs SET status = 'waiting_approval', "
                    "state_version = state_version + 1, updated_at = ? WHERE run_id = ?",
                    (now, run_id),
                )
                self._append_event(
                    conn, run_id, "run.waiting_approval",
                    {"from": run["status"], "to": "waiting_approval", "request_id": request_id},
                )
            row = conn.execute(
                "SELECT * FROM approvals WHERE request_id = ?", (request_id,)
            ).fetchone()
        return self._decode_approval(row)  # type: ignore[return-value]

    def resolve_approval(
        self,
        request_id: str,
        decision: str,
        *,
        authorizer: str,
        scope: str | None = None,
        reason: str | None = None,
    ) -> dict[str, Any]:
        """Atomically decide/consume an approval and resume or deny its invocation."""
        if decision not in APPROVAL_DECISIONS:
            raise ValueError(f"unknown approval decision: {decision}")
        if not str(authorizer or "").strip():
            raise ValueError("authorizer is required")
        now = time.time()
        ts = datetime.now().astimezone().isoformat()
        with self._tx() as conn:
            approval = conn.execute(
                "SELECT * FROM approvals WHERE request_id = ?", (request_id,)
            ).fetchone()
            if approval is None:
                raise RunNotFoundError(request_id)
            if approval["decision"] is not None or approval["consumed_at"] is not None:
                raise ApprovalConflictError(f"approval already decided: {request_id}")
            inv = conn.execute(
                "SELECT * FROM tool_invocations WHERE invocation_id = ?",
                (approval["invocation_id"],),
            ).fetchone()
            if inv is None:
                raise RunNotFoundError(approval["invocation_id"])
            run = conn.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (approval["run_id"],)
            ).fetchone()
            if run is None:
                raise RunNotFoundError(approval["run_id"])
            if inv["status"] != "waiting_approval":
                raise RunConflictError(
                    f"tool {inv['invocation_id']} is {inv['status']}, expected waiting_approval"
                )
            actual_fp = params_fingerprint(
                inv["tool_name"],
                self._json(inv["arguments"], {}),
                workspace=approval["workspace"] or "",
                policy_revision=int(approval["policy_revision"]),
                tool_version=inv["tool_version"],
            )
            if actual_fp != approval["params_fingerprint"]:
                raise ApprovalConflictError("approval fingerprint mismatch")

            effective = decision
            if (
                decision == "allowed_once"
                and approval["expires_at"] is not None
                and float(approval["expires_at"]) < now
            ):
                effective = "expired"

            conn.execute(
                "UPDATE approvals SET decision = ?, scope = COALESCE(?, scope), "
                "authorizer = ?, decided_at = ?, consumed_at = ? "
                "WHERE request_id = ? AND decision IS NULL AND consumed_at IS NULL",
                (
                    effective,
                    scope,
                    authorizer,
                    now,
                    now if effective == "allowed_once" else None,
                    request_id,
                ),
            )
            if conn.execute("SELECT changes()").fetchone()[0] == 0:
                raise ApprovalConflictError(f"approval already decided: {request_id}")
            self._append_event(
                conn, approval["run_id"], "approval.decided",
                {
                    "request_id": request_id,
                    "invocation_id": approval["invocation_id"],
                    "decision": effective,
                    "authorizer": authorizer,
                    "reason": reason,
                },
            )

            if effective == "allowed_once":
                self._append_event(
                    conn, approval["run_id"], "approval.consumed",
                    {"request_id": request_id, "invocation_id": approval["invocation_id"]},
                )
                conn.execute(
                    "UPDATE tool_invocations SET status = 'ready', approval_id = ?, "
                    "state_version = state_version + 1, updated_at = ? WHERE invocation_id = ?",
                    (request_id, now, approval["invocation_id"]),
                )
                self._append_event(
                    conn, approval["run_id"], "tool.ready",
                    {
                        "invocation_id": approval["invocation_id"],
                        "tool_name": inv["tool_name"],
                        "from": "waiting_approval",
                        "to": "ready",
                        "approval_id": request_id,
                    },
                )
                conn.execute(
                    "UPDATE agent_runs SET status = 'running', lease_owner = NULL, "
                    "lease_expires_at = NULL, fence_token = fence_token + 1, "
                    "state_version = state_version + 1, updated_at = ? WHERE run_id = ?",
                    (now, approval["run_id"]),
                )
                self._append_event(
                    conn, approval["run_id"], "run.resumed",
                    {"from": "waiting_approval", "to": "running", "request_id": request_id},
                )
            elif effective in {"denied", "expired"}:
                content = "user_denied" if effective == "denied" else "approval_expired"
                conn.execute(
                    "UPDATE tool_invocations SET status = 'denied', approval_id = ?, "
                    "error = ?, state_version = state_version + 1, updated_at = ?, "
                    "finished_at = ? WHERE invocation_id = ?",
                    (request_id, effective, now, now, approval["invocation_id"]),
                )
                message_id = f"msg_{uuid.uuid4().hex[:16]}"
                msg_id = self._insert_message(
                    conn,
                    run_id=approval["run_id"],
                    session_id=run["session_id"],
                    role="tool",
                    content=content,
                    tool_call_id=inv["provider_call_id"] or inv["invocation_id"],
                    invocation_id=approval["invocation_id"],
                    message_id=message_id,
                    created_at=ts,
                )
                self._sync_session(conn, run["session_id"], content, ts)
                self._append_event(
                    conn, approval["run_id"], "tool.denied",
                    {
                        "invocation_id": approval["invocation_id"],
                        "tool_name": inv["tool_name"],
                        "from": "waiting_approval",
                        "to": "denied",
                        "decision": effective,
                        "message_id": message_id,
                    },
                )
                conn.execute(
                    "UPDATE agent_runs SET status = 'running', lease_owner = NULL, "
                    "lease_expires_at = NULL, fence_token = fence_token + 1, "
                    "state_version = state_version + 1, updated_at = ? WHERE run_id = ?",
                    (now, approval["run_id"]),
                )
                self._append_event(
                    conn, approval["run_id"], "run.resumed",
                    {"from": "waiting_approval", "to": "running", "request_id": request_id},
                )
            else:  # unavailable: fail closed, do not execute
                content = "approval_unavailable"
                conn.execute(
                    "UPDATE tool_invocations SET status = 'denied', approval_id = ?, "
                    "error = 'approval_unavailable', state_version = state_version + 1, "
                    "updated_at = ?, finished_at = ? WHERE invocation_id = ?",
                    (request_id, now, now, approval["invocation_id"]),
                )
                message_id = f"msg_{uuid.uuid4().hex[:16]}"
                self._insert_message(
                    conn,
                    run_id=approval["run_id"],
                    session_id=run["session_id"],
                    role="tool",
                    content=content,
                    tool_call_id=inv["provider_call_id"] or inv["invocation_id"],
                    invocation_id=approval["invocation_id"],
                    message_id=message_id,
                    created_at=ts,
                )
                self._sync_session(conn, run["session_id"], content, ts)
                self._append_event(
                    conn, approval["run_id"], "tool.denied",
                    {
                        "invocation_id": approval["invocation_id"],
                        "tool_name": inv["tool_name"],
                        "from": "waiting_approval",
                        "to": "denied",
                        "decision": "unavailable",
                        "message_id": message_id,
                    },
                )
                conn.execute(
                    "UPDATE agent_runs SET status = 'failed', state_version = state_version + 1, "
                    "error = 'approval_unavailable', termination_reason = ?, "
                    "finished_at = ?, updated_at = ? WHERE run_id = ?",
                    (reason or "approval_unavailable", now, now, approval["run_id"]),
                )
                self._append_event(
                    conn, approval["run_id"], "run.failed",
                    {"from": "waiting_approval", "to": "failed", "reason": reason or "approval_unavailable"},
                )

            updated = conn.execute(
                "SELECT * FROM approvals WHERE request_id = ?", (request_id,)
            ).fetchone()
        return dict(updated)

    def list_approvals(
        self, run_id: str | None = None, *, pending_only: bool = False
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM approvals"
        clauses: list[str] = []
        params: list[Any] = []
        if run_id:
            clauses.append("run_id = ?")
            params.append(run_id)
        if pending_only:
            clauses.append("decision IS NULL")
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at ASC"
        with self._connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------
    # session cleanup
    # ------------------------------------------------------------------
    def delete_session_runs(self, session_id: str) -> dict[str, int]:
        with self._tx() as conn:
            run_rows = conn.execute(
                "SELECT run_id FROM agent_runs WHERE session_id = ?", (session_id,)
            ).fetchall()
            run_ids = [row["run_id"] for row in run_rows]
            counts = {"runs": len(run_ids), "messages": 0, "invocations": 0, "events": 0}
            if run_ids:
                marks = ",".join("?" for _ in run_ids)
                conn.execute(f"DELETE FROM run_events WHERE run_id IN ({marks})", tuple(run_ids))
                conn.execute(f"DELETE FROM approvals WHERE run_id IN ({marks})", tuple(run_ids))
                conn.execute(f"DELETE FROM tool_invocations WHERE run_id IN ({marks})", tuple(run_ids))
                conn.execute(f"DELETE FROM agent_runs WHERE run_id IN ({marks})", tuple(run_ids))
            cur = conn.execute(
                "DELETE FROM run_messages WHERE session_id = ?", (session_id,)
            )
            counts["messages"] = cur.rowcount
            return counts


# ----------------------------------------------------------------------
# TaskStore <-> RunStore reconciliation (half-commit repair)
# ----------------------------------------------------------------------
def reconcile_task_run(task_store, run_store: RunStore, task_id: str) -> dict[str, Any]:
    """Repair one task/run pair after a crash between the two SQLite commits."""
    task = task_store.get(task_id, include_events=False)
    if task is None:
        return {"task_id": task_id, "action": "task_missing"}
    run_id = task.get("run_id")
    run = run_store.get_run(run_id) if run_id else None

    # Task was claimed/queued but Run creation failed: create it now.
    if run is None and task.get("status") in {"queued", "running"}:
        payload = task.get("payload") or {}
        run = run_store.create_run(
            session_id=str(payload.get("session_id") or "default"),
            task_id=task_id,
            kind=str(task.get("type") or "agent_task"),
            spec=payload,
        )
        task_store.link_run(task_id, run["run_id"])
        return {"task_id": task_id, "run_id": run["run_id"], "action": "run_created"}

    if run is None:
        return {"task_id": task_id, "action": "none"}

    # Run reached terminal state but task row still active -> sync task.
    if run["status"] in TERMINAL_RUN_STATES and task.get("status") not in {"succeeded", "failed", "cancelled"}:
        task_store.update_status(
            task_id,
            run["status"],
            result=run.get("result"),
            error=run.get("error"),
            finished_at=run.get("finished_at") or time.time(),
        )
        return {"task_id": task_id, "run_id": run["run_id"], "action": "task_synced"}

    # Task was cancelled but run is still active -> request cancellation.
    if task.get("status") == "cancelled" and run["status"] not in TERMINAL_RUN_STATES:
        run_store.cancel_run(run["run_id"], reason="task_cancelled")
        return {"task_id": task_id, "run_id": run["run_id"], "action": "run_cancelled"}

    # Task failed/cancelled while run still active -> mirror failure for repair.
    if task.get("status") in {"failed", "cancelled"} and run["status"] not in TERMINAL_RUN_STATES:
        updated = run_store.transition_run(
            run["run_id"],
            task["status"],
            fields={"error": task.get("error"), "termination_reason": f"task_{task['status']}"},
        )
        return {"task_id": task_id, "run_id": updated["run_id"], "action": "run_synced"}

    return {"task_id": task_id, "run_id": run["run_id"], "action": "none"}
