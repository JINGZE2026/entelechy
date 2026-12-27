"""P4: privacy-gated crash and anonymous quality telemetry."""
from __future__ import annotations

import json
import stat

import pytest
from fastapi.testclient import TestClient

from entelechy.core import telemetry
from entelechy.core.telemetry import TelemetryService


def test_disabled_by_default_and_nothing_is_recorded(tmp_path):
    service = TelemetryService(tmp_path)
    settings = service.settings()
    assert settings["enabled"] is False
    assert settings["anonymous_id"] is None
    assert settings["local_only"] is True
    assert service.record_crash("ValueError", "boom")["recorded"] is False
    assert service.record_quality("quality.score", 0.9)["recorded"] is False
    assert not service.events_path.exists()
    assert not service.settings_path.exists()
    assert service.events() == []


def test_opt_in_sanitizes_crash_and_quality_events_privately(tmp_path):
    service = TelemetryService(tmp_path)
    enabled = service.update_settings(True)
    anon_id = enabled["anonymous_id"]
    assert enabled["enabled"] is True and anon_id
    assert stat.S_IMODE(service.settings_path.stat().st_mode) == 0o600

    result = service.record_crash(
        "RuntimeError",
        "failed reading /Users/alice/Documents/secret.md for alice@example.com "
        "Authorization: Bearer sk-super-secret-token api_key=abc123",
        "Traceback (most recent call last):\n  File \"/home/bob/project/app.py\", line 1\nRuntimeError",
        source="backend",
        component="api",
        operation="POST /sessions/1234567890abcdef/messages",
    )
    assert result["recorded"] is True
    event = result["event"]
    assert event["anonymous_id"] == anon_id
    assert event["source"] == "backend"
    assert event["operation"] == "POST /sessions/<id>/messages"
    assert "/Users/alice" not in event["message"] and "<home>" in event["message"]
    assert "alice@example.com" not in event["message"] and "<email>" in event["message"]
    assert "sk-super-secret-token" not in event["message"]
    assert "abc123" not in event["message"]
    assert "Bearer sk-super-secret-token" not in event["message"]
    assert event["message"].count("<redacted>") >= 2
    assert "/home/bob" not in event["stack"] and "<home>" in event["stack"]
    assert stat.S_IMODE(service.events_path.stat().st_mode) == 0o600

    quality = service.record_quality("quality.pass_rate", 0.875, unit="ratio", component="eval_gate")
    assert quality["recorded"] is True
    stored = service.events()
    assert len(stored) == 2
    assert stored[0]["kind"] == "quality" and stored[0]["metric"] == "quality.pass_rate"
    assert stored[0]["value"] == 0.875 and stored[0]["unit"] == "ratio"
    with pytest.raises(ValueError):
        service.record_quality("bad metric name!", 1.0)
    with pytest.raises(ValueError):
        service.record_quality("quality.score", float("nan"))
    assert service.settings()["event_count"] == 2


def test_buffer_is_bounded_and_disable_clears_events_and_identity(tmp_path):
    service = TelemetryService(tmp_path)
    first_id = service.update_settings(True)["anonymous_id"]
    for idx in range(telemetry.MAX_EVENTS + 15):
        service.record_quality("quality.count", idx, component="test")
    assert len(service.events(limit=telemetry.MAX_EVENTS)) == telemetry.MAX_EVENTS
    newest = service.events(limit=1)[0]
    assert newest["value"] == telemetry.MAX_EVENTS + 14

    assert service.clear_events() == telemetry.MAX_EVENTS
    assert service.events() == []

    service.record_quality("quality.count", 1)
    disabled = service.update_settings(False)
    assert disabled["enabled"] is False and disabled["anonymous_id"] is None
    assert disabled["event_count"] == 0
    assert service.events() == []
    assert not service.events_path.exists()

    second_id = service.update_settings(True)["anonymous_id"]
    assert second_id and second_id != first_id


def test_telemetry_api_routes_are_local_only_and_opt_in(tmp_path, monkeypatch):
    from entelechy import api_server

    monkeypatch.setenv("ENTELECHY_CONFIG_DIR", str(tmp_path))
    telemetry.reset_telemetry()
    monkeypatch.setattr(api_server, "_is_loopback_client", lambda request: True)
    try:
        with TestClient(api_server.create_app()) as client:
            initial = client.get("/telemetry/settings")
            assert initial.status_code == 200
            assert initial.json()["enabled"] is False and initial.json()["local_only"] is True

            crash_before = client.post("/telemetry/crash", json={"error_type": "Error", "message": "not stored"})
            assert crash_before.status_code == 200 and crash_before.json()["recorded"] is False

            bad = client.post("/telemetry/settings", json={"enabled": "yes"})
            assert bad.status_code == 400

            enabled = client.post("/telemetry/settings", json={"enabled": True})
            assert enabled.status_code == 200 and enabled.json()["enabled"] is True
            assert enabled.json()["anonymous_id"]

            crash = client.post("/telemetry/crash", json={
                "error_type": "TypeError", "message": "boom at /home/alice/x.py",
                "stack": "line 1", "source": "frontend", "component": "ErrorBoundary",
            })
            assert crash.status_code == 200 and crash.json()["recorded"] is True

            quality = client.post("/telemetry/quality", json={
                "metric": "ui.interaction_ms", "value": 42, "unit": "ms", "component": "settings",
            })
            assert quality.status_code == 200 and quality.json()["recorded"] is True
            bad_metric = client.post("/telemetry/quality", json={"metric": "BAD NAME", "value": 1})
            assert bad_metric.status_code == 400

            listed = client.get("/telemetry/events")
            events = listed.json()["events"]
            assert listed.status_code == 200 and len(events) == 2
            crash_event = next(e for e in events if e["kind"] == "crash")
            assert "/home/alice" not in crash_event["message"] and "<home>" in crash_event["message"]

            cleared = client.delete("/telemetry/events")
            assert cleared.status_code == 200 and cleared.json()["removed"] == 2

            off = client.post("/telemetry/settings", json={"enabled": False})
            assert off.status_code == 200 and off.json()["enabled"] is False
            assert off.json()["anonymous_id"] is None
    finally:
        telemetry.reset_telemetry()
