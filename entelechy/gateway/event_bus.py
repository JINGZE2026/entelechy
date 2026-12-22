"""Event-driven webhook system with pub/sub architecture.

Provides:
1. EventBus: Central event dispatch with typed event channels
2. WebhookEventEmitter: Converts gateway events into typed events
3. EventSubscription: Pattern-matching subscription with filters
4. Async event processing with backpressure control

Usage:
    from entelechy.gateway.event_bus import EventBus, Event

    bus = EventBus()
    bus.subscribe("message.received", handler=on_message)
    bus.subscribe("message.*", handler=on_any_message)

    await bus.emit(Event("message.received", data={"user": "alice"}))
"""
from __future__ import annotations

import asyncio
import fnmatch
import logging
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Coroutine

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data types
# ---------------------------------------------------------------------------

class EventPriority(int, Enum):
    """Event processing priority."""
    LOW = 0
    NORMAL = 1
    HIGH = 2
    CRITICAL = 3


@dataclass
class Event:
    """A typed event with metadata."""
    type: str
    data: dict[str, Any] = field(default_factory=dict)
    source: str = ""
    event_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    timestamp: float = field(default_factory=time.time)
    priority: EventPriority = EventPriority.NORMAL
    correlation_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "data": self.data,
            "source": self.source,
            "event_id": self.event_id,
            "timestamp": self.timestamp,
            "priority": self.priority.value,
            "correlation_id": self.correlation_id,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Event:
        d = dict(d)
        if "priority" in d and isinstance(d["priority"], int):
            d["priority"] = EventPriority(d["priority"])
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


@dataclass
class Subscription:
    """An event subscription with optional filter."""
    sub_id: str
    pattern: str           # glob pattern, e.g. "message.*"
    handler: Callable[[Event], Coroutine[Any, Any, None]]
    filter_fn: Callable[[Event], bool] | None = None
    priority: EventPriority = EventPriority.NORMAL
    max_retries: int = 2
    created_at: float = field(default_factory=time.time)

    def matches(self, event_type: str) -> bool:
        """Check if this subscription matches an event type."""
        return fnmatch.fnmatch(event_type, self.pattern)


@dataclass
class EventStats:
    """Statistics for event processing."""
    total_emitted: int = 0
    total_delivered: int = 0
    total_failed: int = 0
    total_dropped: int = 0
    by_type: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    by_subscription: dict[str, int] = field(default_factory=lambda: defaultdict(int))


# ---------------------------------------------------------------------------
# EventBus
# ---------------------------------------------------------------------------

