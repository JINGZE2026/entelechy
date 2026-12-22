"""Agent-exposed tools for the remote access bridge (P2-2).

These let the agent inspect remote state, pair a device, switch modes, generate
a QR code, and deliver / fetch "phone → desktop" tasks via the push inbox.
The actual device-token gating lives in ``RemoteGateway``; the tools accept an
optional ``token`` so a paired session can drive them programmatically.
"""
from __future__ import annotations

from typing import Optional

from entelechy.remote.gateway import get_remote_gateway


async def remote_status(**kwargs) -> dict:
    """Show remote-access status: mode, pairing, url, queue length."""
    gw = get_remote_gateway()
    return gw.status()


async def remote_pair(**kwargs) -> dict:
    """Pair a new remote device — mints a device token + short pairing code."""
    gw = get_remote_gateway()
    return gw.pair()


async def remote_set_mode(
    mode: str = "off",
    relay_url: str = "",
    token: str = "",
    **kwargs,
) -> dict:
    """Switch remote mode: off | lan | relay. Requires the device token."""
    gw = get_remote_gateway()
    return gw.set_mode(mode, relay_url or None, token or None)


async def remote_qr(**kwargs) -> dict:
    """Generate a QR code (data URI) for the current remote URL (scan from phone)."""
    gw = get_remote_gateway()
    return gw.qr()


async def remote_push(task: str = "", token: str = "", from_device: str = "phone", **kwargs) -> dict:
    """Push a task into the inbox (simulates a phone sending a command)."""
    gw = get_remote_gateway()
    return gw.push(task, token or None, from_device)


async def remote_pull(token: str = "", clear: bool = False, **kwargs) -> dict:
    """Fetch queued remote tasks. Set clear=true to drain the inbox."""
    gw = get_remote_gateway()
    return gw.pull(token or None, bool(clear))


async def remote_execute(task_id: str = "", token: str = "", **kwargs) -> dict:
    """Claim one queued remote task; API clients execute it through /remote/execute."""
    gw = get_remote_gateway()
    return gw.claim(task_id, token or None)
