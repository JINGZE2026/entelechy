"""Agent-exposed tools for the message gateway (WeChat / Feishu / WeCom /
DingTalk push).

These let the agent check binding status and push notifications to the
user's phone via the default bound channel — e.g. after finishing a long
task, or when a monitored condition fires.
"""
from __future__ import annotations

from typing import Any

from entelechy.gateway.manager import get_gateway


async def gateway_status(**kwargs) -> dict:
    """Show gateway binding status: which channels are bound, enabled, tested."""
    gw = get_gateway()
    st = gw.status()
    return {
        "ok": True,
        "default": st.get("default"),
        "bound": [
            {"id": cid, "label": ch["label"], "enabled": ch["enabled"], "tested_ok": ch["tested_ok"]}
            for cid, ch in st["channels"].items()
            if ch["bound"]
        ],
        "log_count": st.get("log_count"),
    }


async def gateway_send(
    message: str = "",
    title: str = "Entelechy 通知",
    channel: str = "",
    **kwargs,
) -> dict[str, Any]:
    """Send a push notification to the user's phone via the bound gateway
    channel (WeChat / Feishu / WeCom / DingTalk). `channel` may be
    "serverchan" | "pushplus" | "wecom" | "feishu" | "dingtalk"; empty uses the
    default bound channel."""
    gw = get_gateway()
    if not gw.bound_count():
        return {"ok": False, "error": "未绑定任何网关通道，请先在「网关」面板配置（微信扫码或 webhook）"}
    if not message.strip():
        return {"ok": False, "error": "message is required"}
    if channel:
        return await gw.send(channel, title, message)
    return await gw.send_default(title, message)
