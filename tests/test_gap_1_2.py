"""Tests for Gap 1 (Multi-Platform Gateway) and Gap 2 (Browser Automation)."""
from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from entelechy.gateway import GatewayRegistry, GatewayHandler, IncomingMessage, OutgoingMessage
from entelechy.gateway.cli_gateway import CliGateway
from entelechy.gateway.webhook_gateway import WebhookGateway
from entelechy.gateway.telegram_gateway import TelegramGateway
from entelechy.tools.browser import (
    browser_click,
    browser_extract,
    browser_fill,
    browser_navigate,
    browser_screenshot,
)


@pytest.fixture(autouse=True)
def _no_real_browser_engine(monkeypatch):
    """本模块验证 WebBridge / 静态抓取回退链路：显式关闭 P1-4 的真实浏览器引擎。"""
    monkeypatch.setattr("entelechy.tools.browser._engine_ready", lambda: False)
    monkeypatch.setattr("entelechy.tools.browser._engine_running", lambda: False)


# ---------------------------------------------------------------------------
# Gap 1 — GatewayRegistry
# ---------------------------------------------------------------------------

class TestGatewayRegistry:
    def test_register_and_list(self):
        registry = GatewayRegistry()
        mock_handler = MagicMock(spec=GatewayHandler)
        mock_handler.get_name.return_value = "mock"
        registry.register("mock", mock_handler)
        assert "mock" in registry.list_gateways()
        assert registry.get("mock") is mock_handler

    def test_get_missing_raises(self):
        registry = GatewayRegistry()
        with pytest.raises(KeyError):
            registry.get("missing")

    @pytest.mark.asyncio
    async def test_dispatch(self):
        registry = GatewayRegistry()
        cli = CliGateway()
        registry.register("cli", cli)

        msg = IncomingMessage(
            user_id="user1",
            content="hello",
            platform="cli",
            timestamp="1234567890",
        )
        response = await registry.dispatch("cli", msg)
        assert response.recipient_id == "user1"
        assert response.content == "Echo: hello"
        assert response.platform == "cli"

        outgoing = await cli.get_outgoing()
        assert outgoing.content == "Echo: hello"


# ---------------------------------------------------------------------------
# Gap 1 — CLI Gateway
# ---------------------------------------------------------------------------

class TestCliGateway:
    @pytest.mark.asyncio
    async def test_send_and_receive(self):
        gateway = CliGateway()
        assert gateway.get_name() == "cli"

        out_msg = OutgoingMessage(
            recipient_id="user1",
            content="reply",
            platform="cli",
        )
        await gateway.send(out_msg)
        retrieved = await gateway.get_outgoing()
        assert retrieved.content == "reply"

    @pytest.mark.asyncio
    async def test_put_incoming(self):
        gateway = CliGateway()
        await gateway.put_incoming("user1", "test message")
        msg = await gateway.receive()
        assert msg.user_id == "user1"
        assert msg.content == "test message"
        assert msg.platform == "cli"

    @pytest.mark.asyncio
    async def test_get_outgoing_nowait(self):
        gateway = CliGateway()
        assert gateway.get_outgoing_nowait() is None
        await gateway.send(OutgoingMessage(recipient_id="u", content="c", platform="cli"))
        assert gateway.get_outgoing_nowait() is not None


# ---------------------------------------------------------------------------
# Gap 1 — Webhook Gateway
# ---------------------------------------------------------------------------

