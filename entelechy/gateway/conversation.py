"""Per-user, per-platform conversation context manager.

Maintains a sliding window of recent messages for each (platform, user_id)
pair so that the agent can carry out multi-turn conversations through
gateways instead of treating every incoming message as an isolated request.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

# Default limits
DEFAULT_MAX_TURNS: int = 20          # messages kept per conversation
DEFAULT_TTL_SECONDS: int = 3600 * 2  # 2 hours idle → expire


@dataclass
class ConversationTurn:
    """A single turn in a conversation."""

    role: str            # "user" | "agent"
    content: str
    timestamp: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class Conversation:
    """A conversation identified by (platform, user_id)."""

    platform: str
    user_id: str
    turns: deque[ConversationTurn] = field(default_factory=lambda: deque(maxlen=DEFAULT_MAX_TURNS))
    last_active: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)

    def add_user_message(self, content: str, **meta: Any) -> None:
        self.turns.append(ConversationTurn(role="user", content=content, metadata=meta))
        self.last_active = time.time()

    def add_agent_message(self, content: str, **meta: Any) -> None:
        self.turns.append(ConversationTurn(role="agent", content=content, metadata=meta))
        self.last_active = time.time()

    def get_history(self, max_turns: int | None = None) -> list[dict[str, str]]:
        """Return conversation history as a list of {"role": ..., "content": ...} dicts.

        Suitable for passing directly to LLM chat interfaces.
        """
        turns = list(self.turns)
        if max_turns is not None:
            turns = turns[-max_turns:]
        return [{"role": t.role, "content": t.content} for t in turns]

    @property
    def is_expired(self) -> bool:
        return (time.time() - self.last_active) > DEFAULT_TTL_SECONDS

    def reset(self) -> None:
        """Clear all turns and reset the conversation."""
        self.turns.clear()
        self.last_active = time.time()


class ConversationManager:
    """Manages conversation contexts across all gateway platforms.

    Thread-safe via internal locking (asyncio.Lock for coroutines).
    """

    def __init__(
        self,
        max_turns: int = DEFAULT_MAX_TURNS,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
    ) -> None:
        self._conversations: dict[str, Conversation] = {}
        self._max_turns = max_turns
        self._ttl = ttl_seconds
        self._lock = asyncio.Lock()
        self._cleanup_task: asyncio.Task | None = None
        self._running: bool = False

    def _key(self, platform: str, user_id: str) -> str:
        return f"{platform}:{user_id}"

    # ------------------------------------------------------------------
    # Core API
    # ------------------------------------------------------------------

    async def get_or_create(self, platform: str, user_id: str) -> Conversation:
        """Get an existing conversation or create a new one."""
        async with self._lock:
            key = self._key(platform, user_id)
            conv = self._conversations.get(key)
            if conv is None or conv.is_expired:
                conv = Conversation(
                    platform=platform,
                    user_id=user_id,
                    turns=deque(maxlen=self._max_turns),
                )
                self._conversations[key] = conv
                logger.debug("New conversation created: %s", key)
            return conv

    async def add_user_message(
        self, platform: str, user_id: str, content: str, **meta: Any
    ) -> Conversation:
        """Record a user message and return the updated conversation."""
        conv = await self.get_or_create(platform, user_id)
        conv.add_user_message(content, **meta)
        return conv

    async def add_agent_message(
        self, platform: str, user_id: str, content: str, **meta: Any
    ) -> Conversation:
        """Record an agent response and return the updated conversation."""
        conv = await self.get_or_create(platform, user_id)
        conv.add_agent_message(content, **meta)
        return conv

    async def get_history(
        self, platform: str, user_id: str, max_turns: int | None = None
    ) -> list[dict[str, str]]:
        """Get conversation history for a specific user on a platform."""
        conv = await self.get_or_create(platform, user_id)
        return conv.get_history(max_turns)

    async def reset(self, platform: str, user_id: str) -> None:
        """Reset/clear a specific conversation."""
        async with self._lock:
            key = self._key(platform, user_id)
            conv = self._conversations.get(key)
            if conv:
                conv.reset()

    # ------------------------------------------------------------------
    # Batch / admin
    # ------------------------------------------------------------------

    async def list_active(self) -> list[dict[str, Any]]:
        """List all active (non-expired) conversations with metadata."""
        async with self._lock:
            result = []
            for key, conv in self._conversations.items():
                if not conv.is_expired:
                    result.append({
                        "key": key,
                        "platform": conv.platform,
                        "user_id": conv.user_id,
                        "turn_count": len(conv.turns),
                        "last_active": conv.last_active,
                    })
            return result

    async def cleanup_expired(self) -> int:
        """Remove all expired conversations. Returns count removed."""
        async with self._lock:
            expired_keys = [
                k for k, conv in self._conversations.items() if conv.is_expired
            ]
            for k in expired_keys:
                del self._conversations[k]
            if expired_keys:
                logger.info("Cleaned up %d expired conversations", len(expired_keys))
            return len(expired_keys)

    # ------------------------------------------------------------------
    # Background cleanup lifecycle
    # ------------------------------------------------------------------

    async def start_cleanup(self, interval: int = 600) -> None:
        """Start a background task that periodically removes expired conversations."""
        if self._running:
            return
        self._running = True
        self._cleanup_task = asyncio.create_task(self._cleanup_loop(interval))
        logger.info("ConversationManager cleanup started (interval=%ds)", interval)

    async def stop_cleanup(self) -> None:
        """Stop the background cleanup task."""
        self._running = False
        if self._cleanup_task:
            self._cleanup_task.cancel()
            try:
                await self._cleanup_task
            except asyncio.CancelledError:
                pass
            self._cleanup_task = None

    async def _cleanup_loop(self, interval: int) -> None:
        while self._running:
            try:
                await asyncio.sleep(interval)
                await self.cleanup_expired()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.exception("Cleanup error: %s", exc)

    @property
    def active_count(self) -> int:
        """Number of active conversations (non-expired)."""
        return sum(1 for c in self._conversations.values() if not c.is_expired)
