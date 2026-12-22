"""C7: Goal 持久化断点续跑（与 RunStore 同库）。

每条 run 对应一个 goal 记录：目标文本、任务类型、里程碑进度、交付物摘要、
状态与续跑次数。中断、预算超限、关机重启后都可以凭 goal 恢复同一 run 或
以「继续上次未完成的任务」新建 run 续跑。
"""
from __future__ import annotations

import json
import logging
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from entelechy.core.run_store import db_write_lock

logger = logging.getLogger(__name__)

# 可续跑的 goal 状态（与 run 状态基本一致；succeeded 映射为 completed）。
RESUMABLE_GOAL_STATUSES = frozenset({
    "queued", "running", "waiting_approval", "paused", "failed",
    "budget_exceeded", "interrupted",
})

_SCHEMA = """
CREATE TABLE IF NOT EXISTS agent_goals (
    goal_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    task TEXT NOT NULL DEFAULT '',
    goal TEXT NOT NULL DEFAULT '',
    task_type TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'running',
    milestones TEXT NOT NULL DEFAULT '[]',
    progress TEXT NOT NULL DEFAULT '{}',
    workspace TEXT NOT NULL DEFAULT '',
    folder TEXT NOT NULL DEFAULT '',
    resumed_count INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_goals_session ON agent_goals(session_id, updated_at);
CREATE INDEX IF NOT EXISTS idx_agent_goals_status ON agent_goals(status, updated_at);
CREATE INDEX IF NOT EXISTS idx_agent_goals_run ON agent_goals(run_id);
"""


def goal_status_from_run(status: str) -> str:
    """Map a RunStore status to a goal status (succeeded -> completed)."""
    value = str(status or "").strip()
    if value == "succeeded":
        return "completed"
    if value == "cancelled":
        return "cancelled"
    return value or "running"


def is_goal_resumable(goal: dict[str, Any]) -> bool:
    return str(goal.get("status") or "") in RESUMABLE_GOAL_STATUSES