class TestWebhookGateway:
    @pytest.mark.asyncio
    async def test_start_stop(self):
        gateway = WebhookGateway(name="test_webhook", port=18081)
        await gateway.start()
        try:
            assert gateway._runner is not None
        finally:
            await gateway.stop()
        assert gateway._runner is None

    @pytest.mark.asyncio
    async def test_handle_post_generic(self):
        gateway = WebhookGateway(name="test_webhook", port=18082)
        await gateway.start()
        try:
            import aiohttp
            async with aiohttp.ClientSession() as session:
                payload = {
                    "user_id": "u123",
                    "content": "hello webhook",
                    "text": "hello webhook",
                }
                async with session.post(
                    "http://127.0.0.1:18082/webhook/test_webhook",
                    json=payload,
                ) as resp:
                    assert resp.status == 200
                    data = await resp.json()
                    assert data["status"] == "ok"

            msg = await asyncio.wait_for(gateway.receive(), timeout=2.0)
            assert msg.user_id == "u123"
            assert msg.content == "hello webhook"
        finally:
            await gateway.stop()

    @pytest.mark.asyncio
    async def test_signature_verification_pass(self):
        gateway = WebhookGateway(
            name="test_webhook", port=18083, secrets={"default": "mysecret"}
        )
        body = json.dumps({"text": "hi"}).encode()
        assert gateway._verify_signature(
            MagicMock(headers=MagicMock(get=MagicMock(return_value=None))), body, {}
        ) is True

    @pytest.mark.asyncio
    async def test_feishu_payload_parsing(self):
        gateway = WebhookGateway(name="test_webhook", port=18084)
        payload = {
            "event": {
                "message": {
                    "sender": {"sender_id": {"user_id": "feishu_user"}},
                    "content": "feishu hello",
                }
            }
        }
        msg = gateway._payload_to_message(payload, "feishu")
        assert msg.user_id == "feishu_user"
        assert msg.content == "feishu hello"
        assert msg.platform == "feishu"


# ---------------------------------------------------------------------------
# Gap 1 — Telegram Gateway
# ---------------------------------------------------------------------------

class TestTelegramGateway:
    @pytest.mark.asyncio
    async def test_inject_update(self):
        gateway = TelegramGateway(bot_token="fake_token_123")
        update = {
            "update_id": 1,
            "message": {
                "message_id": 1,
                "from": {"id": 12345, "username": "testuser"},
                "chat": {"id": 67890},
                "text": "hello telegram",
            }
        }
        await gateway.inject_update(update)
        msg = await asyncio.wait_for(gateway.receive(), timeout=2.0)
        assert msg.user_id == "12345"
        assert msg.content == "hello telegram"
        assert msg.platform == "telegram"
        assert msg.metadata.get("username") == "testuser"

    def test_get_name(self):
        gateway = TelegramGateway(bot_token="fake")
        assert gateway.get_name() == "telegram"


# ---------------------------------------------------------------------------
# Gap 2 — Browser Tool (Fallback)
# ---------------------------------------------------------------------------

class TestBrowserFallback:
    @pytest.mark.asyncio
    async def test_navigate_fallback_when_webbridge_down(self):
        with patch("entelechy.tools.browser._is_webbridge_available", return_value=False):
            with patch("entelechy.tools.browser._fallback_fetch", new_callable=AsyncMock) as mock_fetch:
                mock_fetch.return_value = {
                    "url": "https://example.com",
                    "title": "Example Domain",
                    "text": "Example domain text",
                    "links": [],
                    "html_length": 1234,
                }
                result = await browser_navigate("https://example.com")
                assert result["url"] == "https://example.com"
                assert result["title"] == "Example Domain"
                mock_fetch.assert_awaited_once_with("https://example.com")

    @pytest.mark.asyncio
    async def test_click_fallback_returns_error(self):
        with patch("entelechy.tools.browser._is_webbridge_available", return_value=False):
            result = await browser_click("#submit")
            assert result["success"] is False
            assert "WebBridge" in result["error"]

    @pytest.mark.asyncio
    async def test_fill_fallback_returns_error(self):
        with patch("entelechy.tools.browser._is_webbridge_available", return_value=False):
            result = await browser_fill("#name", "Alice")
            assert result["success"] is False
            assert "WebBridge" in result["error"]

    @pytest.mark.asyncio
    async def test_screenshot_fallback_returns_error(self):
        with patch("entelechy.tools.browser._is_webbridge_available", return_value=False):
            result = await browser_screenshot()
            assert result["success"] is False
            assert "WebBridge" in result["error"]

    @pytest.mark.asyncio
    async def test_extract_fallback_with_context_url(self):
        with patch("entelechy.tools.browser._is_webbridge_available", return_value=False):
            with patch("entelechy.tools.browser._fallback_fetch", new_callable=AsyncMock) as mock_fetch:
                mock_fetch.return_value = {
                    "url": "https://example.com",
                    "title": "Example",
                    "text": "text",
                    "links": [],
                    "html_length": 100,
                }
                result = await browser_extract(context={"last_url": "https://example.com"})
                assert result["success"] is True
                assert result["url"] == "https://example.com"

    @pytest.mark.asyncio
    async def test_extract_fallback_without_context(self):
        with patch("entelechy.tools.browser._is_webbridge_available", return_value=False):
            result = await browser_extract()
            assert result["success"] is False
            assert "No page loaded" in result["error"]


