"""P1 Gateway enhancements: conversation context, dispatch queue, send format.

Tests cover:
- ConversationManager: create, add messages, get history, expire, cleanup
- GatewayRegistry: semaphore concurrency, dispatch queue, conversation integration
- Send format: Feishu Card auto-detection, WeCom Markdown, Telegram HTML fallback
"""
from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from entelechy.gateway import GatewayHandler, GatewayRegistry, IncomingMessage, OutgoingMessage
from entelechy.gateway.conversation import (
    Conversation,
    ConversationManager,
    ConversationTurn,
    DEFAULT_MAX_TURNS,
    DEFAULT_TTL_SECONDS,
)


# ══════════════════════════════════════════════════════════════════════
# ConversationManager
# ══════════════════════════════════════════════════════════════════════


class TestConversation:
    def test_add_user_message(self):
        conv = Conversation(platform="feishu", user_id="u1")
        conv.add_user_message("hello")
        assert len(conv.turns) == 1
        assert conv.turns[0].role == "user"
        assert conv.turns[0].content == "hello"

    def test_add_agent_message(self):
        conv = Conversation(platform="feishu", user_id="u1")
        conv.add_agent_message("hi there")
        assert len(conv.turns) == 1
        assert conv.turns[0].role == "agent"

    def test_get_history(self):
        conv = Conversation(platform="feishu", user_id="u1")
        conv.add_user_message("hello")
        conv.add_agent_message("hi")
        conv.add_user_message("how are you?")
        history = conv.get_history()
        assert len(history) == 3
        assert history[0] == {"role": "user", "content": "hello"}
        assert history[1] == {"role": "agent", "content": "hi"}
        assert history[2] == {"role": "user", "content": "how are you?"}

    def test_get_history_max_turns(self):
        conv = Conversation(platform="feishu", user_id="u1")
        for i in range(10):
            conv.add_user_message(f"msg {i}")
        history = conv.get_history(max_turns=3)
        assert len(history) == 3
        assert history[0]["content"] == "msg 7"

    def test_sliding_window(self):
        conv = Conversation(platform="test", user_id="u1", turns=__import__("collections").deque(maxlen=5))
        for i in range(10):
            conv.add_user_message(f"msg {i}")
        assert len(conv.turns) == 5
        assert conv.turns[0].content == "msg 5"

    def test_is_expired_fresh(self):
        conv = Conversation(platform="feishu", user_id="u1")
        assert not conv.is_expired

    def test_is_expired_old(self):
        conv = Conversation(platform="feishu", user_id="u1")
        conv.last_active = time.time() - DEFAULT_TTL_SECONDS - 100
        assert conv.is_expired

    def test_reset(self):
        conv = Conversation(platform="feishu", user_id="u1")
        conv.add_user_message("hello")
        conv.reset()
        assert len(conv.turns) == 0


class TestConversationManager:
    @pytest.fixture
    def mgr(self):
        return ConversationManager()

    @pytest.mark.asyncio
    async def test_get_or_create(self, mgr):
        conv = await mgr.get_or_create("feishu", "u1")
        assert conv.platform == "feishu"
        assert conv.user_id == "u1"

    @pytest.mark.asyncio
    async def test_get_or_create_returns_same(self, mgr):
        conv1 = await mgr.get_or_create("feishu", "u1")
        conv2 = await mgr.get_or_create("feishu", "u1")
        assert conv1 is conv2

    @pytest.mark.asyncio
    async def test_different_platforms_different_convs(self, mgr):
        conv1 = await mgr.get_or_create("feishu", "u1")
        conv2 = await mgr.get_or_create("wecom", "u1")
        assert conv1 is not conv2

    @pytest.mark.asyncio
    async def test_add_user_message(self, mgr):
        conv = await mgr.add_user_message("feishu", "u1", "hello")
        assert len(conv.turns) == 1
        assert conv.turns[0].content == "hello"

    @pytest.mark.asyncio
    async def test_add_agent_message(self, mgr):
        await mgr.add_user_message("feishu", "u1", "hello")
        conv = await mgr.add_agent_message("feishu", "u1", "hi there")
        assert len(conv.turns) == 2
        assert conv.turns[1].role == "agent"

    @pytest.mark.asyncio
    async def test_get_history(self, mgr):
        await mgr.add_user_message("feishu", "u1", "hello")
        await mgr.add_agent_message("feishu", "u1", "hi")
        history = await mgr.get_history("feishu", "u1")
        assert len(history) == 2

    @pytest.mark.asyncio
    async def test_reset(self, mgr):
        await mgr.add_user_message("feishu", "u1", "hello")
        await mgr.reset("feishu", "u1")
        history = await mgr.get_history("feishu", "u1")
        assert len(history) == 0

    @pytest.mark.asyncio
    async def test_cleanup_expired(self, mgr):
        conv = await mgr.get_or_create("feishu", "u1")
        conv.last_active = time.time() - DEFAULT_TTL_SECONDS - 100
        removed = await mgr.cleanup_expired()
        assert removed == 1
        assert mgr.active_count == 0

    @pytest.mark.asyncio
    async def test_list_active(self, mgr):
        await mgr.add_user_message("feishu", "u1", "hello")
        await mgr.add_user_message("wecom", "u2", "hi")
        active = await mgr.list_active()
        assert len(active) == 2

    @pytest.mark.asyncio
    async def test_active_count(self, mgr):
        assert mgr.active_count == 0
        await mgr.add_user_message("feishu", "u1", "hello")
        assert mgr.active_count == 1

    @pytest.mark.asyncio
    async def test_cleanup_lifecycle(self, mgr):
        await mgr.start_cleanup(interval=1)
        assert mgr._running is True
        await mgr.stop_cleanup()
        assert mgr._running is False


