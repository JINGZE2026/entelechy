"""P4: interactive OAuth (PKCE) flow for remote MCP servers."""
from __future__ import annotations

import json
import stat
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from entelechy.tools import mcp_oauth
from entelechy.tools.mcp_manager import MCPManager, MCPServerConfig, TransportType


def _oauth_cfg():
    return {
        "authorization_url": "https://auth.example.com/authorize",
        "token_url": "https://auth.example.com/token",
        "client_id": "client-123",
        "scopes": ["mcp:tools", "offline_access"],
        "redirect_uri": "http://127.0.0.1:18755/mcp/oauth/callback",
    }


def test_start_flow_builds_pkce_authorization_url():
    flow = mcp_oauth.start_flow("remote", _oauth_cfg())
    assert flow["authorization_url"].startswith("https://auth.example.com/authorize?")
    params = dict(httpx.URL(flow["authorization_url"]).params)
    assert params["response_type"] == "code"
    assert params["client_id"] == "client-123"
    assert params["code_challenge_method"] == "S256"
    assert params["scope"] == "mcp:tools offline_access"
    assert params["state"] == flow["state"]
    assert flow["redirect_uri"] == "http://127.0.0.1:18755/mcp/oauth/callback"


@pytest.mark.asyncio
async def test_exchange_refresh_and_auto_refresh_persist_tokens(tmp_path, monkeypatch):
    monkeypatch.setenv("ENTELECHY_MCP_OAUTH_TOKENS", str(tmp_path / "tokens.json"))
    flow = mcp_oauth.start_flow("remote", _oauth_cfg())
    seen: list[dict] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        form = dict(httpx.QueryParams(request.content.decode()))
        seen.append(form)
        if form.get("grant_type") == "authorization_code":
            assert form["code"] == "abc"
            assert form["code_verifier"]
            return httpx.Response(
                200,
                json={"access_token": "at-1", "refresh_token": "rt-1", "expires_in": 3600, "token_type": "Bearer"},
            )
        assert form["grant_type"] == "refresh_token"
        assert form["refresh_token"] == "rt-1"
        return httpx.Response(
            200,
            json={"access_token": "at-2", "expires_in": 3600, "token_type": "Bearer"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        stored = await mcp_oauth.exchange_code("remote", "abc", flow["state"], client=client)
        assert stored["access_token"] == "at-1"
        assert stored["refresh_token"] == "rt-1"
        token_file = tmp_path / "tokens.json"
        assert token_file.is_file()
        assert stat.S_IMODE(token_file.stat().st_mode) == 0o600

        # fresh token is used without hitting the token endpoint again
        assert await mcp_oauth.ensure_access_token("remote", _oauth_cfg(), client=client) == "at-1"

        # force near-expiry: ensure_access_token refreshes transparently
        tokens = mcp_oauth._load_tokens()
        tokens["remote"]["expires_at"] = time.time() - 1
        mcp_oauth._save_tokens(tokens)
        assert await mcp_oauth.ensure_access_token("remote", _oauth_cfg(), client=client) == "at-2"
        status = mcp_oauth.oauth_status("remote")
        assert status["authorized"] is True and status["has_refresh_token"] is True
        # refresh retained the old refresh token when endpoint omits it
        assert mcp_oauth.get_stored_token("remote")["refresh_token"] == "rt-1"

    assert [f["grant_type"] for f in seen] == ["authorization_code", "refresh_token"]


@pytest.mark.asyncio
async def test_invalid_state_and_fail_closed_missing_token(monkeypatch, tmp_path):
    monkeypatch.setenv("ENTELECHY_MCP_OAUTH_TOKENS", str(tmp_path / "tokens.json"))
    with pytest.raises(mcp_oauth.MCPOAuthError):
        await mcp_oauth.exchange_code("remote", "abc", "bogus-state")
    with pytest.raises(mcp_oauth.MCPOAuthError):
        await mcp_oauth.auth_headers("remote", {}, _oauth_cfg())
    # without oauth config plain headers pass through
    assert await mcp_oauth.auth_headers("remote", {"X-A": "1"}, None) == {"X-A": "1"}


@pytest.mark.asyncio
async def test_mcp_manager_injects_oauth_bearer_header(monkeypatch, tmp_path):
    monkeypatch.setenv("ENTELECHY_MCP_OAUTH_TOKENS", str(tmp_path / "tokens.json"))
    flow = mcp_oauth.start_flow("remote", _oauth_cfg())

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"access_token": "at-xyz", "expires_in": 3600})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await mcp_oauth.exchange_code("remote", "code", flow["state"], client=client)

    manager = MCPManager()
    captured: dict = {}

    async def fake_connect(state):
        captured["headers"] = await manager._headers_for(state)
        state.connected = True
        return True

    monkeypatch.setattr(manager, "_connect_http", fake_connect)
    monkeypatch.setattr(manager, "_discover_tools", lambda state: _async_noop())
    cfg = MCPServerConfig(
        name="remote", transport=TransportType.HTTP, url="https://mcp.example.com",
        headers={"X-Custom": "1"}, oauth=_oauth_cfg(),
    )
    assert await manager.add_server(cfg) is True
    assert captured["headers"]["Authorization"] == "Bearer at-xyz"
    assert captured["headers"]["X-Custom"] == "1"


