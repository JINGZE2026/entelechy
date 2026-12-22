"""Tests for P2 Gateway features: Middleware, Router, Rate Limiter."""

import asyncio
import time

import pytest

from entelechy.gateway import GatewayHandler, GatewayRegistry, IncomingMessage, OutgoingMessage


# ==================================================================
# Helpers
# ==================================================================


class _DummyGateway(GatewayHandler):
    """Minimal gateway that records sent messages."""

    def __init__(self, name: str = "dummy"):
        self._name = name
        self.sent: list[OutgoingMessage] = []
        self._inbox: asyncio.Queue[IncomingMessage] = asyncio.Queue()

    async def send(self, message: OutgoingMessage) -> None:
        self.sent.append(message)

    async def receive(self) -> IncomingMessage:
        return await self._inbox.get()

    def get_name(self) -> str:
        return self._name

    def inject(self, msg: IncomingMessage) -> None:
        self._inbox.put_nowait(msg)


def _msg(content: str = "hello", user_id: str = "u1", platform: str = "feishu", **meta) -> IncomingMessage:
    return IncomingMessage(
        user_id=user_id,
        content=content,
        platform=platform,
        timestamp="2026-07-25T00:00:00Z",
        metadata=meta,
    )


# ==================================================================
# P2-A: Middleware
# ==================================================================


class TestTokenAuthMiddleware:
    @pytest.mark.asyncio
    async def test_valid_token_passes(self):
        from entelechy.gateway.middleware import TokenAuthMiddleware

        mw = TokenAuthMiddleware(valid_tokens={"secret123"})
        msg = _msg(auth_token="secret123")
        result = await mw.process("feishu", msg)
        assert result is None  # allowed

    @pytest.mark.asyncio
    async def test_invalid_token_rejected(self):
        from entelechy.gateway.middleware import MiddlewareAbort, TokenAuthMiddleware

        mw = TokenAuthMiddleware(valid_tokens={"secret123"})
        msg = _msg(auth_token="wrong")
        with pytest.raises(MiddlewareAbort):
            await mw.process("feishu", msg)

    @pytest.mark.asyncio
    async def test_missing_token_rejected(self):
        from entelechy.gateway.middleware import MiddlewareAbort, TokenAuthMiddleware

        mw = TokenAuthMiddleware(valid_tokens={"secret123"})
        msg = _msg()  # no auth_token in metadata
        with pytest.raises(MiddlewareAbort):
            await mw.process("feishu", msg)

    @pytest.mark.asyncio
    async def test_add_remove_token(self):
        from entelechy.gateway.middleware import TokenAuthMiddleware

        mw = TokenAuthMiddleware()
        mw.add_token("tok_a")
        msg = _msg(auth_token="tok_a")
        assert await mw.process("feishu", msg) is None
        mw.remove_token("tok_a")
        from entelechy.gateway.middleware import MiddlewareAbort

        with pytest.raises(MiddlewareAbort):
            await mw.process("feishu", msg)


class TestIPAllowlistMiddleware:
    @pytest.mark.asyncio
    async def test_allowed_ip_passes(self):
        from entelechy.gateway.middleware import IPAllowlistMiddleware

        mw = IPAllowlistMiddleware(allowed_ips={"10.0.0.1"})
        msg = _msg(client_ip="10.0.0.1")
        result = await mw.process("feishu", msg)
        assert result is None

    @pytest.mark.asyncio
    async def test_blocked_ip_rejected(self):
        from entelechy.gateway.middleware import IPAllowlistMiddleware, MiddlewareAbort

        mw = IPAllowlistMiddleware(allowed_ips={"10.0.0.1"})
        msg = _msg(client_ip="192.168.1.1")
        with pytest.raises(MiddlewareAbort):
            await mw.process("feishu", msg)

    @pytest.mark.asyncio
    async def test_empty_allowlist_allows_all(self):
        from entelechy.gateway.middleware import IPAllowlistMiddleware

        mw = IPAllowlistMiddleware()  # no IPs configured
        msg = _msg(client_ip="any_ip")
        result = await mw.process("feishu", msg)
        assert result is None


