"""托管试用：令牌、配额、代理转发的单元与接口测试。"""

from __future__ import annotations

import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from entelechy.proxy.quota import QuotaExceededError, QuotaStore
from entelechy.proxy.server import create_proxy_app
from entelechy.proxy.settings import ProxySettings
from entelechy.proxy.tokens import DeviceTokenError, issue_token, verify_token

DEVICE = "dev-test-0001"


# ---------------------------------------------------------------------------
# 令牌
# ---------------------------------------------------------------------------


class TestTokens:
    def test_issue_and_verify(self):
        token = issue_token(DEVICE, int(time.time()) + 60, "s3cret")
        claims = verify_token(token, "s3cret")
        assert claims.device_id == DEVICE
        assert claims.tier == "trial"

    def test_tampered_payload_rejected(self):
        token = issue_token(DEVICE, int(time.time()) + 60, "s3cret")
        parts = token.split(".")
        tampered = f"{parts[0]}.{parts[1]}x.{parts[2]}"
        with pytest.raises(DeviceTokenError):
            verify_token(tampered, "s3cret")

    def test_wrong_secret_rejected(self):
        token = issue_token(DEVICE, int(time.time()) + 60, "s3cret")
        with pytest.raises(DeviceTokenError):
            verify_token(token, "other-secret")

    def test_expired_rejected(self):
        token = issue_token(DEVICE, int(time.time()) - 1, "s3cret")
        with pytest.raises(DeviceTokenError):
            verify_token(token, "s3cret")

    def test_malformed_rejected(self):
        with pytest.raises(DeviceTokenError):
            verify_token("not-a-token", "s3cret")


# ---------------------------------------------------------------------------
# 配额
# ---------------------------------------------------------------------------


class TestQuotaStore:
    def test_register_is_idempotent(self, tmp_path):
        store = QuotaStore(tmp_path / "quota.sqlite3")
        first = store.register(DEVICE, trial_days=7, trial_tokens=1000, trial_requests=5)
        second = store.register(DEVICE, trial_days=7, trial_tokens=1000, trial_requests=5)
        assert first.expires_at == second.expires_at
        assert second.requests_used == 0
        assert second.token_remaining == 1000

    def test_record_usage_and_limits(self, tmp_path):
        store = QuotaStore(tmp_path / "quota.sqlite3")
        store.register(DEVICE, trial_days=7, trial_tokens=100, trial_requests=10)
        store.record(DEVICE, 40)
        assert store.get(DEVICE).token_remaining == 60

        store.record(DEVICE, 60)
        with pytest.raises(QuotaExceededError) as err:
            store.check(DEVICE)
        assert err.value.code == "token_limit"

    def test_request_limit(self, tmp_path):
        store = QuotaStore(tmp_path / "quota.sqlite3")
        store.register(DEVICE, trial_days=7, trial_tokens=10_000, trial_requests=1)
        store.record(DEVICE, 1)
        with pytest.raises(QuotaExceededError) as err:
            store.check(DEVICE)
        assert err.value.code == "request_limit"

    def test_expired_trial(self, tmp_path):
        store = QuotaStore(tmp_path / "quota.sqlite3")
        now = time.time()
        store.register(DEVICE, trial_days=1, trial_tokens=10, trial_requests=1, now=now - 3 * 86400)
        with pytest.raises(QuotaExceededError) as err:
            store.check(DEVICE, now=now)
        assert err.value.code == "trial_expired"

    def test_re_register_after_expiry_rejected(self, tmp_path):
        store = QuotaStore(tmp_path / "quota.sqlite3")
        now = time.time()
        store.register(DEVICE, trial_days=1, trial_tokens=10, trial_requests=1, now=now - 3 * 86400)
        with pytest.raises(QuotaExceededError):
            store.register(DEVICE, trial_days=1, trial_tokens=10, trial_requests=1, now=now)


# ---------------------------------------------------------------------------
# 代理接口
# ---------------------------------------------------------------------------


