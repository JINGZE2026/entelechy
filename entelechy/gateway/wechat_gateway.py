"""Personal WeChat (个人微信) Gateway — multi-bridge integration.

WARNING: WeChat does NOT provide an official Bot API for personal accounts.
This gateway supports three bridge approaches:

1. **iLink Bot API (ilink)** — Official WeChat Bot platform (recommended)
   Best for: Any OS, no extra bridge service needed
   Requires: Scan QR code to bind via iLink API
   Features: Long-polling receive, text/file/image send, auto-reconnect

2. **WeChatFerry (wcferry)** — Windows-only, hooks into WeChat process
   Best for: Windows desktop users running WeChat natively
   Requires: wcferry Python package + running WeChat on Windows

3. **Webhook Bridge** — HTTP-based, works with any bridge service
   Best for: Linux/macOS, or when using third-party bridge services
   Examples: ComWeChatBotClient, wechaty, padlocal, etc.
   Any service that can POST messages to an HTTP endpoint.

Configuration (env vars or constructor):
- WECHAT_BRIDGE_MODE: "ilink", "wcferry" or "webhook" (default: "ilink")
- WECHAT_BRIDGE_URL: Webhook bridge outbound URL (for sending messages)
- WECHAT_WCFERRY_PORT: WeChatFerry WebSocket port (default: 10086)
- WECHAT_ILINK_ACCOUNT_ID: iLink bound account ID
- WECHAT_ILINK_TOKEN: iLink Bot token
- WECHAT_ILINK_HOME_CHANNEL: iLink home channel for sending messages

Webhook endpoints:
- POST /wechat/message  — Receive messages from bridge service
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import math
import os
import time
import urllib.parse
import uuid
from typing import Any

import httpx

from entelechy.gateway import GatewayHandler, IncomingMessage, OutgoingMessage

logger = logging.getLogger(__name__)

_ILINK_CDN_BASE_URL = "https://novac2c.cdn.weixin.qq.com/c2c"


def _encrypt_aes_ecb(plaintext: bytes, key_hex: str) -> bytes:
    """Encrypt iLink media with AES-128-ECB and PKCS7 padding."""
    try:
        # pycryptodome (not legacy pycrypto): bandit B413 false positive
        from Crypto.Cipher import AES  # nosec B413

        key = bytes.fromhex(key_hex)
        cipher = AES.new(key, AES.MODE_ECB)
        pad_len = 16 - (len(plaintext) % 16)
        return cipher.encrypt(plaintext + bytes([pad_len]) * pad_len)
    except ImportError:
        from cryptography.hazmat.backends import default_backend
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        key = bytes.fromhex(key_hex)
        pad_len = 16 - (len(plaintext) % 16)
        cipher = Cipher(algorithms.AES(key), modes.ECB(), backend=default_backend())
        encryptor = cipher.encryptor()
        return encryptor.update(plaintext + bytes([pad_len]) * pad_len) + encryptor.finalize()


class WeChatGateway(GatewayHandler):
    """Personal WeChat gateway via bridge services.

    Since WeChat has no official bot API, this gateway acts as an
    adapter between Entelechy and various WeChat bridge implementations.

    Two modes:
    1. **Webhook mode**: A bridge service (e.g., ComWeChatBotClient,
       wechaty-puppet-service) sends HTTP POST requests to this
       gateway with incoming messages, and we POST replies back to
       the bridge's HTTP endpoint. This is the recommended mode for
       production use.

    2. **WeChatFerry mode**: Connect to a WeChatFerry WebSocket
       server running alongside the WeChat desktop app on Windows.
       Messages are received and sent via WebSocket.

    Security note: Personal WeChat automation may violate WeChat's
    Terms of Service. Use at your own risk. For production use,
    consider 企业微信 (WeCom) instead.
    """

    def __init__(
        self,
        bridge_mode: str = "ilink",
        bridge_url: str = "",
        wcferry_host: str = "127.0.0.1",
        wcferry_port: int = 10086,
        host: str = "0.0.0.0",
        port: int = 8083,
        name: str = "wechat",
        bridge_secret: str = "",
        ilink_account_id: str = "",
        ilink_token: str = "",
        ilink_base_url: str = "https://ilinkai.weixin.qq.com",
        ilink_home_channel: str = "",
    ) -> None:
        self._bridge_mode = bridge_mode
        self._bridge_url = bridge_url.rstrip("/") if bridge_url else ""
        self._wcferry_host = wcferry_host
        self._wcferry_port = wcferry_port
        self._host = host
        self._port = port
        self._name = name
        self._bridge_secret = bridge_secret

        # iLink state
        self._ilink_account_id = ilink_account_id
        self._ilink_token = ilink_token
        self._ilink_base_url = ilink_base_url.rstrip("/") if ilink_base_url else "https://ilinkai.weixin.qq.com"
        self._ilink_home_channel = ilink_home_channel
        self._ilink_poll_task: asyncio.Task | None = None
        self._ilink_get_updates_buf: str = ""  # opaque cursor for long-poll
        self._ilink_qrcode_value: str = ""
        self._ilink_bind_time: float = 0.0  # timestamp of last successful bind
        self._ilink_user_id: str = ""  # ilink_user_id from bind response
        self._ilink_context_tokens: dict[str, str] = {}  # user_id -> context_token cache
        self._ilink_typing_tickets: dict[str, str] = {}  # user_id -> typing_ticket cache

        self._inbox: asyncio.Queue[IncomingMessage] = asyncio.Queue()

        # WeChatFerry WebSocket state
        self._ws: Any = None
        self._ws_task: asyncio.Task | None = None

        # aiohttp server state (webhook mode)
        self._app: Any = None
        self._runner: Any = None
        self._site: Any = None

        # Contact cache: wxid → nickname
        self._contacts: dict[str, str] = {}

    def get_name(self) -> str:
        return self._name

    # ------------------------------------------------------------------
    # Send — via bridge
    # ------------------------------------------------------------------

    async def send(self, message: OutgoingMessage) -> None:
        """Send a message to a WeChat user via the bridge.

        For webhook mode: POST to bridge_url/send
        For wcferry mode: send via WebSocket command
        """
        if self._bridge_mode == "wcferry":
            await self._send_wcferry(message)
        elif self._bridge_mode == "ilink":
            await self._send_ilink(message)
        else:
            await self._send_webhook(message)

    async def _send_webhook(self, message: OutgoingMessage) -> None:
        """Send via webhook bridge HTTP API."""
        if not self._bridge_url:
            logger.warning("WeChat: bridge_url not configured — cannot send message")
            return

        url = f"{self._bridge_url}/send"
        headers = {"Content-Type": "application/json"}
        if self._bridge_secret:
            headers["Authorization"] = f"Bearer {self._bridge_secret}"

        # Common payload format (compatible with most bridge services)
        payload = {
            "type": "text",
            "wxid": message.recipient_id,
            "content": message.content,
        }

        # Support for sending to chat rooms
        if "@" in message.recipient_id and message.metadata.get("at_user"):
            payload["at_user"] = message.metadata["at_user"]

        async with httpx.AsyncClient(timeout=15.0) as client:
            try:
                resp = await client.post(url, json=payload, headers=headers)
                resp.raise_for_status()
                logger.debug("WeChat: message sent to %s via webhook", message.recipient_id)
            except Exception as exc:
                logger.exception("WeChat webhook send error: %s", exc)

    async def _send_wcferry(self, message: OutgoingMessage) -> None:
        """Send via WeChatFerry WebSocket."""
        if self._ws is None or self._ws.closed:
            logger.warning("WeChat: WeChatFerry WebSocket not connected")
            return

        cmd = {
            "cmd": "send_txt",
            "data": {
                "wxid": message.recipient_id,
                "msg": message.content,
            },
        }

        try:
            import websockets
            await self._ws.send(json.dumps(cmd))
            logger.debug("WeChat: message sent to %s via wcferry", message.recipient_id)
        except Exception as exc:
            logger.exception("WeChat wcferry send error: %s", exc)

    # ------------------------------------------------------------------
    # iLink Bot API mode — protocol-compliant implementation
    # Reference: https://github.com/epiral/weixin-bot/blob/main/docs/protocol-spec.md
    # ------------------------------------------------------------------

    @staticmethod
    def _ilink_generate_uin() -> str:
        """Generate X-WECHAT-UIN: random uint32 → decimal string → base64."""
        import os as _os
        import base64 as _base64
        raw = int.from_bytes(_os.urandom(4), "big")
        return _base64.b64encode(str(raw).encode("utf-8")).decode("ascii")

    def _ilink_headers(self) -> dict[str, str]:
        """Build common iLink business request headers (Section 3.1)."""
        return {
            "Content-Type": "application/json",
            "AuthorizationType": "ilink_bot_token",
            "Authorization": f"Bearer {self._ilink_token}",
            "X-WECHAT-UIN": self._ilink_generate_uin(),
        }

    async def _send_ilink(self, message: OutgoingMessage) -> None:
        """Send a text message via iLink Bot API (Section 6)."""
        if not self._ilink_token or not self._ilink_account_id:
            logger.warning("WeChat iLink: token/account_id not configured — cannot send")
            return

        to_user_id = message.recipient_id or self._ilink_user_id
        if not to_user_id:
            logger.warning("WeChat iLink: no recipient_id — cannot send")
            return

        # Get context_token for this user (critical for message routing)
        context_token = self._ilink_context_tokens.get(to_user_id, "")

        import uuid
        client_id = f"entelechy:{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}"

        payload = {
            "msg": {
                "from_user_id": "",
                "to_user_id": to_user_id,
                "client_id": client_id,
                "message_type": 2,
                "message_state": 2,
                "context_token": context_token,
                "item_list": [
                    {
                        "type": 1,
                        "text_item": {"text": message.content},
                    }
                ],
            },
            "base_info": {"channel_version": "1.0.0"},
        }
        headers = self._ilink_headers()

        for attempt in range(3):
            try:
                async with httpx.AsyncClient(timeout=15.0) as client:
                    resp = await client.post(
                        f"{self._ilink_base_url}/ilink/bot/sendmessage",
                        headers=headers,
                        data=json.dumps(payload),
                    )
                    result = json.loads(resp.text)
                    ret = result.get("ret", 0)
                    errcode = result.get("errcode", 0)
                    if ret == 0 and errcode == 0:
                        logger.debug("WeChat iLink: message sent to %s", to_user_id)
                        return
                    elif errcode == -14 or ret == -14:
                        logger.warning("WeChat iLink: session timeout on send, retry %d/3", attempt + 1)
                        await asyncio.sleep(3)
                    else:
                        logger.error("WeChat iLink send error: ret=%s errcode=%s body=%s", ret, errcode, result)
                        return
            except Exception as exc:
                logger.exception("WeChat iLink send exception: %s", exc)
                await asyncio.sleep(2)

    async def send_typing(self, user_id: str, typing: bool) -> None:
        """Show/hide the WeChat "对方正在输入…" typing indicator (iLink sendtyping API).

        Only meaningful in iLink bridge mode. Other modes are no-ops (inherited
        default). Requires a cached ``context_token`` for the user (populated
        when their message arrives) so ``getconfig`` can issue a typing_ticket.
        """
        if self._bridge_mode != "ilink":
            return
        if not self._ilink_token or not self._ilink_account_id:
            return

        to_user_id = user_id or self._ilink_user_id
        if not to_user_id:
            return

        ticket = await self._ilink_get_typing_ticket(to_user_id)
        if not ticket:
            return

        await self._ilink_send_typing(to_user_id, ticket, 1 if typing else 2)

    async def _ilink_get_typing_ticket(self, user_id: str) -> str | None:
        """Fetch (and cache) a typing_ticket for a user via /ilink/bot/getconfig."""
        if user_id in self._ilink_typing_tickets:
            return self._ilink_typing_tickets[user_id]

        context_token = self._ilink_context_tokens.get(user_id, "")
        payload = {
            "ilink_user_id": user_id,
            "context_token": context_token,
            "base_info": {"channel_version": "1.0.0"},
        }
        headers = self._ilink_headers()
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(
                    f"{self._ilink_base_url}/ilink/bot/getconfig",
                    headers=headers,
                    data=json.dumps(payload),
                )
                result = json.loads(resp.text)
                if result.get("ret", 0) == 0:
                    ticket = result.get("typing_ticket")
                    if ticket:
                        self._ilink_typing_tickets[user_id] = ticket
                        return ticket
                else:
                    logger.debug("WeChat iLink getconfig failed: %s", result)
        except Exception as exc:
            logger.debug("WeChat iLink getconfig exception: %s", exc)
        return None

    async def _ilink_send_typing(self, user_id: str, ticket: str, status: int) -> bool:
        """Send a typing status (1=typing, 2=cancel) via /ilink/bot/sendtyping."""
        payload = {
            "ilink_user_id": user_id,
            "typing_ticket": ticket,
            "status": status,
            "base_info": {"channel_version": "1.0.0"},
        }
        headers = self._ilink_headers()
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(
                    f"{self._ilink_base_url}/ilink/bot/sendtyping",
                    headers=headers,
                    data=json.dumps(payload),
                )
                result = json.loads(resp.text)
                if result.get("ret", 0) == 0:
                    return True
                elif result.get("ret") == -14 or result.get("errcode") == -14:
                    # Session timeout — drop cached ticket so next call re-fetches
                    self._ilink_typing_tickets.pop(user_id, None)
                    logger.debug("WeChat iLink sendtyping: session timeout (-14)")
                else:
                    logger.debug("WeChat iLink sendtyping failed: %s", result)
        except Exception as exc:
            logger.debug("WeChat iLink sendtyping exception: %s", exc)
        return False

    async def _ilink_send_file(
        self,
        file_path: str,
        msgtype: str = "file",
        recipient_id: str = "",
    ) -> dict | None:
        """Send a file/image via iLink Bot API (Section 8: getuploadurl → CDN → sendmessage).

        The pipeline follows the official iLink flow: getuploadurl, encrypt and
        POST to the CDN, then send a media item referencing the returned
        ``x-encrypted-param``.
        """
        if not self._ilink_token or not self._ilink_account_id:
            logger.warning("WeChat iLink: token/account_id not configured")
            return None

        filename = os.path.basename(file_path)
        to_user_id = recipient_id or self._ilink_user_id
        if not to_user_id:
            logger.warning("WeChat iLink: no recipient_id for media upload")
            return None

        with open(file_path, "rb") as f:
            plaintext = f.read()
        rawsize = len(plaintext)

        # Calculate MD5 of the file
        rawfilemd5 = hashlib.md5(plaintext, usedforsecurity=False).hexdigest()

        # AES-128-ECB + PKCS7 padding ciphertext size
        filesize = math.ceil((rawsize + 1) / 16) * 16

        # Generate random AES key (32 hex chars = 16 bytes)
        aeskey = os.urandom(16).hex()

        media_type = {"image": 1, "video": 2, "file": 3, "voice": 4}.get(msgtype, 3)

        headers = self._ilink_headers()

        # Step 1: get upload URL
        payload = {
            "filekey": uuid.uuid4().hex[:32],
            "media_type": media_type,
            "to_user_id": to_user_id,
            "rawsize": rawsize,
            "rawfilemd5": rawfilemd5,
            "filesize": filesize,
            "no_need_thumb": True,
            "aeskey": aeskey,
            "base_info": {"channel_version": "1.0.0"},
        }

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                upload_resp = await client.post(
                    f"{self._ilink_base_url}/ilink/bot/getuploadurl",
                    headers=headers,
                    data=json.dumps(payload),
                )
                upload_resp.raise_for_status()
                upload_data = json.loads(upload_resp.text)
                if upload_data.get("ret", 0) != 0:
                    logger.error("WeChat iLink: getuploadurl failed: %s", upload_data)
                    return None
        except Exception as exc:
            logger.error("WeChat iLink: getuploadurl exception: %s", exc)
            return None

        upload_param = str(upload_data.get("upload_param") or "").strip()
        upload_full_url = str(upload_data.get("upload_full_url") or "").strip()
        if not upload_param and not upload_full_url:
            logger.error("WeChat iLink: getuploadurl returned no upload URL: %s", upload_data)
            return None

        encrypted = _encrypt_aes_ecb(plaintext, aeskey)
        cdn_base = os.getenv("WECHAT_ILINK_CDN_BASE_URL", _ILINK_CDN_BASE_URL).rstrip("/")
        cdn_url = upload_full_url or (
            f"{cdn_base}/upload?encrypted_query_param={urllib.parse.quote(upload_param)}"
            f"&filekey={urllib.parse.quote(payload['filekey'])}"
        )

        download_param = ""
        for attempt in range(3):
            try:
                async with httpx.AsyncClient(timeout=60.0) as client:
                    cdn_resp = await client.post(
                        cdn_url,
                        content=encrypted,
                        headers={"Content-Type": "application/octet-stream"},
                    )
                if 400 <= cdn_resp.status_code < 500:
                    detail = cdn_resp.headers.get("x-error-message") or cdn_resp.text[:300]
                    raise RuntimeError(f"CDN upload rejected ({cdn_resp.status_code}): {detail}")
                if cdn_resp.status_code != 200:
                    raise RuntimeError(f"CDN upload failed with HTTP {cdn_resp.status_code}")
                download_param = cdn_resp.headers.get("x-encrypted-param", "").strip()
                if not download_param:
                    raise RuntimeError("CDN response missing x-encrypted-param")
                break
            except Exception as exc:
                if attempt == 2 or (isinstance(exc, RuntimeError) and "rejected" in str(exc)):
                    logger.error("WeChat iLink: CDN upload failed: %s", exc)
                    return None
                await asyncio.sleep(1.0 * (attempt + 1))

        media = {
            "encrypt_query_param": download_param,
            # Official clients base64-encode the ASCII hex key, not raw bytes.
            "aes_key": base64.b64encode(aeskey.encode("ascii")).decode("ascii"),
            "encrypt_type": 1,
        }
        item_type = {"image": 2, "video": 5, "file": 4}.get(msgtype, 4)
        if item_type == 2:
            item = {"type": item_type, "image_item": {"media": media, "mid_size": len(encrypted)}}
        elif item_type == 5:
            item = {"type": item_type, "video_item": {"media": media, "video_size": len(encrypted)}}
        else:
            item = {
                "type": item_type,
                "file_item": {"media": media, "file_name": filename, "len": str(rawsize)},
            }
        client_id = f"entelechy:{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}"
        send_payload = {
            "msg": {
                "from_user_id": "",
                "to_user_id": to_user_id,
                "client_id": client_id,
                "message_type": 2,
                "message_state": 2,
                "context_token": self._ilink_context_tokens.get(to_user_id, ""),
                "item_list": [item],
            },
            "base_info": {"channel_version": "1.0.0"},
        }
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(
                    f"{self._ilink_base_url}/ilink/bot/sendmessage",
                    headers=self._ilink_headers(),
                    data=json.dumps(send_payload),
                )
                result = json.loads(resp.text)
            if result.get("ret", 0) != 0 or result.get("errcode", 0) != 0:
                logger.error("WeChat iLink: media send failed: %s", result)
                return None
        except Exception as exc:
            logger.error("WeChat iLink: media send exception: %s", exc)
            return None
        return {
            "filekey": payload["filekey"],
            "filename": filename,
            "media_type": media_type,
            "rawsize": rawsize,
            "filesize": len(encrypted),
            "encrypt_query_param": download_param,
            "client_id": client_id,
        }

    async def _ilink_poll_loop_guarded(self) -> None:
        """Auto-restart wrapper around _ilink_poll_loop.

        If the poll loop exits unexpectedly, wait 30s and restart it
        so the WeChat gateway stays alive as long as the daemon runs.
        """
        while True:
            try:
                await self._ilink_poll_loop()
                # Normal exit (CancelledError) — stop retrying
                break
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.error("WeChat iLink: poll loop crashed: %s — restarting in 30s", exc)
                print(f"⚠️ 微信 iLink 轮询异常，30秒后自动重启...")
                await asyncio.sleep(30)

    async def _ilink_poll_loop(self) -> None:
        """Long-poll for incoming messages via iLink getupdates API (Section 4)."""
        _first_ok = True
        while True:
            try:
                if not self._ilink_token or not self._ilink_account_id:
                    await asyncio.sleep(5)
                    continue

                headers = self._ilink_headers()

                payload = {
                    "get_updates_buf": self._ilink_get_updates_buf,
                    "base_info": {"channel_version": "1.0.0"},
                }

                async with httpx.AsyncClient(timeout=35.0) as client:
                    resp = await client.post(
                        f"{self._ilink_base_url}/ilink/bot/getupdates",
                        headers=headers,
                        data=json.dumps(payload),
                    )
                    data = json.loads(resp.text)

                ret = data.get("ret", 0)
                errcode = data.get("errcode", 0)

                # Log abnormal getupdates responses for diagnostics
                if errcode != 0 or ret != 0:
                    logger.debug("iLink getupdates: ret=%s errcode=%s data=%s", ret, errcode, json.dumps(data, ensure_ascii=False)[:200])

                # Grace period: within 60s after binding, -14 means
                # the session is still establishing — wait silently.
                if (errcode == -14 or ret == -14) and self._ilink_bind_time and (time.time() - self._ilink_bind_time < 60):
                    if _first_ok:
                        print("⏳ 微信 iLink 会话建立中...")
                        _first_ok = False
                    logger.debug("WeChat iLink: -14 within grace period, waiting for session...")
                    await asyncio.sleep(5)
                    continue

                if _first_ok:
                    if ret == 0 and errcode == 0:
                        print("📡 微信 iLink 长轮询已连接，等待消息中...")
                    else:
                        print(f"⚠️ 微信 iLink 返回: ret={ret}, errcode={errcode}, {data.get('errmsg', '')}")
                    _first_ok = False

                # Handle session timeout — need to re-bind (outside grace period)
                if errcode == -14 or ret == -14:
                    print("🔄 微信 iLink 会话已过期，需要重新扫码绑定...")
                    self._delete_ilink_account()
                    self._ilink_account_id = ""
                    self._ilink_token = ""
                    self._ilink_get_updates_buf = ""
                    self._ilink_context_tokens.clear()
                    self._ilink_typing_tickets.clear()
                    try:
                        await self._ilink_rebind()
                    except Exception as rebind_exc:
                        logger.error("WeChat iLink: rebind failed: %s — will retry in 60s", rebind_exc)
                        print(f"⚠️ 微信 iLink 重新绑定失败，60秒后重试...")
                        await asyncio.sleep(60)
                    _first_ok = True
                    continue

                # Success — update cursor and process messages
                if ret == 0:
                    new_buf = data.get("get_updates_buf", "")
                    if new_buf:
                        self._ilink_get_updates_buf = new_buf

                    msgs = data.get("msgs", [])
                    if msgs:
                        for msg_data in msgs:
                            msg = self._parse_ilink_message(msg_data)
                            if msg:
                                # Cache context_token for this user
                                ctx_token = msg_data.get("context_token", "")
                                if ctx_token and msg.user_id:
                                    self._ilink_context_tokens[msg.user_id] = ctx_token
                                await self._inbox.put(msg)
                                logger.info(
                                    "WeChat iLink: message from %s (%d chars)",
                                    msg.user_id, len(msg.content),
                                )
                            else:
                                logger.warning(
                                    "WeChat iLink: dropped unparseable msg: %s",
                                    json.dumps(msg_data, ensure_ascii=False)[:500],
                                )

            except asyncio.CancelledError:
                break
            except httpx.ReadTimeout:
                logger.debug("WeChat iLink: getupdates timeout (normal for long-poll)")
            except Exception as exc:
                logger.debug("WeChat iLink poll error: %s", exc)
                await asyncio.sleep(5)

    def _parse_ilink_message(self, data: dict) -> IncomingMessage | None:
        """Parse an iLink WeixinMessage (Section 5) into IncomingMessage.

        iLink messages use the structure:
        {
          "from_user_id": "o9cq80...@im.wechat",
          "to_user_id": "e06c1c...@im.bot",
          "message_type": 1,
          "context_token": "AARzJW...",
          "item_list": [{"type": 1, "text_item": {"text": "hello"}}]
        }
        """
        # Only process USER messages (type=1)
        message_type = data.get("message_type", 0)
        if message_type != 1:
            return None

        user_id = data.get("from_user_id", "unknown")
        context_token = data.get("context_token", "")
        item_list = data.get("item_list", [])

        if not item_list:
            return None

        # Process first item
        item = item_list[0]
        item_type = item.get("type", 0)

        if item_type == 1:  # TEXT
            text = item.get("text_item", {}).get("text", "")
            if not text:
                return None
        elif item_type == 2:  # IMAGE
            text = "[image]"
        elif item_type == 3:  # VOICE
            voice_text = item.get("voice_item", {}).get("text", "")
            text = f"[voice] {voice_text}" if voice_text else "[voice]"
        elif item_type == 4:  # FILE
            file_name = item.get("file_item", {}).get("file_name", "")
            text = f"[file] {file_name}" if file_name else "[file]"
        elif item_type == 5:  # VIDEO
            text = "[video]"
        else:
            return None

        return IncomingMessage(
            user_id=user_id,
            content=text,
            platform="wechat",
            timestamp=str(data.get("create_time_ms", int(time.time() * 1000))),
            metadata={
                "context_token": context_token,
                "session_id": data.get("session_id", ""),
                "message_id": data.get("message_id", ""),
                "raw": data,
            },
        )

    async def _ilink_get_qrcode(self) -> dict | None:
        """Request a QR code for WeChat binding via iLink API."""
        headers = {
            "iLink-App-Id": "bot",
            "iLink-App-ClientVersion": "66048",
        }
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.get(
                    f"{self._ilink_base_url}/ilink/bot/get_bot_qrcode?bot_type=3",
                    headers=headers,
                )
                data = json.loads(resp.text)
                self._ilink_qrcode_value = data.get("qrcode", "")
                return data
        except Exception as exc:
            logger.exception("WeChat iLink: get_qrcode failed: %s", exc)
            return None

    async def _ilink_wait_for_bind(self) -> bool:
        """Poll QR code status until user confirms binding.

        Returns True if binding succeeded, False if expired/failed.
        Saves credentials to account file on success.
        Prints interactive status updates to the terminal.
        """
        if not self._ilink_qrcode_value:
            return False

        headers = {
            "iLink-App-Id": "bot",
            "iLink-App-ClientVersion": "66048",
        }
        max_attempts = 60  # 300s / 5s per QR code

        for attempt in range(max_attempts):
            try:
                async with httpx.AsyncClient(timeout=30.0) as client:
                    resp = await client.get(
                        f"{self._ilink_base_url}/ilink/bot/get_qrcode_status?qrcode={self._ilink_qrcode_value}",
                        headers=headers,
                    )
                    status_data = json.loads(resp.text)

                status = status_data.get("status")

                if status == "confirmed":
                    logger.info("iLink bind confirmed: bot_id=%s user_id=%s", status_data.get("ilink_bot_id", ""), status_data.get("ilink_user_id", ""))
                    self._ilink_account_id = status_data.get("ilink_bot_id", "")
                    self._ilink_token = status_data.get("bot_token", "")
                    base_url = status_data.get("baseurl", self._ilink_base_url)
                    if base_url:
                        # Normalize: ensure protocol prefix
                        if not base_url.startswith("http"):
                            base_url = f"https://{base_url}"
                        self._ilink_base_url = base_url
                    user_id = status_data.get("ilink_user_id", "")
                    self._ilink_user_id = user_id

                    # Save credentials
                    self._save_ilink_account(user_id)
                    self._ilink_bind_time = time.time()
                    print("\n✅ 微信绑定成功！")
                    logger.info("WeChat iLink: binding confirmed (account=%s)", self._ilink_account_id)
                    return True

                elif status == "expired":
                    print("\n⏰ 二维码已过期")
                    logger.info("WeChat iLink: QR code expired")
                    return False

                elif status == "scaned":
                    print("📱 已扫码，等待确认...", end="\r", flush=True)
                    logger.info("WeChat iLink: user scanned, waiting for confirm...")

                elif status == "scaned_but_redirect":
                    redirect = status_data.get("redirect_host", "")
                    if redirect:
                        self._ilink_base_url = redirect
                    headers["iLink-Bot-Token"] = status_data.get("bot_token", "")
                    print("📱 已扫码(重定向)，等待确认...", end="\r", flush=True)

            except httpx.ReadTimeout:
                logger.debug("WeChat iLink: poll timeout (normal for long-poll), retrying...")
            except Exception as exc:
                logger.debug("WeChat iLink: poll bind status error: %s", exc)

            await asyncio.sleep(5)

        print("\n⏰ 绑定等待超时")
        logger.warning("WeChat iLink: binding timed out")
        return False

    def _save_ilink_account(self, user_id: str) -> None:
        """Save iLink account credentials to disk."""
        import os
        accounts_dir = os.path.expanduser("~/.config/entelechy/weixin_accounts")
        os.makedirs(accounts_dir, exist_ok=True)
        account_file = os.path.join(accounts_dir, f"{self._ilink_account_id}.json")
        with open(account_file, "w", encoding="utf-8") as f:
            json.dump({
                "account_id": self._ilink_account_id,
                "token": self._ilink_token,
                "base_url": self._ilink_base_url,
                "user_id": user_id,
                "home_channel": self._ilink_home_channel,
                "get_updates_buf": self._ilink_get_updates_buf,
                "created_at": time.time(),
            }, f, indent=2, ensure_ascii=False)
        # Set file permissions to owner-only (Section 2.3 recommendation)
        try:
            os.chmod(account_file, 0o600)
        except OSError:
            pass

    def _delete_ilink_account(self) -> None:
        """Delete saved iLink account credentials from disk."""
        import os
        import glob
        accounts_dir = os.path.expanduser("~/.config/entelechy/weixin_accounts")
        files = glob.glob(os.path.join(accounts_dir, "*.json"))
        for f in files:
            try:
                os.remove(f)
                logger.info("WeChat iLink: deleted stale account file %s", f)
            except OSError:
                pass

    async def _ilink_rebind(self) -> None:
        """Interactive re-binding flow when session expires.

        Generates a QR code, polls for binding, and saves new
        credentials. Raises RuntimeError if user skips or all
        retries are exhausted.
        """
        max_retries = 5
        for retry in range(max_retries):
            print(f"\n{'='*60}")
            print("🔄 微信 iLink 重新绑定" + (f" (第{retry + 1}次尝试)" if retry > 0 else ""))
            print(f"{'='*60}")

            qr_data = await self._ilink_get_qrcode()
            if not qr_data:
                print("❌ 获取二维码失败")
                answer = await asyncio.to_thread(
                    input, "输入 1 重试，输入 2 跳过微信: "
                )
                if answer.strip() == "1":
                    continue
                raise RuntimeError("WeChat iLink: re-bind failed, skipped by user")

            qrcode_value = qr_data.get("qrcode", "")
            qrcode_img = qr_data.get("qrcode_img_content", "")
            scan_url = f"https://liteapp.weixin.qq.com/q/7GiQu1?qrcode={qrcode_value}&bot_type=3"

            print(f"\n📱 请使用微信扫描以下链接重新绑定：")
            print(f"   {scan_url}")
            if qrcode_img:
                print(f"   二维码图片: {qrcode_img}")
            # Open QR URL in default browser for easy scanning
            try:
                import webbrowser
                webbrowser.open(scan_url)
                print("🌐 已在浏览器中打开扫码链接")
            except Exception:
                pass
            print(f"\n⏳ 等待扫码中...（每5秒检查一次）")

            bound = await self._ilink_wait_for_bind()
            if bound:
                print("⏳ 等待会话建立（约15秒）...")
                await asyncio.sleep(15)
                self._ilink_bind_time = time.time()
                # Restart poll loop with new credentials
                print(f"✅ 微信网关 (iLink) 重新绑定成功 — 账号: {self._ilink_account_id[:8]}...")
                return

            # Not bound — ask user
            print(f"{'='*60}")
            print("  1. 重新生成二维码（继续绑定）")
            print("  2. 跳过绑定（稍后再试）")
            answer = await asyncio.to_thread(
                input, "请选择 [1/2]: "
            )
            if answer.strip() == "1":
                continue
            else:
                print("已跳过重新绑定。微信网关将停止。")
                raise RuntimeError("WeChat iLink: re-bind skipped by user")

        raise RuntimeError("WeChat iLink: 重新绑定超时或失败，请重试")

    def _load_ilink_account(self) -> bool:
        """Load iLink account credentials from disk. Returns True if found."""
        import os
        import glob
        accounts_dir = os.path.expanduser("~/.config/entelechy/weixin_accounts")
        files = glob.glob(os.path.join(accounts_dir, "*.json"))
        if not files:
            return False
        # Load the most recent account
        latest = max(files, key=os.path.getmtime)
        try:
            with open(latest, "r", encoding="utf-8") as f:
                acc = json.load(f)
            self._ilink_account_id = acc.get("account_id", "")
            self._ilink_token = acc.get("token", "")
            self._ilink_base_url = acc.get("base_url", self._ilink_base_url)
            if acc.get("home_channel"):
                self._ilink_home_channel = acc["home_channel"]
            if acc.get("user_id"):
                self._ilink_user_id = acc["user_id"]
            if acc.get("get_updates_buf"):
                self._ilink_get_updates_buf = acc["get_updates_buf"]
            loaded = bool(self._ilink_account_id and self._ilink_token)
            if loaded:
                print(f"📱 已加载微信绑定账号: {self._ilink_account_id[:12]}...")
                # Set bind_time from file mtime so grace period works on restart
                self._ilink_bind_time = os.path.getmtime(latest)
            return loaded
        except Exception as exc:
            logger.exception("WeChat iLink: load account error: %s", exc)
            return False

    async def send_image(self, recipient_id: str, image_path: str) -> None:
        """Send an image file to a WeChat user."""
        if self._bridge_mode == "ilink":
            await self._ilink_send_file(image_path, msgtype="image", recipient_id=recipient_id)
        elif self._bridge_mode == "wcferry" and self._ws and not self._ws.closed:
            cmd = {
                "cmd": "send_img",
                "data": {
                    "wxid": recipient_id,
                    "path": image_path,
                },
            }
            await self._ws.send(json.dumps(cmd))
        elif self._bridge_url:
            url = f"{self._bridge_url}/send"
            payload = {
                "type": "image",
                "wxid": recipient_id,
                "path": image_path,
            }
            headers = {"Content-Type": "application/json"}
            if self._bridge_secret:
                headers["Authorization"] = f"Bearer {self._bridge_secret}"

            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(url, json=payload, headers=headers)
                resp.raise_for_status()

    async def send_file(self, recipient_id: str, file_path: str) -> None:
        """Send a file to a WeChat user."""
        if self._bridge_mode == "ilink":
            await self._ilink_send_file(file_path, msgtype="file", recipient_id=recipient_id)
        elif self._bridge_mode == "wcferry" and self._ws and not self._ws.closed:
            cmd = {
                "cmd": "send_file",
                "data": {
                    "wxid": recipient_id,
                    "path": file_path,
                },
            }
            await self._ws.send(json.dumps(cmd))
        elif self._bridge_url:
            url = f"{self._bridge_url}/send"
            payload = {
                "type": "file",
                "wxid": recipient_id,
                "path": file_path,
            }
            headers = {"Content-Type": "application/json"}
            if self._bridge_secret:
                headers["Authorization"] = f"Bearer {self._bridge_secret}"

            async with httpx.AsyncClient(timeout=60.0) as client:
                resp = await client.post(url, json=payload, headers=headers)
                resp.raise_for_status()

    # ------------------------------------------------------------------
    # Receive (from internal inbox)
    # ------------------------------------------------------------------

    async def receive(self) -> IncomingMessage:
        """Wait for and return the next incoming message."""
        return await self._inbox.get()

    # ------------------------------------------------------------------
    # Message parsing
    # ------------------------------------------------------------------

    def _parse_bridge_message(self, payload: dict) -> IncomingMessage | None:
        """Parse a message from the bridge service into IncomingMessage.

        Supports multiple bridge message formats:
        - ComWeChatBotClient format
        - wechaty format
        - WeChatFerry format
        - Generic format
        """
        # WeChatFerry format
        if "cmd" not in payload and "type" in payload:
            msg_type = payload.get("type", 0)
            content = payload.get("content", "")
            sender = payload.get("sender", "")
            room_id = payload.get("room", "")

            # Type 1 = text message
            if isinstance(msg_type, int) and msg_type != 1 and msg_type != 49:
                return None  # Skip non-text/app messages

            if not content:
                return None

            # Skip group messages that don't @ the bot (optional filter)
            if room_id and not content.startswith("@"):
                return None

            user_id = sender or payload.get("wxid", "unknown")

            return IncomingMessage(
                user_id=user_id,
                content=content,
                platform="wechat",
                timestamp=str(payload.get("timestamp", time.time())),
                metadata={
                    "room_id": room_id,
                    "msg_type": msg_type,
                    "wxid": sender,
                },
            )

        # wechaty format
        if "payload" in payload and isinstance(payload["payload"], dict):
            p = payload["payload"]
            text = p.get("text", "")
            talker_id = p.get("from", {}).get("id", "unknown")
            room_id = p.get("room", "")

            if not text:
                return None

            return IncomingMessage(
                user_id=talker_id,
                content=text,
                platform="wechat",
                timestamp=str(p.get("timestamp", time.time())),
                metadata={
                    "room_id": room_id,
                    "msg_id": p.get("id", ""),
                    "type": p.get("type", ""),
                },
            )

        # Generic / ComWeChatBotClient format
        content = payload.get("content") or payload.get("text") or payload.get("msg", "")
        user_id = payload.get("wxid") or payload.get("from_user") or payload.get("sender", "unknown")
        room_id = payload.get("room") or payload.get("group", "")

        if not content:
            return None

        return IncomingMessage(
            user_id=str(user_id),
            content=content,
            platform="wechat",
            timestamp=str(payload.get("timestamp", time.time())),
            metadata={
                "room_id": room_id,
                "msg_id": payload.get("msg_id", ""),
                "raw": payload,
            },
        )

    # ------------------------------------------------------------------
    # iLink lifecycle
    # ------------------------------------------------------------------

    async def _start_ilink(self) -> None:
        """Start iLink Bot API mode.

        If account_id and token are already configured (from config or
        saved file), start polling immediately. Otherwise, enter an
        interactive QR code binding loop with user guidance.
        """
        # Try loading from saved file if not in config
        if not self._ilink_account_id or not self._ilink_token:
            if self._load_ilink_account():
                logger.info("WeChat iLink: loaded saved account %s", self._ilink_account_id)

        if not self._ilink_account_id or not self._ilink_token:
            # No credentials — interactive QR binding loop
            max_retries = 5
            for retry in range(max_retries):
                logger.info("WeChat iLink: no credentials found, requesting QR code...")
                print(f"\n{'='*60}")
                print("🧬 WeChat iLink 绑定" + (f" (第{retry + 1}次尝试)" if retry > 0 else ""))
                print(f"{'='*60}")

                qr_data = await self._ilink_get_qrcode()
                if not qr_data:
                    print("❌ 获取二维码失败")
                    retry_answer = await asyncio.to_thread(
                        input, "输入 1 重试，输入 2 跳过: "
                    )
                    if retry_answer.strip() == "1":
                        continue
                    raise RuntimeError("WeChat iLink: failed to get QR code")

                qrcode_value = qr_data.get("qrcode", "")
                qrcode_img = qr_data.get("qrcode_img_content", "")
                scan_url = f"https://liteapp.weixin.qq.com/q/7GiQu1?qrcode={qrcode_value}&bot_type=3"

                print(f"\n📱 请使用微信扫描以下链接绑定：")
                print(f"   {scan_url}")
                if qrcode_img:
                    print(f"   二维码图片: {qrcode_img}")
                # Open QR URL in default browser for easy scanning
                try:
                    import webbrowser
                    webbrowser.open(scan_url)
                    print("🌐 已在浏览器中打开扫码链接")
                except Exception:
                    pass
                print(f"\n⏳ 等待扫码中...（每5秒检查一次）")

                bound = await self._ilink_wait_for_bind()
                if bound:
                    # Wait for session to establish
                    print("⏳ 等待会话建立（约15秒）...")
                    await asyncio.sleep(15)
                    self._ilink_bind_time = time.time()
                    break

                # Not bound — ask user what to do
                print(f"{'='*60}")
                print("  1. 重新生成二维码（继续绑定）")
                print("  2. 跳过绑定（稍后再试）")
                answer = await asyncio.to_thread(
                    input, "请选择 [1/2]: "
                )
                if answer.strip() == "1":
                    continue
                else:
                    print("已跳过绑定。下次启动 daemon 时将重新生成二维码。")
                    raise RuntimeError("WeChat iLink: binding skipped by user")
            else:
                raise RuntimeError("WeChat iLink: 微信绑定超时或失败，请重试")

        # Start polling loop (wrapped in auto-restart guard)
        self._ilink_poll_task = asyncio.create_task(self._ilink_poll_loop_guarded())
        print(f"✅ 微信网关 (iLink) 已启动 — 账号: {self._ilink_account_id[:8]}...")
        logger.info(
            "WeChat gateway (iLink) started — account=%s, base=%s",
            self._ilink_account_id[:8] + "...",
            self._ilink_base_url,
        )

    async def _stop_ilink(self) -> None:
        """Stop iLink polling."""
        if self._ilink_poll_task:
            self._ilink_poll_task.cancel()
            try:
                await self._ilink_poll_task
            except asyncio.CancelledError:
                pass
            self._ilink_poll_task = None
        logger.info("WeChat gateway (iLink) stopped")

    # ------------------------------------------------------------------
    # Webhook server lifecycle (webhook mode)
    # ------------------------------------------------------------------

    async def start(self) -> None:
        """Start the gateway based on bridge mode."""
        if self._bridge_mode == "ilink":
            await self._start_ilink()
        elif self._bridge_mode == "wcferry":
            await self._start_wcferry()
        else:
            await self._start_webhook()

    async def stop(self) -> None:
        """Stop the gateway."""
        if self._bridge_mode == "ilink":
            await self._stop_ilink()
        elif self._bridge_mode == "wcferry":
            await self._stop_wcferry()
        else:
            await self._stop_webhook()

    async def _start_webhook(self) -> None:
        """Start aiohttp server for webhook mode."""
        try:
            from aiohttp import web
        except ImportError:
            raise RuntimeError("aiohttp is required for WeChatGateway. pip install aiohttp")

        self._app = web.Application()
        self._app.router.add_post("/wechat/message", self._handle_message)
        self._app.router.add_post("/wechat/webhook", self._handle_message)
        self._app.router.add_get("/wechat/health", self._health)

        self._runner = web.AppRunner(self._app)
        await self._runner.setup()
        self._site = web.TCPSite(self._runner, self._host, self._port)
        await self._site.start()

        logger.info("WeChat gateway (webhook mode) started on http://%s:%s/wechat/message", self._host, self._port)

    async def _stop_webhook(self) -> None:
        """Stop webhook server."""
        if self._runner:
            await self._runner.cleanup()
            self._runner = None
            self._site = None
        logger.info("WeChat gateway (webhook mode) stopped")

    async def _start_wcferry(self) -> None:
        """Connect to WeChatFerry WebSocket."""
        try:
            import websockets
        except ImportError:
            raise RuntimeError("websockets is required for WeChatFerry mode. pip install websockets")

        ws_url = f"ws://{self._wcferry_host}:{self._wcferry_port}"
        try:
            self._ws = await websockets.connect(ws_url)
            self._ws_task = asyncio.create_task(self._wcferry_listen())
            logger.info("WeChat gateway (wcferry) connected to %s", ws_url)
        except Exception as exc:
            logger.exception("WeChat wcferry connection failed: %s", exc)

    async def _stop_wcferry(self) -> None:
        """Stop WeChatFerry connection."""
        if self._ws_task:
            self._ws_task.cancel()
            try:
                await self._ws_task
            except asyncio.CancelledError:
                pass
            self._ws_task = None
        if self._ws:
            await self._ws.close()
            self._ws = None
        logger.info("WeChat gateway (wcferry) stopped")

    async def _wcferry_listen(self) -> None:
        """Listen for messages from WeChatFerry WebSocket."""
        while self._ws and not self._ws.closed:
            try:
                raw = await self._ws.recv()
                data = json.loads(raw)

                # WeChatFerry sends messages with type field
                msg_type = data.get("type", 0)
                if msg_type in (1, 49):  # text or app message
                    msg = self._parse_bridge_message(data)
                    if msg:
                        await self._inbox.put(msg)
                        logger.info("WeChat: message from %s (%d chars)", msg.user_id, len(msg.content))

            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.exception("WeChat wcferry listen error: %s", exc)
                await asyncio.sleep(2)

    # ------------------------------------------------------------------
    # HTTP handlers
    # ------------------------------------------------------------------

    async def _handle_message(self, request: Any) -> Any:
        """Handle incoming message from bridge service."""
        from aiohttp import web as _web

        # Optional auth check
        if self._bridge_secret:
            auth = request.headers.get("Authorization", "")
            if not auth.endswith(self._bridge_secret):
                return _web.json_response({"error": "unauthorized"}, status=401)

        try:
            payload = await request.json()
        except Exception:
            return _web.json_response({"error": "invalid json"}, status=400)

        msg = self._parse_bridge_message(payload)
        if msg:
            await self._inbox.put(msg)
            logger.info("WeChat: message from %s (%d chars)", msg.user_id, len(msg.content))

        return _web.json_response({"code": 0, "status": "ok"})

    async def _health(self, request: Any) -> Any:
        """Health check endpoint."""
        from aiohttp import web as _web
        status = "ok"
        if self._bridge_mode == "wcferry":
            status = "connected" if self._ws and not self._ws.closed else "disconnected"
        return _web.json_response({
            "status": status,
            "platform": "wechat",
            "bridge_mode": self._bridge_mode,
        })