class TestSignatureVerifyMiddleware:
    @pytest.mark.asyncio
    async def test_valid_signature_passes(self):
        import hashlib
        import hmac

        from entelechy.gateway.middleware import SignatureVerifyMiddleware

        secret = "my_secret"
        content = "hello"
        sig = hmac.new(secret.encode(), content.encode(), hashlib.sha256).hexdigest()
        msg = _msg(content=content, signature=sig)
        mw = SignatureVerifyMiddleware(secret=secret)
        result = await mw.process("feishu", msg)
        assert result is None

    @pytest.mark.asyncio
    async def test_invalid_signature_rejected(self):
        from entelechy.gateway.middleware import MiddlewareAbort, SignatureVerifyMiddleware

        mw = SignatureVerifyMiddleware(secret="my_secret")
        msg = _msg(signature="bad_sig")
        with pytest.raises(MiddlewareAbort):
            await mw.process("feishu", msg)

    @pytest.mark.asyncio
    async def test_missing_signature_rejected(self):
        from entelechy.gateway.middleware import MiddlewareAbort, SignatureVerifyMiddleware

        mw = SignatureVerifyMiddleware(secret="my_secret")
        msg = _msg()  # no signature
        with pytest.raises(MiddlewareAbort):
            await mw.process("feishu", msg)


class TestUserPermissionMiddleware:
    @pytest.mark.asyncio
    async def test_allowed_user_passes(self):
        from entelechy.gateway.middleware import UserPermissionMiddleware

        mw = UserPermissionMiddleware(allowed_users={"u1"})
        msg = _msg(user_id="u1")
        result = await mw.process("feishu", msg)
        assert result is None

    @pytest.mark.asyncio
    async def test_blocked_user_rejected(self):
        from entelechy.gateway.middleware import MiddlewareAbort, UserPermissionMiddleware

        mw = UserPermissionMiddleware(blocked_users={"u_banned"})
        msg = _msg(user_id="u_banned")
        with pytest.raises(MiddlewareAbort):
            await mw.process("feishu", msg)

    @pytest.mark.asyncio
    async def test_admin_command_by_non_admin_rejected(self):
        from entelechy.gateway.middleware import MiddlewareAbort, UserPermissionMiddleware

        mw = UserPermissionMiddleware(admin_users={"u_admin"})
        msg = _msg(content="/admin restart", user_id="u_regular")
        with pytest.raises(MiddlewareAbort):
            await mw.process("feishu", msg)

    @pytest.mark.asyncio
    async def test_admin_command_by_admin_passes(self):
        from entelechy.gateway.middleware import UserPermissionMiddleware

        mw = UserPermissionMiddleware(admin_users={"u_admin"})
        msg = _msg(content="/admin restart", user_id="u_admin")
        result = await mw.process("feishu", msg)
        assert result is None

    @pytest.mark.asyncio
    async def test_regular_message_by_non_admin_passes(self):
        from entelechy.gateway.middleware import UserPermissionMiddleware

        mw = UserPermissionMiddleware(admin_users={"u_admin"})
        msg = _msg(content="hello", user_id="u_regular")
        result = await mw.process("feishu", msg)
        assert result is None


class TestMiddlewareChain:
    @pytest.mark.asyncio
    async def test_chain_allows_when_all_pass(self):
        from entelechy.gateway.middleware import (
            IPAllowlistMiddleware,
            MiddlewareChain,
            TokenAuthMiddleware,
        )

        chain = MiddlewareChain()
        chain.add(TokenAuthMiddleware(valid_tokens={"tok"}))
        chain.add(IPAllowlistMiddleware(allowed_ips={"10.0.0.1"}))

        msg = _msg(auth_token="tok", client_ip="10.0.0.1")
        result = await chain.run("feishu", msg)
        assert result.user_id == "u1"

    @pytest.mark.asyncio
    async def test_chain_rejects_on_first_failure(self):
        from entelechy.gateway.middleware import (
            IPAllowlistMiddleware,
            MiddlewareAbort,
            MiddlewareChain,
            TokenAuthMiddleware,
        )

        chain = MiddlewareChain()
        chain.add(TokenAuthMiddleware(valid_tokens={"tok"}))
        chain.add(IPAllowlistMiddleware(allowed_ips={"10.0.0.1"}))

        msg = _msg(auth_token="wrong", client_ip="10.0.0.1")
        with pytest.raises(MiddlewareAbort):
            await chain.run("feishu", msg)

    @pytest.mark.asyncio
    async def test_chain_add_remove(self):
        from entelechy.gateway.middleware import MiddlewareChain, TokenAuthMiddleware

        chain = MiddlewareChain()
        mw = TokenAuthMiddleware(valid_tokens={"tok"})
        chain.add(mw)
        assert len(chain.chain) == 1
        chain.remove(mw)
        assert len(chain.chain) == 0


