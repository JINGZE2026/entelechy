"""Privacy-gated crash and anonymous quality telemetry (P4).

Design rules:
- Off by default. Nothing is recorded or generated until the user explicitly
  opts in through the settings UI/API.
- Local-only buffer (JSONL, mode 0600) capped at 200 events. There is no
  network upload; the settings payload explicitly reports ``local_only: true``.
- Payloads are aggressively sanitised: home directories, emails, tokens and
  other user-identifying content are stripped before storing. Only an
  anonymous random id, app version, OS name and sanitised diagnostics remain.
- Disabling clears the anonymous id and deletes buffered events.
"""
from __future__ import annotations

import json
import math
import os
import platform
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from entelechy.config import get_config_dir

MAX_EVENTS = 200
MAX_MESSAGE = 300
MAX_STACK = 2000

_HOME_RE = re.compile(r"(?:[A-Za-z]:\\Users\\[^\\\s]+|/(?:Users|home|root)/[^/\s]+)")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_SECRET_RE = re.compile(
    r"(?i)\b(authorization)\b\s*[:=]\s*(?:(?:bearer|basic|token|digest)\s+)?[^\s,;]+"
    r"|\b(bearer|token|api[_-]?key|secret|password)\b\s*[:=]\s*[^\s,;]+"
    r"|\b(bearer)\s+[A-Za-z0-9._~+/=-]{8,}"
)
_LONG_ID_RE = re.compile(r"/[0-9a-fA-F-]{8,}")
_METRIC_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,39}$")
_SAFE_TOKEN_RE = re.compile(r"[^A-Za-z0-9_.:/\- ]")


def _app_version() -> str:
    try:
        from entelechy import __version__
        return str(__version__)
    except Exception:  # noqa: BLE001
        return "unknown"


