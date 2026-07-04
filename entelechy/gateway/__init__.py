"""Pluggable gateway system for multi-platform messaging."""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class IncomingMessage:
    """A message received from an external platform."""

    user_id: str
    content: str
    platform: str
    timestamp: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class OutgoingMessage:
    """A message to be sent to an external platform."""

    recipient_id: str
    content: str
    platform: str
    metadata: dict[str, Any] = field(default_factory=dict)


class GatewayHandler(ABC):
    """Abstract base class for all platform gateways."""

    @abstractmethod
    async def send(self, message: OutgoingMessage) -> None:
        """Send a message to the platform."""

    @abstractmethod
    async def receive(self) -> IncomingMessage:
        """Receive a message from the platform (blocking)."""

    @abstractmethod
    def get_name(self) -> str:
        """Return the unique name of this gateway."""


class GatewayRegistry:
    """Central registry managing all active gateways."""

    def __init__(self) -> None:
        self._gateways: dict[str, GatewayHandler] = {}

    def register(self, name: str, handler: GatewayHandler) -> None:
        """Register a gateway handler under a unique name."""
        self._gateways[name] = handler
        logger.info("Registered gateway: %s", name)

    def get(self, name: str) -> GatewayHandler:
        """Retrieve a gateway by name."""
        if name not in self._gateways:
            raise KeyError(f"Gateway '{name}' not found in registry")
        return self._gateways[name]

    def list_gateways(self) -> list[str]:
        """List all registered gateway names."""
        return list(self._gateways.keys())

    async def dispatch(self, gateway_name: str, message: IncomingMessage) -> OutgoingMessage:
        """Dispatch an incoming message to the agent and return the response.

        For MVP this simply routes the message back through the same gateway.
        In production, this would invoke the agent's ReAct loop and return
        the agent's answer wrapped in an OutgoingMessage.
        """
        gateway = self.get(gateway_name)
        # Create an outgoing response echoing the incoming content
        response = OutgoingMessage(
            recipient_id=message.user_id,
            content=f"Echo: {message.content}",
            platform=message.platform,
            metadata={"gateway": gateway_name, **message.metadata},
        )
        await gateway.send(response)
        return response
