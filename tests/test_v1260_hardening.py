"""Phase 1 (1.26.0) hardening: DNS pinning, native-nav policy endpoint."""
from __future__ import annotations

import socket

import httpcore
import httpx
import pytest
from starlette.testclient import TestClient

from entelechy.security.network_policy import (
    BlockedUrlError,
    SafeAsyncTransport,
    resolve_validated_ip,
)


def _public_dns(host, port, *args, **kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port or 443))]


def _loopback_dns(host, port, *args, **kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port or 443))]


class TestDnsPinning:
    def test_resolve_validated_ip_returns_public_ipv4(self, monkeypatch):
        monkeypatch.setattr(socket, "getaddrinfo", _public_dns)
        decision, pinned = resolve_validated_ip("https://public.example/path")
        assert decision.allowed is True
        assert pinned == "93.184.216.34"

    def test_resolve_validated_ip_rejects_rebound_hostname(self, monkeypatch):
        monkeypatch.setattr(socket, "getaddrinfo", _loopback_dns)
        decision, pinned = resolve_validated_ip("https://rebind.example/")
        assert decision.allowed is False
        assert pinned is None

    def test_ip_literal_is_validated_but_not_pinned(self):
        decision, pinned = resolve_validated_ip("https://93.184.216.34/")
        assert decision.allowed is True
        assert pinned is None
        decision, pinned = resolve_validated_ip("http://127.0.0.1/")
        assert decision.allowed is False

    @pytest.mark.asyncio
    async def test_transport_blocks_rebinding_before_connecting(self, monkeypatch):
        monkeypatch.setattr(socket, "getaddrinfo", _loopback_dns)
        transport = SafeAsyncTransport()
        request = httpcore.Request("GET", "https://public.example/")
        with pytest.raises(BlockedUrlError) as exc:
            await transport.handle_async_request(request)
        assert exc.value.decision.code in {"loopback", "private_network"}

    @pytest.mark.asyncio
    async def test_transport_pins_connection_and_preserves_sni(self, monkeypatch):
        monkeypatch.setattr(socket, "getaddrinfo", _public_dns)
        captured: dict = {}

        async def fake_parent(self, request):
            captured["host"] = request.url.host
            captured["sni"] = request.extensions.get("sni_hostname")
            return httpx.Response(200, text="ok")

        monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", fake_parent)
        transport = SafeAsyncTransport()
        request = httpcore.Request("GET", "https://public.example/path")
        response = await transport.handle_async_request(request)
        assert response.status_code == 200
        assert captured["host"] == b"93.184.216.34"
        assert captured["sni"] == "public.example"


class TestDaemonCli:
    def test_daemon_list_exits_without_restart_loop(self, monkeypatch):
        import entelechy.main as main_mod

        calls: list[bool] = []

        async def fake_run_daemon(config, gateways=None, list_only=False):
            calls.append(list_only)

        def forbidden_sleep(_seconds):
            raise AssertionError("daemon --list must not enter the restart loop")

        monkeypatch.setattr(main_mod, "_run_daemon", fake_run_daemon)
        monkeypatch.setattr(main_mod, "_setup_logging", lambda *a, **k: None)
        monkeypatch.setattr("time.sleep", forbidden_sleep)
        fake_llm = type("LLM", (), {"api_key": "x", "provider": "dots"})()
        fake_cfg = type("Cfg", (), {"llm": fake_llm})()
        monkeypatch.setattr(
            main_mod.AgentConfig, "load_default", classmethod(lambda cls: fake_cfg)
        )

        main_mod.daemon(config_path=None, gateways=None, list_gateways=True, log_level="INFO")
        assert calls == [True]


class TestResourceLimiterWindowsFallback:
    def test_runs_without_posix_resource_module(self, monkeypatch):
        import sys

        import entelechy.security.resource_limiter as rl

        monkeypatch.setattr(rl, "resource", None)
        limiter = rl.ResourceLimiter(rl.ResourceLimits(max_memory_mb=256, cpu_time_seconds=10))
        assert limiter.limits.to_rlimit_dict() == {}
        result = limiter.run_with_limits([sys.executable, "-c", "print(42)"], timeout=10)
        assert result["exit_code"] == 0
        assert "42" in result["stdout"]


class TestNetworkPolicyEndpoint:
    def test_check_endpoint_blocks_loopback_and_allows_public(self, monkeypatch):
        from entelechy.api_server import create_app

        monkeypatch.setattr(socket, "getaddrinfo", _public_dns)
        with TestClient(create_app()) as client:
            denied = client.get(
                "/security/network-policy/check",
                params={"url": "http://127.0.0.1:18755/health"},
            ).json()
            assert denied["allowed"] is False
            assert denied["code"] == "loopback"

            allowed = client.get(
                "/security/network-policy/check",
                params={"url": "https://public.example/"},
            ).json()
            assert allowed["allowed"] is True


@pytest.mark.asyncio
async def test_transport_pins_httpx_request_and_preserves_host_path(monkeypatch):
    import httpcore
    import httpx
    from entelechy.security.network_policy import SafeAsyncTransport

    monkeypatch.setattr(socket, "getaddrinfo", _public_dns)
    captured: dict = {}

    async def fake_parent(self, request):
        captured["url"] = str(request.url)
        captured["host_header"] = request.headers.get("host")
        captured["sni"] = request.extensions.get("sni_hostname")
        return httpx.Response(200, text="ok", request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", fake_parent)
    transport = SafeAsyncTransport()
    request = httpx.Request("GET", "https://public.example/path/x?q=1")
    response = await transport.handle_async_request(request)
    assert response.status_code == 200
    assert "93.184.216.34" in captured["url"]
    assert "/path/x?q=1" in captured["url"]
    assert captured["host_header"] == "public.example"
    assert captured["sni"] == "public.example"
