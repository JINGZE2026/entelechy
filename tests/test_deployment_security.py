from __future__ import annotations

import pytest

from entelechy import api_server
from entelechy.config import LLMConfig
from entelechy.remote.gateway import RemoteGateway


def test_llm_key_can_be_loaded_from_secret_file(tmp_path, monkeypatch):
    secret = tmp_path / "openai_api_key"
    secret.write_text("sk-from-mounted-secret\n", encoding="utf-8")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("ENTELECHY_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY_FILE", str(secret))

    assert LLMConfig(provider="openai").api_key == "sk-from-mounted-secret"


def test_explicit_empty_secret_file_fails_closed(tmp_path, monkeypatch):
    secret = tmp_path / "empty"
    secret.write_text("\n", encoding="utf-8")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY_FILE", str(secret))

    with pytest.raises(ValueError, match="empty"):
        LLMConfig(provider="openai")


def test_remote_gateway_uses_preprovisioned_token_file(tmp_path, monkeypatch):
    token = "a" * 32
    secret = tmp_path / "device_token"
    secret.write_text(token + "\n", encoding="utf-8")
    monkeypatch.setenv("ENTELECHY_DEVICE_TOKEN_FILE", str(secret))

    gateway = RemoteGateway(tmp_path / "remote.json")

    assert gateway.is_paired() is True
    assert gateway.authenticate(token) is True
    status = gateway.status()
    assert status["device_token_masked"] == "aaaaaa…"
    assert "device_token" not in status


def test_remote_gateway_rejects_weak_preprovisioned_token(tmp_path, monkeypatch):
    secret = tmp_path / "device_token"
    secret.write_text("too-short", encoding="utf-8")
    monkeypatch.setenv("ENTELECHY_DEVICE_TOKEN_FILE", str(secret))

    with pytest.raises(ValueError, match="32-512"):
        RemoteGateway(tmp_path / "remote.json")


def test_external_api_bind_requires_preprovisioned_token(tmp_path, monkeypatch):
    monkeypatch.delenv("ENTELECHY_DEVICE_TOKEN_FILE", raising=False)
    gateway = RemoteGateway(tmp_path / "remote.json")
    monkeypatch.setattr(api_server, "get_remote_gateway", lambda: gateway)

    with pytest.raises(RuntimeError, match="Refusing non-loopback bind"):
        api_server.serve(host="0.0.0.0", port=8000)
