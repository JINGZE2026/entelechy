"""CLI gateway using asyncio.Queue for local chat interactions."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from entelechy.gateway import GatewayHandler, IncomingMessage, OutgoingMessage

logger = logging.getLogger(__name__)


class CliGateway(GatewayHandler):
    """Gateway that reads/writes via asyncio.Queue for local CLI use."""

    def __init__(self) -> None:
        self._inbox: asyncio.Queue[IncomingMessage] = asyncio.Queue()
        self._outbox: asyncio.Queue[OutgoingMessage] = asyncio.Queue()
        self._name = "cli"

    def get_name(self) -> str:
        return self._name

    async def send(self, message: OutgoingMessage) -> None:
        """Enqueue an outgoing message."""
        await self._outbox.put(message)
        logger.debug("CLI gateway sent message to %s", message.recipient_id)

    async def receive(self) -> IncomingMessage:
        """Wait for and return the next incoming message."""
        return await self._inbox.get()

    async def put_incoming(self, user_id: str, content: str) -> None:
        """Helper to inject a user message into the inbox."""
        msg = IncomingMessage(
            user_id=user_id,
            content=content,
            platform="cli",
            timestamp=str(time.time()),
            metadata={"source": "local"},
        )
        await self._inbox.put(msg)

    async def get_outgoing(self) -> OutgoingMessage:
        """Helper to retrieve the next outgoing message."""
        return await self._outbox.get()

    def get_outgoing_nowait(self) -> OutgoingMessage | None:
        """Non-blocking retrieve of outgoing message if available."""
        if self._outbox.empty():
            return None
        try:
            return self._outbox.get_nowait()
        except asyncio.QueueEmpty:
            return None