async def _async_noop():
    return None


def test_oauth_api_routes_and_client_flow(tmp_path, monkeypatch):
    from entelechy import api_server
    from entelechy.tools import mcp_runtime

    monkeypatch.setenv("ENTELECHY_MCP_OAUTH_TOKENS", str(tmp_path / "tokens.json"))
    monkeypatch.setattr(api_server, "_is_loopback_client", lambda request: True)
    monkeypatch.setattr(api_server, "_api_state", api_server._api_state)

    async def fake_complete(server, code, state):
        return {"ok": True, "server": server, "connected": True, "authorized": True, "expires_at": 123.0, "expired": False}

    async def fake_status(server):
        return {"server": server, "authorized": False, "expires_at": None, "expired": False, "configured": True, "oauth_configured": True}

    async def fake_start(server, *, redirect_uri=""):
        return mcp_oauth.start_flow(server, _oauth_cfg(), redirect_uri=redirect_uri)

    async def fake_refresh(server):
        return {"ok": True, "server": server, "authorized": True, "expires_at": 456.0, "expired": False}

    runtime = mcp_runtime.get_runtime()
    monkeypatch.setattr(runtime, "start_oauth", fake_start)
    monkeypatch.setattr(runtime, "complete_oauth", fake_complete)
    monkeypatch.setattr(runtime, "oauth_status", fake_status)
    monkeypatch.setattr(runtime, "refresh_oauth", fake_refresh)

    with TestClient(api_server.create_app()) as client:
        status = client.get("/mcp/servers/remote/oauth/status")
        assert status.status_code == 200 and status.json()["authorized"] is False

        started = client.post("/mcp/servers/remote/oauth/start", json={})
        assert started.status_code == 200
        body = started.json()
        assert body["authorization_url"].startswith("https://auth.example.com/authorize?")
        state = body["state"]

        callback = client.post(
            "/mcp/servers/remote/oauth/callback", json={"code": "c1", "state": state}
        )
        assert callback.status_code == 200
        assert callback.json()["connected"] is True and callback.json()["authorized"] is True

        bad = client.post("/mcp/servers/remote/oauth/callback", json={"code": "c1"})
        assert bad.status_code == 400

        refreshed = client.post("/mcp/servers/remote/oauth/refresh", json={})
        assert refreshed.status_code == 200 and refreshed.json()["ok"] is True

        # Browser redirect target completes the PKCE flow from state -> server.
        flow = mcp_oauth.start_flow("remote", _oauth_cfg())
        browser = client.get(f"/mcp/oauth/callback?code=c2&state={flow['state']}")
        assert browser.status_code == 200
        assert "授权成功" in browser.text and "remote" in browser.text
        failed = client.get("/mcp/oauth/callback?code=c2&state=expired-or-bogus")
        assert failed.status_code == 400 and "无效或已过期" in failed.text
        denied = client.get("/mcp/oauth/callback?error=access_denied&error_description=user+cancelled")
        assert denied.status_code == 400 and "access_denied" in denied.text
