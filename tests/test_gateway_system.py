"""Tests for gateway system — dispatch, Feishu, WeCom, WeChat gateways."""
from __future__ import annotations

import asyncio
import json
import time
import pytest

from entelechy.gateway import (
    GatewayHandler,
    GatewayRegistry,
    IncomingMessage,
    OutgoingMessage,
)
from entelechy.core.result import AgentResult
from entelechy.gateway.conversation import ConversationManager


# ======================================================================
# Helper: Mock Agent with async run()
# ======================================================================

class MockAgent:
    """Minimal agent mock that returns a fixed answer."""

    def __init__(self, answer: str = "Hello from Entelechy!"):
        self._answer = answer
        self.run_count = 0
        self.last_input = ""

    async def run(self, user_input: str) -> AgentResult:
        self.run_count += 1
        self.last_input = user_input
        return AgentResult(
            answer=self._answer,
            iterations=1,
            tool_calls=[],
            trace=[],
        )


# ======================================================================
# Helper: In-memory gateway for testing
# ======================================================================

class InMemoryGateway(GatewayHandler):
    """Gateway that stores messages in memory for testing."""

    def __init__(self, name: str = "test"):
        self._name = name
        self._inbox: asyncio.Queue[IncomingMessage] = asyncio.Queue()
        self._sent: list[OutgoingMessage] = []

    def get_name(self) -> str:
        return self._name

    async def send(self, message: OutgoingMessage) -> None:
        self._sent.append(message)

    async def receive(self) -> IncomingMessage:
        return await self._inbox.get()

    async def inject(self, user_id: str, content: str, platform: str = "test") -> None:
        msg = IncomingMessage(
            user_id=user_id,
            content=content,
            platform=platform,
            timestamp=str(time.time()),
        )
        await self._inbox.put(msg)


# ======================================================================
# GatewayRegistry Tests
# ======================================================================

