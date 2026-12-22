"""Simple Telegram bot integration using long-polling."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import httpx

from entelechy.gateway import GatewayHandler, IncomingMessage, OutgoingMessage

logger = logging.getLogger(__name__)

TELEGRAM_API = "https://api.telegram.org/bot{token}"


class TelegramGateway(GatewayHandler):
    """Lightweight Telegram gateway using httpx polling."""

    def __init__(self, bot_token: str, name: str = "telegram") -> None:
        self._token = bot_token
        self._name = name
        self._base_url = TELEGRAM_API.format(token=bot_token)
        self._inbox: asyncio.Queue[IncomingMessage] = asyncio.Queue()
        self._outbox: asyncio.Queue[OutgoingMessage] = asyncio.Queue()
        self._offset: int = 0
        self._polling_task: asyncio.Task | None = None
        self._running: bool = False

    def get_name(self) -> str:
        return self._name

    async def start(self) -> None:
        """Start the polling loop."""
        self._running = True
        self._polling_task = asyncio.create_task(self._poll_loop())
        logger.info("Telegram gateway started for bot %s...", self._token[:10])

    async def stop(self) -> None:
        """Stop the polling loop."""
        self._running = False
        if self._polling_task:
            self._polling_task.cancel()
            try:
                await self._polling_task
            except asyncio.CancelledError:
                pass
            self._polling_task = None
        logger.info("Telegram gateway stopped")

    async def _poll_loop(self) -> None:
        """Long-polling loop for Telegram updates."""
        async with httpx.AsyncClient(timeout=30.0) as client:
            while self._running:
                try:
                    resp = await client.get(
                        f"{self._base_url}/getUpdates",
                        params={"offset": self._offset, "limit": 10},
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    if not data.get("ok"):
                        logger.warning("Telegram API error: %s", data)
                        await asyncio.sleep(5)
                        continue

                    for update in data.get("result", []):
                        self._offset = max(self._offset, update["update_id"] + 1)
                        msg = self._update_to_message(update)
                        if msg:
                            await self._inbox.put(msg)
                            logger.info("Telegram message from %s: %s", msg.user_id, msg.content)

                except asyncio.CancelledError:
                    break
                except Exception as exc:
                    logger.exception("Telegram polling error: %s", exc)
                    await asyncio.sleep(5)

    def _update_to_message(self, update: dict) -> IncomingMessage | None:
        """Convert a Telegram update to an IncomingMessage."""
        msg_data = update.get("message")
        if not msg_data:
            return None
        text = msg_data.get("text", "")
        user = msg_data.get("from", {})
        user_id = str(user.get("id", "unknown"))
        return IncomingMessage(
            user_id=user_id,
            content=text,
            platform="telegram",
            timestamp=str(time.time()),
            metadata={
                "chat_id": msg_data.get("chat", {}).get("id"),
                "username": user.get("username"),
                "raw_update": update,
            },
        )

    async def send(self, message: OutgoingMessage) -> None:
        """Send a message via Telegram API.

        Uses MarkdownV2 parse_mode for rich formatting when the content
        contains markdown indicators. Falls back to plain text otherwise.
        """
        chat_id = message.metadata.get("chat_id", message.recipient_id)
        content = message.content

        # Determine if content should use MarkdownV2 formatting
        use_md = any(c in content for c in ["**", "```", "##", "- ", "|"])

        payload: dict[str, Any] = {"chat_id": chat_id}

        if use_md:
            # Telegram MarkdownV2 requires escaping special chars
            payload["text"] = content[:4096]
            payload["parse_mode"] = "MarkdownV2"
        else:
            payload["text"] = content[:4096]

        async with httpx.AsyncClient(timeout=30.0) as client:
            try:
                resp = await client.post(
                    f"{self._base_url}/sendMessage",
                    json=payload,
                )
                if not resp.ok:
                    # MarkdownV2 can fail on badly formatted content; retry as plain text
                    if use_md:
                        logger.warning("Telegram MarkdownV2 failed, retrying as plain text")
                        payload_plain = {"chat_id": chat_id, "text": content[:4096]}
                        resp = await client.post(
                            f"{self._base_url}/sendMessage",
                            json=payload_plain,
                        )
                    resp.raise_for_status()
                logger.debug("Telegram message sent to %s", chat_id)
            except Exception as exc:
                logger.exception("Failed to send Telegram message: %s", exc)

    async def receive(self) -> IncomingMessage:
        """Wait for and return the next incoming message."""
        return await self._inbox.get()

    # ------------------------------------------------------------------
    # Test helpers
    # ------------------------------------------------------------------

    async def inject_update(self, update: dict) -> None:
        """Inject a fake update for testing."""
        msg = self._update_to_message(update)
        if msg:
            await self._inbox.put(msg)