def _settings(tmp_path, **overrides) -> ProxySettings:
    values = {
        "upstream_base_url": "https://upstream.test/v1",
        "upstream_api_key": "upstream-key",
        "upstream_model": "upstream-model",
        "device_secret": "test-secret",
        "db_path": tmp_path / "quota.sqlite3",
        "trial_days": 7,
        "trial_tokens": 10_000,
        "trial_requests": 10,
    }
    values.update(overrides)
    return ProxySettings(**values)


def _upstream(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content or b"{}")
    if body.get("stream"):
        events = (
            'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n'
            'data: {"choices":[],"usage":{"total_tokens":42}}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=events.encode(),
        )
    return httpx.Response(
        200,
        json={
            "id": "chatcmpl-test",
            "choices": [{"message": {"role": "assistant", "content": "hi"}}],
            "usage": {"total_tokens": 42},
        },
    )


@pytest.fixture()
def proxy(tmp_path):
    settings = _settings(tmp_path)
    app = create_proxy_app(settings, upstream_transport=httpx.MockTransport(_upstream))
    with TestClient(app) as client:
        yield client


def _register(client: TestClient) -> tuple[str, dict]:
    response = client.post(
        "/v1/devices/register",
        json={"device_id": DEVICE, "app_version": "test", "platform": "test"},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    return data["token"], data["quota"]


class TestProxyAPI:
    def test_health(self, proxy):
        body = proxy.get("/health").json()
        assert body["ok"] is True
        assert body["upstream_configured"] is True

    def test_register_returns_trial_quota_and_token(self, proxy):
        token, quota = _register(proxy)
        assert token
        assert quota["tier"] == "trial"
        assert quota["token_remaining"] == 10_000
        assert quota["request_remaining"] == 10

    def test_quota_endpoint(self, proxy):
        token, _ = _register(proxy)
        response = proxy.get("/v1/quota", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 200
        assert response.json()["quota"]["requests_used"] == 0

    def test_requires_token(self, proxy):
        response = proxy.get("/v1/quota")
        assert response.status_code == 401

    def test_tampered_token_rejected(self, proxy):
        token, _ = _register(proxy)
        response = proxy.get(
            "/v1/quota", headers={"Authorization": f"Bearer {token[:-2]}xx"}
        )
        assert response.status_code == 401

    def test_chat_non_stream_and_quota_charge(self, proxy):
        token, _ = _register(proxy)
        response = proxy.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "model": "entelechy-auto",
                "messages": [{"role": "user", "content": "hello"}],
                "max_tokens": 99999,
            },
        )
        assert response.status_code == 200
        assert response.json()["choices"][0]["message"]["content"] == "hi"

        quota = proxy.get(
            "/v1/quota", headers={"Authorization": f"Bearer {token}"}
        ).json()["quota"]
        assert quota["requests_used"] == 1
        assert quota["tokens_used"] == 42
        assert quota["token_remaining"] == 10_000 - 42

    def test_chat_stream_charges_usage(self, proxy):
        token, _ = _register(proxy)
        with proxy.stream(
            "POST",
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "model": "entelechy-auto",
                "messages": [{"role": "user", "content": "hello"}],
                "stream": True,
            },
        ) as response:
            body = response.read().decode()

        assert response.status_code == 200
        assert "hi" in body
        assert "[DONE]" in body

        quota = proxy.get(
            "/v1/quota", headers={"Authorization": f"Bearer {token}"}
        ).json()["quota"]
        assert quota["tokens_used"] == 42

    def test_model_rewrite_and_cap(self, proxy):
        token, _ = _register(proxy)
        captured: list[dict] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(json.loads(request.content))
            return httpx.Response(200, json={"choices": [], "usage": {"total_tokens": 1}})

        app = create_proxy_app(
            _settings(proxy.app.state.settings.db_path.parent, max_tokens_cap=128),
            upstream_transport=httpx.MockTransport(handler),
        )
        with TestClient(app) as client:
            token, _ = _register(client)
            response = client.post(
                "/v1/chat/completions",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "model": "entelechy-auto",
                    "messages": [{"role": "user", "content": "hi"}],
                    "max_tokens": 4096,
                },
            )
        assert response.status_code == 200
        assert captured[0]["model"] == "upstream-model"
        assert captured[0]["max_tokens"] == 128

    def test_exhausted_quota_returns_429(self, tmp_path):
        settings = _settings(tmp_path, trial_requests=1)
        app = create_proxy_app(settings, upstream_transport=httpx.MockTransport(_upstream))
        with TestClient(app) as client:
            token, _ = _register(client)
            first = client.post(
                "/v1/chat/completions",
                headers={"Authorization": f"Bearer {token}"},
                json={"model": "entelechy-auto", "messages": [{"role": "user", "content": "hi"}]},
            )
            assert first.status_code == 200
            second = client.post(
                "/v1/chat/completions",
                headers={"Authorization": f"Bearer {token}"},
                json={"model": "entelechy-auto", "messages": [{"role": "user", "content": "hi"}]},
            )
            assert second.status_code == 429
            assert second.json()["error"]["code"] == "request_limit"


