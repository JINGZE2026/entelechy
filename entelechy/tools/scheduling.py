"""Backward-compatible scheduling tools backed by the automation engine.

Historically this module only wrote tasks to ``scheduled_tasks.json`` and
``run_task`` marked them completed without executing anything. The public tool
names are kept for compatibility, but all state and execution now flow through
the persistent automation engine so there is one authoritative scheduler and
one run history.
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Any

from entelechy.automation.engine import Automation, get_engine


def _task_dict(a: Automation) -> dict[str, Any]:
    """Return the legacy task shape without hiding automation run failures."""
    latest = a.runs[0].to_dict() if a.runs else None
    return {
        "id": a.id,
        "task": a.prompt,
        "name": a.name,
        "execute_at": a.next_run,
        "interval": a.interval_seconds,
        "created_at": a.created_at,
        "status": (
            "scheduled"
            if a.enabled and a.last_status is None
            else a.last_status or ("disabled" if not a.enabled else "scheduled")
        ),
        "enabled": a.enabled,
        "last_run": a.last_run,
        "last_result": latest,
    }


async def schedule_task(
    task: str,
    delay: float | None = None,
    at: str | None = None,
    interval: float | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Schedule an Agent prompt using the persistent automation engine."""
    if not task or not task.strip():
        return {"success": False, "error": "'task' must not be empty"}
    if delay is not None and at is not None:
        return {"success": False, "error": "Specify only one of 'delay' or 'at'"}
    if delay is not None and delay < 0:
        return {"success": False, "error": "'delay' must be non-negative"}
    if interval is not None and interval <= 0:
        return {"success": False, "error": "'interval' must be greater than zero"}
    if delay is None and at is None and interval is None:
        return {
            "success": False,
            "error": "Must specify 'delay', 'at', or 'interval'",
        }

    execute_at: float | None = None
    if at is not None:
        try:
            execute_at = datetime.fromisoformat(at).timestamp()
        except ValueError:
            return {
                "success": False,
                "error": (
                    f"Invalid datetime format: {at}. "
                    "Use ISO format (e.g., '2026-08-23T10:00:00')"
                ),
            }
    elif delay is not None:
        execute_at = time.time() + delay

    engine = get_engine()
    await engine.ensure_started()
    if interval is not None:
        automation = await engine.create(
            name=task[:60],
            prompt=task,
            schedule_type="interval",
            interval_seconds=max(1, int(interval)),
        )
        if execute_at is not None:
            automation.next_run = execute_at
            await engine.persist()
    else:
        automation = await engine.create(
            name=task[:60],
            prompt=task,
            schedule_type="once",
            at=execute_at,
        )

    return {
        "success": True,
        "task_id": automation.id,
        "execute_at": datetime.fromtimestamp(automation.next_run).isoformat()
        if automation.next_run
        else None,
        "message": "Task scheduled with the automation engine",
    }


async def cancel_task(
    task_id: str,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Delete a scheduled automation that has not started running."""
    engine = get_engine()
    automation = await engine.get(task_id)
    if automation is None:
        return {"success": False, "error": f"Task not found: {task_id}"}
    if engine.is_in_flight(task_id):
        return {"success": False, "error": f"Task is currently running: {task_id}"}
    deleted = await engine.delete(task_id)
    return {
        "success": deleted,
        "task_id": task_id,
        "message": f"Task cancelled: {automation.prompt}" if deleted else "Task not found",
    }


async def list_tasks(
    status: str | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """List tasks from the authoritative automation store."""
    engine = get_engine()
    tasks = [_task_dict(a) for a in await engine.list_all()]
    if status:
        tasks = [t for t in tasks if t["status"] == status]
    return {"success": True, "tasks": tasks, "count": len(tasks)}


async def run_task(
    task_id: str,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run a scheduled task now and report the real execution outcome."""
    engine = get_engine()
    automation = await engine.get(task_id)
    if automation is None:
        return {"success": False, "error": f"Task not found: {task_id}"}
    if engine.is_in_flight(task_id):
        return {"success": False, "error": f"Task is already running: {task_id}"}

    automation = await engine.force_run(task_id)
    if automation is None or not automation.runs:
        return {"success": False, "error": "Task did not produce a run record"}
    record = automation.runs[0]
    if record.status != "success":
        return {
            "success": False,
            "task_id": task_id,
            "task": automation.prompt,
            "error": record.error or "Task execution failed",
        }
    return {
        "success": True,
        "task_id": task_id,
        "task": automation.prompt,
        "result": record.output,
        "message": f"Task executed: {automation.prompt}",
    }
