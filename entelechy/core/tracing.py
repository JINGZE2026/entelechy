"""Structured tracing and observability for Entelechy.

Provides a TraceCollector that records every step of agent execution
with timestamps, durations, and hierarchical spans.

Usage:
    from entelechy.core.tracing import TraceCollector, Span

    collector = TraceCollector()
    with collector.span("react_loop", task="analyze data"):
        collector.event("tool_call", tool="web_search", query="...")
        collector.event("tool_result", success=True, tokens=150)
    trace_data = collector.to_dict()
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Generator

logger = logging.getLogger(__name__)


@dataclass
class Span:
    """A named duration within a trace."""

    span_id: str
    name: str
    start_time: float
    end_time: float | None = None
    attributes: dict[str, Any] = field(default_factory=dict)
    events: list[dict] = field(default_factory=list)
    status: str = "ok"  # ok | error | timeout

    @property
    def duration_ms(self) -> float | None:
        if self.end_time is None:
            return None
        return (self.end_time - self.start_time) * 1000

    def to_dict(self) -> dict:
        return {
            "span_id": self.span_id,
            "name": self.name,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "duration_ms": self.duration_ms,
            "status": self.status,
            "attributes": self.attributes,
            "events": self.events,
        }


class TraceCollector:
    """Collects structured trace data during agent execution.

    Supports nested spans and event logging for full observability.
    Thread-safe via simple list append (single-threaded async context).
    """

    def __init__(self) -> None:
        self.trace_id: str = uuid.uuid4().hex[:16]
        self._spans: list[Span] = []
        self._span_stack: list[Span] = []
        self._global_attrs: dict[str, Any] = {}

    def set_attribute(self, key: str, value: Any) -> None:
        """Set a global trace attribute (e.g. model name, session id)."""
        self._global_attrs[key] = value

    @contextmanager
    def span(self, name: str, **attributes: Any) -> Generator[Span, None, None]:
        """Create a span that times the enclosed block.

        Usage:
            with collector.span("llm_call", model="gpt-4o"):
                ...
        """
        span = Span(
            span_id=uuid.uuid4().hex[:12],
            name=name,
            start_time=time.time(),
            attributes=attributes,
        )
        self._spans.append(span)
        self._span_stack.append(span)
        try:
            yield span
        except Exception as exc:
            span.status = "error"
            span.attributes["error"] = str(exc)
            raise
        finally:
            span.end_time = time.time()
            self._span_stack.pop()

    def event(self, name: str, **attributes: Any) -> None:
        """Record a point-in-time event within the current span.

        If no span is active, records at trace level.
        """
        event = {
            "name": name,
            "timestamp": time.time(),
            "attributes": attributes,
        }
        if self._span_stack:
            self._span_stack[-1].events.append(event)
        else:
            # Top-level event
            if not hasattr(self, "_top_level_events"):
                self._top_level_events: list[dict] = []
            self._top_level_events.append(event)

    def to_dict(self) -> dict:
        """Serialize the entire trace as a dict."""
        result = {
            "trace_id": self.trace_id,
            "spans": [s.to_dict() for s in self._spans],
            "global_attributes": self._global_attrs,
            "total_duration_ms": None,
        }
        # Calculate total duration if we have spans
        if self._spans:
            earliest = min(s.start_time for s in self._spans)
            latest = max(s.end_time or s.start_time for s in self._spans)
            result["total_duration_ms"] = (latest - earliest) * 1000
        if hasattr(self, "_top_level_events"):
            result["events"] = self._top_level_events
        return result

    def to_json(self, indent: int = 2) -> str:
        """Serialize trace as formatted JSON."""
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False, default=str)

    @property
    def span_count(self) -> int:
        return len(self._spans)

    @property
    def event_count(self) -> int:
        return sum(len(s.events) for s in self._spans) + getattr(self, "_top_level_events", []).__len__()

    # ---- OpenTelemetry Export ----

    def export_otel(self, endpoint: str | None = None) -> dict[str, Any]:
        """Export trace data in OpenTelemetry format.

        Args:
            endpoint: OTLP HTTP endpoint URL. If None, returns data without sending.

        Returns:
            Dict with export status and data.
        """
        otel_data = self._to_otel_format()

        if endpoint:
            try:
                import urllib.request
                req = urllib.request.Request(
                    endpoint,
                    data=json.dumps(otel_data, default=str).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=10) as resp:
                    if resp.status == 200:
                        return {"status": "exported", "endpoint": endpoint, "spans": len(otel_data.get("resourceSpans", []))}
                    return {"status": "failed", "code": resp.status}
            except Exception as exc:
                logger.warning("OTel export failed: %s", exc)
                return {"status": "error", "message": str(exc), "data": otel_data}

        return {"status": "ready", "data": otel_data}

    def _to_otel_format(self) -> dict[str, Any]:
        """Convert internal trace to OpenTelemetry-compatible format."""
        spans = []
        for s in self._spans:
            span_ot = {
                "traceId": self.trace_id,
                "spanId": s.span_id,
                "name": s.name,
                "kind": 1,  # INTERNAL
                "startTimeUnixNano": int(s.start_time * 1e9),
                "endTimeUnixNano": int((s.end_time or s.start_time) * 1e9),
                "status": {"code": 0 if s.status == "ok" else 2},  # OK=0, ERROR=2
                "attributes": [
                    {"key": k, "value": {"stringValue": str(v)}}
                    for k, v in s.attributes.items()
                ],
            }
            if s.status == "error" and "error" in s.attributes:
                span_ot["status"]["message"] = s.attributes["error"]
            for ev in s.events:
                span_ot.setdefault("events", []).append({
                    "timeUnixNano": int(ev.get("timestamp", 0) * 1e9),
                    "name": ev.get("name", ""),
                    "attributes": [
                        {"key": k, "value": {"stringValue": str(v)}}
                        for k, v in ev.get("attributes", {}).items()
                    ],
                })
            spans.append(span_ot)

        return {
            "resourceSpans": [{
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": "entelechy-agent"}},
                        {"key": "service.version", "value": {"stringValue": "1.0.0"}},
                    ] + [
                        {"key": k, "value": {"stringValue": str(v)}}
                        for k, v in self._global_attrs.items()
                    ]
                },
                "scopeSpans": [{
                    "scope": {"name": "entelechy.tracing", "version": "1.0.0"},
                    "spans": spans,
                }],
            }]
        }