class TestGatewayRegistry:
    """Test GatewayRegistry dispatch and lifecycle."""

    @pytest.mark.asyncio
    async def test_dispatch_echo_when_no_agent(self):
        """Without an agent bound, dispatch echoes the message."""
        registry = GatewayRegistry()
        gw = InMemoryGateway("test")
        registry.register("test", gw)

        msg = IncomingMessage(
            user_id="user1", content="hello", platform="test", timestamp=str(time.time())
        )
        result = await registry.dispatch("test", msg)

        assert result is not None
        assert "Echo" in result.content
        assert len(gw._sent) == 1

    @pytest.mark.asyncio
    async def test_dispatch_calls_agent_run(self):
        """With an agent bound, dispatch calls agent.run() and returns the answer."""
        registry = GatewayRegistry()
        agent = MockAgent(answer="I am Entelechy!")
        registry.set_agent(agent)

        gw = InMemoryGateway("test")
        registry.register("test", gw)

        msg = IncomingMessage(
            user_id="user1", content="Who are you?", platform="test", timestamp=str(time.time())
        )
        result = await registry.dispatch("test", msg)

        assert result is not None
        assert result.content == "I am Entelechy!"
        assert agent.run_count == 1
        assert agent.last_input == "Who are you?"
        assert len(gw._sent) == 1
        assert gw._sent[0].content == "I am Entelechy!"

    @pytest.mark.asyncio
    async def test_dispatch_sends_via_gateway(self):
        """The response goes through the originating gateway's send()."""
        registry = GatewayRegistry()
        registry.set_agent(MockAgent("test answer"))

        gw = InMemoryGateway("feishu")
        registry.register("feishu", gw)

        msg = IncomingMessage(
            user_id="ou_123", content="hi", platform="feishu", timestamp=str(time.time())
        )
        await registry.dispatch("feishu", msg)

        assert len(gw._sent) == 1
        assert gw._sent[0].content == "test answer"
        assert gw._sent[0].platform == "feishu"
        assert gw._sent[0].recipient_id == "ou_123"

    @pytest.mark.asyncio
    async def test_dispatch_agent_error_handled(self):
        """If agent.run() raises, dispatch returns error message instead of crashing."""
        registry = GatewayRegistry()

        class FailingAgent:
            async def run(self, user_input: str) -> AgentResult:
                raise RuntimeError("LLM timeout")

        registry.set_agent(FailingAgent())

        gw = InMemoryGateway("test")
        registry.register("test", gw)

        msg = IncomingMessage(
            user_id="u1", content="hello", platform="test", timestamp=str(time.time())
        )
        result = await registry.dispatch("test", msg)

        assert result is not None
        assert "Agent error" in result.content

    @pytest.mark.asyncio
    async def test_register_unregister(self):
        """Gateway can be registered and unregistered."""
        registry = GatewayRegistry()
        gw = InMemoryGateway("test")
        registry.register("test", gw)
        assert "test" in registry.list_gateways()

        registry.unregister("test")
        assert "test" not in registry.list_gateways()

    @pytest.mark.asyncio
    async def test_get_missing_gateway_raises(self):
        """Getting a non-existent gateway raises KeyError."""
        registry = GatewayRegistry()
        with pytest.raises(KeyError, match="not found"):
            registry.get("nonexistent")

    @pytest.mark.asyncio
    async def test_hooks_called(self):
        """on_receive and on_response hooks are called during dispatch."""
        registry = GatewayRegistry()
        registry.set_agent(MockAgent("ok"))

        received = []
        responded = []

        async def on_recv(gw_name, msg):
            received.append((gw_name, msg.content))

        async def on_resp(gw_name, msg):
            responded.append((gw_name, msg.content))

        registry.on_receive(on_recv)
        registry.on_response(on_resp)

        gw = InMemoryGateway("test")
        registry.register("test", gw)

        msg = IncomingMessage(
            user_id="u1", content="ping", platform="test", timestamp=str(time.time())
        )
        await registry.dispatch("test", msg)

        assert len(received) == 1
        assert received[0] == ("test", "ping")
        assert len(responded) == 1
        assert responded[0] == ("test", "ok")

    @pytest.mark.asyncio
    async def test_listen_one_dispatches_message(self):
        """listen_all dispatches messages from all gateways."""
        registry = GatewayRegistry()
        registry.set_agent(MockAgent("response"))

        gw = InMemoryGateway("test")
        registry.register("test", gw)

        # Start listening in background
        listen_task = asyncio.create_task(registry.listen_all())

        # Give it a moment to start
        await asyncio.sleep(0.1)

        # Inject a message
        await gw.inject("user1", "hello")

        # Wait for dispatch to complete
        await asyncio.sleep(0.5)

        # Stop
        await registry.stop_all()

        # Verify the message was dispatched and sent back
        assert len(gw._sent) == 1
        assert gw._sent[0].content == "response"

    @pytest.mark.asyncio
    async def test_multi_gateway_dispatch(self):
        """Multiple gateways can be dispatched independently."""
        registry = GatewayRegistry()
        registry.set_agent(MockAgent("answer"))

        gw1 = InMemoryGateway("feishu")
        gw2 = InMemoryGateway("wecom")
        registry.register("feishu", gw1)
        registry.register("wecom", gw2)

        msg1 = IncomingMessage(
            user_id="ou_1", content="from feishu", platform="feishu", timestamp=str(time.time())
        )
        msg2 = IncomingMessage(
            user_id="user2", content="from wecom", platform="wecom", timestamp=str(time.time())
        )

        await registry.dispatch("feishu", msg1)
        await registry.dispatch("wecom", msg2)

        assert len(gw1._sent) == 1
        assert gw1._sent[0].recipient_id == "ou_1"
        assert len(gw2._sent) == 1
        assert gw2._sent[0].recipient_id == "user2"


# ======================================================================
# Feishu Gateway Tests
# ======================================================================