class TestMiddlewareInDispatch:
    @pytest.mark.asyncio
    async def test_middleware_reject_returns_none(self):
        from unittest.mock import AsyncMock, MagicMock

        from entelechy.gateway.middleware import MiddlewareAbort, MiddlewareChain, TokenAuthMiddleware

        registry = GatewayRegistry()
        gw = _DummyGateway()
        registry.register("feishu", gw)

        chain = MiddlewareChain()
        chain.add(TokenAuthMiddleware(valid_tokens={"secret"}))
        registry.middleware_chain = chain

        msg = _msg(auth_token="wrong")
        result = await registry.dispatch("feishu", msg)
        assert result is None  # rejected by middleware

    @pytest.mark.asyncio
    async def test_middleware_allow_dispatches(self):
        from unittest.mock import AsyncMock, MagicMock

        from entelechy.gateway.middleware import MiddlewareChain, TokenAuthMiddleware

        registry = GatewayRegistry()
        gw = _DummyGateway()
        registry.register("feishu", gw)

        chain = MiddlewareChain()
        chain.add(TokenAuthMiddleware(valid_tokens={"secret"}))
        registry.middleware_chain = chain

        agent = MagicMock()
        agent.run = AsyncMock(return_value=MagicMock(answer="OK"))
        registry.set_agent(agent)

        msg = _msg(auth_token="secret")
        result = await registry.dispatch("feishu", msg)
        assert result is not None
        assert result.content == "OK"


# ==================================================================
# P2-B: Message Router
# ==================================================================


class TestKeywordRule:
    def test_keyword_match(self):
        from entelechy.gateway.router import KeywordRule, RouteAction

        rule = KeywordRule("help", keywords=["help", "帮助"], action=RouteAction.HANDLE)
        msg = _msg(content="I need help")
        assert rule.match("feishu", msg) is True

    def test_keyword_no_match(self):
        from entelechy.gateway.router import KeywordRule, RouteAction

        rule = KeywordRule("help", keywords=["help"], action=RouteAction.HANDLE)
        msg = _msg(content="weather today")
        assert rule.match("feishu", msg) is False

    def test_regex_match(self):
        from entelechy.gateway.router import KeywordRule, RouteAction

        rule = KeywordRule("number", pattern=r"\d{3,}", action=RouteAction.DROP)
        msg = _msg(content="code 12345")
        assert rule.match("feishu", msg) is True


class TestPlatformRule:
    def test_platform_match(self):
        from entelechy.gateway.router import PlatformRule, RouteAction

        rule = PlatformRule("wecom_only", platforms={"wecom"}, action=RouteAction.DROP)
        msg = _msg(platform="wecom")
        assert rule.match("wecom", msg) is True

    def test_platform_no_match(self):
        from entelechy.gateway.router import PlatformRule, RouteAction

        rule = PlatformRule("wecom_only", platforms={"wecom"}, action=RouteAction.DROP)
        msg = _msg(platform="feishu")
        assert rule.match("feishu", msg) is False


class TestCommandRule:
    def test_command_match(self):
        from entelechy.gateway.router import CommandRule, RouteAction

        rule = CommandRule("help_cmd", command="/help", action=RouteAction.HANDLE)
        msg = _msg(content="/help me")
        assert rule.match("feishu", msg) is True

    def test_command_no_match(self):
        from entelechy.gateway.router import CommandRule, RouteAction

        rule = CommandRule("help_cmd", command="/help", action=RouteAction.HANDLE)
        msg = _msg(content="hello world")
        assert rule.match("feishu", msg) is False

    def test_command_auto_slash(self):
        from entelechy.gateway.router import CommandRule, RouteAction

        rule = CommandRule("help_cmd", command="help", action=RouteAction.HANDLE)
        msg = _msg(content="/help me")
        assert rule.match("feishu", msg) is True


