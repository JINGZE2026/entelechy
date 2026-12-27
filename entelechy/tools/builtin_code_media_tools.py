"""Code-session, voice, media, remote and gateway tools.

Extracted from entelechy.tools.register_builtin_tools; call order preserves
the original tool registration order.
"""
from __future__ import annotations

from entelechy.tools.registry import ToolRegistry


def register_code_media_tools(registry: ToolRegistry) -> None:
    from entelechy.tools import (
        gateway_send,
        gateway_status,
        model3d_generate,
        mouse_click,
        mouse_move,
        mouse_scroll,
        remote_execute,
        remote_pair,
        remote_pull,
        remote_push,
        remote_qr,
        remote_set_mode,
        remote_status,
        screen_capture,
    )

    @registry.register(
        name="model3d_generate",
        description=(
            "Generate a 3D model from a text prompt. Offline path emits a real, openable "
            ".glb (a prompt-coloured cube); a cloud 3D service can be wired in for "
            "high-fidelity meshes. Use for 'make a 3D model / 生成 3D / 建个模型' requests. "
            "Returns a /generated/*.glb link."
        ),
        parameters={
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "string",
                    "description": "3D 模型描述",
                },
                "format": {
                    "type": "string",
                    "description": "输出格式，当前离线仅支持 glb",
                },
            },
            "required": ["prompt"],
        },
        category="multimodal",
    )
    async def _model3d_generate(**kwargs):
        return await model3d_generate(
            kwargs.get("prompt", ""), kwargs.get("format", "glb")
        )

    # ---------------------------------------------------------------------------
    # Remote access bridge Tools (P2-2): pair / mode / QR / push-inbox
    # ---------------------------------------------------------------------------

    @registry.register(
        name="remote_status",
        description="Show remote-access status (mode, pairing, url, pending task count).",
        parameters={"type": "object", "properties": {}},
        category="remote",
    )
    async def _remote_status(**kwargs):
        return await remote_status()

    @registry.register(
        name="remote_pair",
        description="Pair a new remote device — mints a device token + short pairing code for the phone.",
        parameters={"type": "object", "properties": {}},
        category="remote",
    )
    async def _remote_pair(**kwargs):
        return await remote_pair()

    @registry.register(
        name="remote_set_mode",
        description="Switch remote mode: off | lan | relay. LAN=scan QR on same WiFi; relay=cloud relay URL. Requires device_token.",
        parameters={
            "type": "object",
            "properties": {
                "mode": {"type": "string", "description": "off | lan | relay"},
                "relay_url": {"type": "string", "description": "中继服务器 URL（relay 模式必填）"},
                "token": {"type": "string", "description": "配对设备 token"},
            },
            "required": ["mode"],
        },
        category="remote",
    )
    async def _remote_set_mode(**kwargs):
        return await remote_set_mode(
            mode=kwargs.get("mode", "off"),
            relay_url=kwargs.get("relay_url", ""),
            token=kwargs.get("token", ""),
        )

    @registry.register(
        name="remote_qr",
        description="Generate a QR code (data URI) for the current remote URL — scan it from a phone to open the UI.",
        parameters={"type": "object", "properties": {}},
        category="remote",
    )
    async def _remote_qr(**kwargs):
        return await remote_qr()

    @registry.register(
        name="remote_push",
        description="Push a task into the inbox (simulates a phone sending a command to this desktop).",
        parameters={
            "type": "object",
            "properties": {
                "task": {"type": "string", "description": "要下发的任务/指令"},
                "token": {"type": "string", "description": "配对设备 token"},
                "from_device": {"type": "string", "description": "来源，默认 phone"},
            },
            "required": ["task"],
        },
        category="remote",
    )
    async def _remote_push(**kwargs):
        return await remote_push(
            task=kwargs.get("task", ""),
            token=kwargs.get("token", ""),
            from_device=kwargs.get("from_device", "phone"),
        )

    @registry.register(
        name="remote_pull",
        description="Fetch queued remote tasks (phone → desktop). Set clear=true to drain the inbox.",
        parameters={
            "type": "object",
            "properties": {
                "token": {"type": "string", "description": "配对设备 token"},
                "clear": {"type": "boolean", "description": "拉取后清空收件箱"},
            },
        },
        category="remote",
    )
    async def _remote_pull(**kwargs):
        return await remote_pull(
            token=kwargs.get("token", ""), clear=bool(kwargs.get("clear", False))
        )

    @registry.register(
        name="remote_execute",
        description="Claim one queued phone task for controlled desktop execution; requires the paired device token.",
        parameters={
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "收件箱任务 ID"},
                "token": {"type": "string", "description": "配对设备 token"},
            },
            "required": ["task_id"],
        },
        category="remote",
    )
    async def _remote_execute(**kwargs):
        return await remote_execute(
            task_id=kwargs.get("task_id", ""), token=kwargs.get("token", "")
        )

    # ---------------------------------------------------------------------------
    # Message gateway (微信 / 飞书 / 企业微信 / 钉钉推送)
    # ---------------------------------------------------------------------------

    @registry.register(
        name="gateway_status",
        description="Show message-gateway binding status (which WeChat/Feishu/WeCom/DingTalk channels are bound).",
        parameters={"type": "object", "properties": {}},
        category="notify",
    )
    async def _gateway_status(**kwargs):
        return await gateway_status()

    @registry.register(
        name="gateway_send",
        description=(
            "Push a notification to the user's phone via the bound gateway "
            "(WeChat Server酱/PushPlus, WeCom group robot, Feishu bot or DingTalk). "
            "Use after finishing long tasks or when a monitored condition fires."
        ),
        parameters={
            "type": "object",
            "properties": {
                "message": {"type": "string", "description": "通知正文"},
                "title": {"type": "string", "description": "通知标题（默认 Entelechy 通知）"},
                "channel": {
                    "type": "string",
                    "description": "serverchan | pushplus | wecom | feishu | dingtalk；留空用默认通道",
                },
            },
            "required": ["message"],
        },
        category="notify",
    )
    async def _gateway_send(**kwargs):
        return await gateway_send(
            message=kwargs.get("message", ""),
            title=kwargs.get("title", "Entelechy 通知"),
            channel=kwargs.get("channel", ""),
        )

    @registry.register(
        name="screen_capture",
        description=(
            "Capture the macOS screen (main display, or a region) to a PNG and return its path "
            "plus a /generated screenshot_url. The image is scaled to logical points so image "
            "pixel coordinates match mouse_click / mouse_drag coordinates 1:1. Also returns "
            "display bounds/scale, frontmost app and cursor position. Requires Screen "
            "Recording permission; check computer_use_status first."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Save path for the PNG (default: generated dir, served at /generated/)",
                },
                "region": {
                    "type": "string",
                    "description": "Optional region 'WxH+X+Y' in logical points, e.g. 800x600+100+100",
                },
            },
        },
        requires_confirm=True,
        category="computer_use",
    )
    async def _screen_capture(**kwargs):
        return await screen_capture(
            path=kwargs.get("path"),
            region=kwargs.get("region"),
            context=kwargs.get("context"),
        )

    @registry.register(
        name="mouse_move",
        description="Move the macOS mouse pointer to screen coordinates (x, y).",
        parameters={
            "type": "object",
            "properties": {
                "x": {"type": "number", "description": "Screen x coordinate"},
                "y": {"type": "number", "description": "Screen y coordinate"},
            },
            "required": ["x", "y"],
        },
        requires_confirm=True,
        category="computer_use",
    )
    async def _mouse_move(**kwargs):
        return await mouse_move(x=float(kwargs["x"]), y=float(kwargs["y"]))

    @registry.register(
        name="mouse_click",
        description=(
            "Click at screen coordinates (x, y). button: left|right, "
            "clicks: 1 single / 2 double. For GUI automation without APIs."
        ),
        parameters={
            "type": "object",
            "properties": {
                "x": {"type": "number", "description": "Screen x coordinate"},
                "y": {"type": "number", "description": "Screen y coordinate"},
                "button": {
                    "type": "string", "enum": ["left", "right"], "default": "left",
                },
                "clicks": {"type": "integer", "default": 1, "minimum": 1, "maximum": 3},
            },
            "required": ["x", "y"],
        },
        requires_confirm=True,
        category="computer_use",
    )
    async def _mouse_click(**kwargs):
        return await mouse_click(
            x=float(kwargs["x"]),
            y=float(kwargs["y"]),
            clicks=int(kwargs.get("clicks", 1)),
            button=kwargs.get("button", "left"),
        )

    @registry.register(
        name="mouse_scroll",
        description="Scroll vertically (delta_y > 0 up, < 0 down) or horizontally (delta_x) at the current or given position.",
        parameters={
            "type": "object",
            "properties": {
                "delta_y": {"type": "integer", "description": "Vertical scroll amount (positive = up)"},
                "delta_x": {"type": "integer", "default": 0, "description": "Optional horizontal scroll amount"},
                "x": {"type": "number", "description": "Optional x to scroll at"},
                "y": {"type": "number", "description": "Optional y to scroll at"},
            },
            "required": ["delta_y"],
        },
        requires_confirm=True,
        category="computer_use",
    )
    async def _mouse_scroll(**kwargs):
        return await mouse_scroll(
            delta_y=int(kwargs["delta_y"]),
            x=kwargs.get("x"),
            y=kwargs.get("y"),
            delta_x=int(kwargs.get("delta_x") or 0),
        )