class EventBus:
    """Central event bus with pub/sub pattern matching.

    Features:
    - Glob-pattern subscription (e.g., "message.*", "agent.**")
    - Priority-based delivery ordering
    - Async handler execution with backpressure
    - Dead letter queue for failed deliveries
    - Event replay for recovery
    """

    def __init__(
        self,
        max_queue_size: int = 1000,
        max_handlers_per_event: int = 50,
        dead_letter_capacity: int = 100,
        replay_capacity: int = 500,
    ) -> None:
        self._subscriptions: dict[str, Subscription] = {}
        self._queue: asyncio.Queue[Event] = asyncio.Queue(maxsize=max_queue_size)
        self._dead_letters: list[Event] = []
        self._dead_letter_capacity = dead_letter_capacity
        self._replay_buffer: list[Event] = []
        self._replay_capacity = replay_capacity
        self._max_handlers_per_event = max_handlers_per_event
        self._stats = EventStats()
        self._running = False
        self._dispatch_task: asyncio.Task | None = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def start(self) -> None:
        """Start the event dispatch loop."""
        if self._running:
            return
        self._running = True
        self._dispatch_task = asyncio.create_task(self._dispatch_loop())
        logger.info("EventBus started")

    async def stop(self) -> None:
        """Stop the event dispatch loop."""
        self._running = False
        if self._dispatch_task and not self._dispatch_task.done():
            self._dispatch_task.cancel()
            try:
                await self._dispatch_task
            except asyncio.CancelledError:
                pass
        logger.info("EventBus stopped (emitted=%d, delivered=%d, failed=%d)",
                     self._stats.total_emitted, self._stats.total_delivered,
                     self._stats.total_failed)

    # ------------------------------------------------------------------
    # Subscribe / Unsubscribe
    # ------------------------------------------------------------------

    def subscribe(
        self,
        pattern: str,
        handler: Callable[[Event], Coroutine[Any, Any, None]],
        filter_fn: Callable[[Event], bool] | None = None,
        priority: EventPriority = EventPriority.NORMAL,
        max_retries: int = 2,
    ) -> str:
        """Subscribe to events matching a glob pattern.

        Args:
            pattern: Glob pattern (e.g., "message.*", "agent.**").
            handler: Async callback invoked for matching events.
            filter_fn: Optional additional filter function.
            priority: Handler priority (higher = called first).
            max_retries: Max retry attempts on handler failure.

        Returns:
            Subscription ID for later unsubscription.
        """
        sub_id = uuid.uuid4().hex[:8]
        sub = Subscription(
            sub_id=sub_id,
            pattern=pattern,
            handler=handler,
            filter_fn=filter_fn,
            priority=priority,
            max_retries=max_retries,
        )
        self._subscriptions[sub_id] = sub
        logger.debug("Subscribed %s to %s", sub_id, pattern)
        return sub_id

    def unsubscribe(self, sub_id: str) -> bool:
        """Remove a subscription by ID.

        Returns True if found and removed.
        """
        if sub_id in self._subscriptions:
            del self._subscriptions[sub_id]
            return True
        return False

    def get_subscriptions(self) -> list[dict[str, Any]]:
        """List all active subscriptions."""
        return [
            {
                "sub_id": s.sub_id,
                "pattern": s.pattern,
                "priority": s.priority.value,
                "created_at": s.created_at,
            }
            for s in self._subscriptions.values()
        ]

    # ------------------------------------------------------------------
    # Emit
    # ------------------------------------------------------------------

    async def emit(self, event: Event) -> bool:
        """Emit an event to the bus.

        Returns True if the event was queued, False if dropped (queue full).
        """
        self._stats.total_emitted += 1
        self._stats.by_type[event.type] += 1

        # Record in replay buffer
        self._replay_buffer.append(event)
        if len(self._replay_buffer) > self._replay_capacity:
            self._replay_buffer = self._replay_buffer[-self._replay_capacity:]

        try:
            self._queue.put_nowait(event)
            return True
        except asyncio.QueueFull:
            self._stats.total_dropped += 1
            self._add_dead_letter(event, "queue_full")
            logger.warning("EventBus queue full, dropped event %s", event.type)
            return False

    def emit_sync(self, event: Event) -> bool:
        """Synchronous emit - queues event without awaiting.

        Returns True if queued, False if dropped.
        """
        self._stats.total_emitted += 1
        self._stats.by_type[event.type] += 1
        try:
            self._queue.put_nowait(event)
            return True
        except asyncio.QueueFull:
            self._stats.total_dropped += 1
            return False

    # ------------------------------------------------------------------
    # Dispatch
    # ------------------------------------------------------------------

    async def _dispatch_loop(self) -> None:
        """Main dispatch loop."""
        while self._running:
            try:
                event = await asyncio.wait_for(self._queue.get(), timeout=1.0)
            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                break

            await self._dispatch_event(event)

    async def _dispatch_event(self, event: Event) -> None:
        """Dispatch a single event to matching subscriptions."""
        # Find matching subscriptions, sorted by priority (high first)
        matching = sorted(
            [s for s in self._subscriptions.values() if s.matches(event.type)],
            key=lambda s: s.priority.value,
            reverse=True,
        )

        if not matching:
            return

        # Limit handlers per event
        matching = matching[:self._max_handlers_per_event]

        for sub in matching:
            # Apply optional filter
            if sub.filter_fn and not sub.filter_fn(event):
                continue

            # Attempt delivery with retries
            for attempt in range(sub.max_retries + 1):
                try:
                    await sub.handler(event)
                    self._stats.total_delivered += 1
                    self._stats.by_subscription[sub.sub_id] += 1
                    break
                except Exception as exc:
                    if attempt < sub.max_retries:
                        logger.debug(
                            "Handler %s failed (attempt %d/%d): %s",
                            sub.sub_id, attempt + 1, sub.max_retries + 1, exc,
                        )
                        await asyncio.sleep(0.1 * (attempt + 1))  # Simple backoff
                    else:
                        self._stats.total_failed += 1
                        self._add_dead_letter(event, f"handler_error:{exc}")
                        logger.warning(
                            "Handler %s failed after %d attempts: %s",
                            sub.sub_id, sub.max_retries + 1, exc,
                        )

    # ------------------------------------------------------------------
    # Dead letters & Replay
    # ------------------------------------------------------------------

    def _add_dead_letter(self, event: Event, reason: str) -> None:
        """Add an event to the dead letter queue."""
        event.data["_dead_letter_reason"] = reason
        self._dead_letters.append(event)
        if len(self._dead_letters) > self._dead_letter_capacity:
            self._dead_letters = self._dead_letters[-self._dead_letter_capacity:]

    def get_dead_letters(self, limit: int = 20) -> list[dict[str, Any]]:
        """Get recent dead-letter events."""
        return [e.to_dict() for e in self._dead_letters[-limit:]]

    def replay_events(self, pattern: str = "*", limit: int = 100) -> list[Event]:
        """Get events from replay buffer matching a pattern.

        These can be re-emitted for recovery.
        """
        return [
            e for e in self._replay_buffer[-limit:]
            if fnmatch.fnmatch(e.type, pattern)
        ]

    async def replay_dead_letters(self, pattern: str = "*") -> int:
        """Re-emit dead letter events matching pattern.

        Returns count of re-emitted events.
        """
        count = 0
        to_replay = [e for e in self._dead_letters if fnmatch.fnmatch(e.type, pattern)]
        self._dead_letters.clear()
        for event in to_replay:
            event.data.pop("_dead_letter_reason", None)
            if await self.emit(event):
                count += 1
        return count

    # ------------------------------------------------------------------
    # Stats
    # ------------------------------------------------------------------

    def get_stats(self) -> dict[str, Any]:
        """Get event bus statistics."""
        return {
            "total_emitted": self._stats.total_emitted,
            "total_delivered": self._stats.total_delivered,
            "total_failed": self._stats.total_failed,
            "total_dropped": self._stats.total_dropped,
            "subscription_count": len(self._subscriptions),
            "dead_letter_count": len(self._dead_letters),
            "replay_buffer_size": len(self._replay_buffer),
            "queue_size": self._queue.qsize(),
            "by_type": dict(self._stats.by_type),
        }

    @property
    def subscription_count(self) -> int:
        return len(self._subscriptions)

    @property
    def is_running(self) -> bool:
        return self._running


