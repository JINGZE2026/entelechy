"""WeCom (企业微信) Gateway — callback + message send API.

Supports:
- Callback URL verification (echostr decryption)
- Message encryption/decryption (AES-256-CBC, PKCS#7)
- Receive text/image/file/voice messages
- Reply via application message API (cgi-bin/message/send)
- Markdown message support for richer output
- JSAPI signature verification

Configuration (env vars or constructor):
- WECOM_CORP_ID: 企业ID
- WECOM_AGENT_ID: 应用AgentId
- WECOM_SECRET: 应用Secret
- WECOM_TOKEN: 回调Token
- WECOM_ENCODING_AES_KEY: 回调EncodingAESKey (43 chars)

Webhook endpoints:
- GET  /wecom/callback  — URL verification (echostr)
- POST /wecom/callback  — Message event callback
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import struct
import time
import xml.etree.ElementTree as ET
from typing import Any

import httpx

from entelechy.gateway import GatewayHandler, IncomingMessage, OutgoingMessage

logger = logging.getLogger(__name__)

WECOM_API = "https://qyapi.weixin.qq.com/cgi-bin"


# ======================================================================
# AES encryption/decryption for WeCom callback messages
# ======================================================================

class WeComCrypto:
    """WeCom message encryption/decryption (AES-256-CBC with PKCS#7).

    WeCom uses a custom AES scheme:
    - Key = Base64 decode(EncodingAESKey + "=")  → 32 bytes
    - IV = Key[:16]
    - Plaintext = random(16) + msg_len(4, big-endian) + msg + receiveid
    - PKCS#7 padding to 32-byte block size
    """

    def __init__(self, token: str, encoding_aes_key: str, corp_id: str) -> None:
        self._token = token
        self._corp_id = corp_id
        # Decode AES key: base64(43 chars) → 32 bytes
        self._aes_key = base64.b64decode(encoding_aes_key + "=")
        self._iv = self._aes_key[:16]

    def decrypt(self, encrypted: str) -> tuple[str, str]:
        """Decrypt a WeCom message. Returns (message, corp_id)."""
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        from cryptography.hazmat.backends import default_backend

        ciphertext = base64.b64decode(encrypted)
        cipher = Cipher(algorithms.AES(self._aes_key), modes.CBC(self._iv), backend=default_backend())
        decryptor = cipher.decryptor()
        plaintext = decryptor.update(ciphertext) + decryptor.finalize()

        # Remove PKCS#7 padding
        pad_len = plaintext[-1]
        plaintext = plaintext[:-pad_len]

        # Parse: random(16) + msg_len(4) + msg + receiveid
        msg_len = struct.unpack("!I", plaintext[16:20])[0]
        msg = plaintext[20:20 + msg_len].decode("utf-8")
        receive_id = plaintext[20 + msg_len:].decode("utf-8")

        return msg, receive_id

    def encrypt(self, message: str) -> str:
        """Encrypt a message for WeCom."""
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        from cryptography.hazmat.backends import default_backend

        msg_bytes = message.encode("utf-8")
        corp_bytes = self._corp_id.encode("utf-8")

        # random(16) + msg_len(4) + msg + receiveid
        import os
        random_bytes = os.urandom(16)
        msg_len = struct.pack("!I", len(msg_bytes))
        plaintext = random_bytes + msg_len + msg_bytes + corp_bytes

        # PKCS#7 padding to 32-byte blocks
        block_size = 32
        pad_len = block_size - (len(plaintext) % block_size)
        plaintext += bytes([pad_len] * pad_len)

        cipher = Cipher(algorithms.AES(self._aes_key), modes.CBC(self._iv), backend=default_backend())
        encryptor = cipher.encryptor()
        ciphertext = encryptor.update(plaintext) + encryptor.finalize()

        return base64.b64encode(ciphertext).decode("utf-8")

    def verify_signature(self, signature: str, timestamp: str, nonce: str, encrypted: str = "") -> bool:
        """Verify the msg_signature from WeCom.

        signature = SHA1(sort([token, timestamp, nonce, encrypted]))
        """
        parts = sorted([self._token, timestamp, nonce, encrypted])
        computed = hashlib.sha1("".join(parts).encode("utf-8"), usedforsecurity=False).hexdigest()
        return hmac_compare(computed, signature)


def hmac_compare(a: str, b: str) -> bool:
    """Constant-time string comparison."""
    return hashlib.sha256(a.encode()).hexdigest() == hashlib.sha256(b.encode()).hexdigest()


# ======================================================================
# WeCom Gateway
# ======================================================================

class WeComGateway(GatewayHandler):
    """企业微信 (WeCom) gateway with callback verification and message API.

    Lifecycle:
        gw = WeComGateway(corp_id=..., agent_id=..., secret=...,
                          token=..., encoding_aes_key=...)
        await gw.start()       # start callback server + token refresh
        # ... messages flow through receive() → dispatch → send()
        await gw.stop()
    """

    def __init__(
        self,
        corp_id: str = "",
        agent_id: str = "",
        secret: str = "",
        token: str = "",
        encoding_aes_key: str = "",
        host: str = "0.0.0.0",
        port: int = 8082,
        name: str = "wecom",
    ) -> None:
        self._corp_id = corp_id
        self._agent_id = agent_id
        self._secret = secret
        self._token = token
        self._encoding_aes_key = encoding_aes_key
        self._host = host
        self._port = port
        self._name = name

        self._inbox: asyncio.Queue[IncomingMessage] = asyncio.Queue()
        self._access_token: str = ""
        self._token_expires: float = 0.0

        # Crypto helper (init only if we have all required params)
        self._crypto: WeComCrypto | None = None
        if token and encoding_aes_key and corp_id:
            try:
                self._crypto = WeComCrypto(token, encoding_aes_key, corp_id)
            except Exception as exc:
                logger.warning("WeCom crypto init failed: %s", exc)

        # aiohttp server state
        self._app: Any = None
        self._runner: Any = None
        self._site: Any = None

    def get_name(self) -> str:
        return self._name

    # ------------------------------------------------------------------
    # Access token management
    # ------------------------------------------------------------------

    async def _refresh_token(self) -> None:
        """Obtain or refresh access_token."""
        if not self._corp_id or not self._secret:
            logger.warning("WeCom: corp_id/secret not configured — token refresh skipped")
            return

        url = f"{WECOM_API}/gettoken"
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url, params={
                "corpid": self._corp_id,
                "corpsecret": self._secret,
            })
            resp.raise_for_status()
            data = resp.json()

        if data.get("errcode") != 0:
            logger.error("WeCom token refresh failed: %s", data.get("errmsg"))
            return

        self._access_token = data["access_token"]
        self._token_expires = time.time() + data.get("expires_in", 7200) - 300
        logger.info("WeCom: access_token refreshed, expires in %ds", data.get("expires_in", 7200))

    async def _get_token(self) -> str:
        """Get a valid access_token, refreshing if needed."""
        if time.time() >= self._token_expires or not self._access_token:
            await self._refresh_token()
        return self._access_token

    # ------------------------------------------------------------------
    # Callback verification (GET)
    # ------------------------------------------------------------------

    def _verify_callback(self, msg_signature: str, timestamp: str, nonce: str, echostr: str) -> str | None:
        """Verify and decrypt the echostr from WeCom URL verification.

        Returns the plaintext echostr to return, or None if verification fails.
        """
        if not self._crypto:
            logger.error("WeCom: crypto not initialized — cannot verify callback")
            return None

        if not self._crypto.verify_signature(msg_signature, timestamp, nonce, echostr):
            logger.warning("WeCom: callback signature verification failed")
            return None

        try:
            plain_echostr, _ = self._crypto.decrypt(echostr)
            return plain_echostr
        except Exception as exc:
            logger.exception("WeCom: echostr decryption failed: %s", exc)
            return None

    # ------------------------------------------------------------------
    # Event parsing (POST callback)
    # ------------------------------------------------------------------

    def _parse_callback(self, xml_str: str, msg_signature: str, timestamp: str, nonce: str) -> IncomingMessage | None:
        """Parse a WeCom callback XML into an IncomingMessage."""
        if self._crypto:
            # Verify signature
            root = ET.fromstring(xml_str)
            encrypt_node = root.find("Encrypt")
            encrypted = encrypt_node.text if encrypt_node is not None else ""

            if not self._crypto.verify_signature(msg_signature, timestamp, nonce, encrypted):
                logger.warning("WeCom: callback signature verification failed")
                return None

            # Decrypt
            try:
                plain_xml, _ = self._crypto.decrypt(encrypted)
                root = ET.fromstring(plain_xml)
            except Exception as exc:
                logger.exception("WeCom: decryption failed: %s", exc)
                return None
        else:
            # No encryption — parse directly (less secure, only for testing)
            root = ET.fromstring(xml_str)

        msg_type = root.findtext("MsgType", "")
        content = root.findtext("Content", "")
        from_user = root.findtext("FromUserName", "unknown")
        to_user = root.findtext("ToUserName", "")
        msg_id = root.findtext("MsgId", "")
        agent_id = root.findtext("AgentID", "")
        create_time = root.findtext("CreateTime", str(int(time.time())))

        # Handle non-text messages
        if not content:
            if msg_type == "image":
                pic_url = root.findtext("PicUrl", "")
                content = f"[图片] {pic_url}" if pic_url else "[图片]"
            elif msg_type == "voice":
                recognition = root.findtext("Recognition", "")
                content = recognition if recognition else "[语音]"
            elif msg_type == "video" or msg_type == "shortvideo":
                content = "[视频]"
            elif msg_type == "location":
                label = root.findtext("Label", "")
                lat = root.findtext("Location_X", "")
                lon = root.findtext("Location_Y", "")
                content = f"[位置] {label} ({lat}, {lon})" if label else f"[位置] ({lat}, {lon})"
            elif msg_type == "event":
                event_type = root.findtext("Event", "")
                if event_type == "subscribe":
                    content = "[关注事件]"
                elif event_type == "unsubscribe":
                    content = "[取消关注事件]"
                elif event_type == "click":
                    event_key = root.findtext("EventKey", "")
                    content = f"[菜单点击] {event_key}"
                else:
                    return None  # Ignore other events
            else:
                return None

        if not content:
            return None

        return IncomingMessage(
            user_id=from_user,
            content=content,
            platform="wecom",
            timestamp=create_time,
            metadata={
                "to_user": to_user,
                "msg_id": msg_id,
                "agent_id": agent_id,
                "msg_type": msg_type,
            },
        )

    # ------------------------------------------------------------------
    # Send — application message API
    # ------------------------------------------------------------------

    async def send(self, message: OutgoingMessage) -> None:
        """Send a message to a WeCom user via the application message API.

        WeCom supports text and markdown message types. If the content
        is longer than 2048 chars or contains markdown formatting, we
        use markdown type; otherwise text.
        """
        token = await self._get_token()
        if not token:
            logger.error("WeCom: no access_token — cannot send message")
            return

        url = f"{WECOM_API}/message/send?access_token={token}"

        # Determine message type
        content = message.content
        use_markdown = len(content) > 512 or any(c in content for c in ["**", "##", "- ", "```", "|"])

        if use_markdown:
            # Markdown: max 2048 chars
            body = {
                "touser": message.recipient_id,
                "msgtype": "markdown",
                "agentid": int(self._agent_id) if self._agent_id else 0,
                "markdown": {
                    "content": content[:2048],
                },
            }
        else:
            # Text: max 2048 chars
            body = {
                "touser": message.recipient_id,
                "msgtype": "text",
                "agentid": int(self._agent_id) if self._agent_id else 0,
                "text": {
                    "content": content[:2048],
                },
            }

        async with httpx.AsyncClient(timeout=15.0) as client:
            try:
                resp = await client.post(url, json=body)
                resp.raise_for_status()
                data = resp.json()
                if data.get("errcode") != 0:
                    logger.error("WeCom send failed: errcode=%s errmsg=%s", data.get("errcode"), data.get("errmsg"))
                else:
                    logger.debug("WeCom message sent to %s", message.recipient_id)
            except Exception as exc:
                logger.exception("WeCom send error: %s", exc)

    # ------------------------------------------------------------------
    # Receive (from internal inbox)
    # ------------------------------------------------------------------

    async def receive(self) -> IncomingMessage:
        """Wait for and return the next incoming message."""
        return await self._inbox.get()

    # ------------------------------------------------------------------
    # Webhook server lifecycle
    # ------------------------------------------------------------------

    async def start(self) -> None:
        """Start the aiohttp callback server and token refresh."""
        try:
            from aiohttp import web
        except ImportError:
            raise RuntimeError("aiohttp is required for WeComGateway. pip install aiohttp")

        self._app = web.Application()
        self._app.router.add_get("/wecom/callback", self._handle_verification)
        self._app.router.add_post("/wecom/callback", self._handle_message)
        self._app.router.add_get("/wecom/health", self._health)

        self._runner = web.AppRunner(self._app)
        await self._runner.setup()
        self._site = web.TCPSite(self._runner, self._host, self._port)
        await self._site.start()

        # Initial token refresh
        await self._refresh_token()

        logger.info("WeCom gateway started on http://%s:%s/wecom/callback", self._host, self._port)

    async def stop(self) -> None:
        """Stop the callback server."""
        if self._runner:
            await self._runner.cleanup()
            self._runner = None
            self._site = None
        logger.info("WeCom gateway stopped")

    # ------------------------------------------------------------------
    # HTTP handlers
    # ------------------------------------------------------------------

    async def _handle_verification(self, request: Any) -> Any:
        """Handle GET /wecom/callback — URL verification."""
        from aiohttp import web as _web

        msg_signature = request.query.get("msg_signature", "")
        timestamp = request.query.get("timestamp", "")
        nonce = request.query.get("nonce", "")
        echostr = request.query.get("echostr", "")

        plain = self._verify_callback(msg_signature, timestamp, nonce, echostr)
        if plain is None:
            return _web.Response(status=403, text="Verification failed")

        return _web.Response(text=plain)

    async def _handle_message(self, request: Any) -> Any:
        """Handle POST /wecom/callback — message event."""
        from aiohttp import web as _web

        msg_signature = request.query.get("msg_signature", "")
        timestamp = request.query.get("timestamp", "")
        nonce = request.query.get("nonce", "")

        body = await request.text()

        msg = self._parse_callback(body, msg_signature, timestamp, nonce)
        if msg:
            await self._inbox.put(msg)
            logger.info("WeCom: message from %s (%d chars)", msg.user_id, len(msg.content))

        # Always return "success" to acknowledge
        return _web.Response(text="success")

    async def _health(self, request: Any) -> Any:
        """Health check endpoint."""
        from aiohttp import web as _web
        return _web.json_response({
            "status": "ok",
            "platform": "wecom",
            "token_valid": bool(self._access_token) and time.time() < self._token_expires,
        })
