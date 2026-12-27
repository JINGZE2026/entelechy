"""Automation and git tools.

Extracted from entelechy.tools.register_builtin_tools; call order preserves
the original tool registration order.
"""
from __future__ import annotations

from entelechy.tools.registry import ToolRegistry


def register_automation_git_tools(registry: ToolRegistry) -> None:
    from entelechy.tools import (
        datetime,
        git_add,
        git_diff,
        git_log,
        git_status,
        web_form_submit,
        web_interact,
        web_take_snapshot,
        web_wait_for_element,
    )

    @registry.register(
        name="automation_list",
        description="List all scheduled automations (id, name, schedule, next run, status).",
        parameters={"type": "object", "properties": {}},
        category="automation",
    )
    async def _automation_list(**kwargs):
        from entelechy.automation.engine import get_engine

        engine = get_engine()
        items = await engine.list_all()
        return {
            "count": len(items),
            "automations": [
                {
                    "id": a.id,
                    "name": a.name,
                    "schedule_type": a.schedule_type,
                    "enabled": a.enabled,
                    "next_run": datetime.fromtimestamp(a.next_run).isoformat() if a.next_run else None,
                    "last_status": a.last_status,
                }
                for a in items
            ],
        }

    @registry.register(
        name="automation_delete",
        description="Delete a scheduled automation by id.",
        parameters={
            "type": "object",
            "properties": {"auto_id": {"type": "string", "description": "Automation id"}},
            "required": ["auto_id"],
        },
        category="automation",
    )
    async def _automation_delete(**kwargs):
        from entelechy.automation.engine import get_engine

        engine = get_engine()
        ok = await engine.delete(kwargs.get("auto_id", ""))
        return {"deleted": ok}

    @registry.register(
        name="automation_run",
        description="Run a scheduled automation immediately, regardless of its schedule.",
        parameters={
            "type": "object",
            "properties": {"auto_id": {"type": "string", "description": "Automation id"}},
            "required": ["auto_id"],
        },
        category="automation",
    )
    async def _automation_run(**kwargs):
        from entelechy.automation.engine import get_engine

        engine = get_engine()
        a = await engine.force_run(kwargs.get("auto_id", ""))
        if a is None:
            return {"success": False, "error": "automation not found"}
        last = a.runs[0] if a.runs else None
        return {
            "success": True,
            "id": a.id,
            "last_status": a.last_status,
            "last_output": last.output[:800] if last else "",
        }

    # ---------------------------------------------------------------------------
    # Enhanced Web Interaction (merged: 原 web_interact / web_form_submit /
    # web_wait_for_element / web_take_snapshot 四个 WebBridge 工具合并为一个入口)
    # ---------------------------------------------------------------------------

    @registry.register(
        name="browser_interact",
        description=(
            "Interact with the current web page: action=click|fill|scroll|wait|execute_js|"
            "snapshot|wait_for_element|submit_form. Prefers the desktop browser tab (WKWebView), "
            "then the Playwright engine, then WebBridge. Use snapshot to read the page, "
            "execute_js for custom DOM work, submit_form for multi-field forms."
        ),
        parameters={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "click", "fill", "scroll", "wait", "execute_js",
                        "snapshot", "wait_for_element", "submit_form",
                    ],
                    "description": "Action to perform",
                },
                "selector": {
                    "type": "string",
                    "description": "CSS selector for target element (click/fill/wait_for_element)",
                },
                "value": {
                    "type": "string",
                    "description": "Value for the action (text to fill, JS code, scroll pixels, wait seconds)",
                },
                "timeout": {
                    "type": "integer",
                    "default": 10,
                    "description": "Max wait seconds for wait_for_element",
                },
                "form_selector": {
                    "type": "string",
                    "description": "CSS selector for the form element (submit_form)",
                },
                "form_data": {
                    "type": "object",
                    "description": "Dict of field selector -> value (submit_form)",
                },
                "submit_selector": {
                    "type": "string",
                    "description": "CSS selector for submit button (submit_form, optional)",
                },
            },
            "required": ["action"],
        },
        category="browser",
    )
    async def _browser_interact(**kwargs):
        action = str(kwargs.get("action") or "").strip().lower()
        selector = kwargs.get("selector")
        value = kwargs.get("value")
        if action == "snapshot":
            return await web_take_snapshot()
        if action == "wait_for_element":
            if not selector:
                return {"success": False, "error": "Selector required for wait_for_element action"}
            return await web_wait_for_element(selector=selector, timeout=int(kwargs.get("timeout") or 10))
        if action == "submit_form":
            if not kwargs.get("form_selector") or not kwargs.get("form_data"):
                return {"success": False, "error": "form_selector and form_data required for submit_form action"}
            return await web_form_submit(
                form_selector=kwargs["form_selector"],
                form_data=kwargs["form_data"],
                submit_selector=kwargs.get("submit_selector"),
            )
        return await web_interact(action=action, selector=selector, value=value)

    # ---- Git tools ----

    @registry.register(
        name="git_status",
        description="Show working tree status: branch, staged/unstaged/untracked files.",
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Repository root path (defaults to cwd)",
                },
            },
        },
        category="git",
    )
    async def _git_status(**kwargs):
        return await git_status(**kwargs)

    @registry.register(
        name="git_diff",
        description="Show changes (unstaged by default, or staged with staged=true).",
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Repository root path",
                },
                "staged": {
                    "type": "boolean",
                    "default": False,
                    "description": "Show staged changes (--cached)",
                },
                "file": {
                    "type": "string",
                    "description": "Specific file to diff",
                },
            },
        },
        category="git",
    )
    async def _git_diff(**kwargs):
        return await git_diff(**kwargs)

    @registry.register(
        name="git_log",
        description="Show commit history.",
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Repository root path",
                },
                "n": {
                    "type": "integer",
                    "default": 10,
                    "description": "Number of commits to show",
                },
                "oneline": {
                    "type": "boolean",
                    "default": True,
                    "description": "Use --oneline format",
                },
            },
        },
        category="git",
    )
    async def _git_log(**kwargs):
        return await git_log(**kwargs)

    @registry.register(
        name="git_add",
        description="Stage files for commit.",
        parameters={
            "type": "object",
            "properties": {
                "files": {
                    "type": "array",
                    "items": {"type": "string"},
                    "default": ["."],
                    "description": "File paths to add (default: all)",
                },
                "path": {
                    "type": "string",
                    "description": "Repository root path",
                },
            },
        },
        requires_confirm=True,
        category="git",
    )
    async def _git_add(**kwargs):
        return await git_add(**kwargs)