class TestFeishuGateway:
    """Test FeishuGateway message parsing and challenge handling."""

    def test_challenge_response(self):
        """URL verification challenge returns the challenge value."""
        from entelechy.gateway.feishu_gateway import FeishuGateway

        gw = FeishuGateway(
            app_id="cli_test",
            app_secret="secret_test",
            verification_token="verify_token_123",
        )

        payload = {
            "type": "url_verification",
            "token": "verify_token_123",
            "challenge": "test_challenge_value",
        }
        result = gw._handle_challenge(payload)
        assert result is not None
        assert result["challenge"] == "test_challenge_value"

    def test_challenge_wrong_token(self):
        """Challenge with wrong token still returns challenge (Feishu spec)."""
        from entelechy.gateway.feishu_gateway import FeishuGateway

        gw = FeishuGateway(verification_token="correct_token")
        payload = {
            "type": "url_verification",
            "token": "wrong_token",
            "challenge": "abc",
        }
        # Still returns the challenge — Feishu will retry if token is wrong
        result = gw._handle_challenge(payload)
        assert result is not None

    def test_non_challenge_event(self):
        """Non-challenge events return None from _handle_challenge."""
        from entelechy.gateway.feishu_gateway import FeishuGateway

        gw = FeishuGateway()
        payload = {"type": "event_callback", "event": {}}
        result = gw._handle_challenge(payload)
        assert result is None

    def test_parse_text_message(self):
        """Parse a 2.0 format text message event."""
        from entelechy.gateway.feishu_gateway import FeishuGateway

        gw = FeishuGateway()
        payload = {
            "header": {"event_type": "im.message.receive_v1"},
            "event": {
                "sender": {
                    "sender_id": {"user_id": "uid_123", "open_id": "ou_456"},
                },
                "message": {
                    "message_id": "msg_abc",
                    "chat_id": "oc_xyz",
                    "message_type": "text",
                    "content": json.dumps({"text": "Hello Entelechy!"}),
                },
            },
        }
        msg = gw._parse_event(payload)
        assert msg is not None
        assert msg.content == "Hello Entelechy!"
        assert msg.platform == "feishu"
        assert msg.user_id == "uid_123"
        assert msg.metadata["chat_id"] == "oc_xyz"
        assert msg.metadata["message_id"] == "msg_abc"

    def test_parse_image_message(self):
        """Parse an image message event."""
        from entelechy.gateway.feishu_gateway import FeishuGateway

        gw = FeishuGateway()
        payload = {
            "header": {"event_type": "im.message.receive_v1"},
            "event": {
                "sender": {"sender_id": {"user_id": "uid_1"}},
                "message": {
                    "message_id": "msg_img",
                    "chat_id": "oc_1",
                    "message_type": "image",
                    "content": json.dumps({"image_key": "img_key_123"}),
                },
            },
        }
        msg = gw._parse_event(payload)
        assert msg is not None
        assert "[图片]" in msg.content

    def test_parse_non_message_event_ignored(self):
        """Non-message events are ignored."""
        from entelechy.gateway.feishu_gateway import FeishuGateway

        gw = FeishuGateway()
        payload = {
            "header": {"event_type": "contact.user.created"},
            "event": {},
        }
        msg = gw._parse_event(payload)
        assert msg is None


# ======================================================================
# WeCom Gateway Tests
# ======================================================================