class TestUserRule:
    def test_user_match(self):
        from entelechy.gateway.router import RouteAction, UserRule

        rule = UserRule("vip", user_ids={"u_vip"}, action=RouteAction.HANDLE)
        msg = _msg(user_id="u_vip")
        assert rule.match("feishu", msg) is True

    def test_user_no_match(self):
        from entelechy.gateway.router import RouteAction, UserRule

        rule = UserRule("vip", user_ids={"u_vip"}, action=RouteAction.HANDLE)
        msg = _msg(user_id="u_regular")
        assert rule.match("feishu", msg) is False


class TestCompositeRule:
    def test_and_all_match(self):
        from entelechy.gateway.router import CommandRule, CompositeRule, PlatformRule, RouteAction

        cmd = CommandRule("help_cmd", command="/help")
        plat = PlatformRule("feishu_only", platforms={"feishu"})
        rule = CompositeRule("help_on_feishu", rules=[cmd, plat], logic=CompositeRule.Logic.AND, action=RouteAction.HANDLE)
        msg = _msg(content="/help me", platform="feishu")
        assert rule.match("feishu", msg) is True

    def test_and_partial_no_match(self):
        from entelechy.gateway.router import CommandRule, CompositeRule, PlatformRule, RouteAction

        cmd = CommandRule("help_cmd", command="/help")
        plat = PlatformRule("feishu_only", platforms={"feishu"})
        rule = CompositeRule("help_on_feishu", rules=[cmd, plat], logic=CompositeRule.Logic.AND, action=RouteAction.HANDLE)
        msg = _msg(content="/help me", platform="wecom")
        assert rule.match("wecom", msg) is False

    def test_or_any_match(self):
        from entelechy.gateway.router import CommandRule, CompositeRule, KeywordRule, RouteAction

        kw = KeywordRule("urgent", keywords=["urgent"])
        cmd = CommandRule("help_cmd", command="/help")
        rule = CompositeRule("urgent_or_help", rules=[kw, cmd], logic=CompositeRule.Logic.OR, action=RouteAction.HANDLE)
        msg = _msg(content="this is urgent")
        assert rule.match("feishu", msg) is True


class TestMessageRouter:
    def test_no_rules_returns_dispatch(self):
        from entelechy.gateway.router import MessageRouter, RouteAction

        router = MessageRouter()
        msg = _msg()
        result = router.evaluate("feishu", msg)
        assert result.action == RouteAction.DISPATCH

    def test_first_matching_rule_wins(self):
        from entelechy.gateway.router import KeywordRule, MessageRouter, RouteAction

        router = MessageRouter()
        router.add_rule(KeywordRule("drop_spam", keywords=["spam"], action=RouteAction.DROP, priority=10))
        router.add_rule(KeywordRule("help", keywords=["help"], action=RouteAction.HANDLE, priority=5))
        msg = _msg(content="spam help")
        result = router.evaluate("feishu", msg)
        assert result.action == RouteAction.DROP
        assert result.rule_name == "drop_spam"

    def test_priority_ordering(self):
        from entelechy.gateway.router import KeywordRule, MessageRouter, RouteAction

        router = MessageRouter()
        router.add_rule(KeywordRule("low", keywords=["help"], action=RouteAction.DROP, priority=1))
        router.add_rule(KeywordRule("high", keywords=["help"], action=RouteAction.HANDLE, priority=10))
        msg = _msg(content="help me")
        result = router.evaluate("feishu", msg)
        assert result.action == RouteAction.HANDLE
        assert result.rule_name == "high"

    def test_remove_rule(self):
        from entelechy.gateway.router import KeywordRule, MessageRouter, RouteAction

        router = MessageRouter()
        router.add_rule(KeywordRule("drop", keywords=["spam"], action=RouteAction.DROP))
        router.remove_rule("drop")
        assert len(router.rules) == 0

    def test_transform_rule(self):
        from entelechy.gateway.router import KeywordRule, MessageRouter, RouteAction

        router = MessageRouter()
        router.add_rule(KeywordRule(
            "prefix", keywords=["translate"],
            action=RouteAction.TRANSFORM,
            transformer=lambda c: f"[AUTO] {c}",
        ))
        msg = _msg(content="translate this")
        result = router.evaluate("feishu", msg)
        assert result.action == RouteAction.TRANSFORM
        assert result.transformer is not None
        assert result.transformer("translate this") == "[AUTO] translate this"