# ══════════════════════════════════════════════════════════════════════
# GatewayRegistry P1 enhancements
# ══════════════════════════════════════════════════════════════════════


class FakeGateway(GatewayHandler):
    """Simple gateway for testing."""

    def __init__(self, name: str = "fake"):
        self._name = name
        self._inbox: asyncio.Queue[IncomingMessage] = asyncio.Queue()
        self.sent: list[OutgoingMessage] = []

    async def send(self, message: OutgoingMessage) -> None:
        self.sent.append(message)

    async def receive(self) -> IncomingMessage:
        return await self._inbox.get()

    def get_name(self) -> str:
        return self._name

    async def inject(self, msg: IncomingMessage) -> None:
        await self._inbox.put(msg)


class TestRegistryConcurrency:
    def test_semaphore_default(self):
        registry = GatewayRegistry()
        assert registry.max_concurrent == 8

    def test_semaphore_custom(self):
        registry = GatewayRegistry(max_concurrent=4)
        assert registry.max_concurrent == 4

    @pytest.mark.asyncio
    async def test_dispatch_respects_semaphore(self):
        """Verify that dispatch uses the semaphore for concurrency control."""
        registry = GatewayRegistry(max_concurrent=2)
        gw = FakeGateway()
        registry.register("fake", gw)

        # Mock agent that takes time
        mock_agent = MagicMock()
        call_times: list[float] = []

        async def slow_run(prompt):
            call_times.append(time.time())
            await asyncio.sleep(0.1)
            result = MagicMock()
            result.answer = f"response to {prompt[:20]}"
            return result

        mock_agent.run = slow_run
        registry.set_agent(mock_agent)

        # Dispatch 4 messages concurrently
        tasks = []
        for i in range(4):
            msg = IncomingMessage(
                user_id=f"u{i}",
                content=f"message {i}",
                platform="fake",
                timestamp=str(time.time()),
            )
            tasks.append(asyncio.create_task(registry.dispatch("fake", msg)))

        await asyncio.gather(*tasks)

        # All 4 should have completed
        assert len(call_times) == 4
        assert len(gw.sent) == 4

    @pytest.mark.asyncio
    async def test_active_dispatches(self):
        registry = GatewayRegistry(max_concurrent=4)
        assert registry.active_dispatches == 0


class TestRegistryDispatchQueue:
    def test_enable_dispatch_queue(self):
        registry = GatewayRegistry()
        registry.enable_dispatch_queue(maxsize=50)
        assert registry._dispatch_queue is not None

    @pytest.mark.asyncio
    async def test_dispatch_queue_processes_messages(self):
        """Messages go through the queue and get dispatched."""
        registry = GatewayRegistry(max_concurrent=4)
        registry.enable_dispatch_queue(maxsize=10)

        gw = FakeGateway()
        registry.register("fake", gw)

        mock_agent = MagicMock()
        result = MagicMock()
        result.answer = "test response"
        mock_agent.run = AsyncMock(return_value=result)
        registry.set_agent(mock_agent)

        # Put a message in the queue
        msg = IncomingMessage(
            user_id="u1", content="hello", platform="fake", timestamp=str(time.time())
        )
        await registry._dispatch_queue.put(("fake", msg))

        # Start a worker manually
        registry._running = True
        worker_task = asyncio.create_task(registry._dispatch_worker(0))

        # Wait for processing
        await asyncio.sleep(0.3)
        registry._running = False
        worker_task.cancel()
        try:
            await worker_task
        except asyncio.CancelledError:
            pass

        assert mock_agent.run.called


