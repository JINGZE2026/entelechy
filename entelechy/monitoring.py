"""L6 Engineering: Monitoring and Observability Module.

Provides structured logging, metrics collection, and health checks.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict

import structlog
from prometheus_client import Counter, Histogram, Gauge, generate_latest

# --- Structured Logging ---

def configure_logging(
    level: str = "INFO",
    json_format: bool = True,
    include_timestamp: bool = True,
) -> None:
    """Configure structured logging with structlog.
    
    Args:
        level: Logging level (DEBUG, INFO, WARNING, ERROR).
        json_format: If True, output JSON logs (for production).
        include_timestamp: If True, include timestamp in logs.
    """
    if json_format:
        structlog.configure(
            processors=[
                structlog.contextvars.merge_contextvars,
                structlog.processors.add_log_level,
                structlog.processors.TimeStamper(fmt="iso") if include_timestamp else None,
                structlog.dev.ConsoleRenderer() if level == "DEBUG" else structlog.processors.JSONRenderer(),
            ],
            wrapper_class=structlog.make_filtering_bound_logger(
                getattr(logging, level)
            ),
            logger_factory=structlog.PrintLoggerFactory(),
            cache_logger_on_first_use=True,
        )
    else:
        # Fallback to standard logging
        logging.basicConfig(
            level=getattr(logging, level),
            format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        )


# --- Metrics Collection ---

class MetricType(Enum):
    COUNTER = "counter"
    HISTOGRAM = "histogram"
    GAUGE = "gauge"


@dataclass
class MetricConfig:
    """Configuration for a metric."""
    name: str
    description: str
    metric_type: MetricType
    labels: list[str] = field(default_factory=list)
    buckets: list[float] = field(default_factory=lambda: [0.1, 0.5, 1.0, 2.5, 5.0, 10.0])


class MetricsCollector:
    """Collects and exposes Prometheus metrics.
    
    Usage:
        metrics = MetricsCollector()
        metrics.inc("requests_total", labels={"method": "GET"})
        
        @metrics.time("request_duration_seconds")
        def handle_request():
            ...
    """
    
    def __init__(self) -> None:
        self._counters: Dict[str, Counter] = {}
        self._histograms: Dict[str, Histogram] = {}
        self._gauges: Dict[str, Gauge] = {}
        
        # Initialize core metrics
        self._init_core_metrics()
    
    def _init_core_metrics(self) -> None:
        """Initialize core metrics for the agent."""
        # Request metrics
        self.register_counter(
            "entelechy_requests_total",
            "Total number of requests",
            ["method", "endpoint", "status"]
        )
        
        # LLM metrics
        self.register_counter(
            "entelechy_llm_calls_total",
            "Total number of LLM API calls",
            ["provider", "model", "status"]
        )
        self.register_histogram(
            "entelechy_llm_duration_seconds",
            "LLM API call duration",
            ["provider", "model"],
            buckets=[0.5, 1.0, 2.0, 5.0, 10.0, 30.0, 60.0]
        )
        
        # Tool metrics
        self.register_counter(
            "entelechy_tool_calls_total",
            "Total number of tool calls",
            ["tool_name", "status"]
        )
        self.register_histogram(
            "entelechy_tool_duration_seconds",
            "Tool execution duration",
            ["tool_name"],
            buckets=[0.1, 0.5, 1.0, 5.0, 10.0, 30.0]
        )
        
        # Memory metrics
        self.register_counter(
            "entelechy_memory_queries_total",
            "Total number of memory queries",
            ["memory_type", "operation"]
        )
        
        # Evolution metrics
        self.register_counter(
            "entelechy_evolution_runs_total",
            "Total number of evolution runs",
            ["engine", "status"]
        )
        
        # Error metrics
        self.register_counter(
            "entelechy_errors_total",
            "Total number of errors",
            ["module", "error_type"]
        )
    
    def register_counter(self, name: str, description: str, labels: list[str]) -> Counter:
        """Register a new counter metric."""
        if name not in self._counters:
            self._counters[name] = Counter(name, description, labels)
        return self._counters[name]
    
    def register_histogram(
        self, name: str, description: str, labels: list[str], buckets: list[float]
    ) -> Histogram:
        """Register a new histogram metric."""
        if name not in self._histograms:
            self._histograms[name] = Histogram(name, description, labels, buckets=buckets)
        return self._histograms[name]
    
    def register_gauge(self, name: str, description: str, labels: list[str]) -> Gauge:
        """Register a new gauge metric."""
        if name not in self._gauges:
            self._gauges[name] = Gauge(name, description, labels)
        return self._gauges[name]
    
    def inc(self, name: str, value: float = 1.0, labels: Dict[str, str] = {}) -> None:
        """Increment a counter metric."""
        if name in self._counters:
            self._counters[name].labels(**labels).inc(value)
    
    def observe(self, name: str, value: float, labels: Dict[str, str] = {}) -> None:
        """Observe a value for a histogram metric."""
        if name in self._histograms:
            self._histograms[name].labels(**labels).observe(value)
    
    def set(self, name: str, value: float, labels: Dict[str, str] = {}) -> None:
        """Set a gauge metric value."""
        if name in self._gauges:
            self._gauges[name].labels(**labels).set(value)
    
    def time(self, name: str, labels: Dict[str, str] = {}) -> Callable:
        """Decorator to time a function and record to a histogram."""
        def decorator(func: Callable) -> Callable:
            def wrapper(*args, **kwargs) -> Any:
                start = time.time()
                try:
                    result = func(*args, **kwargs)
                    self.observe(name, time.time() - start, labels)
                    return result
                except Exception as e:
                    self.inc("entelechy_errors_total", labels={"module": func.__module__, "error_type": type(e).__name__})
                    raise
            return wrapper
        return decorator
    
    def generate_metrics(self) -> bytes:
        """Generate Prometheus metrics output."""
        return generate_latest()


# --- Health Checks ---

class HealthStatus(Enum):
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"


@dataclass
class HealthCheck:
    """Result of a health check."""
    status: HealthStatus
    message: str
    details: Dict[str, Any] = field(default_factory=dict)


class HealthChecker:
    """Performs health checks on system components.
    
    Usage:
        checker = HealthChecker()
        checker.register_check("database", check_database)
        result = checker.check_all()
    """
    
    def __init__(self) -> None:
        self._checks: Dict[str, Callable[[], HealthCheck]] = {}
    
    def register_check(self, name: str, check_func: Callable[[], HealthCheck]) -> None:
        """Register a health check function."""
        self._checks[name] = check_func
    
    def check_all(self) -> Dict[str, HealthCheck]:
        """Run all registered health checks."""
        results = {}
        for name, check_func in self._checks.items():
            try:
                results[name] = check_func()
            except Exception as e:
                results[name] = HealthCheck(
                    status=HealthStatus.UNHEALTHY,
                    message=f"Health check failed: {e}",
                )
        return results
    
    def is_healthy(self) -> bool:
        """Check if all components are healthy."""
        results = self.check_all()
        return all(r.status == HealthStatus.HEALTHY for r in results.values())


# --- Global Instances ---

# Global metrics collector
metrics = MetricsCollector()

# Global health checker
health_checker = HealthChecker()


def get_metrics() -> bytes:
    """Get Prometheus metrics output."""
    return metrics.generate_metrics()


def check_health() -> Dict[str, Any]:
    """Perform health check and return results."""
    results = health_checker.check_all()
    return {
        "status": "healthy" if all(r.status == HealthStatus.HEALTHY for r in results.values()) else "unhealthy",
        "checks": {
            name: {
                "status": r.status.value,
                "message": r.message,
                "details": r.details,
            }
            for name, r in results.items()
        },
    }