# ---------------------------------------------------------------------------
# Gap 2 — Browser Tool (WebBridge path)
# ---------------------------------------------------------------------------

class TestBrowserWebBridge:
    @pytest.mark.asyncio
    async def test_navigate_webbridge(self):
        with patch("entelechy.tools.browser._is_webbridge_available", return_value=True):
            with patch(
                "entelechy.tools.browser._webbridge_command", new_callable=AsyncMock
            ) as mock_cmd:
                mock_cmd.return_value = {"url": "https://example.com", "title": "Example"}
                result = await browser_navigate("https://example.com")
                assert result["url"] == "https://example.com"
                mock_cmd.assert_awaited_once_with("navigate", {"url": "https://example.com"})

    @pytest.mark.asyncio
    async def test_click_webbridge(self):
        with patch("entelechy.tools.browser._is_webbridge_available", return_value=True):
            with patch(
                "entelechy.tools.browser._webbridge_command", new_callable=AsyncMock
            ) as mock_cmd:
                mock_cmd.return_value = {"success": True}
                result = await browser_click("#submit")
                assert result["success"] is True
                mock_cmd.assert_awaited_once_with("click", {"selector": "#submit"})

    @pytest.mark.asyncio
    async def test_extract_webbridge(self):
        with patch("entelechy.tools.browser._is_webbridge_available", return_value=True):
            with patch(
                "entelechy.tools.browser._webbridge_command", new_callable=AsyncMock
            ) as mock_cmd:
                mock_cmd.return_value = {
                    "title": "Page",
                    "url": "https://example.com",
                    "elements": [{"tag": "div", "text": "hello"}],
                }
                result = await browser_extract()
                assert result["success"] is True
                assert result["title"] == "Page"
                assert len(result["elements"]) == 1

    @pytest.mark.asyncio
    async def test_screenshot_webbridge_base64(self):
        with patch("entelechy.tools.browser._is_webbridge_available", return_value=True):
            with patch(
                "entelechy.tools.browser._webbridge_command", new_callable=AsyncMock
            ) as mock_cmd:
                import base64
                mock_cmd.return_value = {"data": base64.b64encode(b"fake_png").decode()}
                result = await browser_screenshot()
                assert result["success"] is True
                assert "path" in result

    @pytest.mark.asyncio
    async def test_webbridge_failure_falls_back(self):
        with patch("entelechy.tools.browser._is_webbridge_available", return_value=True):
            with patch(
                "entelechy.tools.browser._webbridge_command", new_callable=AsyncMock
            ) as mock_cmd:
                mock_cmd.side_effect = Exception("Connection refused")
                with patch("entelechy.tools.browser._fallback_fetch", new_callable=AsyncMock) as mock_fetch:
                    mock_fetch.return_value = {"url": "https://example.com", "title": "Fallback"}
                    result = await browser_navigate("https://example.com")
                    assert result["title"] == "Fallback"


# ---------------------------------------------------------------------------
# Integration: Browser tool registration via ToolRegistry
# ---------------------------------------------------------------------------

class TestBrowserToolRegistry:
    def test_browser_tools_registered(self):
        from entelechy.tools import register_builtin_tools
        from entelechy.tools.registry import ToolRegistry
        from entelechy.config import AgentConfig

        config = AgentConfig()
        registry = ToolRegistry(config.tools)
        register_builtin_tools(registry)

        for tool_name in [
            "browser_navigate",
            "browser_click",
            "browser_fill",
            "browser_screenshot",
            "browser_extract",
        ]:
            assert registry.get(tool_name).name == tool_name

        browser_tools = registry.list_tools(category="browser")
        assert len(browser_tools) >= 5  # At least the 5 core browser tools