class TestRouterInDispatch:
    @pytest.mark.asyncio
    async def test_drop_rule_returns_none(self):
        from unittest.mock import AsyncMock, MagicMock

        from entelechy.gateway.router import KeywordRule, MessageRouter, RouteAction

        registry = GatewayRegistry()
        gw = _DummyGateway()
        registry.register("feishu", gw)

        router = MessageRouter()
        router.add_rule(KeywordRule("drop_spam", keywords=["spam"], action=RouteAction.DROP, priority=10))
        registry.message_router = router

        agent = MagicMock()
        agent.run = AsyncMock(return_value=MagicMock(answer="should not reach"))
        registry.set_agent(agent)

        msg = _msg(content="spam message")
        result = await registry.dispatch("feishu", msg)
        assert result is None  # dropped by router

    @pytest.mark.asyncio
    async def test_handle_rule_bypasses_agent(self):
        from unittest.mock import AsyncMock, MagicMock

        from entelechy.gateway.router import CommandRule, MessageRouter, RouteAction

        async def help_handler(gw_name, msg):
            return f"Help requested: {msg.content}"

        registry = GatewayRegistry()
        gw = _DummyGateway()
        registry.register("feishu", gw)

        router = MessageRouter()
        router.add_rule(CommandRule(
            "help", command="/help",
            action=RouteAction.HANDLE,
            handler=help_handler,
            priority=10,
        ))
        registry.message_router = router

        agent = MagicMock()
        agent.run = AsyncMock(return_value=MagicMock(answer="agent answer"))
        registry.set_agent(agent)

        msg = _msg(content="/help me")
        result = await registry.dispatch("feishu", msg)
        assert result is not None
        assert "Help requested" in result.content
        # Agent should NOT have been called
        agent.run.assert_not_called()

    @pytest.mark.asyncio
    async def test_transform_rule_modifies_content(self):
        from unittest.mock import AsyncMock, MagicMock

        from entelechy.gateway.router import KeywordRule, MessageRouter, RouteAction

        registry = GatewayRegistry()
        gw = _DummyGateway()
        registry.register("feishu", gw)

        router = MessageRouter()
        router.add_rule(KeywordRule(
            "prefix", keywords=["translate"],
            action=RouteAction.TRANSFORM,
            transformer=lambda c: f"[AUTO] {c}",
            priority=10,
        ))
        registry.message_router = router

        agent = MagicMock()
        agent.run = AsyncMock(return_value=MagicMock(answer="translated result"))
        registry.set_agent(agent)

        msg = _msg(content="translate this")
        result = await registry.dispatch("feishu", msg)
        assert result is not None
        # Agent should have received the transformed prompt
        call_args = agent.run.call_args[0][0]
        assert "[AUTO]" in call_args


# ==================================================================
# P2-C: Rate Limiter
# ==================================================================


