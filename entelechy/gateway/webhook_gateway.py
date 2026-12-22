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


# ---------------------------------------------------------------------------
# P3-C4: Async reply support for webhook gateways
# ---------------------------------------------------------------------------

class AsyncWebhookGateway(WebhookGateway):
    """Extended WebhookGateway with async reply support.

    Adds:
    - Callback URL support: Reply via HTTP POST to a callback URL
    - Poll-based reply: Client polls /webhook/{name}/replies for responses
    - Reply timeout management
    - Reply queue per conversation
    """

    def __init__(
        self,
        name: str = "webhook_async",
        host: str = "127.0.0.1",
        port: int = 8081,
        secrets: dict[str, str] | None = None,
        reply_timeout: float = 300.0,
        max_reply_queue: int = 100,
    ) -> None:
        super().__init__(name=name, host=host, port=port, secrets=secrets)
        self._reply_timeout = reply_timeout
        self._max_reply_queue = max_reply_queue
        self._reply_queues: dict[str, asyncio.Queue[OutgoingMessage]] = {}
        self._callback_urls: dict[str, str] = {}  # conversation_id → callback URL
        self._pending_replies: dict[str, asyncio.Event] = {}

        # Add poll endpoint
        self._app.router.add_get("/webhook/{gateway_name}/replies", self._handle_poll)

    async def _handle_post(self, request: web.Request) -> web.Response:
        """Handle incoming webhook with async reply support."""
        gateway_name = request.match_info.get("gateway_name", "unknown")
        body = await request.read()
        payload = await request.json() if body else {}

        # Signature verification
        if not self._verify_signature(request, body, payload):
            return web.Response(status=401, text="Unauthorized")

        # Parse message
        try:
            msg = self._payload_to_message(payload, gateway_name)
        except Exception as exc:
            logger.exception("Failed to parse webhook payload: %s", exc)
            return web.Response(status=400, text="Bad Request")

        # Extract callback URL if provided
        callback_url = payload.get("callback_url", "")
        conversation_id = payload.get("conversation_id", msg.user_id)
        if callback_url:
            self._callback_urls[conversation_id] = callback_url

        await self._inbox.put(msg)
        logger.info("AsyncWebhook received from %s on %s (conv=%s)",
                     msg.user_id, gateway_name, conversation_id)

        # Return immediately with conversation_id for polling
        return web.json_response({
            "status": "ok",
            "conversation_id": conversation_id,
            "poll_url": f"/webhook/{gateway_name}/replies?conversation_id={conversation_id}",
        })

    async def _handle_poll(self, request: web.Request) -> web.Response:
        """Handle reply polling requests."""
        conversation_id = request.query.get("conversation_id", "")
        if not conversation_id:
            return web.json_response({"error": "conversation_id required"}, status=400)

        queue = self._reply_queues.get(conversation_id)
        if not queue or queue.empty():
            return web.json_response({"replies": [], "pending": False})

        replies = []
        while not queue.empty():
            try:
                msg = queue.get_nowait()
                replies.append({
                    "content": msg.content,
                    "recipient_id": msg.recipient_id,
                    "platform": msg.platform,
                    "metadata": msg.metadata,
                })
            except asyncio.QueueEmpty:
                break

        return web.json_response({"replies": replies, "pending": not queue.empty()})

    async def send(self, message: OutgoingMessage) -> None:
        """Send a reply, either via callback URL or queue for polling."""
        conversation_id = message.metadata.get("conversation_id", message.recipient_id)

        # Try callback URL first
        callback_url = self._callback_urls.get(conversation_id)
        if callback_url:
            try:
                import urllib.request
                payload = json.dumps({
                    "content": message.content,
                    "recipient_id": message.recipient_id,
                    "platform": message.platform,
                    "metadata": message.metadata,
                }).encode("utf-8")
                req = urllib.request.Request(
                    callback_url,
                    data=payload,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                loop = asyncio.get_event_loop()
                await loop.run_in_executor(
                    None,
                    lambda: urllib.request.urlopen(req, timeout=10),
                )
                logger.info("AsyncWebhook sent reply via callback to %s", callback_url)
                return
            except Exception as exc:
                logger.warning("Callback URL failed, falling back to poll queue: %s", exc)

        # Fall back to poll queue
        if conversation_id not in self._reply_queues:
            self._reply_queues[conversation_id] = asyncio.Queue(maxsize=self._max_reply_queue)
        try:
            self._reply_queues[conversation_id].put_nowait(message)
        except asyncio.QueueFull:
            logger.warning("Reply queue full for conversation %s", conversation_id)

        await self._outbox.put(message)

    def set_callback_url(self, conversation_id: str, url: str) -> None:
        """Set a callback URL for async replies to a conversation."""
        self._callback_urls[conversation_id] = url

    def get_pending_reply_count(self, conversation_id: str) -> int:
        """Get number of pending replies for a conversation."""
        queue = self._reply_queues.get(conversation_id)
        return queue.qsize() if queue else 0

    def clear_reply_queue(self, conversation_id: str) -> int:
        """Clear pending replies for a conversation. Returns count cleared."""
        queue = self._reply_queues.get(conversation_id)
        if not queue:
            return 0
        count = queue.qsize()
        while not queue.empty():
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        return count