class GoalStore:
    """SQLite store for persistent goals (shares the RunStore database file)."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path).expanduser()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = db_write_lock(self.db_path)
        self._ensure_schema()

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
                conn.executescript(_SCHEMA)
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

    @staticmethod
    def _decode(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        data = dict(row)
        for key, default in (("milestones", []), ("progress", {})):
            raw = data.get(key)
            if isinstance(raw, str):
                try:
                    data[key] = json.loads(raw)
                except (TypeError, ValueError):
                    data[key] = default
        data["resumable"] = is_goal_resumable(data)
        return data

    def upsert(
        self,
        *,
        session_id: str,
        run_id: str,
        task: str = "",
        goal: str = "",
        task_type: str = "",
        status: str = "running",
        milestones: list[dict[str, Any]] | None = None,
        progress: dict[str, Any] | None = None,
        workspace: str = "",
        folder: str = "",
        goal_id: str | None = None,
    ) -> dict[str, Any]:
        now = time.time()
        milestones_json = json.dumps(milestones or [], ensure_ascii=False, default=str)
        progress_json = json.dumps(progress or {}, ensure_ascii=False, default=str)
        with self._tx() as conn:
            row = conn.execute(
                "SELECT goal_id, created_at FROM agent_goals WHERE run_id = ? ORDER BY updated_at DESC LIMIT 1",
                (run_id,),
            ).fetchone()
            if row is not None:
                conn.execute(
                    """
                    UPDATE agent_goals SET session_id = ?, task = ?, goal = ?, task_type = ?,
                        status = ?, milestones = ?, progress = ?, workspace = ?, folder = ?, updated_at = ?
                    WHERE goal_id = ?
                    """,
                    (
                        session_id, task, goal, task_type, status, milestones_json,
                        progress_json, workspace, folder, now, row["goal_id"],
                    ),
                )
                gid = row["goal_id"]
            else:
                gid = goal_id or f"goal_{uuid.uuid4().hex[:16]}"
                conn.execute(
                    """
                    INSERT INTO agent_goals (
                        goal_id, session_id, run_id, task, goal, task_type, status,
                        milestones, progress, workspace, folder, resumed_count, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                    """,
                    (
                        gid, session_id, run_id, task, goal, task_type, status,
                        milestones_json, progress_json, workspace, folder, now, now,
                    ),
                )
            updated = conn.execute(
                "SELECT * FROM agent_goals WHERE goal_id = ?", (gid,)
            ).fetchone()
        return self._decode(updated)  # type: ignore[return-value]

    def get(self, goal_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM agent_goals WHERE goal_id = ?", (goal_id,)
            ).fetchone()
        return self._decode(row)

    def get_by_run(self, run_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM agent_goals WHERE run_id = ? ORDER BY updated_at DESC LIMIT 1",
                (run_id,),
            ).fetchone()
        return self._decode(row)

    def list(
        self,
        *,
        session_id: str | None = None,
        status: str | None = None,
        resumable_only: bool = False,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM agent_goals"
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
        goals = [self._decode(r) for r in rows]
        goals = [g for g in goals if g is not None]
        if resumable_only:
            goals = [g for g in goals if g.get("resumable")]
        return goals  # type: ignore[return-value]

    def mark_resumed(
        self,
        goal_id: str,
        *,
        new_run_id: str | None = None,
        status: str = "running",
    ) -> dict[str, Any] | None:
        now = time.time()
        with self._tx() as conn:
            row = conn.execute(
                "SELECT * FROM agent_goals WHERE goal_id = ?", (goal_id,)
            ).fetchone()
            if row is None:
                return None
            run_id = new_run_id or row["run_id"]
            conn.execute(
                """
                UPDATE agent_goals SET run_id = ?, status = ?, resumed_count = resumed_count + 1,
                    updated_at = ? WHERE goal_id = ?
                """,
                (run_id, status, now, goal_id),
            )
            updated = conn.execute(
                "SELECT * FROM agent_goals WHERE goal_id = ?", (goal_id,)
            ).fetchone()
        return self._decode(updated)

    def delete(self, goal_id: str) -> bool:
        with self._tx() as conn:
            cur = conn.execute("DELETE FROM agent_goals WHERE goal_id = ?", (goal_id,))
            return cur.rowcount > 0

    def upsert_from_run(
        self,
        store: Any,
        run_id: str,
        *,
        status: str | None = None,
    ) -> dict[str, Any] | None:
        """Derive goal/milestones/progress from RunStore evidence and persist."""
        from entelechy.core.quality_rubric import infer_task_type
        from entelechy.core.task_planner import plan_from_dict

        run = store.get_run(run_id)
        if run is None:
            return None
        spec = run.get("spec") if isinstance(run.get("spec"), dict) else {}
        task = str(spec.get("task") or "")
        if not task:
            try:
                for msg in store.get_transcript(run_id):
                    if msg.get("role") == "user" and str(msg.get("content") or "").strip():
                        task = str(msg.get("content") or "")
                        break
            except Exception:  # noqa: BLE001
                task = ""
        plan = None
        gaps: list[str] = []
        try:
            events = store.get_events(run_id, limit=100000)
        except Exception:  # noqa: BLE001
            events = []
        for event in events:
            payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
            etype = str(event.get("type") or "")
            if etype == "run.plan_created":
                restored = plan_from_dict(payload)
                if restored is not None:
                    plan = restored
            elif etype == "run.plan_progress" and plan is not None:
                milestone = plan.milestone(str(payload.get("milestone_id") or ""))
                if milestone is not None and payload.get("status"):
                    milestone.status = str(payload.get("status"))
                    milestone.evidence = str(payload.get("evidence") or "")
            elif etype == "run.plan_gate":
                gaps = [str(g) for g in (payload.get("gaps") or [])]

        goal_text = plan.goal if plan is not None else task[:500]
        task_type = plan.task_type if plan is not None else infer_task_type(task)
        milestones = (
            [
                {"id": m.id, "title": m.title, "status": m.status, "evidence": m.evidence}
                for m in plan.milestones
            ]
            if plan is not None
            else []
        )
        done = sum(1 for m in milestones if m["status"] in {"done", "skipped"})
        progress: dict[str, Any] = {
            "milestones_done": done,
            "milestones_total": len(milestones),
            "gaps": gaps[:10],
        }
        result = run.get("result")
        if isinstance(result, dict):
            deliverables = result.get("deliverables") or []
            if isinstance(deliverables, list):
                progress["deliverables"] = [
                    {
                        "name": str(d.get("name") or ""),
                        "path": str(d.get("path") or ""),
                    }
                    for d in deliverables[:10]
                    if isinstance(d, dict)
                ]
            quality = result.get("quality_report")
            if isinstance(quality, dict):
                progress["quality"] = {
                    "passed": bool(quality.get("passed")),
                    "score": quality.get("score"),
                    "summary": quality.get("summary"),
                }
        final_status = status or goal_status_from_run(str(run.get("status") or ""))
        return self.upsert(
            session_id=str(run.get("session_id") or "default"),
            run_id=run_id,
            task=task,
            goal=goal_text,
            task_type=task_type,
            status=final_status,
            milestones=milestones,
            progress=progress,
            workspace=str(spec.get("folder") or ""),
            folder=str(spec.get("folder") or ""),
        )