# ---------------------------------------------------------------------------
# 桌面端后端：一键启用 / 查询额度 / 停用
# ---------------------------------------------------------------------------


QUOTA = {
    "tier": "trial",
    "expires_at": int(time.time()) + 7 * 86400,
    "token_limit": 1000,
    "tokens_used": 0,
    "token_remaining": 1000,
    "request_limit": 5,
    "requests_used": 0,
    "request_remaining": 5,
    "active": True,
}


class _FakeAsyncClient:
    """替换 httpx.AsyncClient，避免测试真的打托管服务。"""

    def __init__(self, *args, fail: bool = False, **kwargs):
        self.fail = fail

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, json=None, **kwargs):
        if self.fail:
            raise httpx.ConnectError("boom")
        return httpx.Response(
            200,
            json={
                "ok": True,
                "token": "v1.fake.token",
                "expires_at": QUOTA["expires_at"],
                "quota": QUOTA,
            },
        )

    async def get(self, url, headers=None, **kwargs):
        if self.fail:
            raise httpx.ConnectError("boom")
        return httpx.Response(200, json={"ok": True, "quota": QUOTA})


class TestDesktopActivation:
    def test_activate_switches_provider_and_reports_quota(self, tmp_path, monkeypatch):
        from entelechy import api_server, secrets_store

        monkeypatch.setenv("ENTELECHY_CONFIG_DIR", str(tmp_path))
        monkeypatch.setenv("ENTELECHY_PROXY_URL", "http://127.0.0.1:8787/v1")
        stored: dict[str, str] = {}
        monkeypatch.setattr(secrets_store, "set_secret", lambda p, v: stored.__setitem__(p, v) or "file")
        monkeypatch.setattr(secrets_store, "get_secret", lambda p: stored.get(p))
        monkeypatch.setattr(secrets_store, "delete_secret", lambda p: bool(stored.pop(p, None)))
        monkeypatch.setattr(api_server.httpx, "AsyncClient", _FakeAsyncClient)

        with TestClient(api_server.create_app()) as client:
            response = client.post("/llm/proxy/activate")
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["active"] is True
            assert body["provider"] == "entelechy"

            config = client.get("/config/llm").json()
            assert config["provider"] == "entelechy"
            assert config["model"] == "entelechy-auto"
            assert config["has_api_key"] is True

            quota = client.get("/llm/proxy/quota").json()
            assert quota["active"] is True
            assert quota["quota"]["token_remaining"] == 1000

    def test_activation_reports_unavailable_without_leaking_details(self, tmp_path, monkeypatch):
        from entelechy import api_server, secrets_store

        monkeypatch.setenv("ENTELECHY_CONFIG_DIR", str(tmp_path))
        monkeypatch.setenv("ENTELECHY_PROXY_URL", "http://127.0.0.1:8787/v1")
        monkeypatch.setattr(secrets_store, "get_secret", lambda p: None)
        monkeypatch.setattr(
            api_server.httpx,
            "AsyncClient",
            lambda *a, **kw: _FakeAsyncClient(*a, fail=True, **kw),
        )

        with TestClient(api_server.create_app()) as client:
            response = client.post("/llm/proxy/activate")
            assert response.status_code in (502, 503)
            assert "托管服务暂不可用" in response.json()["error"]

