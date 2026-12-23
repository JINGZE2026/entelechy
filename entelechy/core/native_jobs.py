"""P1-4: 原生后台作业（异步子代理任务，可查询/取消/持久化状态）。

与 legacy BackgroundTaskManager（run_stream + legacy checkpoint）不同，本模块
直接基于原生 kernel 的 ``run_subagent`` 执行后台任务，状态写入 RunStore 同库
``native_jobs`` 表，主对话可继续并在稍后查询结果。
"""
from __future__ import annotations

import asyncio
import logging
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS native_jobs (
    job_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    prompt TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'queued',
    result TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    iterations INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    finished_at REAL
);
CREATE INDEX IF NOT EXISTS idx_native_jobs_session ON native_jobs(session_id, updated_at);
"""

_MANAGERS: dict[str, "NativeJobManager"] = {}
_MANAGERS_LOCK = threading.Lock()


class NativeJobManager:
    """In-process async job runner with SQLite state (one instance per db path)."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(Path(db_path).expanduser())
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._tasks: dict[str, asyncio.Task] = {}
        self._runners: dict[str, Any] = {}
        with self._connect() as conn:
            conn.executescript(_SCHEMA)
            # Jobs left running from a previous process are marked interrupted.
            conn.execute(
                "UPDATE native_jobs SET status = 'interrupted', error = ?, updated_at = ? "
                "WHERE status IN ('queued', 'running')",
                ("process_restarted", time.time()),
            )

    @classmethod
    def for_db(cls, db_path: str | Path) -> "NativeJobManager":
        key = str(Path(db_path).expanduser())
        with _MANAGERS_LOCK:
            manager = _MANAGERS.get(key)
            if manager is None:
                manager = cls(key)
                _MANAGERS[key] = manager
            return manager

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=15000")
        return conn

    def _update(self, job_id: str, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = time.time()
        cols = ", ".join(f"{k} = ?" for k in fields)
        with self._lock:
            with self._connect() as conn:
                conn.execute(f"UPDATE native_jobs SET {cols} WHERE job_id = ?", (*fields.values(), job_id))

    @staticmethod
    def _decode(row: sqlite3.Row | None) -> dict[str, Any] | None:
        return dict(row) if row is not None else None

    def submit(
        self,
        *,
        parent_runner: Any,
        title: str,
        prompt: str,
        session_id: str = "",
        max_iterations: int = 10,
        max_tool_calls: int = 30,
    ) -> dict[str, Any]:
        job_id = "job_" + uuid.uuid4().hex[:12]
        now = time.time()
        session = str(session_id or (getattr(parent_runner, "context", {}) or {}).get("session_id") or "default")
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    "INSERT INTO native_jobs (job_id, session_id, title, prompt, status, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, 'queued', ?, ?)",
                    (job_id, session, str(title or "后台作业")[:120], str(prompt or ""), now, now),
                )
        self._runners[job_id] = parent_runner
        try:
            loop = asyncio.get_running_loop()
            task = loop.create_task(self._run(job_id, max_iterations, max_tool_calls))
            self._tasks[job_id] = task
        except RuntimeError:
            self._update(job_id, status="failed", error="no running event loop")
        return self.get(job_id) or {"job_id": job_id, "status": "queued"}

    async def _run(self, job_id: str, max_iterations: int, max_tool_calls: int) -> None:
        from entelechy.core.native_subagent import run_subagent

        job = self.get(job_id)
        if job is None:
            return
        parent_runner = self._runners.get(job_id)
        self._update(job_id, status="running")
        try:
            if parent_runner is None:
                raise RuntimeError("parent runner unavailable")
            result = await run_subagent(
                parent_runner,
                task=str(job.get("prompt") or ""),
                name=f"job-{job_id[-6:]}",
                tools=None,
                max_iterations=max_iterations,
                max_tool_calls=max_tool_calls,
                session_id=str(job.get("session_id") or "default"),
            )
            self._update(
                job_id,
                status="succeeded" if result.get("success") else "failed",
                result=str(result.get("result") or result.get("answer") or ""),
                error=str(result.get("error") or ""),
                iterations=int(result.get("iterations") or 0),
                finished_at=time.time(),
            )
        except asyncio.CancelledError:
            self._update(job_id, status="cancelled", error="cancelled", finished_at=time.time())
            raise
        except Exception as exc:  # noqa: BLE001
            logger.exception("native job %s failed", job_id)
            self._update(job_id, status="failed", error=f"{type(exc).__name__}: {exc}", finished_at=time.time())
        finally:
            self._runners.pop(job_id, None)

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM native_jobs WHERE job_id = ?", (job_id,)).fetchone()
        return self._decode(row)

    def list(self, *, session_id: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        sql = "SELECT * FROM native_jobs"
        params: list[Any] = []
        if session_id:
            sql += " WHERE session_id = ?"
            params.append(session_id)
        sql += " ORDER BY updated_at DESC LIMIT ?"
        params.append(max(1, int(limit)))
        with self._connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [self._decode(r) for r in rows if r is not None]  # type: ignore[misc]

    async def wait(self, job_id: str, timeout: float = 30.0) -> dict[str, Any] | None:
        task = self._tasks.get(job_id)
        if task is not None and not task.done():
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=timeout)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                pass
        return self.get(job_id)

    async def cancel(self, job_id: str) -> bool:
        task = self._tasks.get(job_id)
        if task is None or task.done():
            job = self.get(job_id)
            if job is None:
                return False
            if job.get("status") in {"queued", "running"}:
                self._update(job_id, status="cancelled", error="cancelled", finished_at=time.time())
                return True
            return False
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
        return True

    async def shutdown(self) -> None:
        tasks = [t for t in self._tasks.values() if not t.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
