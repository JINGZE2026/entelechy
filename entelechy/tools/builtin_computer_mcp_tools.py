"""Desktop computer-use and MCP connector tools.

Extracted from entelechy.tools.register_builtin_tools; call order preserves
the original tool registration order.
"""
from __future__ import annotations

from entelechy.tools.registry import ToolRegistry


def register_computer_mcp_tools(registry: ToolRegistry) -> None:
    from entelechy.tools import (
        app_activate,
        computer_use_status,
        keyboard_hotkey,
        keyboard_type,
        mouse_drag,
        ui_action,
        ui_inspect,
        window_list,
    )

    @registry.register(
        name="mouse_drag",
        description=(
            "Press at (x1, y1), drag smoothly to (x2, y2) and release (logical screen points). "
            "Use for selecting text, moving windows, sliders or drag-and-drop."
        ),
        parameters={
            "type": "object",
            "properties": {
                "x1": {"type": "number", "description": "Start x coordinate"},
                "y1": {"type": "number", "description": "Start y coordinate"},
                "x2": {"type": "number", "description": "End x coordinate"},
                "y2": {"type": "number", "description": "End y coordinate"},
                "duration": {"type": "number", "default": 0.3, "description": "Drag duration in seconds"},
                "button": {"type": "string", "enum": ["left", "right"], "default": "left"},
            },
            "required": ["x1", "y1", "x2", "y2"],
        },
        requires_confirm=True,
        category="computer_use",
    )
    async def _mouse_drag(**kwargs):
        return await mouse_drag(
            x1=float(kwargs["x1"]),
            y1=float(kwargs["y1"]),
            x2=float(kwargs["x2"]),
            y2=float(kwargs["y2"]),
            duration=float(kwargs.get("duration") or 0.3),
            button=kwargs.get("button", "left"),
        )

    @registry.register(
        name="keyboard_type",
        description=(
            "Type a Unicode string into the currently focused field. method=auto (default) "
            "uses clipboard paste (pbcopy + cmd+v, restoring the clipboard) for long or "
            "non-ASCII text, and per-character Unicode events otherwise; method=type forces "
            "character typing, method=paste forces clipboard paste."
        ),
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Text to type"},
                "method": {
                    "type": "string",
                    "enum": ["auto", "type", "paste"],
                    "default": "auto",
                    "description": "Input method: auto | type | paste",
                },
            },
            "required": ["text"],
        },
        requires_confirm=True,
        category="computer_use",
    )
    async def _keyboard_type(**kwargs):
        return await keyboard_type(text=kwargs["text"], method=kwargs.get("method", "auto"))

    @registry.register(
        name="keyboard_hotkey",
        description=(
            "Send a hotkey, e.g. 'cmd+c', 'cmd+shift+p', 'ctrl+up'. "
            "Special keys: return/tab/space/delete/escape/up/down/left/right/f1-f12."
        ),
        parameters={
            "type": "object",
            "properties": {
                "spec": {"type": "string", "description": "Hotkey spec, e.g. cmd+c"},
            },
            "required": ["spec"],
        },
        requires_confirm=True,
        category="computer_use",
    )
    async def _keyboard_hotkey(**kwargs):
        return await keyboard_hotkey(spec=kwargs["spec"])

    @registry.register(
        name="app_activate",
        description="Bring an app to the foreground by display name (e.g. 'Safari').",
        parameters={
            "type": "object",
            "properties": {
                "app_name": {"type": "string", "description": "App display name"},
            },
            "required": ["app_name"],
        },
        requires_confirm=True,
        category="computer_use",
    )
    async def _app_activate(**kwargs):
        return await app_activate(app_name=kwargs["app_name"])

    @registry.register(
        name="window_list",
        description=(
            "List on-screen windows (front-to-back) with app name, title, pid and logical "
            "bounds. Read-only; works with Screen Recording permission (titles may be empty "
            "without it). Use it to find which app/window to operate or to get a pid for ui_inspect."
        ),
        parameters={
            "type": "object",
            "properties": {
                "app": {"type": "string", "description": "Optional app-name substring filter (e.g. 'Finder')"},
                "limit": {"type": "integer", "default": 20, "description": "Max windows to return (1-100)"},
                "include_all": {
                    "type": "boolean",
                    "default": False,
                    "description": "Include panels/menubar layers (default: normal windows only)",
                },
            },
        },
        category="computer_use",
    )
    async def _window_list(**kwargs):
        return await window_list(
            app=kwargs.get("app"),
            limit=int(kwargs.get("limit") or 20),
            include_all=bool(kwargs.get("include_all")),
        )

    @registry.register(
        name="ui_inspect",
        description=(
            "Read the macOS accessibility tree of the frontmost app (or a pid from "
            "window_list): returns indexed UI elements with role, title, value, description, "
            "logical-point bounds, enabled/focused. Prefer this over pure vision to locate "
            "buttons/fields, then call ui_action(index, ...) or mouse_click at bounds center. "
            "Requires Accessibility permission; pass query to filter."
        ),
        parameters={
            "type": "object",
            "properties": {
                "pid": {"type": "integer", "description": "Optional target app pid (default: frontmost app)"},
                "max_elements": {"type": "integer", "default": 80, "description": "Max elements (1-300)"},
                "max_depth": {"type": "integer", "default": 8, "description": "Max tree depth (1-12)"},
                "query": {"type": "string", "description": "Optional case-insensitive filter over role/title/value/description"},
            },
        },
        category="computer_use",
    )
    async def _ui_inspect(**kwargs):
        return await ui_inspect(
            pid=kwargs.get("pid"),
            max_elements=int(kwargs.get("max_elements") or 80),
            max_depth=int(kwargs.get("max_depth") or 8),
            query=kwargs.get("query"),
        )

    @registry.register(
        name="ui_action",
        description=(
            "Act on an element returned by the latest ui_inspect: action=press (AXPress) | "
            "focus | set_value (requires value). Uses the element index from ui_inspect."
        ),
        parameters={
            "type": "object",
            "properties": {
                "index": {"type": "integer", "description": "Element index from the latest ui_inspect"},
                "action": {
                    "type": "string",
                    "enum": ["press", "focus", "set_value"],
                    "default": "press",
                },
                "value": {"type": "string", "description": "Value for set_value"},
            },
            "required": ["index"],
        },
        requires_confirm=True,
        category="computer_use",
    )
    async def _ui_action(**kwargs):
        return await ui_action(
            index=int(kwargs["index"]),
            action=kwargs.get("action", "press"),
            value=kwargs.get("value"),
        )

    @registry.register(
        name="computer_use_status",
        description=(
            "Report computer-use capability: platform support, Screen Recording / "
            "Accessibility permissions, display sizes/scale, frontmost app and cursor. "
            "Call before using screen_capture / mouse / keyboard / window / ui tools. "
            "Pass prompt=true to trigger the macOS permission prompts that add this app to "
            "the Screen Recording / Accessibility lists in System Settings."
        ),
        parameters={
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "boolean",
                    "default": False,
                    "description": "Trigger macOS Screen Recording + Accessibility permission prompts",
                },
            },
        },
        category="computer_use",
    )
    async def _computer_use_status(**kwargs):
        return computer_use_status(prompt=bool(kwargs.get("prompt")))

    # ---------------------------------------------------------------------------
    # P2-1: MCP 连接器（服务器配置在能力中心 / ~/.config/entelechy/mcp_servers.json）
    # ---------------------------------------------------------------------------

    @registry.register(
        name="mcp_list_tools",
        description=(
            "List configured MCP connector servers and their tools. Call this before "
            "mcp_call_tool when the task needs an external service (Feishu/Notion/database/etc.)."
        ),
        parameters={
            "type": "object",
            "properties": {
                "server": {"type": "string", "description": "Optional server name filter"},
            },
        },
        category="mcp",
    )
    async def _mcp_list_tools(**kwargs):
        from entelechy.tools.mcp_runtime import get_runtime

        servers = await get_runtime().list_servers()
        server = str(kwargs.get("server") or "").strip()
        if server:
            servers = [s for s in servers if s["name"] == server]
        return {
            "success": True,
            "servers": [
                {
                    "name": s["name"],
                    "transport": s["transport"],
                    "connected": s["connected"],
                    "tool_count": s["tool_count"],
                }
                for s in servers
            ],
            "tools": [
                {"server": s["name"], "tool": t["name"], "description": t["description"]}
                for s in servers
                for t in s["tools"]
            ],
        }

    @registry.register(
        name="mcp_call_tool",
        description=(
            "Invoke a tool on a configured MCP connector server. Pass server, tool (name from "
            "mcp_list_tools) and arguments as a JSON object."
        ),
        parameters={
            "type": "object",
            "properties": {
                "server": {"type": "string", "description": "MCP server name"},
                "tool": {"type": "string", "description": "Tool name on that server"},
                "arguments": {"type": "object", "description": "Arguments object for the MCP tool"},
            },
            "required": ["server", "tool"],
        },
        category="mcp",
    )
    async def _mcp_call_tool(**kwargs):
        from entelechy.tools.mcp_runtime import get_runtime

        server = str(kwargs.get("server") or "").strip()
        tool = str(kwargs.get("tool") or "").strip()
        arguments = kwargs.get("arguments") or {}
        if not isinstance(arguments, dict):
            arguments = {}
        if not server or not tool:
            return {"success": False, "error": "server and tool are required"}
        try:
            result = await get_runtime().call_tool(server, tool, arguments)
            return {"success": True, "server": server, "tool": tool, "result": result}
        except Exception as exc:
            return {"success": False, "error": f"{type(exc).__name__}: {exc}"}