class TestWeComGateway:
    """Test WeComGateway message parsing."""

    def test_parse_text_message_no_encryption(self):
        """Parse a plain text callback (no encryption)."""
        from entelechy.gateway.wecom_gateway import WeComGateway

        gw = WeComGateway(
            corp_id="corp123",
            agent_id="1000001",
            secret="secret123",
        )
        # Without encryption, we parse the XML directly
        xml_str = """<xml>
            <ToUserName><![CDATA[corp123]]></ToUserName>
            <FromUserName><![CDATA[UserID001]]></FromUserName>
            <CreateTime>1234567890</CreateTime>
            <MsgType><![CDATA[text]]></MsgType>
            <Content><![CDATA[Hello from WeCom!]]></Content>
            <MsgId>1234567890123456</MsgId>
            <AgentID>1000001</AgentID>
        </xml>"""

        msg = gw._parse_callback(xml_str, "", "", "")
        assert msg is not None
        assert msg.content == "Hello from WeCom!"
        assert msg.platform == "wecom"
        assert msg.user_id == "UserID001"
        assert msg.metadata["agent_id"] == "1000001"

    def test_parse_location_message(self):
        """Parse a location message."""
        from entelechy.gateway.wecom_gateway import WeComGateway

        gw = WeComGateway()
        xml_str = """<xml>
            <ToUserName><![CDATA[corp]]></ToUserName>
            <FromUserName><![CDATA[user1]]></FromUserName>
            <CreateTime>1234567890</CreateTime>
            <MsgType><![CDATA[location]]></MsgType>
            <Location_X>39.9</Location_X>
            <Location_Y>116.4</Location_Y>
            <Label><![CDATA[Beijing]]></Label>
        </xml>"""

        msg = gw._parse_callback(xml_str, "", "", "")
        assert msg is not None
        assert "[位置]" in msg.content
        assert "Beijing" in msg.content

    def test_parse_event_subscribe(self):
        """Parse a subscribe event."""
        from entelechy.gateway.wecom_gateway import WeComGateway

        gw = WeComGateway()
        xml_str = """<xml>
            <ToUserName><![CDATA[corp]]></ToUserName>
            <FromUserName><![CDATA[user1]]></FromUserName>
            <CreateTime>1234567890</CreateTime>
            <MsgType><![CDATA[event]]></MsgType>
            <Event><![CDATA[subscribe]]></Event>
        </xml>"""

        msg = gw._parse_callback(xml_str, "", "", "")
        assert msg is not None
        assert "[关注事件]" in msg.content

    def test_parse_empty_content_ignored(self):
        """Messages with no content are ignored."""
        from entelechy.gateway.wecom_gateway import WeComGateway

        gw = WeComGateway()
        xml_str = """<xml>
            <ToUserName><![CDATA[corp]]></ToUserName>
            <FromUserName><![CDATA[user1]]></FromUserName>
            <CreateTime>1234567890</CreateTime>
            <MsgType><![CDATA[text]]></MsgType>
            <Content></Content>
        </xml>"""

        msg = gw._parse_callback(xml_str, "", "", "")
        # Empty content → None
        assert msg is None


# ======================================================================
# WeChat Gateway Tests
# ======================================================================

class TestWeChatGateway:
    """Test WeChatGateway message parsing."""

    def test_parse_generic_message(self):
        """Parse a generic webhook bridge message."""
        from entelechy.gateway.wechat_gateway import WeChatGateway

        gw = WeChatGateway(bridge_mode="webhook")
        payload = {
            "wxid": "wxid_abc123",
            "content": "Hello from WeChat!",
            "timestamp": 1234567890,
        }
        msg = gw._parse_bridge_message(payload)
        assert msg is not None
        assert msg.content == "Hello from WeChat!"
        assert msg.platform == "wechat"
        assert msg.user_id == "wxid_abc123"

    def test_parse_wcferry_message(self):
        """Parse a WeChatFerry format message."""
        from entelechy.gateway.wechat_gateway import WeChatGateway

        gw = WeChatGateway(bridge_mode="wcferry")
        payload = {
            "type": 1,
            "content": "test message",
            "sender": "wxid_sender",
            "room": "",
            "timestamp": 1234567890,
        }
        msg = gw._parse_bridge_message(payload)
        assert msg is not None
        assert msg.content == "test message"
        assert msg.user_id == "wxid_sender"

    def test_parse_wechaty_message(self):
        """Parse a wechaty format message."""
        from entelechy.gateway.wechat_gateway import WeChatGateway

        gw = WeChatGateway()
        payload = {
            "payload": {
                "id": "msg_123",
                "from": {"id": "contact_abc"},
                "text": "wechaty message",
                "timestamp": 1234567890,
                "type": "text",
            }
        }
        msg = gw._parse_bridge_message(payload)
        assert msg is not None
        assert msg.content == "wechaty message"
        assert msg.user_id == "contact_abc"

    def test_parse_empty_message_ignored(self):
        """Empty messages are ignored."""
        from entelechy.gateway.wechat_gateway import WeChatGateway

        gw = WeChatGateway()
        payload = {"wxid": "wxid_abc", "content": ""}
        msg = gw._parse_bridge_message(payload)
        assert msg is None

    def test_get_name(self):
        """Gateway name is configurable."""
        from entelechy.gateway.wechat_gateway import WeChatGateway

        gw = WeChatGateway(name="my_wechat")
        assert gw.get_name() == "my_wechat"

    def test_room_message_without_at_filtered(self):
        """Group messages without @mention are filtered out."""
        from entelechy.gateway.wechat_gateway import WeChatGateway

        gw = WeChatGateway()
        payload = {
            "type": 1,
            "content": "hello group",
            "sender": "wxid_abc",
            "room": "room123@chatroom",
        }
        msg = gw._parse_bridge_message(payload)
        assert msg is None  # Filtered: no @ in content


