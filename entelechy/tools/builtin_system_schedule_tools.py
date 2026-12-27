"""System info, scheduling and notification tools.

Extracted from entelechy.tools.register_builtin_tools; call order preserves
the original tool registration order.
"""
from __future__ import annotations

from entelechy.tools.registry import ToolRegistry


def register_system_schedule_tools(registry: ToolRegistry) -> None:
    from entelechy.tools import (
        cancel_task,
        datetime,
        get_directory_tree,
        get_file_info,
        get_system_info,
        list_tasks,
        run_task,
        schedule_task,
        send_alert,
        send_notification,
    )

    @registry.register(
        name="get_system_info",
        description="Get system information (OS, Python version, hardware).",
        parameters={
            "type": "object",
            "properties": {
                "include_python": {
                    "type": "boolean",
                    "default": True,
                    "description": "Whether to include Python information",
                },
                "include_hardware": {
                    "type": "boolean",
                    "default": True,
                    "description": "Whether to include hardware information",
                },
            },
        },
        category="system",
    )
    async def _get_system_info(**kwargs):
        return await get_system_info(**kwargs)

    @registry.register(
        name="get_file_info",
        description="Get detailed information about a file (size, dates, hashes).",
        parameters={
            "type": "object",
            "properties": {
                "file_path": {
                    "type": "string",
                    "description": "Path to the file",
                },
                "include_hash": {
                    "type": "boolean",
                    "default": False,
                    "description": "Whether to compute file hash (MD5, SHA256)",
                },
            },
            "required": ["file_path"],
        },
        category="system",
    )
    async def _get_file_info(**kwargs):
        return await get_file_info(**kwargs)

    @registry.register(
        name="get_directory_tree",
        description="Get directory tree structure.",
        parameters={
            "type": "object",
            "properties": {
                "directory_path": {
                    "type": "string",
                    "description": "Path to the directory",
                },
                "max_depth": {
                    "type": "integer",
                    "default": 3,
                    "description": "Maximum depth to traverse",
                },
                "include_files": {
                    "type": "boolean",
                    "default": True,
                    "description": "Whether to include files in the tree",
                },
            },
            "required": ["directory_path"],
        },
        category="system",
    )
    async def _get_directory_tree(**kwargs):
        return await get_directory_tree(**kwargs)

    # ---------------------------------------------------------------------------
    # Scheduling Tools
    # ---------------------------------------------------------------------------

    @registry.register(
        name="schedule_task",
        description=(
            "Compatibility alias for the persistent automation engine. Schedule an Agent "
            "prompt for real background execution; run failures are recorded and never "
            "reported as successful. Prefer automation_create for new workflows."
        ),
        parameters={
            "type": "object",
            "properties": {
                "task": {
                    "type": "string",
                    "description": "Task description or command to execute",
                },
                "delay": {
                    "type": "number",
                    "description": "Delay in seconds before execution (mutually exclusive with 'at')",
                },
                "at": {
                    "type": "string",
                    "description": "ISO format datetime string for execution time (mutually exclusive with 'delay')",
                },
                "interval": {
                    "type": "number",
                    "description": "If provided, repeat task at this interval (in seconds)",
                },
            },
            "required": ["task"],
        },
        category="scheduling",
    )
    async def _schedule_task(**kwargs):
        return await schedule_task(**kwargs)

    @registry.register(
        name="list_tasks",
        description="List all scheduled tasks.",
        parameters={
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "description": "Filter by status (e.g., 'scheduled', 'completed')",
                },
            },
        },
        category="scheduling",
    )
    async def _list_tasks(**kwargs):
        return await list_tasks(**kwargs)

    @registry.register(
        name="cancel_task",
        description="Cancel a scheduled task.",
        parameters={
            "type": "object",
            "properties": {
                "task_id": {
                    "type": "string",
                    "description": "Task identifier",
                },
            },
            "required": ["task_id"],
        },
        category="scheduling",
    )
    async def _cancel_task(**kwargs):
        return await cancel_task(**kwargs)

    @registry.register(
        name="run_scheduled_task",
        description=(
            "Run a scheduled task immediately and return its real Agent result. "
            "Returns success=false when no executor is configured or execution fails."
        ),
        parameters={
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "Task identifier"},
            },
            "required": ["task_id"],
        },
        category="scheduling",
    )
    async def _run_scheduled_task(**kwargs):
        return await run_task(**kwargs)

    # ---------------------------------------------------------------------------
    # Notification Tools
    # ---------------------------------------------------------------------------

    @registry.register(
        name="send_notification",
        description="Send a notification (desktop, email, or webhook).",
        parameters={
            "type": "object",
            "properties": {
                "message": {
                    "type": "string",
                    "description": "Notification message",
                },
                "title": {
                    "type": "string",
                    "description": "Optional notification title",
                },
                "method": {
                    "type": "string",
                    "enum": ["desktop", "email", "webhook"],
                    "default": "desktop",
                    "description": "Notification method",
                },
            },
            "required": ["message"],
        },
        category="notification",
    )
    async def _send_notification(**kwargs):
        return await send_notification(**kwargs)

    @registry.register(
        name="send_alert",
        description="Send an alert notification with severity level.",
        parameters={
            "type": "object",
            "properties": {
                "alert": {
                    "type": "string",
                    "description": "Alert message",
                },
                "severity": {
                    "type": "string",
                    "enum": ["info", "warning", "error", "critical"],
                    "default": "info",
                    "description": "Alert severity",
                },
            },
            "required": ["alert"],
        },
        category="notification",
    )
    async def _send_alert(**kwargs):
        return await send_alert(**kwargs)

    # ---------------------------------------------------------------------------
    # Automation Tools (scheduled background tasks)
    # ---------------------------------------------------------------------------

    @registry.register(
        name="automation_create",
        description=(
            "Create a scheduled automation that runs a prompt on a timer in the background, "
            "without you being present. Use this when the user wants a recurring or future "
            "task: daily briefings, periodic reports, reminders, monitoring, etc. "
            "schedule_type: 'once' (needs 'at' as ISO datetime), 'interval' (needs "
            "'interval_seconds'), 'daily' (needs 'hour'/'minute'), or 'weekly' (needs "
            "'weekdays' as a list 0=Mon..6=Sun plus 'hour'/'minute')."
        ),
        parameters={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Human-readable name for the automation"},
                "prompt": {"type": "string", "description": "The instruction to run when it fires"},
                "schedule_type": {
                    "type": "string",
                    "enum": ["once", "interval", "daily", "weekly"],
                    "default": "daily",
                },
                "at": {
                    "type": "string",
                    "description": "For 'once': ISO datetime, e.g. 2026-08-12T09:00:00",
                },
                "interval_seconds": {
                    "type": "integer",
                    "description": "For 'interval': seconds between runs",
                },
                "hour": {"type": "integer", "description": "For daily/weekly: hour 0-23"},
                "minute": {"type": "integer", "description": "For daily/weekly: minute 0-59"},
                "weekdays": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": "For weekly: days 0=Mon..6=Sun",
                },
                "notify": {
                    "type": "boolean",
                    "default": False,
                    "description": "If true, send a notification with the result when it runs",
                },
                "enabled": {"type": "boolean", "default": True},
            },
            "required": ["prompt"],
        },
        category="automation",
    )
    async def _automation_create(**kwargs):
        from entelechy.automation.engine import get_engine

        engine = get_engine()
        at = None
        if kwargs.get("at"):
            try:
                at = datetime.fromisoformat(kwargs["at"]).timestamp()
            except ValueError:
                return {"success": False, "error": f"invalid 'at' datetime: {kwargs['at']}"}
        try:
            a = await engine.create(
                name=kwargs.get("name", "") or (kwargs.get("prompt", "")[:30]),
                prompt=kwargs.get("prompt", ""),
                schedule_type=kwargs.get("schedule_type", "daily"),
                at=at,
                interval_seconds=kwargs.get("interval_seconds"),
                hour=kwargs.get("hour"),
                minute=kwargs.get("minute"),
                weekdays=kwargs.get("weekdays"),
                enabled=bool(kwargs.get("enabled", True)),
                notify=bool(kwargs.get("notify", False)),
            )
        except ValueError as exc:
            return {"success": False, "error": str(exc)}
        return {
            "success": True,
            "id": a.id,
            "name": a.name,
            "schedule_type": a.schedule_type,
            "next_run": datetime.fromtimestamp(a.next_run).isoformat() if a.next_run else None,
            "message": f"自动化已创建：{a.name}",
        }
