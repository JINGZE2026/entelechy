"""WeChat iLink Bot API client (official ClawBot protocol).

WeChat's official personal-account bot bridge: ``https://ilinkai.weixin.qq.com``
— a pure HTTP/JSON protocol (no WebSocket, no PC/WeChat online, no reverse
engineering). This client implements the three flows Entelechy needs:

1. **QR binding** — ``get_bot_qrcode`` returns a token + QR content URL; the
   user scans it with WeChat, then ``get_qrcode_status`` polls until
   ``status == "confirmed"`` and yields the bot credentials (bot_token,
   ilink_bot_id, ilink_user_id, baseurl).
2. **Long-poll receive** — ``getupdates`` holds the connection (up to ~35s),
   returning user messages plus an opaque cursor (``get_updates_buf``) that
   MUST be echoed back to avoid duplicates; persist it across restarts.
3. **Reply** — ``sendmessage`` echoes the per-message ``context_token`` back
   to associate the reply with the correct conversation window.

Auth headers on runtime calls::

    AuthorizationType: ilink_bot_token
    Authorization: Bearer {bot_token}
    X-WECHAT-UIN: base64(random uint32)   # anti-replay, changes every call

Reference: github.com/epiral/weixin-bot PROTOCOL.md + tencent openclaw-weixin.
"""
from __future__ import annotations

import base64
import json
import logging
import random
import struct
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

BASE_URL = "https://ilinkai.weixin.qq.com"
CHANNEL_VERSION = "2.1.1"


def _uin() -> str:
    """X-WECHAT-UIN: base64 of a random uint32 (changes every request)."""
    return base64.b64encode(struct.pack("<I", random.getrandbits(32))).decode("ascii")


class ILinkError(Exception):
    """Raised for protocol-level failures (ret != 0 / session expired)."""


def _request(
    url: str,
    method: str = "GET",
    payload: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 45.0,
) -> tuple[int, Any]:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "Entelechy/1.0",
            **(headers or {}),
        },
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace") or "{}"
            try:
                return resp.status, json.loads(raw)
            except json.JSONDecodeError:
                return resp.status, {"_raw": raw[:500]}
    except urllib.error.HTTPError as exc:
        raw = ""
        try:
            raw = exc.read().decode("utf-8", "replace")[:500]
        except Exception:
            pass
        try:
            return exc.code, json.loads(raw) if raw else {"error": str(exc)}
        except json.JSONDecodeError:
            return exc.code, {"error": str(exc), "_raw": raw}
    except Exception as exc:
        return 0, {"error": str(exc)}


