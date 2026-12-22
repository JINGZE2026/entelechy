"""Pluggable gateway system for multi-platform messaging."""
from __future__ import annotations

import asyncio
import inspect
import logging
import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable, Coroutine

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

    async def send_typing(self, user_id: str, typing: bool) -> None:
        """Optional: show/hide a typing indicator (e.g. WeChat "对方正在输入…").

        Default is a no-op. Gateways that support a typing status (e.g.
        WeChat iLink via ``/ilink/bot/sendtyping``) override this.
        """
        return None


class GatewayRegistry:
    """Central registry managing all active gateways.

    The registry connects external messaging platforms (Feishu, WeCom,
    WeChat, Telegram, etc.) to the Agent's ReAct loop.  Incoming
    messages are dispatched to ``agent.run()`` and the resulting answer
    is sent back through the originating gateway.

    Features:
      * **Concurrency control** — a semaphore limits how many agent
        calls run in parallel (default 8).  Overflow messages are
        queued in an async ``dispatch_queue`` so no message is lost.
      * **Conversation context** — an optional ``ConversationManager``
        maintains per-user, per-platform chat history so the agent
        receives multi-turn context instead of isolated single prompts.

    Usage::

        registry = GatewayRegistry(max_concurrent=4)
        registry.set_agent(my_react_agent)
        registry.register("feishu", feishu_gw)

        # Enable conversation context (recommended)
        from entelechy.gateway.conversation import ConversationManager
        registry.conversation_mgr = ConversationManager()

        await registry.start_all()
        await registry.listen_all()
    """

    def __init__(self, max_concurrent: int = 8) -> None:
        self._gateways: dict[str, GatewayHandler] = {}
        self._agent: Any | None = None
        self._running: bool = False
        self._listen_tasks: dict[str, asyncio.Task] = {}

        # Concurrency control
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._max_concurrent = max_concurrent
        self._dispatch_queue: asyncio.Queue[tuple[str, IncomingMessage]] | None = None
        self._dispatch_worker_count: int = 0

        # Conversation context
        self._conversation_mgr: Any | None = None  # ConversationManager

        # P2: Middleware, Router, Rate Limiter
        self._middleware_chain: Any | None = None  # MiddlewareChain
        self._message_router: Any | None = None  # MessageRouter
        self._rate_limiter: Any | None = None  # RateLimiter

        # Optional per-gateway hooks
        # on_receive(gateway_name, IncomingMessage) -> called before agent
        # on_response(gateway_name, OutgoingMessage) -> called after agent
        self._on_receive_hooks: list[Callable] = []
        self._on_response_hooks: list[Callable] = []

    # ------------------------------------------------------------------
    # Agent binding
    # ------------------------------------------------------------------

    def set_agent(self, agent: Any) -> None:
        """Bind a ReActAgent (or any object with ``async run(str) -> AgentResult``)."""
        self._agent = agent
        logger.info("GatewayRegistry: agent bound (%s)", type(agent).__name__)

    @property
    def agent(self) -> Any | None:
        return self._agent

    # ------------------------------------------------------------------
    # Conversation context
    # ------------------------------------------------------------------

    @property
    def conversation_mgr(self) -> Any | None:
        """Return the active ConversationManager (if set)."""
        return self._conversation_mgr

    @conversation_mgr.setter
    def conversation_mgr(self, mgr: Any) -> None:
        """Set the ConversationManager for multi-turn context."""
        self._conversation_mgr = mgr
        logger.info("GatewayRegistry: ConversationManager bound")

    # ------------------------------------------------------------------
    # P2: Middleware, Router, Rate Limiter
    # ------------------------------------------------------------------

    @property
    def middleware_chain(self) -> Any | None:
        return self._middleware_chain

    @middleware_chain.setter
    def middleware_chain(self, chain: Any) -> None:
        self._middleware_chain = chain
        logger.info("GatewayRegistry: MiddlewareChain bound")

    @property
    def message_router(self) -> Any | None:
        return self._message_router

    @message_router.setter
    def message_router(self, router: Any) -> None:
        self._message_router = router
        logger.info("GatewayRegistry: MessageRouter bound")

    @property
    def rate_limiter(self) -> Any | None:
        return self._rate_limiter

    @rate_limiter.setter
    def rate_limiter(self, limiter: Any) -> None:
        self._rate_limiter = limiter
        logger.info("GatewayRegistry: RateLimiter bound")

    # ------------------------------------------------------------------
    # Concurrency stats
    # ------------------------------------------------------------------

    @property
    def max_concurrent(self) -> int:
        return self._max_concurrent

    @property
    def active_dispatches(self) -> int:
        """Current number of in-flight agent dispatches."""
        return self._max_concurrent - self._semaphore._value

    # ------------------------------------------------------------------
    # Gateway registration
    # ------------------------------------------------------------------

    def register(self, name: str, handler: GatewayHandler) -> None:
        """Register a gateway handler under a unique name."""
        self._gateways[name] = handler
        logger.info("Registered gateway: %s", name)

    def unregister(self, name: str) -> None:
        """Unregister a gateway handler."""
        if name in self._gateways:
            del self._gateways[name]
            logger.info("Unregistered gateway: %s", name)

    def get(self, name: str) -> GatewayHandler:
        """Retrieve a gateway by name."""
        if name not in self._gateways:
            raise KeyError(f"Gateway '{name}' not found in registry")
        return self._gateways[name]

    def list_gateways(self) -> list[str]:
        """List all registered gateway names."""
        return list(self._gateways.keys())

    # ------------------------------------------------------------------
    # Hooks
    # ------------------------------------------------------------------

    def on_receive(self, hook: Callable) -> None:
        """Register a hook called when a message is received (before agent)."""
        self._on_receive_hooks.append(hook)

    def on_response(self, hook: Callable) -> None:
        """Register a hook called when a response is sent (after agent)."""
        self._on_response_hooks.append(hook)

    # ------------------------------------------------------------------
    # Core dispatch — the bridge between Gateway and Agent
    # ------------------------------------------------------------------

    async def dispatch(self, gateway_name: str, message: IncomingMessage) -> OutgoingMessage | None:
        """Dispatch an incoming message to the agent and return the response.

        Flow:
        1. Run ``on_receive`` hooks
        2. **Middleware chain** — reject / mutate the message (P2)
        3. **Rate limiter** — reject if over limit (P2)
        4. **Message router** — determine action (dispatch / route / drop / handle / transform) (P2)
        5. **Record user message** in ConversationManager (if bound)
        6. Build prompt: if conversation context exists, prepend history
        7. Acquire semaphore → call ``agent.run(prompt)`` → release
        8. **Record agent response** in ConversationManager (if bound)
        9. Wrap the answer in an OutgoingMessage
        10. Send via the originating gateway
        11. Run ``on_response`` hooks
        """
        # --- Pre-agent hooks ---
        for hook in self._on_receive_hooks:
            try:
                await hook(gateway_name, message)
            except Exception as exc:
                logger.warning("on_receive hook error: %s", exc)

        # --- P2-A: Middleware chain ---
        if self._middleware_chain is not None:
            try:
                message = await self._middleware_chain.run(gateway_name, message)
            except Exception as exc:
                # MiddlewareAbort or any middleware exception → reject
                logger.info("Middleware rejected message on %s: %s", gateway_name, exc)
                return None

        # --- P2-C: Rate limiter ---
        if self._rate_limiter is not None:
            if not self._rate_limiter.check_and_record(message.platform, message.user_id):
                logger.info(
                    "Rate limited: user %s on %s", message.user_id, message.platform,
                )
                return None

        # --- P2-B: Message router ---
        if self._message_router is not None:
            route_result = self._message_router.evaluate(gateway_name, message)

            if route_result.action.value == "drop":
                logger.info("Router: dropping message from %s (rule: %s)", gateway_name, route_result.rule_name)
                return None

            if route_result.action.value == "handle" and route_result.handler is not None:
                try:
                    handler_result = await route_result.handler(gateway_name, message)
                    if handler_result is not None and isinstance(handler_result, str):
                        answer = handler_result
                    else:
                        return None
                except Exception as exc:
                    logger.exception("Router handler error: %s", exc)
                    return None
                # Jump to sending the answer
                response = OutgoingMessage(
                    recipient_id=message.user_id,
                    content=answer,
                    platform=message.platform,
                    metadata={"gateway": gateway_name, "original_timestamp": message.timestamp, **message.metadata},
                )
                gateway = self.get(gateway_name)
                try:
                    await gateway.send(response)
                except Exception as exc:
                    logger.exception("Gateway.send() failed for %s: %s", gateway_name, exc)
                return response

            if route_result.action.value == "route_to" and route_result.target:
                target_gw_name = route_result.target
                if target_gw_name in self._gateways:
                    # Re-dispatch through the target gateway
                    logger.info("Router: re-routing from %s to %s", gateway_name, target_gw_name)
                    return await self.dispatch(target_gw_name, message)
                else:
                    logger.warning("Router: target gateway '%s' not found", target_gw_name)

            if route_result.action.value == "transform" and route_result.transformer:
                try:
                    message = IncomingMessage(
                        user_id=message.user_id,
                        content=route_result.transformer(message.content),
                        platform=message.platform,
                        timestamp=message.timestamp,
                        metadata=message.metadata,
                    )
                except Exception as exc:
                    logger.warning("Router transform error: %s", exc)

        # --- Conversation context: record user message ---
        prompt = message.content
        if self._conversation_mgr is not None:
            try:
                await self._conversation_mgr.add_user_message(
                    message.platform, message.user_id, message.content,
                    gateway=gateway_name,
                )
                history = await self._conversation_mgr.get_history(
                    message.platform, message.user_id,
                )
                if len(history) > 1:
                    # Build a multi-turn prompt with conversation history
                    parts: list[str] = []
                    for turn in history:
                        role_label = "User" if turn["role"] == "user" else "Assistant"
                        parts.append(f"{role_label}: {turn['content']}")
                    prompt = "\n".join(parts)
            except Exception as exc:
                logger.warning("ConversationManager error: %s", exc)

        # --- Typing indicator (e.g. WeChat "对方正在输入…") ---
        gateway = self.get(gateway_name)
        supports_typing = hasattr(gateway, "send_typing")
        typing_task: "asyncio.Task | None" = None
        if supports_typing:
            try:
                await gateway.send_typing(message.user_id, True)
                typing_task = asyncio.create_task(
                    self._typing_keepalive(gateway, message.user_id)
                )
            except Exception as exc:
                logger.debug("Failed to start typing indicator: %s", exc)
                typing_task = None

        # --- Agent invocation (semaphore-guarded) ---
        answer: str | None = None
        async with self._semaphore:
            if self._agent is not None:
                try:
                    run = self._agent.run
                    # Gateway context is intentionally passed separately so an
                    # agent's input guard does not scan older turns. Keep the
                    # fallback for third-party agents using the original API.
                    try:
                        supports_guard_input = "guard_input" in inspect.signature(run).parameters
                    except (TypeError, ValueError):
                        supports_guard_input = False
                    if supports_guard_input:
                        result = await run(prompt, guard_input=message.content)
                    else:
                        result = await run(prompt)
                    answer = result.answer
                    logger.info(
                        "Agent responded via %s for user %s (%d chars)",
                        gateway_name, message.user_id, len(answer or ""),
                    )
                except Exception as exc:
                    logger.exception("Agent.run() failed in dispatch: %s", exc)
                    answer = f"[Agent error] {exc}"
            else:
                logger.warning("No agent bound to GatewayRegistry — echoing message")
                answer = f"Echo: {message.content}"

        if answer is None:
            if typing_task is not None:
                typing_task.cancel()
                try:
                    await typing_task
                except (asyncio.CancelledError, Exception):
                    pass
            return None

        # --- Conversation context: record agent response ---
        if self._conversation_mgr is not None:
            try:
                await self._conversation_mgr.add_agent_message(
                    message.platform, message.user_id, answer,
                    gateway=gateway_name,
                )
            except Exception as exc:
                logger.warning("ConversationManager record error: %s", exc)

        # --- Build outgoing message ---
        response = OutgoingMessage(
            recipient_id=message.user_id,
            content=answer,
            platform=message.platform,
            metadata={
                "gateway": gateway_name,
                "original_timestamp": message.timestamp,
                **message.metadata,
            },
        )

        # --- Send via gateway ---
        try:
            await gateway.send(response)
        except Exception as exc:
            logger.exception("Gateway.send() failed for %s: %s", gateway_name, exc)

        # --- Stop typing indicator (reply is on its way) ---
        if typing_task is not None:
            typing_task.cancel()
            try:
                await typing_task
            except (asyncio.CancelledError, Exception):
                pass
            if supports_typing:
                try:
                    await gateway.send_typing(message.user_id, False)
                except Exception as exc:
                    logger.debug("Failed to stop typing indicator: %s", exc)

        # --- Post-response hooks ---
        for hook in self._on_response_hooks:
            try:
                await hook(gateway_name, response)
            except Exception as exc:
                logger.warning("on_response hook error: %s", exc)

        return response

    async def _typing_keepalive(self, gateway: Any, user_id: str, interval: float = 5.0) -> None:
        """Periodically re-send the typing indicator while the agent runs.

        Some platforms (e.g. WeChat iLink) only show "对方正在输入…" for a
        short window, so we refresh it every ``interval`` seconds until the
        agent finishes. Cancelled by the caller once the reply is sent.
        """
        try:
            while True:
                await asyncio.sleep(interval)
                try:
                    await gateway.send_typing(user_id, True)
                except Exception as exc:
                    logger.debug("Typing keepalive error for %s: %s", user_id, exc)
        except asyncio.CancelledError:
            pass

    # ------------------------------------------------------------------
    # Lifecycle — start / stop / listen
    # ------------------------------------------------------------------

    async def start_all(self) -> None:
        """Start all gateways that expose a ``start()`` method."""
        for name, gw in self._gateways.items():
            if hasattr(gw, "start") and asyncio.iscoroutinefunction(gw.start):
                try:
                    await gw.start()
                    logger.info("Gateway started: %s", name)
                except Exception as exc:
                    logger.exception("Failed to start gateway %s: %s", name, exc)

    async def stop_all(self) -> None:
        """Stop all gateways and cancel listen tasks."""
        self._running = False

        # Cancel listen tasks
        for name, task in self._listen_tasks.items():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._listen_tasks.clear()

        # Stop gateways with lifecycle
        for name, gw in self._gateways.items():
            if hasattr(gw, "stop") and asyncio.iscoroutinefunction(gw.stop):
                try:
                    await gw.stop()
                    logger.info("Gateway stopped: %s", name)
                except Exception as exc:
                    logger.exception("Failed to stop gateway %s: %s", name, exc)

        # Stop conversation manager cleanup
        if self._conversation_mgr is not None and hasattr(self._conversation_mgr, "stop_cleanup"):
            try:
                await self._conversation_mgr.stop_cleanup()
            except Exception as exc:
                logger.warning("Failed to stop ConversationManager cleanup: %s", exc)

    async def listen_all(self) -> None:
        """Run a dispatch loop for every registered gateway.

        Each gateway's ``receive()`` is awaited in a separate asyncio.Task;
        when a message arrives it is dispatched to ``self.dispatch()``.

        If a dispatch queue is enabled (via ``enable_dispatch_queue``),
        messages are first placed in the queue and consumed by worker
        tasks, providing back-pressure and overflow protection.

        This method blocks until ``stop_all()`` is called.
        """
        self._running = True

        # Start dispatch queue workers if queue is enabled
        if self._dispatch_queue is not None:
            worker_count = min(self._max_concurrent, len(self._gateways) * 2) or self._max_concurrent
            for i in range(worker_count):
                task = asyncio.create_task(self._dispatch_worker(i))
                self._listen_tasks[f"_worker_{i}"] = task
            logger.info("Dispatch queue enabled with %d workers", worker_count)

        for name, gw in self._gateways.items():
            task = asyncio.create_task(self._listen_one(name, gw))
            self._listen_tasks[name] = task
            logger.info("Listening on gateway: %s", name)

        # Block until stopped
        try:
            while self._running:
                await asyncio.sleep(1)
        except asyncio.CancelledError:
            pass

    def enable_dispatch_queue(self, maxsize: int = 100) -> None:
        """Enable the dispatch queue for overflow protection.

        When enabled, incoming messages are placed in an async queue
        instead of being dispatched immediately.  Worker tasks consume
        the queue and dispatch messages through the semaphore-guarded
        ``dispatch()`` method.
        """
        self._dispatch_queue = asyncio.Queue(maxsize=maxsize)
        logger.info("Dispatch queue enabled (maxsize=%d)", maxsize)

    async def _dispatch_worker(self, worker_id: int) -> None:
        """Consume messages from the dispatch queue and dispatch them."""
        assert self._dispatch_queue is not None
        while self._running:
            try:
                gateway_name, msg = await asyncio.wait_for(
                    self._dispatch_queue.get(), timeout=5.0
                )
                await self.dispatch(gateway_name, msg)
                self._dispatch_queue.task_done()
            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.exception("Dispatch worker %d error: %s", worker_id, exc)

    async def _listen_one(self, name: str, gw: GatewayHandler) -> None:
        """Consume messages from a single gateway and dispatch them.

        Uses the dispatch queue when available (overflow protection),
        otherwise dispatches inline.
        """
        while self._running:
            try:
                msg = await gw.receive()
                if self._dispatch_queue is not None:
                    await self._dispatch_queue.put((name, msg))
                else:
                    # Dispatch in a new task so we don't block the listen loop
                    asyncio.create_task(self.dispatch(name, msg))
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.exception("Listen error on %s: %s", name, exc)
                await asyncio.sleep(2)