# ---------------------------------------------------------------------------
# WebhookEventEmitter - Bridge between gateways and event bus
# ---------------------------------------------------------------------------

class WebhookEventEmitter:
    """Converts gateway incoming/outgoing messages into typed events.

    Events emitted:
    - gateway.message.received: When a gateway receives a message
    - gateway.message.sent: When a gateway sends a response
    - gateway.error: When a gateway encounters an error
    - gateway.started: When a gateway starts
    - gateway.stopped: When a gateway stops
    """

    def __init__(self, bus: EventBus) -> None:
        self._bus = bus

    async def on_message_received(self, platform: str, user_id: str, content: str) -> None:
        """Emit a message.received event."""
        await self._bus.emit(Event(
            type="gateway.message.received",
            data={
                "platform": platform,
                "user_id": user_id,
                "content": content,
            },
            source=platform,
        ))

    async def on_message_sent(self, platform: str, recipient_id: str, content: str) -> None:
        """Emit a message.sent event."""
        await self._bus.emit(Event(
            type="gateway.message.sent",
            data={
                "platform": platform,
                "recipient_id": recipient_id,
                "content": content,
            },
            source=platform,
        ))

    async def on_error(self, platform: str, error: str) -> None:
        """Emit a gateway.error event."""
        await self._bus.emit(Event(
            type="gateway.error",
            data={"platform": platform, "error": error},
            source=platform,
            priority=EventPriority.HIGH,
        ))

    async def on_gateway_started(self, platform: str) -> None:
        """Emit a gateway.started event."""
        await self._bus.emit(Event(
            type="gateway.started",
            data={"platform": platform},
            source=platform,
        ))

    async def on_gateway_stopped(self, platform: str) -> None:
        """Emit a gateway.stopped event."""
        await self._bus.emit(Event(
            type="gateway.stopped",
            data={"platform": platform},
            source=platform,
        ))