class TestRateLimiterBasic:
    def test_allow_under_limit(self):
        from entelechy.gateway.ratelimit import RateLimiter

        limiter = RateLimiter()
        limiter.set_limit("feishu", max_requests=5, window_seconds=60)
        assert limiter.allow("feishu", "u1") is True

    def test_block_over_limit(self):
        from entelechy.gateway.ratelimit import RateLimiter

        limiter = RateLimiter()
        limiter.set_limit("feishu", max_requests=3, window_seconds=60)
        for _ in range(3):
            assert limiter.check_and_record("feishu", "u1") is True
        # 4th should be blocked
        assert limiter.allow("feishu", "u1") is False

    def test_different_users_independent(self):
        from entelechy.gateway.ratelimit import RateLimiter

        limiter = RateLimiter()
        limiter.set_limit("feishu", max_requests=2, window_seconds=60, max_platform_requests=100)
        assert limiter.check_and_record("feishu", "u1") is True
        assert limiter.check_and_record("feishu", "u1") is True
        # u1 is blocked (per-user limit)
        assert limiter.allow("feishu", "u1") is False
        # u2 is still allowed (independent per-user bucket, platform limit high)
        assert limiter.allow("feishu", "u2") is True

    def test_default_config_fallback(self):
        from entelechy.gateway.ratelimit import RateLimiter

        limiter = RateLimiter()
        limiter.set_limit("default", max_requests=5, window_seconds=60)
        # Platform not explicitly configured, falls back to default
        assert limiter.allow("telegram", "u1") is True


class TestRateLimiterReset:
    def test_reset_all(self):
        from entelechy.gateway.ratelimit import RateLimiter

        limiter = RateLimiter()
        limiter.set_limit("feishu", max_requests=1, window_seconds=60)
        limiter.check_and_record("feishu", "u1")
        assert limiter.allow("feishu", "u1") is False
        limiter.reset()
        assert limiter.allow("feishu", "u1") is True

    def test_reset_platform(self):
        from entelechy.gateway.ratelimit import RateLimiter

        limiter = RateLimiter()
        limiter.set_limit("feishu", max_requests=1, window_seconds=60)
        limiter.check_and_record("feishu", "u1")
        limiter.reset(platform="feishu")
        assert limiter.allow("feishu", "u1") is True

    def test_reset_specific_user(self):
        from entelechy.gateway.ratelimit import RateLimiter

        limiter = RateLimiter()
        limiter.set_limit("feishu", max_requests=1, window_seconds=60)
        limiter.check_and_record("feishu", "u1")
        limiter.reset(platform="feishu", user_id="u1")
        assert limiter.allow("feishu", "u1") is True


class TestRateLimiterUsage:
    def test_get_usage(self):
        from entelechy.gateway.ratelimit import RateLimiter

        limiter = RateLimiter()
        limiter.set_limit("feishu", max_requests=10, window_seconds=60)
        limiter.check_and_record("feishu", "u1")
        limiter.check_and_record("feishu", "u1")
        usage = limiter.get_usage("feishu", "u1")
        assert usage["user_count"] == 2
        assert usage["user_limit"] == 10
        assert usage["platform_count"] == 2
        assert usage["platform_limit"] == 10

    def test_remove_limit(self):
        from entelechy.gateway.ratelimit import RateLimiter

        limiter = RateLimiter()
        limiter.set_limit("feishu", max_requests=1, window_seconds=60)
        limiter.check_and_record("feishu", "u1")
        limiter.remove_limit("feishu")
        # No limit configured, default has high limits, should be allowed
        assert limiter.allow("feishu", "u1") is True


class TestRateLimiterInDispatch:
    @pytest.mark.asyncio
    async def test_rate_limited_returns_none(self):
        from unittest.mock import AsyncMock, MagicMock

        from entelechy.gateway.ratelimit import RateLimiter

        registry = GatewayRegistry()
        gw = _DummyGateway()
        registry.register("feishu", gw)

        limiter = RateLimiter()
        limiter.set_limit("feishu", max_requests=1, window_seconds=60)
        registry.rate_limiter = limiter

        agent = MagicMock()
        agent.run = AsyncMock(return_value=MagicMock(answer="OK"))
        registry.set_agent(agent)

        # First message passes
        msg1 = _msg()
        result1 = await registry.dispatch("feishu", msg1)
        assert result1 is not None

        # Second message is rate-limited
        msg2 = _msg()
        result2 = await registry.dispatch("feishu", msg2)
        assert result2 is None

    @pytest.mark.asyncio
    async def test_rate_limiter_different_users_independent(self):
        from unittest.mock import AsyncMock, MagicMock

        from entelechy.gateway.ratelimit import RateLimiter

        registry = GatewayRegistry()
        gw = _DummyGateway()
        registry.register("feishu", gw)

        limiter = RateLimiter()
        limiter.set_limit("feishu", max_requests=1, window_seconds=60, max_platform_requests=100)
        registry.rate_limiter = limiter

        agent = MagicMock()
        agent.run = AsyncMock(return_value=MagicMock(answer="OK"))
        registry.set_agent(agent)

        # u1
        result1 = await registry.dispatch("feishu", _msg(user_id="u1"))
        assert result1 is not None
        # u1 again - rate limited
        result2 = await registry.dispatch("feishu", _msg(user_id="u1"))
        assert result2 is None
        # u2 - not rate limited (different user, platform limit high)
        result3 = await registry.dispatch("feishu", _msg(user_id="u2"))
        assert result3 is not None