# ======================================================================
# Integration: GatewayRegistry + Agent end-to-end
# ======================================================================

class TestGatewayIntegration:
    """End-to-end gateway dispatch integration tests."""

    @pytest.mark.asyncio
    async def test_feishu_dispatch_e2e(self):
        """Simulate a Feishu message → agent → reply flow."""
        registry = GatewayRegistry()
        agent = MockAgent("我是Entelechy，你的自进化AI助手")
        registry.set_agent(agent)

        gw = InMemoryGateway("feishu")
        registry.register("feishu", gw)

        msg = IncomingMessage(
            user_id="ou_abc",
            content="你好，你是谁？",
            platform="feishu",
            timestamp=str(time.time()),
            metadata={"chat_id": "oc_xyz", "message_id": "msg_123"},
        )
        result = await registry.dispatch("feishu", msg)

        assert result is not None
        assert "Entelechy" in result.content
        assert agent.run_count == 1
        assert gw._sent[0].metadata.get("message_id") == "msg_123"

    @pytest.mark.asyncio
    async def test_wecom_dispatch_e2e(self):
        """Simulate a WeCom message → agent → reply flow."""
        registry = GatewayRegistry()
        agent = MockAgent("收到，正在处理")
        registry.set_agent(agent)

        gw = InMemoryGateway("wecom")
        registry.register("wecom", gw)

        msg = IncomingMessage(
            user_id="UserID001",
            content="帮我分析一下这个数据",
            platform="wecom",
            timestamp=str(time.time()),
        )
        result = await registry.dispatch("wecom", msg)

        assert result is not None
        assert "处理" in result.content

    @pytest.mark.asyncio
    @pytest.mark.parametrize("platform", ["wechat", "feishu"])
    async def test_gateway_history_does_not_retrigger_identity_guard(self, platform):
        """An old identity question must not block a later normal message."""
        registry = GatewayRegistry()
        gw = InMemoryGateway(platform)
        registry.register(platform, gw)

        class GuardAwareAgent:
            def __init__(self):
                self.calls = []

            async def run(self, prompt, *, guard_input=None):
                self.calls.append((prompt, guard_input))
                answer = "自我介绍" if guard_input == "你是谁" else f"已处理：{guard_input}"
                return AgentResult(answer=answer, iterations=1, tool_calls=[], trace=[])

        agent = GuardAwareAgent()
        registry.set_agent(agent)
        registry.conversation_mgr = ConversationManager()

        first = IncomingMessage(
            user_id="gateway_user", content="你是谁", platform=platform, timestamp=str(time.time())
        )
        second = IncomingMessage(
            user_id="gateway_user", content="帮我查天气", platform=platform, timestamp=str(time.time())
        )

        await registry.dispatch(platform, first)
        result = await registry.dispatch(platform, second)

        assert result is not None
        assert result.content == "已处理：帮我查天气"
        assert agent.calls[1][1] == "帮我查天气"
        assert agent.calls[1][0].count("User: 帮我查天气") == 1

    @pytest.mark.asyncio
    async def test_concurrent_messages_different_gateways(self):
        """Multiple messages from different gateways are handled concurrently."""
        registry = GatewayRegistry()
        agent = MockAgent("ok")
        registry.set_agent(agent)

        gw1 = InMemoryGateway("feishu")
        gw2 = InMemoryGateway("wecom")
        registry.register("feishu", gw1)
        registry.register("wecom", gw2)

        # Dispatch concurrently
        msg1 = IncomingMessage(user_id="u1", content="msg1", platform="feishu", timestamp=str(time.time()))
        msg2 = IncomingMessage(user_id="u2", content="msg2", platform="wecom", timestamp=str(time.time()))

        results = await asyncio.gather(
            registry.dispatch("feishu", msg1),
            registry.dispatch("wecom", msg2),
        )

        assert all(r is not None for r in results)
        assert agent.run_count == 2
        assert len(gw1._sent) == 1
        assert len(gw2._sent) == 1