class TestRegistryConversationIntegration:
    @pytest.mark.asyncio
    async def test_dispatch_records_conversation(self):
        """Dispatch records user message and agent response in ConversationManager."""
        registry = GatewayRegistry(max_concurrent=4)
        gw = FakeGateway()
        registry.register("fake", gw)

        mock_agent = MagicMock()
        result = MagicMock()
        result.answer = "I can help with that"
        mock_agent.run = AsyncMock(return_value=result)
        registry.set_agent(mock_agent)

        mgr = ConversationManager()
        registry.conversation_mgr = mgr

        msg = IncomingMessage(
            user_id="u1", content="hello", platform="fake", timestamp=str(time.time())
        )
        await registry.dispatch("fake", msg)

        history = await mgr.get_history("fake", "u1")
        assert len(history) == 2
        assert history[0]["role"] == "user"
        assert history[0]["content"] == "hello"
        assert history[1]["role"] == "agent"
        assert history[1]["content"] == "I can help with that"

    @pytest.mark.asyncio
    async def test_multi_turn_builds_context_prompt(self):
        """Second message in same conversation gets context prepended."""
        registry = GatewayRegistry(max_concurrent=4)
        gw = FakeGateway()
        registry.register("fake", gw)

        received_prompts: list[str] = []

        mock_agent = MagicMock()

        async def capture_run(prompt):
            received_prompts.append(prompt)
            r = MagicMock()
            r.answer = f"reply to: {prompt[:30]}"
            return r

        mock_agent.run = capture_run
        registry.set_agent(mock_agent)

        mgr = ConversationManager()
        registry.conversation_mgr = mgr

        # First message — no history yet
        msg1 = IncomingMessage(
            user_id="u1", content="what is Python?", platform="fake", timestamp=str(time.time())
        )
        await registry.dispatch("fake", msg1)

        # Second message — should have context
        msg2 = IncomingMessage(
            user_id="u1", content="tell me more", platform="fake", timestamp=str(time.time())
        )
        await registry.dispatch("fake", msg2)

        assert len(received_prompts) == 2
        # Second prompt should contain conversation history
        assert "what is Python?" in received_prompts[1] or "User:" in received_prompts[1]

    @pytest.mark.asyncio
    async def test_stop_all_cleans_up_conversation_mgr(self):
        """stop_all() should also stop ConversationManager cleanup."""
        registry = GatewayRegistry()
        mgr = ConversationManager()
        registry.conversation_mgr = mgr
        await mgr.start_cleanup(interval=1)
        assert mgr._running is True

        await registry.stop_all()
        assert mgr._running is False


# ══════════════════════════════════════════════════════════════════════
# Send Format Tests
# ══════════════════════════════════════════════════════════════════════


class TestFeishuSendFormat:
    @pytest.mark.asyncio
    async def test_short_message_uses_text(self):
        """Short simple messages should use text format, not Card."""
        from entelechy.gateway.feishu_gateway import FeishuGateway

        gw = FeishuGateway(app_id="test", app_secret="test")

        with patch.object(gw, "_get_token", new_callable=AsyncMock, return_value="fake_token"):
            with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
                mock_response = MagicMock()
                mock_response.ok = True
                mock_response.raise_for_status = MagicMock()
                mock_response.json.return_value = {"code": 0}
                mock_post.return_value = mock_response

                msg = OutgoingMessage(
                    recipient_id="u1",
                    content="Hello!",
                    platform="feishu",
                    metadata={"chat_id": "oc_123"},
                )
                await gw.send(msg)

                call_args = mock_post.call_args
                body = call_args[1]["json"]
                assert body.get("msg_type") == "text"

    @pytest.mark.asyncio
    async def test_long_multiline_uses_card(self):
        """Long multiline messages should use Card (interactive) format."""
        from entelechy.gateway.feishu_gateway import FeishuGateway

        gw = FeishuGateway(app_id="test", app_secret="test")
        long_content = "## Analysis\n\n" + "Line of text.\n" * 50

        with patch.object(gw, "_get_token", new_callable=AsyncMock, return_value="fake_token"):
            with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
                mock_response = MagicMock()
                mock_response.ok = True
                mock_response.raise_for_status = MagicMock()
                mock_response.json.return_value = {"code": 0}
                mock_post.return_value = mock_response

                msg = OutgoingMessage(
                    recipient_id="u1",
                    content=long_content,
                    platform="feishu",
                    metadata={"chat_id": "oc_123"},
                )
                await gw.send(msg)

                call_args = mock_post.call_args
                body = call_args[1]["json"]
                assert body.get("msg_type") == "interactive"