# ==================================================================
# P2 Integration: Middleware + Router + RateLimiter together
# ==================================================================


class TestP2Integration:
    @pytest.mark.asyncio
    async def test_full_p2_pipeline_reject_middleware(self):
        """Middleware rejects → no router/rate-limit check."""
        from unittest.mock import AsyncMock, MagicMock

        from entelechy.gateway.middleware import MiddlewareChain, TokenAuthMiddleware
        from entelechy.gateway.ratelimit import RateLimiter
        from entelechy.gateway.router import MessageRouter

        registry = GatewayRegistry()
        gw = _DummyGateway()
        registry.register("feishu", gw)

        chain = MiddlewareChain()
        chain.add(TokenAuthMiddleware(valid_tokens={"secret"}))
        registry.middleware_chain = chain

        registry.message_router = MessageRouter()
        limiter = RateLimiter()
        limiter.set_limit("feishu", max_requests=1, window_seconds=60)
        registry.rate_limiter = limiter

        agent = MagicMock()
        agent.run = AsyncMock(return_value=MagicMock(answer="OK"))
        registry.set_agent(agent)

        # Bad token → middleware rejects
        result = await registry.dispatch("feishu", _msg(auth_token="wrong"))
        assert result is None

    @pytest.mark.asyncio
    async def test_full_p2_pipeline_all_pass(self):
        """All P2 layers pass → agent dispatches normally."""
        from unittest.mock import AsyncMock, MagicMock

        from entelechy.gateway.middleware import MiddlewareChain, TokenAuthMiddleware
        from entelechy.gateway.ratelimit import RateLimiter
        from entelechy.gateway.router import MessageRouter

        registry = GatewayRegistry()
        gw = _DummyGateway()
        registry.register("feishu", gw)

        chain = MiddlewareChain()
        chain.add(TokenAuthMiddleware(valid_tokens={"secret"}))
        registry.middleware_chain = chain

        registry.message_router = MessageRouter()
        limiter = RateLimiter()
        limiter.set_limit("feishu", max_requests=10, window_seconds=60)
        registry.rate_limiter = limiter

        agent = MagicMock()
        agent.run = AsyncMock(return_value=MagicMock(answer="All good"))
        registry.set_agent(agent)

        result = await registry.dispatch("feishu", _msg(auth_token="secret"))
        assert result is not None
        assert result.content == "All good"

    @pytest.mark.asyncio
    async def test_middleware_pass_router_drop(self):
        """Middleware passes, but router drops the message."""
        from unittest.mock import AsyncMock, MagicMock

        from entelechy.gateway.middleware import MiddlewareChain, TokenAuthMiddleware
        from entelechy.gateway.router import KeywordRule, MessageRouter, RouteAction

        registry = GatewayRegistry()
        gw = _DummyGateway()
        registry.register("feishu", gw)

        chain = MiddlewareChain()
        chain.add(TokenAuthMiddleware(valid_tokens={"secret"}))
        registry.middleware_chain = chain

        router = MessageRouter()
        router.add_rule(KeywordRule("drop_spam", keywords=["spam"], action=RouteAction.DROP, priority=10))
        registry.message_router = router

        agent = MagicMock()
        agent.run = AsyncMock(return_value=MagicMock(answer="should not reach"))
        registry.set_agent(agent)

        result = await registry.dispatch("feishu", _msg(content="spam message", auth_token="secret"))
        assert result is None
