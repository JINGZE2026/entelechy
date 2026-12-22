"""OpenTelemetry observability integration for Entelechy.

Provides structured observability with three pillars:
1. Traces: Hierarchical spans for agent execution, LLM calls, tool invocations
2. Metrics: Quantitative measurements (latency, token usage, success rates)
3. Export: OTLP-compatible export to Jaeger, Prometheus, Grafana, etc.

Architecture:
- OtelTracer: Wraps TraceCollector with automatic span injection
- OtelMeter: Collects and aggregates metrics from agent operations
- OtelExporter: Exports traces and metrics via OTLP protocol
- OtelDashboard: Pre-configured dashboard definitions for common visualizations

Integration:
- Agent.run() -> automatic trace with spans for each ReAct iteration
- LLMAdapter.chat() -> span for LLM latency + token metrics
- Tool execution -> span per tool call with success/failure tracking
- AutoEvolutionEngine.process_result() -> evolution cycle trace
- SchedulerV2 -> scheduled job execution traces

Usage:
    from entelechy.core.otel import OtelConfig, OtelManager

    config = OtelConfig(
        enabled=True,
        endpoint="http://localhost:4318/v1/traces",
        metrics_endpoint="http://localhost:9090/metrics",
        service_name="entelechy-agent",
    )
    manager = OtelManager(config)

    # Auto-traced agent execution
    with manager.trace("agent_run", task="analyze data"):
        # Spans are automatically created for LLM calls, tool calls
        result = await agent.run("analyze data")

    # Manual metrics
    manager.record_metric("llm_tokens", 150, kind="counter")
    manager.record_metric("llm_latency_ms", 234.5, kind="histogram")

    # Export
    await manager.flush()
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Generator

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

class MetricKind(str, Enum):
    """Types of OpenTelemetry metrics."""
    COUNTER = "counter"        # Monotonic increasing (e.g., total tokens)
    GAUGE = "gauge"            # Point-in-time value (e.g., memory usage)
    HISTOGRAM = "histogram"    # Distribution (e.g., latency)
    UPDOWN_COUNTER = "updown_counter"  # Can increase or decrease (e.g., active agents)


@dataclass
class OtelConfig:
    """Configuration for OpenTelemetry observability.

    Attributes:
        enabled: Whether observability is active.
        endpoint: OTLP HTTP endpoint for trace export.
        metrics_endpoint: Prometheus push gateway or OTLP metrics endpoint.
        service_name: Service name for resource identification.
        service_version: Service version string.
        export_interval: Seconds between automatic flushes.
        max_trace_buffer: Maximum traces to buffer before dropping old ones.
        max_metric_buffer: Maximum metric points to buffer.
        persist_dir: Directory for local trace/metric persistence.
        sample_rate: Fraction of traces to export (1.0 = all, 0.1 = 10%).
        trace_agent_runs: Whether to auto-trace agent.run() calls.
        trace_llm_calls: Whether to auto-trace LLM calls.
        trace_tool_calls: Whether to auto-trace tool executions.
        trace_evolution: Whether to auto-trace evolution cycles.
        collect_metrics: Whether to collect quantitative metrics.
    """
    enabled: bool = True
    endpoint: str = ""          # Empty = no remote export
    metrics_endpoint: str = ""  # Empty = no remote metrics export
    service_name: str = "entelechy-agent"
    service_version: str = "1.0.0"
    export_interval: int = 60   # Flush every 60 seconds
    max_trace_buffer: int = 1000
    max_metric_buffer: int = 5000
    persist_dir: str = ""
    sample_rate: float = 1.0
    trace_agent_runs: bool = True
    trace_llm_calls: bool = True
    trace_tool_calls: bool = True
    trace_evolution: bool = True
    collect_metrics: bool = True

    def __post_init__(self) -> None:
        if not self.persist_dir:
            from entelechy.config import get_data_paths

            self.persist_dir = str(get_data_paths().otel_dir)


# ---------------------------------------------------------------------------
# Data types
# ---------------------------------------------------------------------------

@dataclass
class MetricPoint:
    """A single metric measurement."""
    name: str
    kind: MetricKind
    value: float
    timestamp: float = field(default_factory=time.time)
    attributes: dict[str, Any] = field(default_factory=dict)
    unit: str = ""


@dataclass
class TraceSummary:
    """Summary of a completed trace."""
    trace_id: str
    name: str
    duration_ms: float
    span_count: int
    status: str = "ok"
    attributes: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# OtelTracer - Trace management
# ---------------------------------------------------------------------------

class OtelTracer:
    """Manages OpenTelemetry-compatible traces with automatic span creation.

    Wraps the existing TraceCollector and extends it with:
    - Automatic span injection for agent/LLM/tool calls
    - Hierarchical span nesting
    - OTLP format conversion
    - Local persistence and remote export
    """

    def __init__(self, config: OtelConfig) -> None:
        self.config = config
        self._trace_buffer: list[dict] = []
        self._active_traces: dict[str, dict] = {}
        self._trace_counter: int = 0

    @contextmanager
    def trace(self, name: str, **attributes: Any) -> Generator[dict, None, None]:
        """Create a top-level trace with automatic timing.

        Usage:
            with tracer.trace("agent_run", task="analyze data"):
                ...
        """
        trace_id = uuid.uuid4().hex[:16]
        trace_data = {
            "trace_id": trace_id,
            "name": name,
            "start_time": time.time(),
            "attributes": attributes,
            "spans": [],
            "status": "ok",
        }
        self._active_traces[trace_id] = trace_data
        self._trace_counter += 1

        try:
            yield trace_data
        except Exception as exc:
            trace_data["status"] = "error"
            trace_data["attributes"]["error"] = str(exc)
            raise
        finally:
            trace_data["end_time"] = time.time()
            trace_data["duration_ms"] = (trace_data["end_time"] - trace_data["start_time"]) * 1000
            del self._active_traces[trace_id]

            # Buffer trace (check sample rate)
            if self.config.sample_rate >= 1.0 or (
                self.config.sample_rate > 0 and
                self._trace_counter % max(1, int(1 / self.config.sample_rate)) == 0
            ):
                self._trace_buffer.append(trace_data)
                if len(self._trace_buffer) > self.config.max_trace_buffer:
                    self._trace_buffer = self._trace_buffer[-self.config.max_trace_buffer:]

    @contextmanager
    def span(self, trace_data: dict, name: str, **attributes: Any) -> Generator[dict, None, None]:
        """Create a span within an active trace.

        Usage:
            with tracer.trace("agent_run") as t:
                with tracer.span(t, "llm_call", model="gpt-4o") as s:
                    ...
        """
        span_data = {
            "span_id": uuid.uuid4().hex[:12],
            "name": name,
            "start_time": time.time(),
            "attributes": attributes,
            "events": [],
            "status": "ok",
        }

        try:
            yield span_data
        except Exception as exc:
            span_data["status"] = "error"
            span_data["attributes"]["error"] = str(exc)
            raise
        finally:
            span_data["end_time"] = time.time()
            span_data["duration_ms"] = (span_data["end_time"] - span_data["start_time"]) * 1000
            trace_data["spans"].append(span_data)

    def event(self, span_data: dict, name: str, **attributes: Any) -> None:
        """Record an event within a span."""
        span_data["events"].append({
            "name": name,
            "timestamp": time.time(),
            "attributes": attributes,
        })

    def add_span_attribute(self, span_data: dict, key: str, value: Any) -> None:
        """Add an attribute to an active span."""
        span_data["attributes"][key] = value

    def get_summary(self, trace_data: dict) -> TraceSummary:
        """Get a summary of a completed trace."""
        return TraceSummary(
            trace_id=trace_data["trace_id"],
            name=trace_data["name"],
            duration_ms=trace_data.get("duration_ms", 0),
            span_count=len(trace_data.get("spans", [])),
            status=trace_data.get("status", "ok"),
            attributes=trace_data.get("attributes", {}),
        )

    def to_otel_format(self, trace_data: dict) -> dict[str, Any]:
        """Convert internal trace to OpenTelemetry OTLP format."""
        spans_otel = []
        for s in trace_data.get("spans", []):
            span_ot = {
                "traceId": trace_data["trace_id"],
                "spanId": s["span_id"],
                "name": s["name"],
                "kind": 1,  # INTERNAL
                "startTimeUnixNano": int(s["start_time"] * 1e9),
                "endTimeUnixNano": int(s.get("end_time", s["start_time"]) * 1e9),
                "status": {
                    "code": 0 if s["status"] == "ok" else 2,
                },
                "attributes": [
                    {"key": k, "value": {"stringValue": str(v)}}
                    for k, v in s.get("attributes", {}).items()
                ],
            }
            if s["status"] == "error" and "error" in s.get("attributes", {}):
                span_ot["status"]["message"] = s["attributes"]["error"]
            for ev in s.get("events", []):
                span_ot.setdefault("events", []).append({
                    "timeUnixNano": int(ev.get("timestamp", 0) * 1e9),
                    "name": ev.get("name", ""),
                    "attributes": [
                        {"key": k, "value": {"stringValue": str(v)}}
                        for k, v in ev.get("attributes", {}).items()
                    ],
                })
            spans_otel.append(span_ot)

        return {
            "resourceSpans": [{
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": self.config.service_name}},
                        {"key": "service.version", "value": {"stringValue": self.config.service_version}},
                    ] + [
                        {"key": k, "value": {"stringValue": str(v)}}
                        for k, v in trace_data.get("attributes", {}).items()
                    ]
                },
                "scopeSpans": [{
                    "scope": {"name": "entelechy.otel", "version": self.config.service_version},
                    "spans": spans_otel,
                }],
            }]
        }

    def flush_buffer(self) -> list[dict]:
        """Flush and return all buffered traces."""
        traces = list(self._trace_buffer)
        self._trace_buffer.clear()
        return traces

    @property
    def buffer_size(self) -> int:
        return len(self._trace_buffer)

    @property
    def active_trace_count(self) -> int:
        return len(self._active_traces)


# ---------------------------------------------------------------------------
# OtelMeter - Metrics collection
# ---------------------------------------------------------------------------

class OtelMeter:
    """Collects and aggregates OpenTelemetry metrics.

    Supports four metric kinds:
    - Counter: Monotonic increasing values (total tokens, total errors)
    - Gauge: Point-in-time values (memory usage, active agents)
    - Histogram: Value distributions (latency, response time)
    - UpDownCounter: Values that can increase or decrease (active connections)

    Aggregation:
    - Counter: Sum of all values
    - Gauge: Last value
    - Histogram: Min, max, sum, count, and percentile buckets
    - UpDownCounter: Sum of all values
    """

    def __init__(self, config: OtelConfig) -> None:
        self.config = config
        self._metrics: dict[str, list[MetricPoint]] = defaultdict(list)
        self._aggregations: dict[str, dict[str, Any]] = {}

    def record(
        self,
        name: str,
        value: float,
        kind: MetricKind = MetricKind.GAUGE,
        attributes: dict[str, Any] | None = None,
        unit: str = "",
    ) -> None:
        """Record a metric measurement.

        Args:
            name: Metric name (e.g., "llm.latency_ms").
            value: Measurement value.
            kind: Metric kind (counter/gauge/histogram/updown_counter).
            attributes: Key-value pairs for dimensional metrics.
            unit: Unit string (e.g., "ms", "tokens", "percent").
        """
        if not self.config.enabled or not self.config.collect_metrics:
            return

        point = MetricPoint(
            name=name,
            kind=kind,
            value=value,
            attributes=attributes or {},
            unit=unit,
        )
        self._metrics[name].append(point)

        # Buffer limit
        total_points = sum(len(pts) for pts in self._metrics.values())
        if total_points > self.config.max_metric_buffer:
            # Drop oldest points across all metrics
            non_empty = {key: points for key, points in self._metrics.items() if points}
            if non_empty:
                oldest_metric = min(
                    non_empty,
                    key=lambda key: non_empty[key][0].timestamp,
                )
                self._metrics[oldest_metric] = self._metrics[oldest_metric][1:]
                if not self._metrics[oldest_metric]:
                    del self._metrics[oldest_metric]
                    self._aggregations.pop(oldest_metric, None)

        # Update aggregation
        self._update_aggregation(name)

    def _update_aggregation(self, name: str) -> None:
        """Update the aggregated value for a metric."""
        points = self._metrics[name]
        if not points:
            return

        kind = points[-1].kind
        agg: dict[str, Any] = {"kind": kind.value}

        if kind == MetricKind.COUNTER:
            agg["value"] = sum(p.value for p in points)
            agg["count"] = len(points)
        elif kind == MetricKind.GAUGE:
            agg["value"] = points[-1].value
            agg["last_updated"] = points[-1].timestamp
        elif kind == MetricKind.HISTOGRAM:
            values = [p.value for p in points]
            agg["min"] = min(values)
            agg["max"] = max(values)
            agg["sum"] = sum(values)
            agg["count"] = len(values)
            agg["avg"] = sum(values) / len(values) if values else 0
            # Percentile buckets
            sorted_vals = sorted(values)
            for pct in [50, 75, 90, 95, 99]:
                idx = int(len(sorted_vals) * pct / 100)
                if idx < len(sorted_vals):
                    agg[f"p{pct}"] = sorted_vals[idx]
        elif kind == MetricKind.UPDOWN_COUNTER:
            agg["value"] = sum(p.value for p in points)
            agg["count"] = len(points)

        self._aggregations[name] = agg

    def get_aggregation(self, name: str) -> dict[str, Any] | None:
        """Get the current aggregation for a metric."""
        return self._aggregations.get(name)

    def get_all_aggregations(self) -> dict[str, dict[str, Any]]:
        """Get all current metric aggregations."""
        return dict(self._aggregations)

    def flush_buffer(self) -> list[MetricPoint]:
        """Flush and return all buffered metric points."""
        points = []
        for name_pts in self._metrics.values():
            points.extend(name_pts)
        self._metrics.clear()
        self._aggregations.clear()
        return points

    def to_otel_format(self, points: list[MetricPoint] | None = None) -> dict[str, Any]:
        """Convert metrics to OpenTelemetry OTLP metrics format."""
        if points is None:
            points = self.flush_buffer()

        metrics_data = []
        for point in points:
            metric = {
                "name": point.name,
                "unit": point.unit or "1",
                "description": f"Entelechy metric: {point.name}",
            }

            if point.kind == MetricKind.COUNTER:
                metric["dataPoints"] = [{
                    "asDouble": point.value,
                    "timeUnixNano": int(point.timestamp * 1e9),
                    "attributes": [
                        {"key": k, "value": {"stringValue": str(v)}}
                        for k, v in point.attributes.items()
                    ],
                }]
            elif point.kind == MetricKind.GAUGE:
                metric["gauge"] = {
                    "dataPoints": [{
                        "asDouble": point.value,
                        "timeUnixNano": int(point.timestamp * 1e9),
                    }]
                }
            elif point.kind == MetricKind.HISTOGRAM:
                metric["histogram"] = {
                    "dataPoints": [{
                        "count": 1,
                        "sum": point.value,
                        "min": point.value,
                        "max": point.value,
                        "timeUnixNano": int(point.timestamp * 1e9),
                    }]
                }
            elif point.kind == MetricKind.UPDOWN_COUNTER:
                metric["dataPoints"] = [{
                    "asDouble": point.value,
                    "timeUnixNano": int(point.timestamp * 1e9),
                }]

            metrics_data.append(metric)

        return {
            "resourceMetrics": [{
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": self.config.service_name}},
                        {"key": "service.version", "value": {"stringValue": self.config.service_version}},
                    ]
                },
                "scopeMetrics": [{
                    "scope": {"name": "entelechy.otel", "version": self.config.service_version},
                    "metrics": metrics_data,
                }],
            }]
        }

    @property
    def total_points(self) -> int:
        return sum(len(pts) for pts in self._metrics.values())

    @property
    def metric_names(self) -> list[str]:
        return list(self._metrics.keys())


# ---------------------------------------------------------------------------
# OtelExporter - Remote and local export
# ---------------------------------------------------------------------------

class OtelExporter:
    """Exports traces and metrics via OTLP HTTP protocol.

    Supports:
    - OTLP HTTP/JSON trace export (Jaeger, Tempo, etc.)
    - OTLP HTTP/JSON metrics export (Prometheus, Grafana, etc.)
    - Local file persistence as JSON
    - Graceful degradation when endpoints unavailable
    """

    def __init__(self, config: OtelConfig) -> None:
        self.config = config
        self._export_count: int = 0
        self._error_count: int = 0
        self._last_export_time: float = 0.0

    async def export_traces(self, traces: list[dict]) -> dict[str, Any]:
        """Export traces to configured endpoint and/or local file.

        Args:
            traces: List of trace dicts to export.

        Returns:
            Export status dict.
        """
        if not traces:
            return {"status": "empty", "count": 0}

        results = {
            "status": "ok",
            "count": len(traces),
            "remote": None,
            "local": None,
        }

        # Convert to OTLP format
        otel_data = []
        for trace in traces:
            # Convert internal format to OTLP
            otel_trace = self._convert_trace(trace)
            otel_data.append(otel_trace)

        # Remote export
        if self.config.endpoint:
            remote_result = await self._export_http(
                self.config.endpoint,
                {"resourceSpans": [s for t in otel_data for s in t.get("resourceSpans", [])]},
            )
            results["remote"] = remote_result

        # Local persistence
        if self.config.persist_dir:
            local_result = self._persist_local(otel_data, "traces")
            results["local"] = local_result

        self._export_count += len(traces)
        self._last_export_time = time.time()
        return results

    async def export_metrics(self, metrics_data: dict) -> dict[str, Any]:
        """Export metrics to configured endpoint and/or local file.

        Args:
            metrics_data: OTLP-format metrics data dict.

        Returns:
            Export status dict.
        """
        results = {
            "status": "ok",
            "remote": None,
            "local": None,
        }

        # Remote export
        if self.config.metrics_endpoint:
            remote_result = await self._export_http(
                self.config.metrics_endpoint, metrics_data
            )
            results["remote"] = remote_result

        # Local persistence
        if self.config.persist_dir:
            local_result = self._persist_local(metrics_data, "metrics")
            results["local"] = local_result

        self._export_count += 1
        self._last_export_time = time.time()
        return results

    async def _export_http(self, endpoint: str, data: dict) -> dict[str, Any]:
        """Export data via HTTP POST to an OTLP endpoint."""
        try:
            import urllib.request

            payload = json.dumps(data, default=str, ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(
                endpoint,
                data=payload,
                headers={
                    "Content-Type": "application/json",
                },
                method="POST",
            )

            # Run in thread pool to avoid blocking
            loop = asyncio.get_event_loop()
            def _do_request():
                with urllib.request.urlopen(req, timeout=10) as resp:
                    return {"status": "exported", "code": resp.status}

            result = await loop.run_in_executor(None, _do_request)
            return result
        except Exception as exc:
            self._error_count += 1
            logger.debug("OTel HTTP export failed: %s", exc)
            return {"status": "failed", "error": str(exc)}

    def _convert_trace(self, trace: dict) -> dict[str, Any]:
        """Convert internal trace format to OTLP format."""
        spans_otel = []
        for s in trace.get("spans", []):
            span_ot = {
                "traceId": trace["trace_id"],
                "spanId": s.get("span_id", uuid.uuid4().hex[:12]),
                "name": s.get("name", "unknown"),
                "kind": 1,
                "startTimeUnixNano": int(s.get("start_time", 0) * 1e9),
                "endTimeUnixNano": int(s.get("end_time", s.get("start_time", 0)) * 1e9),
                "status": {
                    "code": 0 if s.get("status") == "ok" else 2,
                },
                "attributes": [
                    {"key": k, "value": {"stringValue": str(v)}}
                    for k, v in s.get("attributes", {}).items()
                ],
            }
            if s.get("status") == "error" and "error" in s.get("attributes", {}):
                span_ot["status"]["message"] = s["attributes"]["error"]
            for ev in s.get("events", []):
                span_ot.setdefault("events", []).append({
                    "timeUnixNano": int(ev.get("timestamp", 0) * 1e9),
                    "name": ev.get("name", ""),
                    "attributes": [
                        {"key": k, "value": {"stringValue": str(v)}}
                        for k, v in ev.get("attributes", {}).items()
                    ],
                })
            spans_otel.append(span_ot)

        return {
            "resourceSpans": [{
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": self.config.service_name}},
                        {"key": "service.version", "value": {"stringValue": self.config.service_version}},
                    ] + [
                        {"key": k, "value": {"stringValue": str(v)}}
                        for k, v in trace.get("attributes", {}).items()
                    ]
                },
                "scopeSpans": [{
                    "scope": {"name": "entelechy.otel", "version": self.config.service_version},
                    "spans": spans_otel,
                }],
            }]
        }

    def _persist_local(self, data: Any, kind: str) -> dict[str, Any]:
        """Persist data to local directory."""
        persist_dir = Path(self.config.persist_dir)
        persist_dir.mkdir(parents=True, exist_ok=True)

        timestamp = int(time.time() * 1000)
        filename = f"{kind}_{timestamp}.json"
        filepath = persist_dir / filename

        try:
            filepath.write_text(
                json.dumps(data, default=str, ensure_ascii=False, indent=2)
            )
            return {"status": "saved", "path": str(filepath)}
        except OSError as exc:
            logger.warning("OTel local persist failed: %s", exc)
            return {"status": "failed", "error": str(exc)}

    @property
    def export_count(self) -> int:
        return self._export_count

    @property
    def error_count(self) -> int:
        return self._error_count

    @property
    def last_export_time(self) -> float:
        return self._last_export_time


# ---------------------------------------------------------------------------
# Pre-configured Dashboard Definitions
# ---------------------------------------------------------------------------

class OtelDashboard:
    """Pre-configured dashboard definitions for common Entelechy visualizations.

    Generates JSON configurations compatible with Grafana dashboard format.
    """

    @staticmethod
    def agent_performance_dashboard() -> dict[str, Any]:
        """Dashboard for agent performance metrics."""
        return {
            "dashboard": {
                "title": "Entelechy Agent Performance",
                "tags": ["entelechy", "agent"],
                "panels": [
                    {
                        "id": 1,
                        "title": "Agent Run Latency (ms)",
                        "type": "timeseries",
                        "targets": [{"expr": "histogram_quantile(0.95, rate(entelechy_llm_latency_ms_bucket[5m]))"}],
                        "gridPos": {"h": 8, "w": 12, "x": 0, "y": 0},
                    },
                    {
                        "id": 2,
                        "title": "LLM Token Usage",
                        "type": "stat",
                        "targets": [{"expr": "sum(entelechy_llm_tokens_total)"}],
                        "gridPos": {"h": 4, "w": 6, "x": 0, "y": 8},
                    },
                    {
                        "id": 3,
                        "title": "Tool Call Success Rate",
                        "type": "gauge",
                        "targets": [{"expr": "rate(entelechy_tool_success_total[5m]) / rate(entelechy_tool_calls_total[5m])"}],
                        "gridPos": {"h": 4, "w": 6, "x": 6, "y": 8},
                    },
                    {
                        "id": 4,
                        "title": "Evolution Cycle Duration",
                        "type": "timeseries",
                        "targets": [{"expr": "rate(entelechy_evolution_duration_ms[5m])"}],
                        "gridPos": {"h": 8, "w": 12, "x": 0, "y": 12},
                    },
                    {
                        "id": 5,
                        "title": "Skill Registration Count",
                        "type": "stat",
                        "targets": [{"expr": "entelechy_skills_registered_total"}],
                        "gridPos": {"h": 4, "w": 6, "x": 0, "y": 20},
                    },
                    {
                        "id": 6,
                        "title": "Error Rate",
                        "type": "timeseries",
                        "targets": [{"expr": "rate(entelechy_errors_total[5m])"}],
                        "gridPos": {"h": 4, "w": 6, "x": 6, "y": 20},
                    },
                ],
                "refresh": "30s",
                "time": {"from": "now-1h", "to": "now"},
            },
            "overwrite": True,
        }

    @staticmethod
    def evolution_dashboard() -> dict[str, Any]:
        """Dashboard for evolution cycle metrics."""
        return {
            "dashboard": {
                "title": "Entelechy Evolution Cycles",
                "tags": ["entelechy", "evolution"],
                "panels": [
                    {
                        "id": 1,
                        "title": "Skill Extraction Rate",
                        "type": "stat",
                        "targets": [{"expr": "rate(entelechy_skill_extracted_total[1h])"}],
                        "gridPos": {"h": 4, "w": 6, "x": 0, "y": 0},
                    },
                    {
                        "id": 2,
                        "title": "Skill Optimization Pass Rate",
                        "type": "gauge",
                        "targets": [{"expr": "rate(entelechy_skill_optimized_success_total[1h]) / rate(entelechy_skill_optimized_total[1h])"}],
                        "gridPos": {"h": 4, "w": 6, "x": 6, "y": 0},
                    },
                    {
                        "id": 3,
                        "title": "Anti-Pattern Detection Rate",
                        "type": "timeseries",
                        "targets": [{"expr": "rate(entelechy_antipattern_detected_total[1h])"}],
                        "gridPos": {"h": 8, "w": 12, "x": 0, "y": 4},
                    },
                    {
                        "id": 4,
                        "title": "Evolution Cycle Duration (ms)",
                        "type": "timeseries",
                        "targets": [{"expr": "entelechy_evolution_duration_ms"}],
                        "gridPos": {"h": 8, "w": 12, "x": 0, "y": 12},
                    },
                ],
                "refresh": "1m",
                "time": {"from": "now-6h", "to": "now"},
            },
            "overwrite": True,
        }

    @staticmethod
    def resource_dashboard() -> dict[str, Any]:
        """Dashboard for resource usage metrics."""
        return {
            "dashboard": {
                "title": "Entelechy Resource Usage",
                "tags": ["entelechy", "resources"],
                "panels": [
                    {
                        "id": 1,
                        "title": "Memory Usage (MB)",
                        "type": "timeseries",
                        "targets": [{"expr": "entelechy_memory_usage_mb"}],
                        "gridPos": {"h": 8, "w": 12, "x": 0, "y": 0},
                    },
                    {
                        "id": 2,
                        "title": "Active Agents",
                        "type": "stat",
                        "targets": [{"expr": "entelechy_active_agents"}],
                        "gridPos": {"h": 4, "w": 6, "x": 0, "y": 8},
                    },
                    {
                        "id": 3,
                        "title": "LLM API Call Rate",
                        "type": "timeseries",
                        "targets": [{"expr": "rate(entelechy_llm_calls_total[5m])"}],
                        "gridPos": {"h": 4, "w": 6, "x": 6, "y": 8},
                    },
                ],
                "refresh": "30s",
                "time": {"from": "now-1h", "to": "now"},
            },
            "overwrite": True,
        }


# ---------------------------------------------------------------------------
# OtelManager - Unified observability manager
# ---------------------------------------------------------------------------

class OtelManager:
    """Unified OpenTelemetry observability manager.

    Combines tracing, metrics, and export into a single interface.
    Provides automatic periodic flush and lifecycle management.

    Usage:
        manager = OtelManager(OtelConfig(enabled=True))

        # Create a traced execution context
        with manager.trace("agent_run", task="analyze data"):
            # Spans for LLM calls and tool calls
            with manager.span("llm_call", model="gpt-4o"):
                ...

        # Record metrics
        manager.record_metric("llm_tokens", 150, kind="counter")

        # Manual flush (also auto-flushes periodically)
        await manager.flush()

        # Get status
        status = manager.get_status()
    """

    def __init__(self, config: OtelConfig) -> None:
        self.config = config
        self.tracer = OtelTracer(config)
        self.meter = OtelMeter(config)
        self.exporter = OtelExporter(config)
        self._flush_task: asyncio.Task | None = None
        self._running = False

    async def start(self) -> None:
        """Start periodic auto-flush."""
        if self._running:
            return
        self._running = True
        if self.config.export_interval > 0:
            self._flush_task = asyncio.create_task(self._auto_flush_loop())
        logger.info("OtelManager started (interval=%ds)", self.config.export_interval)

    async def stop(self) -> None:
        """Stop periodic flush and do final export."""
        self._running = False
        if self._flush_task and not self._flush_task.done():
            self._flush_task.cancel()
            try:
                await self._flush_task
            except asyncio.CancelledError:
                pass
        # Final flush
        await self.flush()
        logger.info("OtelManager stopped")

    @contextmanager
    def trace(self, name: str, **attributes: Any) -> Generator[dict, None, None]:
        """Create a traced execution context."""
        if not self.config.enabled or not self.config.trace_agent_runs:
            # Return a dummy trace dict when disabled
            yield {"trace_id": "disabled", "name": name, "spans": []}
            return
        with self.tracer.trace(name, **attributes) as t:
            yield t

    @contextmanager
    def span(self, trace_data: dict, name: str, **attributes: Any) -> Generator[dict, None, None]:
        """Create a span within a trace."""
        if trace_data.get("trace_id") == "disabled":
            yield {"span_id": "disabled", "name": name, "events": []}
            return
        with self.tracer.span(trace_data, name, **attributes) as s:
            yield s

    def event(self, span_data: dict, name: str, **attributes: Any) -> None:
        """Record an event within a span."""
        if span_data.get("span_id") == "disabled":
            return
        self.tracer.event(span_data, name, **attributes)

    def record_metric(
        self,
        name: str,
        value: float,
        kind: str | MetricKind = MetricKind.GAUGE,
        attributes: dict[str, Any] | None = None,
        unit: str = "",
    ) -> None:
        """Record a metric measurement."""
        if not self.config.enabled or not self.config.collect_metrics:
            return
        if isinstance(kind, str):
            kind = MetricKind(kind)
        self.meter.record(name, value, kind, attributes, unit)

    async def flush(self) -> dict[str, Any]:
        """Flush all buffered traces and metrics."""
        results: dict[str, Any] = {"traces": None, "metrics": None}

        # Flush traces
        traces = self.tracer.flush_buffer()
        if traces:
            results["traces"] = await self.exporter.export_traces(traces)

        # Flush metrics
        metric_points = self.meter.flush_buffer()
        if metric_points:
            metrics_data = self.meter.to_otel_format(metric_points)
            results["metrics"] = await self.exporter.export_metrics(metrics_data)

        return results

    def get_status(self) -> dict[str, Any]:
        """Get observability manager status."""
        return {
            "enabled": self.config.enabled,
            "running": self._running,
            "trace_buffer_size": self.tracer.buffer_size,
            "active_traces": self.tracer.active_trace_count,
            "metric_names": self.meter.metric_names,
            "total_metric_points": self.meter.total_points,
            "export_count": self.exporter.export_count,
            "export_errors": self.exporter.error_count,
            "last_export_time": self.exporter.last_export_time,
            "endpoint": self.config.endpoint or "(local only)",
            "metrics_endpoint": self.config.metrics_endpoint or "(local only)",
        }

    def get_metric_summary(self) -> dict[str, dict[str, Any]]:
        """Get aggregated metrics summary."""
        return self.meter.get_all_aggregations()

    async def _auto_flush_loop(self) -> None:
        """Periodic auto-flush loop."""
        while self._running:
            await asyncio.sleep(self.config.export_interval)
            try:
                await self.flush()
            except Exception as exc:
                logger.debug("Auto-flush error: %s", exc)

    # --- Convenience methods for common Entelechy patterns ---

    def trace_llm_call(self, model: str, tokens_in: int = 0, tokens_out: int = 0) -> None:
        """Record LLM call metrics without creating a full span."""
        if not self.config.enabled:
            return
        self.record_metric("llm.tokens.input", tokens_in, MetricKind.COUNTER, {"model": model}, "tokens")
        self.record_metric("llm.tokens.output", tokens_out, MetricKind.COUNTER, {"model": model}, "tokens")
        self.record_metric("llm.calls", 1, MetricKind.COUNTER, {"model": model})

    def trace_tool_call(self, tool_name: str, success: bool, duration_ms: float = 0) -> None:
        """Record tool call metrics."""
        if not self.config.enabled:
            return
        self.record_metric("tool.calls", 1, MetricKind.COUNTER, {"tool": tool_name})
        status = "success" if success else "error"
        self.record_metric(f"tool.{status}", 1, MetricKind.COUNTER, {"tool": tool_name})
        if duration_ms > 0:
            self.record_metric("tool.duration_ms", duration_ms, MetricKind.HISTOGRAM, {"tool": tool_name}, "ms")

    def trace_evolution_cycle(self, skills_extracted: int, skills_optimized: int,
                              antipatterns: int, duration_ms: float) -> None:
        """Record evolution cycle metrics."""
        if not self.config.enabled:
            return
        self.record_metric("evolution.skills_extracted", skills_extracted, MetricKind.COUNTER)
        self.record_metric("evolution.skills_optimized", skills_optimized, MetricKind.COUNTER)
        self.record_metric("evolution.antipatterns_detected", antipatterns, MetricKind.COUNTER)
        self.record_metric("evolution.duration_ms", duration_ms, MetricKind.HISTOGRAM, unit="ms")


# ---------------------------------------------------------------------------
# P3-C2: Real backend connectors (Jaeger, Tempo, Prometheus)
# ---------------------------------------------------------------------------

class OtelBackendConnector:
    """Real backend connectors for OpenTelemetry data export.

    Supports:
    1. Jaeger: OTLP HTTP/JSON → Jaeger all-in-one collector
    2. Tempo: Grafana Tempo trace backend
    3. Prometheus: Push gateway for metrics
    4. Generic OTLP: Any OTLP-compatible endpoint
    5. Grafana: Direct Grafana datasource API

    All connectors use HTTP (no gRPC dependency) and gracefully
    degrade when the backend is unavailable.
    """

    def __init__(self, config: OtelConfig) -> None:
        self.config = config
        self._connectors: dict[str, dict[str, Any]] = {
            "jaeger": {
                "trace_endpoint": config.endpoint or "http://localhost:4318/v1/traces",
                "health_url": "http://localhost:16686",
            },
            "tempo": {
                "trace_endpoint": config.endpoint or "http://localhost:4318/v1/traces",
                "health_url": "http://localhost:3200/ready",
            },
            "prometheus": {
                "metrics_endpoint": config.metrics_endpoint or "http://localhost:9091",
                "push_url": f"{config.metrics_endpoint or 'http://localhost:9091'}/metrics/job/entelechy",
            },
            "grafana": {
                "url": "http://localhost:3000",
                "api_key": "",
            },
        }

    def configure_backend(self, name: str, **kwargs: Any) -> None:
        """Configure a specific backend connector."""
        if name in self._connectors:
            self._connectors[name].update(kwargs)
        else:
            self._connectors[name] = kwargs

    async def export_traces_to_jaeger(self, traces: list[dict]) -> dict[str, Any]:
        """Export traces to Jaeger via OTLP HTTP.

        Jaeger all-in-one (1.35+) accepts OTLP HTTP on port 4318.
        """
        endpoint = self._connectors["jaeger"]["trace_endpoint"]
        return await self._export_otlp_http(endpoint, self._merge_traces(traces))

    async def export_traces_to_tempo(self, traces: list[dict]) -> dict[str, Any]:
        """Export traces to Grafana Tempo via OTLP HTTP.

        Tempo accepts OTLP HTTP on port 4318 by default.
        """
        endpoint = self._connectors["tempo"]["trace_endpoint"]
        return await self._export_otlp_http(endpoint, self._merge_traces(traces))

    async def export_metrics_to_prometheus(self, metrics_data: dict) -> dict[str, Any]:
        """Export metrics to Prometheus Push Gateway.

        Pushes metrics in OTLP JSON format to the push gateway.
        """
        push_url = self._connectors["prometheus"].get("push_url", "")
        if not push_url:
            return {"status": "skipped", "reason": "no push_url configured"}

        return await self._export_otlp_http(push_url, metrics_data)

    async def check_jaeger_health(self) -> dict[str, Any]:
        """Check if Jaeger backend is reachable."""
        health_url = self._connectors["jaeger"].get("health_url", "")
        return await self._check_health(health_url)

    async def check_tempo_health(self) -> dict[str, Any]:
        """Check if Tempo backend is reachable."""
        health_url = self._connectors["tempo"].get("health_url", "")
        return await self._check_health(health_url)

    async def check_prometheus_health(self) -> dict[str, Any]:
        """Check if Prometheus Push Gateway is reachable."""
        metrics_endpoint = self._connectors["prometheus"].get("metrics_endpoint", "")
        return await self._check_health(metrics_endpoint)

    async def check_health(self, url: str = "") -> dict[str, Any]:
        """Check health of a specific backend URL.

        Public convenience wrapper around the static _check_health.
        Returns {"status": "not_configured"} if url is empty.
        """
        return await self._check_health(url)

    async def check_all_health(self) -> dict[str, dict[str, Any]]:
        """Check health of all configured backends."""
        results = {}
        if self.config.endpoint:
            results["traces"] = await self._check_health(
                self.config.endpoint.replace("/v1/traces", "")
                if "/v1/traces" in self.config.endpoint
                else self.config.endpoint
            )
        if self.config.metrics_endpoint:
            results["metrics"] = await self._check_health(self.config.metrics_endpoint)
        return results

    def get_jaeger_search_url(self, trace_id: str, service: str = "") -> str:
        """Get Jaeger UI URL for a specific trace."""
        base = self._connectors["jaeger"].get("health_url", "http://localhost:16686")
        url = f"{base}/api/traces/{trace_id}"
        if service:
            url += f"?service={service}"
        return url

    def get_grafana_dashboard_url(self, dashboard_uid: str = "") -> str:
        """Get Grafana dashboard URL."""
        base = self._connectors["grafana"].get("url", "http://localhost:3000")
        if dashboard_uid:
            return f"{base}/d/{dashboard_uid}"
        return f"{base}/dashboards"

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _export_otlp_http(self, endpoint: str, data: dict) -> dict[str, Any]:
        """Export data via OTLP HTTP/JSON."""
        try:
            import urllib.request

            payload = json.dumps(data, default=str, ensure_ascii=False).encode("utf-8")
            headers = {"Content-Type": "application/json"}

            # Add API key if configured
            api_key = self.config.endpoint and ""
            for backend_config in self._connectors.values():
                if backend_config.get("api_key"):
                    headers["Authorization"] = f"Bearer {backend_config['api_key']}"
                    break

            req = urllib.request.Request(endpoint, data=payload, headers=headers, method="POST")

            loop = asyncio.get_event_loop()
            def _do():
                with urllib.request.urlopen(req, timeout=10) as resp:
                    return resp.status, resp.read().decode("utf-8", errors="replace")

            status, body = await loop.run_in_executor(None, _do)
            return {
                "status": "exported" if 200 <= status < 300 else "failed",
                "code": status,
                "endpoint": endpoint,
            }
        except Exception as exc:
            logger.debug("OTLP HTTP export to %s failed: %s", endpoint, exc)
            return {"status": "error", "error": str(exc), "endpoint": endpoint}

    @staticmethod
    async def _check_health(url: str) -> dict[str, Any]:
        """Check if a backend URL is reachable."""
        if not url:
            return {"status": "not_configured"}
        try:
            import urllib.request
            loop = asyncio.get_event_loop()
            def _do():
                req = urllib.request.Request(url, method="GET")
                with urllib.request.urlopen(req, timeout=5) as resp:
                    return resp.status
            status = await loop.run_in_executor(None, _do)
            return {"status": "healthy", "code": status}
        except Exception as exc:
            return {"status": "unhealthy", "error": str(exc)}

    @staticmethod
    def _merge_traces(traces: list[dict]) -> dict[str, Any]:
        """Merge multiple trace dicts into a single OTLP export payload."""
        all_spans = []
        for t in traces:
            if "resourceSpans" in t:
                for rs in t["resourceSpans"]:
                    for ss in rs.get("scopeSpans", []):
                        all_spans.extend(ss.get("spans", []))
            elif "spans" in t:
                all_spans.extend(t["spans"])

        return {
            "resourceSpans": [{
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": "entelechy-agent"}},
                    ]
                },
                "scopeSpans": [{
                    "scope": {"name": "entelechy.otel", "version": "1.0.0"},
                    "spans": all_spans,
                }],
            }]
        }


# ---------------------------------------------------------------------------
# Convenience functions
# ---------------------------------------------------------------------------

def get_otel_manager(config: OtelConfig | None = None) -> OtelManager:
    """Create or get the global OtelManager instance."""
    if config is None:
        config = OtelConfig()
    return OtelManager(config)


def get_backend_connector(config: OtelConfig | None = None) -> OtelBackendConnector:
    """Create a backend connector for real OTel backends."""
    if config is None:
        config = OtelConfig()
    return OtelBackendConnector(config)