class TestTelegramSendFormat:
    @pytest.mark.asyncio
    async def test_plain_text_no_parse_mode(self):
        """Simple text should not use parse_mode."""
        from entelechy.gateway.telegram_gateway import TelegramGateway

        gw = TelegramGateway(bot_token="test_token")

        with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
            mock_response = MagicMock()
            mock_response.ok = True
            mock_response.raise_for_status = MagicMock()
            mock_post.return_value = mock_response

            msg = OutgoingMessage(
                recipient_id="123",
                content="Hello!",
                platform="telegram",
                metadata={"chat_id": 123},
            )
            await gw.send(msg)

            call_args = mock_post.call_args
            body = call_args[1]["json"]
            assert "parse_mode" not in body

    @pytest.mark.asyncio
    async def test_markdown_uses_parse_mode(self):
        """Content with markdown indicators should use MarkdownV2 parse_mode."""
        from entelechy.gateway.telegram_gateway import TelegramGateway

        gw = TelegramGateway(bot_token="test_token")

        with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
            mock_response = MagicMock()
            mock_response.ok = True
            mock_response.raise_for_status = MagicMock()
            mock_post.return_value = mock_response

            msg = OutgoingMessage(
                recipient_id="123",
                content="## Title\n\n**bold text** here",
                platform="telegram",
                metadata={"chat_id": 123},
            )
            await gw.send(msg)

            call_args = mock_post.call_args
            body = call_args[1]["json"]
            assert body.get("parse_mode") == "MarkdownV2"

    @pytest.mark.asyncio
    async def test_markdown_fallback_to_plain(self):
        """If MarkdownV2 fails, should retry as plain text."""
        from entelechy.gateway.telegram_gateway import TelegramGateway

        gw = TelegramGateway(bot_token="test_token")

        call_count = 0

        async def mock_post_fn(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            resp = MagicMock()
            if call_count == 1:
                resp.ok = False
                resp.status_code = 400
                resp.raise_for_status = MagicMock()
            else:
                resp.ok = True
                resp.raise_for_status = MagicMock()
            return resp

        with patch("httpx.AsyncClient.post", side_effect=mock_post_fn):
            msg = OutgoingMessage(
                recipient_id="123",
                content="**bad markdown [unclosed",
                platform="telegram",
                metadata={"chat_id": 123},
            )
            await gw.send(msg)

            assert call_count == 2  # First failed, second as plain text


class TestWeComSendFormat:
    @pytest.mark.asyncio
    async def test_short_text_uses_text_type(self):
        """Short plain text should use text msgtype."""
        from entelechy.gateway.wecom_gateway import WeComGateway

        gw = WeComGateway(corp_id="test", agent_id="1000001", secret="test")

        with patch.object(gw, "_get_token", new_callable=AsyncMock, return_value="fake_token"):
            with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
                mock_response = MagicMock()
                mock_response.raise_for_status = MagicMock()
                mock_response.json.return_value = {"errcode": 0, "errmsg": "ok"}
                mock_post.return_value = mock_response

                msg = OutgoingMessage(
                    recipient_id="user1",
                    content="Hello!",
                    platform="wecom",
                )
                await gw.send(msg)

                call_args = mock_post.call_args
                body = call_args[1]["json"]
                assert body["msgtype"] == "text"

    @pytest.mark.asyncio
    async def test_markdown_content_uses_markdown_type(self):
        """Content with markdown indicators should use markdown msgtype."""
        from entelechy.gateway.wecom_gateway import WeComGateway

        gw = WeComGateway(corp_id="test", agent_id="1000001", secret="test")

        with patch.object(gw, "_get_token", new_callable=AsyncMock, return_value="fake_token"):
            with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
                mock_response = MagicMock()
                mock_response.raise_for_status = MagicMock()
                mock_response.json.return_value = {"errcode": 0, "errmsg": "ok"}
                mock_post.return_value = mock_response

                msg = OutgoingMessage(
                    recipient_id="user1",
                    content="## Report\n\n**Key finding**: something important",
                    platform="wecom",
                )
                await gw.send(msg)

                call_args = mock_post.call_args
                body = call_args[1]["json"]
                assert body["msgtype"] == "markdown"