class ILinkClient:
    """Stateless client for the iLink protocol (all calls are async-safe via
    asyncio.to_thread at the caller level)."""

    def __init__(
        self,
        bot_token: Optional[str] = None,
        baseurl: Optional[str] = None,
    ) -> None:
        self.bot_token = bot_token
        self.baseurl = (baseurl or BASE_URL).rstrip("/")

    # ------------------------------------------------------------ auth
    def _headers(self) -> Dict[str, str]:
        h: Dict[str, str] = {}
        if self.bot_token:
            h["AuthorizationType"] = "ilink_bot_token"
            h["Authorization"] = f"Bearer {self.bot_token}"
            h["X-WECHAT-UIN"] = _uin()
        return h

    # ------------------------------------------------------- QR binding
    async def get_bot_qrcode(self) -> Dict[str, Any]:
        """Step 1: request a binding QR. Returns {qrcode, qrcode_img_content}."""
        status, body = await asyncio_to_thread(
            _request,
            f"{BASE_URL}/ilink/bot/get_bot_qrcode?bot_type=3",
        )
        if status != 200:
            return {"ok": False, "error": f"HTTP {status}: {body.get('error', body)}"}
        qr = body.get("qrcode") or body.get("qrcode_img_content")
        if not qr:
            return {"ok": False, "error": f"iLink 未返回二维码: {str(body)[:200]}"}
        return {
            "ok": True,
            "qrcode": body["qrcode"],
            "qrcode_img_content": body.get("qrcode_img_content", ""),
        }

    async def get_qrcode_status(self, qrcode: str) -> Dict[str, Any]:
        """Step 2: poll scan status → 'wait' | 'scaned' | 'confirmed' | 'expired'."""
        status, body = await asyncio_to_thread(
            _request,
            f"{BASE_URL}/ilink/bot/get_qrcode_status?qrcode={qrcode}",
            headers={"iLink-App-ClientVersion": "1"},
        )
        if status != 200:
            return {"ok": False, "error": f"HTTP {status}", "status": "error"}
        st = body.get("status", "error")
        out: Dict[str, Any] = {"ok": True, "status": st}
        if st == "confirmed":
            out.update(
                {
                    "bot_token": body.get("bot_token"),
                    "ilink_bot_id": body.get("ilink_bot_id"),
                    "ilink_user_id": body.get("ilink_user_id"),
                    "baseurl": body.get("baseurl", BASE_URL),
                }
            )
        return out

    # ------------------------------------------------------ long poll RX
    async def get_updates(self, buf: str = "") -> Dict[str, Any]:
        """Long-poll for new messages. Echo back the cursor from the previous
        call. Returns {ret, msgs, get_updates_buf, longpolling_timeout_ms}."""
        status, body = await asyncio_to_thread(
            _request,
            f"{self.baseurl}/ilink/bot/getupdates",
            method="POST",
            payload={"get_updates_buf": buf or "", "base_info": {"channel_version": CHANNEL_VERSION}},
            headers=self._headers(),
            timeout=45.0,
        )
        if status != 200:
            return {"ok": False, "error": f"HTTP {status}: {body}"}
        if body.get("ret") not in (0, None):
            err = body.get("errmsg") or body.get("error") or str(body)[:200]
            if body.get("errcode") == -14 or "expired" in str(body).lower():
                return {"ok": False, "session_expired": True, "error": err}
            return {"ok": False, "error": err}
        return {
            "ok": True,
            "msgs": body.get("msgs", []),
            "buf": body.get("get_updates_buf", buf),
            "timeout_ms": body.get("longpolling_timeout_ms", 35000),
        }

    # ---------------------------------------------------------- send
    async def send_message(
        self,
        to_user_id: str,
        context_token: str,
        text: str,
        client_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Reply to a user message. context_token MUST be the one received in
        the inbound message (echo back verbatim)."""
        payload = {
            "msg": {
                "from_user_id": "",
                "to_user_id": to_user_id,
                "client_id": client_id or f"entelechy_{int(time.time())}",
                "message_type": 2,  # BOT
                "message_state": 2,  # FINISH
                "context_token": context_token,
                "item_list": [{"type": 1, "text_item": {"text": text[:4000]}}],
            },
            "base_info": {"channel_version": CHANNEL_VERSION},
        }
        status, body = await asyncio_to_thread(
            _request,
            f"{self.baseurl}/ilink/bot/sendmessage",
            method="POST",
            payload=payload,
            headers=self._headers(),
            timeout=20.0,
        )
        if status != 200:
            return {"ok": False, "error": f"HTTP {status}: {body}"}
        if isinstance(body, dict) and body.get("ret") not in (0, None):
            err = body.get("errmsg") or str(body)[:200]
            if body.get("errcode") == -14:
                return {"ok": False, "session_expired": True, "error": err}
            return {"ok": False, "error": err}
        return {"ok": True, "sent": True}

    async def send_typing(self, ilink_user_id: str, ticket: str, status: int = 1) -> Dict[str, Any]:
        """Show/hide the 'typing…' indicator (1 = start, 2 = cancel)."""
        payload = {
            "ilink_user_id": ilink_user_id,
            "typing_ticket": ticket,
            "status": status,
            "base_info": {"channel_version": CHANNEL_VERSION},
        }
        status, body = await asyncio_to_thread(
            _request,
            f"{self.baseurl}/ilink/bot/sendtyping",
            method="POST",
            payload=payload,
            headers=self._headers(),
            timeout=15.0,
        )
        return {"ok": status == 200, "body": body}

    async def get_config(self, ilink_user_id: str, context_token: str) -> Dict[str, Any]:
        """Fetch a typing ticket for a conversation."""
        payload = {
            "ilink_user_id": ilink_user_id,
            "context_token": context_token,
            "base_info": {"channel_version": CHANNEL_VERSION},
        }
        status, body = await asyncio_to_thread(
            _request,
            f"{self.baseurl}/ilink/bot/getconfig",
            method="POST",
            payload=payload,
            headers=self._headers(),
            timeout=15.0,
        )
        return {"ok": status == 200, "body": body}


# tiny helper so the module stays importable without asyncio at top-level
import asyncio  # noqa: E402


async def asyncio_to_thread(fn, *args, **kwargs):  # pragma: no cover - trivial
    return await asyncio.to_thread(fn, *args, **kwargs)
