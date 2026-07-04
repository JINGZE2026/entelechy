"""Webhook-based gateway for HTTP integrations (Feishu/Lark, DingTalk, WeChat Work)."""
from __future__ import annotations

import asyncio
import hmac
import hashlib
import json
import logging
import time
from typing import Any

from aiohttp import web

from entelechy.gateway import GatewayHandler, IncomingMessage, OutgoingMessage

logger = logging.getLogger(__name__)


class WebhookGateway(GatewayHandler):
    """Lightweight aiohttp webhook gateway with signature verification."""

    def __init__(
        self,
        name: str = "webhook",
        host: str = "127.0.0.1",
        port: int = 8080,
        secrets: dict[str, str] | None = None,
    ) -> None:
        self._name = name
        self._host = host
        self._port = port
        self._secrets = secrets or {}
        self._inbox: asyncio.Queue[IncomingMessage] = asyncio.Queue()
        self._outbox: asyncio.Queue[OutgoingMessage] = asyncio.Queue()
        self._app = web.Application()
        self._app.router.add_post("/webhook/{gateway_name}", self._handle_post)
        self._runner: web.AppRunner | None = None
        self._site: web.TCPSite | None = None

    def get_name(self) -> str:
        return self._name

    # ------------------------------------------------------------------
    # aiohttp handlers
    # ------------------------------------------------------------------

    async def _handle_post(self, request: web.Request) -> web.Response:
        gateway_name = request.match_info.get("gateway_name", "unknown")
        body = await request.read()
        payload = await request.json() if body else {}

        # Signature verification
        if not self._verify_signature(request, body, payload):
            logger.warning("Webhook signature verification failed for %s", gateway_name)
            return web.Response(status=401, text="Unauthorized")

        # Convert payload to IncomingMessage
        try:
            msg = self._payload_to_message(payload, gateway_name)
        except Exception as exc:
            logger.exception("Failed to parse webhook payload: %s", exc)
            return web.Response(status=400, text="Bad Request")

        await self._inbox.put(msg)
        logger.info("Webhook received message from %s on %s", msg.user_id, gateway_name)

        # For synchronous webhook response, return 200 immediately
        return web.json_response({"status": "ok"})

    # ------------------------------------------------------------------
    # Signature verification helpers
    # ------------------------------------------------------------------

    def _verify_signature(self, request: web.Request, body: bytes, payload: dict) -> bool:
        """Verify webhook signatures for Feishu/Lark and WeChat Work.

        Returns True if no secret is configured or signature matches.
        """
        platform = (request.headers.get("X-Platform") or payload.get("platform", "")).lower()
        secret = self._secrets.get(platform) or self._secrets.get("default")

        if not secret:
            return True  # No secret configured → pass

        # Feishu/Lark signature
        if "feishu" in platform or "lark" in platform:
            timestamp = request.headers.get("X-Lark-Request-Timestamp", "")
            nonce = request.headers.get("X-Lark-Request-Nonce", "")
            signature = request.headers.get("X-Lark-Signature", "")
            expected = self._sign_feishu(timestamp, nonce, body, secret)
            return hmac.compare_digest(expected, signature)

        # WeChat Work signature
        if "wechat" in platform or "wecom" in platform:
            signature = request.headers.get("X-WeChat-Signature", "")
            expected = self._sign_wechat(body, secret)
            return hmac.compare_digest(expected, signature)

        # Generic fallback: check if payload contains a signature field
        if "signature" in payload:
            expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
            return hmac.compare_digest(expected, payload["signature"])

        return True

    @staticmethod
    def _sign_feishu(timestamp: str, nonce: str, body: bytes, secret: str) -> str:
        """Generate Feishu/Lark signature."""
        to_sign = (timestamp + nonce + secret).encode()
        return hmac.new(secret.encode(), to_sign, hashlib.sha256).hexdigest()

    @staticmethod
    def _sign_wechat(body: bytes, secret: str) -> str:
        """Generate WeChat Work signature."""
        return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()

    # ------------------------------------------------------------------
    # Message conversion
    # ------------------------------------------------------------------

    def _payload_to_message(self, payload: dict, platform: str) -> IncomingMessage:
        """Convert a generic webhook payload to an IncomingMessage."""
        # Feishu/Lark format
        if "event" in payload and "message" in payload.get("event", {}):
            event = payload["event"]
            msg_data = event["message"]
            return IncomingMessage(
                user_id=str(msg_data.get("sender", {}).get("sender_id", {}).get("user_id", "unknown")),
                content=str(msg_data.get("content", "")),
                platform="feishu",
                timestamp=str(time.time()),
                metadata={"raw_payload": payload},
            )

        # Generic fallback
        return IncomingMessage(
            user_id=str(payload.get("user_id", payload.get("FromUserName", "unknown"))),
            content=str(payload.get("content", payload.get("text", payload.get("Text", "")))),
            platform=platform,
            timestamp=str(payload.get("timestamp", str(time.time()))),
            metadata={"raw_payload": payload},
        )

    # ------------------------------------------------------------------
    # GatewayHandler interface
    # ------------------------------------------------------------------

    async def send(self, message: OutgoingMessage) -> None:
        """Enqueue an outgoing message."""
        await self._outbox.put(message)
        logger.debug("Webhook gateway sent message to %s", message.recipient_id)

    async def receive(self) -> IncomingMessage:
        """Wait for and return the next incoming message."""
        return await self._inbox.get()

    # ------------------------------------------------------------------
    # Server lifecycle
    # ------------------------------------------------------------------

    async def start(self) -> None:
        """Start the aiohttp server."""
        self._runner = web.AppRunner(self._app)
        await self._runner.setup()
        self._site = web.TCPSite(self._runner, self._host, self._port)
        await self._site.start()
        logger.info("Webhook server started on http://%s:%s", self._host, self._port)

    async def stop(self) -> None:
        """Stop the aiohttp server."""
        if self._runner:
            await self._runner.cleanup()
            self._runner = None
            self._site = None
            logger.info("Webhook server stopped")