def _chmod_private(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def sanitize_text(value: Any, limit: int = MAX_MESSAGE) -> str:
    text = "" if value is None else str(value)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    def _redact(match: re.Match[str]) -> str:
        if match.group(1):
            return "authorization=<redacted>"
        if match.group(2):
            return f"{match.group(2)}=<redacted>"
        return "Bearer <redacted>"

    text = _SECRET_RE.sub(_redact, text)
    text = _HOME_RE.sub("<home>", text)
    text = _EMAIL_RE.sub("<email>", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) > limit:
        text = text[:limit].rstrip() + "…"
    return text


def _safe_token(value: Any, limit: int = 80) -> str:
    text = _SAFE_TOKEN_RE.sub("", str(value or ""))
    text = _LONG_ID_RE.sub("/<id>", text)
    return text[:limit]


class TelemetryService:
    def __init__(self, config_dir: Path | None = None) -> None:
        self._config_dir = Path(config_dir).expanduser() if config_dir is not None else None
        self._lock = threading.RLock()

    # -- paths -------------------------------------------------------------
    @property
    def config_dir(self) -> Path:
        base = self._config_dir or get_config_dir()
        base.mkdir(parents=True, exist_ok=True)
        return base

    @property
    def settings_path(self) -> Path:
        return self.config_dir / "telemetry.json"

    @property
    def events_path(self) -> Path:
        return self.config_dir / "telemetry_events.jsonl"

    # -- settings ----------------------------------------------------------
    def _load_settings(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.settings_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return raw
        except (OSError, ValueError):
            pass
        return {}

    def _write_settings(self, data: dict[str, Any]) -> None:
        path = self.settings_path
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        _chmod_private(tmp)
        tmp.replace(path)

    def is_enabled(self) -> bool:
        with self._lock:
            return bool(self._load_settings().get("enabled"))

    def settings(self) -> dict[str, Any]:
        with self._lock:
            raw = self._load_settings()
            enabled = bool(raw.get("enabled"))
            return {
                "enabled": enabled,
                "anonymous_id": raw.get("anonymous_id") if enabled else None,
                "local_only": True,
                "buffer_limit": MAX_EVENTS,
                "event_count": self._count_events(),
                "updated_at": raw.get("updated_at"),
                "app_version": _app_version(),
            }

    def update_settings(self, enabled: bool) -> dict[str, Any]:
        with self._lock:
            current = self._load_settings()
            if enabled:
                updated = {
                    "enabled": True,
                    "anonymous_id": current.get("anonymous_id") or uuid.uuid4().hex,
                    "updated_at": time.time(),
                }
            else:
                updated = {"enabled": False, "anonymous_id": None, "updated_at": time.time()}
            self._write_settings(updated)
            if not enabled:
                self.clear_events()
            return self.settings()

    # -- events ------------------------------------------------------------
    def _read_events(self) -> list[dict[str, Any]]:
        path = self.events_path
        if not path.is_file():
            return []
        events: list[dict[str, Any]] = []
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                if isinstance(item, dict):
                    events.append(item)
        except OSError:
            return []
        return events

    def _count_events(self) -> int:
        return len(self._read_events())

    def _append_event(self, event: dict[str, Any]) -> None:
        events = self._read_events()
        events.append(event)
        if len(events) > MAX_EVENTS:
            events = events[-MAX_EVENTS:]
        path = self.events_path
        tmp = path.with_name(path.name + ".tmp")
        content = "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in events)
        tmp.write_text(content, encoding="utf-8")
        _chmod_private(tmp)
        tmp.replace(path)

    def _base_event(self, kind: str) -> dict[str, Any] | None:
        settings = self._load_settings()
        if not settings.get("enabled"):
            return None
        return {
            "kind": kind,
            "ts": time.time(),
            "app_version": _app_version(),
            "os": platform.system() or "unknown",
            "anonymous_id": settings.get("anonymous_id"),
        }

    def record_crash(
        self,
        error_type: str,
        message: str = "",
        stack: str = "",
        *,
        source: str = "backend",
        component: str = "",
        operation: str = "",
    ) -> dict[str, Any]:
        with self._lock:
            event = self._base_event("crash")
            if event is None:
                return {"recorded": False, "reason": "disabled"}
            event.update({
                "source": _safe_token(source, 16) or "backend",
                "error_type": _safe_token(error_type, 80) or "Error",
                "message": sanitize_text(message, MAX_MESSAGE),
                "stack": sanitize_text(stack, MAX_STACK),
                "component": _safe_token(component, 48),
                "operation": _safe_token(operation, 80),
            })
            self._append_event(event)
            return {"recorded": True, "event": event}

    def record_quality(
        self,
        metric: str,
        value: float,
        *,
        unit: str = "",
        component: str = "",
    ) -> dict[str, Any]:
        with self._lock:
            event = self._base_event("quality")
            if event is None:
                return {"recorded": False, "reason": "disabled"}
            name = str(metric or "").strip().lower()
            if not _METRIC_RE.match(name):
                raise ValueError("invalid telemetry metric name")
            try:
                number = float(value)
            except (TypeError, ValueError) as exc:
                raise ValueError("telemetry metric value must be numeric") from exc
            if not math.isfinite(number):
                raise ValueError("telemetry metric value must be finite")
            event.update({
                "metric": name,
                "value": round(number, 6),
                "unit": _safe_token(unit, 16),
                "component": _safe_token(component, 48),
            })
            self._append_event(event)
            return {"recorded": True, "event": event}

    def events(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            events = self._read_events()
            try:
                count = max(1, min(MAX_EVENTS, int(limit)))
            except (TypeError, ValueError):
                count = 50
            return list(reversed(events[-count:]))

    def clear_events(self) -> int:
        with self._lock:
            removed = self._count_events()
            try:
                self.events_path.unlink(missing_ok=True)
            except OSError:
                pass
            return removed


_default: TelemetryService | None = None
_default_lock = threading.Lock()


def get_telemetry() -> TelemetryService:
    global _default
    with _default_lock:
        if _default is None:
            _default = TelemetryService()
        return _default


def reset_telemetry() -> None:
    global _default
    with _default_lock:
        _default = None
