"""Feishu/Lark Gateway — event subscription + reply API.

Supports:
- **WebSocket long-connection mode** (recommended, no public IP needed)
- **Webhook callback mode** (requires public IP or tunnel)
- Event subscription verification (URL challenge, webhook mode only)
- Message event handling (im.message.receive_v1)
- Reply via Open API (im/v1/messages/{message_id}/reply)
- Card messages for rich content responses
- Tenant access token auto-refresh via app_id/app_secret

Configuration (env vars or constructor):
- FEISHU_APP_ID / FEISHU_APP_SECRET: App credentials
- FEISHU_VERIFICATION_TOKEN: Event subscription verification (webhook only)
- FEISHU_ENCRYPT_KEY: Event encryption key (optional, webhook only)
- FEISHU_MODE: "ws" (default) or "webhook"

Webhook endpoints (webhook mode only):
- POST /feishu/event  — Event subscription callback
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import time
from typing import Any

import httpx

from entelechy.gateway import GatewayHandler, IncomingMessage, OutgoingMessage

logger = logging.getLogger(__name__)

FEISHU_OPEN_API = "https://open.feishu.cn/open-apis"


class FeishuGateway(GatewayHandler):
    """Feishu/Lark gateway using event subscription + Open API reply.

    Two modes of operation:
    1. **WebSocket mode** (default, recommended): Uses lark-oapi WsClient
       to maintain a persistent WebSocket connection. No public IP needed.
       Best for local development and behind-NAT deployments.
    2. **Webhook mode**: Start an aiohttp server that receives Feishu
       event callbacks. Requires a public IP or reverse tunnel.

    Lifecycle:
        gw = FeishuGateway(app_id=..., app_secret=..., mode="ws")
        await gw.start()       # start WS client or webhook server + token refresh
        # ... messages flow through receive() → dispatch → send()
        await gw.stop()        # shutdown
    """

    def __init__(
        self,
        app_id: str = "",
        app_secret: str = "",
        verification_token: str = "",
        encrypt_key: str = "",
        host: str = "0.0.0.0",
        port: int = 8081,
        mode: str = "ws",
        name: str = "feishu",
    ) -> None:
        self._app_id = app_id
        self._app_secret = app_secret
        self._verification_token = verification_token
        self._encrypt_key = encrypt_key
        self._host = host
        self._port = port
        self._mode = mode.lower()
        self._name = name

        self._inbox: asyncio.Queue[IncomingMessage] = asyncio.Queue()
        self._tenant_token: str = ""
        self._token_expires: float = 0.0

        # aiohttp server state (webhook mode only)
        self._app: Any = None
        self._runner: Any = None
        self._site: Any = None

        # WebSocket client state (ws mode only)
        self._ws_client: Any = None
        self._ws_thread: Any = None

    def get_name(self) -> str:
        return self._name

    # ------------------------------------------------------------------
    # Tenant Access Token management
    # ------------------------------------------------------------------

    async def _refresh_token(self) -> None:
        """Obtain or refresh tenant_access_token."""
        if not self._app_id or not self._app_secret:
            logger.warning("Feishu: app_id/app_secret not configured — token refresh skipped")
            return

        url = f"{FEISHU_OPEN_API}/auth/v3/tenant_access_token/internal"
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                url,
                json={
                    "app_id": self._app_id,
                    "app_secret": self._app_secret,
                },
            )
            resp.raise_for_status()
            data = resp.json()

        if data.get("code") != 0:
            logger.error("Feishu token refresh failed: %s", data.get("msg"))
            return

        self._tenant_token = data["tenant_access_token"]
        # Refresh 5 minutes before expiry
        self._token_expires = time.time() + data.get("expire", 7200) - 300
        logger.info("Feishu: tenant_access_token refreshed, expires in %ds", data.get("expire", 7200))

    async def _get_token(self) -> str:
        """Get a valid tenant_access_token, refreshing if needed."""
        if time.time() >= self._token_expires or not self._tenant_token:
            await self._refresh_token()
        return self._tenant_token

    # ------------------------------------------------------------------
    # Event verification (challenge)
    # ------------------------------------------------------------------

    def _handle_challenge(self, payload: dict) -> dict | None:
        """Handle Feishu URL verification challenge.

        When configuring the event subscription URL, Feishu sends a
        challenge request. We must respond with the challenge value.
        """
        if payload.get("type") == "url_verification":
            token = payload.get("token", "")
            if token != self._verification_token:
                logger.warning("Feishu challenge: verification token mismatch")
            challenge = payload.get("challenge", "")
            return {"challenge": challenge}
        return None

    # ------------------------------------------------------------------
    # Event parsing
    # ------------------------------------------------------------------

    def _parse_event(self, payload: dict) -> IncomingMessage | None:
        """Parse a Feishu event callback into an IncomingMessage.

        Supports:
        - im.message.receive_v1 (2.0 event format)
        - Legacy v1 message events
        """
        # --- 2.0 event format ---
        event = payload.get("event", {})
        header = payload.get("header", {})

        # Only handle message events
        event_type = header.get("event_type") or payload.get("event_type", "")
        if event_type != "im.message.receive_v1":
            logger.debug("Feishu: ignoring event type %s", event_type)
            return None

        msg_data = event.get("message", {})
        sender = event.get("sender", {})
        sender_id = sender.get("sender_id", {})

        # Extract text content
        content_str = msg_data.get("content", "{}")
        try:
            content_obj = json.loads(content_str) if isinstance(content_str, str) else content_str
        except json.JSONDecodeError:
            content_obj = {}

        # Text message
        text = content_obj.get("text", "")

        # If no text, try other message types
        if not text:
            # Image: just note it's an image
            if "image_key" in content_obj:
                text = "[图片]"
            # File
            elif "file_key" in content_obj:
                text = f"[文件: {content_obj.get('file_name', 'unknown')}]"
            # Post (rich text)
            elif "post" in content_obj:
                post = content_obj["post"]
                # Extract plain text from post content
                paragraphs = []
                for locale, post_data in post.items():
                    if isinstance(post_data, dict):
                        for content_line in post_data.get("content", []):
                            line_parts = []
                            for seg in content_line:
                                line_parts.append(seg.get("text", ""))
                            paragraphs.append("".join(line_parts))
                text = "\n".join(paragraphs) if paragraphs else "[富文本消息]"

        if not text:
            return None

        user_id = sender_id.get("user_id") or sender_id.get("open_id") or "unknown"
        chat_id = msg_data.get("chat_id", "")
        message_id = msg_data.get("message_id", "")
        msg_type = msg_data.get("message_type", "text")

        return IncomingMessage(
            user_id=str(user_id),
            content=text,
            platform="feishu",
            timestamp=str(time.time()),
            metadata={
                "chat_id": chat_id,
                "message_id": message_id,
                "msg_type": msg_type,
                "open_id": sender_id.get("open_id", ""),
                "union_id": sender_id.get("union_id", ""),
                "raw_event": payload,
            },
        )

    # ------------------------------------------------------------------
    # Send — reply via Feishu Open API
    # ------------------------------------------------------------------

    async def send(self, message: OutgoingMessage) -> None:
        """Send a message back to Feishu.

        If the original message has a ``message_id`` in metadata, we
        reply to that message. Otherwise, we send a new message to the
        ``chat_id``.
        """
        token = await self._get_token()
        if not token:
            logger.error("Feishu: no tenant_access_token — cannot send message")
            return

        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }

        # Prefer reply to original message
        message_id = message.metadata.get("message_id", "")
        chat_id = message.metadata.get("chat_id", "")

        # Truncate content to Feishu's limit (4096 chars for text)
        content = message.content[:4000] if len(message.content) > 4000 else message.content

        # Determine message format: use Card for long/multiline content
        use_card = ("\n" in content and len(content) > 200) or message.metadata.get("format") == "card"

        if message_id:
            url = f"{FEISHU_OPEN_API}/im/v1/messages/{message_id}/reply"
            if use_card:
                card_body = {
                    "header": {"title": {"tag": "plain_text", "content": "🧬 Entelechy"}},
                    "elements": [{"tag": "markdown", "content": content[:6000]}],
                }
                body = {
                    "msg_type": "interactive",
                    "content": json.dumps(card_body, ensure_ascii=False),
                }
            else:
                body = {
                    "msg_type": "text",
                    "content": json.dumps({"text": content}, ensure_ascii=False),
                }
        elif chat_id:
            url = f"{FEISHU_OPEN_API}/im/v1/messages"
            if use_card:
                card_body = {
                    "header": {"title": {"tag": "plain_text", "content": "🧬 Entelechy"}},
                    "elements": [{"tag": "markdown", "content": content[:6000]}],
                }
                body = {
                    "receive_id": chat_id,
                    "msg_type": "interactive",
                    "content": json.dumps(card_body, ensure_ascii=False),
                }
            else:
                body = {
                    "receive_id": chat_id,
                    "msg_type": "text",
                    "content": json.dumps({"text": content}, ensure_ascii=False),
                }
            headers["Content-Type"] = "application/json; charset=utf-8"
        else:
            logger.warning("Feishu: no message_id or chat_id — cannot send")
            return

        async with httpx.AsyncClient(timeout=15.0) as client:
            try:
                resp = await client.post(url, headers=headers, json=body)
                resp.raise_for_status()
                data = resp.json()
                if data.get("code") != 0:
                    logger.error("Feishu send failed: code=%s msg=%s", data.get("code"), data.get("msg"))
                else:
                    logger.debug("Feishu message sent to %s", message_id or chat_id)
            except Exception as exc:
                logger.exception("Feishu send error: %s", exc)

    async def send_card(
        self,
        chat_id: str,
        title: str,
        content: str,
        elements: list[dict] | None = None,
    ) -> None:
        """Send an interactive card message (richer than plain text).

        Cards support markdown, buttons, columns, etc.
        See: https://open.feishu.cn/document/uAjLw4CM/ukzMukzMukzM/feishu-cards/card-components/interactive-elements
        """
        token = await self._get_token()
        if not token:
            return

        card: dict[str, Any] = {
            "header": {
                "title": {"tag": "plain_text", "content": title},
            },
            "elements": [
                {"tag": "markdown", "content": content},
            ],
        }
        if elements:
            card["elements"].extend(elements)

        url = f"{FEISHU_OPEN_API}/im/v1/messages"
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=utf-8",
        }
        body = {
            "receive_id": chat_id,
            "msg_type": "interactive",
            "content": json.dumps(card, ensure_ascii=False),
        }

        async with httpx.AsyncClient(timeout=15.0) as client:
            try:
                resp = await client.post(url, headers=headers, json=body)
                resp.raise_for_status()
                data = resp.json()
                if data.get("code") != 0:
                    logger.error("Feishu card send failed: %s", data.get("msg"))
            except Exception as exc:
                logger.exception("Feishu card send error: %s", exc)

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
        """Start gateway — WS client or webhook server, depending on mode."""
        # Always refresh token for send() to work
        await self._refresh_token()

        if self._mode == "ws":
            await self._start_ws()
        else:
            await self._start_webhook()

    async def stop(self) -> None:
        """Stop gateway — shut down WS client or webhook server."""
        if self._mode == "ws":
            await self._stop_ws()
        else:
            await self._stop_webhook()

    # ------------------------------------------------------------------
    # WebSocket long-connection mode
    # ------------------------------------------------------------------

    async def _start_ws(self) -> None:
        """Start the lark-oapi WebSocket client.

        The WS client runs its own event loop in a background thread,
        so we wrap it with asyncio thread helpers.  Events received
        through WS are parsed and enqueued into the same _inbox used
        by webhook mode — downstream logic is identical.
        """
        try:
            from lark_oapi.ws import Client as WsClient
            from lark_oapi.event.dispatcher_handler import EventDispatcherHandler
            from lark_oapi.core.enum import LogLevel
        except ImportError:
            raise RuntimeError(
                "lark-oapi is required for Feishu WS mode. "
                "pip install lark-oapi>=1.4.0"
            )

        # Build the event handler that routes im.message.receive_v1 → our inbox
        def _on_message(data: Any) -> None:
            """Callback for incoming Feishu messages via WS."""
            try:
                msg = self._parse_ws_event(data)
                if msg:
                    # _inbox is asyncio.Queue — must use put_nowait from
                    # non-async context (WS callback runs in another thread)
                    try:
                        self._inbox.put_nowait(msg)
                        logger.info(
                            "Feishu WS: message from %s (%d chars)",
                            msg.user_id, len(msg.content),
                        )
                    except asyncio.QueueFull:
                        logger.warning("Feishu WS: inbox full, dropping message")
            except Exception as exc:
                logger.exception("Feishu WS: error parsing event: %s", exc)

        handler = (
            EventDispatcherHandler.builder(
                encrypt_key=self._encrypt_key,
                verification_token=self._verification_token,
            )
            .register_p2_im_message_receive_v1(_on_message)
            .build()
        )

        self._ws_client = WsClient(
            app_id=self._app_id,
            app_secret=self._app_secret,
            event_handler=handler,
            auto_reconnect=True,
        )

        # WsClient.start() is blocking (runs loop.run_until_complete).
        # The SDK grabs the event loop at module-level via asyncio.get_event_loop(),
        # which returns the *already-running* daemon loop if called from the main
        # thread.  To avoid "This event loop is already running" we must patch
        # the module-level `loop` variable inside the WS thread before start().
        import threading

        def _ws_thread_main() -> None:
            """Run WS client in a fresh event loop (avoids conflict with daemon loop).

            If the WS client exits unexpectedly, automatically restart it
            after a short delay to keep the Feishu gateway alive.
            """
            while True:
                import lark_oapi.ws.client as _ws_mod
                new_loop = asyncio.new_event_loop()
                asyncio.set_event_loop(new_loop)
                _ws_mod.loop = new_loop  # patch module-level loop
                try:
                    self._ws_client.start()
                    # Normal exit (stop() called) — break the retry loop
                    break
                except Exception as exc:
                    logger.error("Feishu WS client exited with error: %s — restarting in 10s", exc)
                    try:
                        new_loop.close()
                    except Exception:
                        pass
                    import time as _time
                    _time.sleep(10)
                    # Rebuild client for fresh connection
                    self._ws_client = WsClient(
                        app_id=self._app_id,
                        app_secret=self._app_secret,
                        event_handler=handler,
                        auto_reconnect=True,
                    )

        self._ws_thread = threading.Thread(
            target=_ws_thread_main,
            name="feishu-ws-client",
            daemon=True,
        )
        self._ws_thread.start()

        # Give the WS client a moment to connect
        await asyncio.sleep(0.5)

        logger.info(
            "Feishu gateway started in WS mode (app_id=%s...)",
            self._app_id[:6] if self._app_id else "N/A",
        )

    async def _stop_ws(self) -> None:
        """Stop the WebSocket client."""
        if self._ws_client is not None:
            try:
                # The WS client runs in a daemon thread with its own loop.
                # Signal disconnect via the patched module-level loop.
                import lark_oapi.ws.client as _ws_mod
                ws_loop = _ws_mod.loop
                if ws_loop and not ws_loop.is_closed():
                    ws_loop.call_soon_threadsafe(
                        lambda: asyncio.ensure_future(self._ws_client._disconnect(), loop=ws_loop)
                    )
            except Exception as exc:
                logger.debug("Feishu WS: cleanup note: %s", exc)
            self._ws_client = None
        if self._ws_thread is not None:
            self._ws_thread = None
        logger.info("Feishu WS gateway stopped")

    def _parse_ws_event(self, data: Any) -> IncomingMessage | None:
        """Parse a P2ImMessageReceiveV1 event from WS into IncomingMessage.

        The lark-oapi SDK has already decoded the protobuf frame and
        deserialized the event into a P2ImMessageReceiveV1 object with
        structured ``event.sender`` and ``event.message`` fields.
        """
        # data is a P2ImMessageReceiveV1 instance
        event_data = getattr(data, 'event', None)
        if event_data is None:
            return None

        sender = getattr(event_data, 'sender', None)
        msg_obj = getattr(event_data, 'message', None)
        if msg_obj is None:
            return None

        # Extract text content
        content_str = getattr(msg_obj, 'content', '{}') or '{}'
        try:
            content_obj = json.loads(content_str) if isinstance(content_str, str) else content_str
        except json.JSONDecodeError:
            content_obj = {}

        text = content_obj.get("text", "")

        if not text:
            if "image_key" in content_obj:
                text = "[图片]"
            elif "file_key" in content_obj:
                text = f"[文件: {content_obj.get('file_name', 'unknown')}]"
            elif "post" in content_obj:
                post = content_obj["post"]
                paragraphs = []
                for locale, post_data in post.items():
                    if isinstance(post_data, dict):
                        for content_line in post_data.get("content", []):
                            line_parts = []
                            for seg in content_line:
                                line_parts.append(seg.get("text", ""))
                            paragraphs.append("".join(line_parts))
                text = "\n".join(paragraphs) if paragraphs else "[富文本消息]"

        if not text:
            return None

        # Sender info
        sender_id_obj = getattr(sender, 'sender_id', None) if sender else None
        user_id = "unknown"
        open_id = ""
        if sender_id_obj:
            user_id = (
                getattr(sender_id_obj, 'user_id', None)
                or getattr(sender_id_obj, 'open_id', None)
                or "unknown"
            )
            open_id = getattr(sender_id_obj, 'open_id', '') or ''

        chat_id = getattr(msg_obj, 'chat_id', '') or ''
        message_id = getattr(msg_obj, 'message_id', '') or ''
        msg_type = getattr(msg_obj, 'message_type', 'text') or 'text'

        return IncomingMessage(
            user_id=str(user_id),
            content=text,
            platform="feishu",
            timestamp=str(time.time()),
            metadata={
                "chat_id": chat_id,
                "message_id": message_id,
                "msg_type": msg_type,
                "open_id": open_id,
                "union_id": getattr(sender_id_obj, 'union_id', '') or '' if sender_id_obj else '',
                "ws_mode": True,
            },
        )

    # ------------------------------------------------------------------
    # Webhook callback mode
    # ------------------------------------------------------------------

    async def _start_webhook(self) -> None:
        """Start the aiohttp webhook server."""
        try:
            from aiohttp import web
        except ImportError:
            raise RuntimeError("aiohttp is required for FeishuGateway webhook mode. pip install aiohttp")

        self._app = web.Application()
        self._app.router.add_post("/feishu/event", self._handle_event)
        self._app.router.add_get("/feishu/health", self._health)

        self._runner = web.AppRunner(self._app)
        await self._runner.setup()
        self._site = web.TCPSite(self._runner, self._host, self._port)
        await self._site.start()

        logger.info("Feishu gateway started in webhook mode on http://%s:%s/feishu/event", self._host, self._port)

    async def _stop_webhook(self) -> None:
        """Stop the webhook server."""
        if self._runner:
            await self._runner.cleanup()
            self._runner = None
            self._site = None
        logger.info("Feishu webhook gateway stopped")

    async def _handle_event(self, request: Any) -> Any:
        """Handle incoming Feishu event callback."""
        from aiohttp import web as _web

        try:
            payload = await request.json()
        except Exception:
            return _web.json_response({"error": "invalid json"}, status=400)

        # 1. URL verification challenge
        challenge_resp = self._handle_challenge(payload)
        if challenge_resp is not None:
            return _web.json_response(challenge_resp)

        # 2. Verify event token
        header = payload.get("header", {})
        token = header.get("token", "")
        if self._verification_token and token != self._verification_token:
            logger.warning("Feishu: verification token mismatch")
            return _web.json_response({"error": "unauthorized"}, status=401)

        # 3. Parse and enqueue message
        msg = self._parse_event(payload)
        if msg:
            await self._inbox.put(msg)
            logger.info("Feishu: message from %s (%d chars)", msg.user_id, len(msg.content))

        # Always return 200 quickly to acknowledge receipt
        return _web.json_response({"code": 0})

    async def _health(self, request: Any) -> Any:
        """Health check endpoint."""
        from aiohttp import web as _web
        return _web.json_response({
            "status": "ok",
            "platform": "feishu",
            "token_valid": bool(self._tenant_token) and time.time() < self._token_expires,
        })
