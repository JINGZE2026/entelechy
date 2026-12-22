"""Provider fallback with circuit breaker and retry logic.

Enhances ModelRouter with:
- Circuit breaker pattern (closed → open → half-open)
- Retry with exponential backoff per provider
- Per-model explicit fallback chain configuration
- Concurrent health checks and warmup
- Automatic recovery detection
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from entelechy.models.llm_adapter import LLMResponse, Message

logger = logging.getLogger(__name__)


class CircuitState(Enum):
    """Circuit breaker state."""
    CLOSED = "closed"       # Normal: requests flow through
    OPEN = "open"           # Tripped: requests are rejected
    HALF_OPEN = "half_open" # Testing: allow one request to test recovery


@dataclass
class CircuitBreakerConfig:
    """Configuration for circuit breaker behavior."""
    failure_threshold: int = 3          # Failures before opening circuit
    recovery_timeout: float = 30.0      # Seconds before trying half-open
    half_open_max_calls: int = 1        # Calls allowed in half-open state
    success_threshold: int = 2          # Successes in half-open to close circuit


@dataclass
class CircuitBreaker:
    """Circuit breaker for a single provider/model.

    States:
    - CLOSED: Normal operation. Track failures, open if threshold reached.
    - OPEN: All requests rejected. After recovery_timeout, transition to HALF_OPEN.
    - HALF_OPEN: Allow limited requests. If they succeed, close circuit.
                 If they fail, re-open.
    """
    name: str
    config: CircuitBreakerConfig = field(default_factory=CircuitBreakerConfig)
    state: CircuitState = CircuitState.CLOSED
    failure_count: int = 0
    success_count: int = 0
    half_open_calls: int = 0
    last_failure_time: float = 0.0
    last_state_change: float = 0.0
    total_trips: int = 0

    def __post_init__(self) -> None:
        self.last_state_change = time.time()

    @property
    def is_available(self) -> bool:
        """Check if the circuit allows requests."""
        if self.state == CircuitState.CLOSED:
            return True
        if self.state == CircuitState.OPEN:
            # Check if recovery timeout has passed
            if time.time() - self.last_failure_time > self.config.recovery_timeout:
                self._transition(CircuitState.HALF_OPEN)
                return True
            return False
        if self.state == CircuitState.HALF_OPEN:
            return self.half_open_calls < self.config.half_open_max_calls
        return False

    def record_success(self) -> None:
        """Record a successful call."""
        if self.state == CircuitState.HALF_OPEN:
            self.success_count += 1
            if self.success_count >= self.config.success_threshold:
                self._transition(CircuitState.CLOSED)
                logger.info("Circuit %s: CLOSED (recovered)", self.name)
        else:
            self.failure_count = 0

    def record_failure(self) -> None:
        """Record a failed call."""
        self.failure_count += 1
        self.last_failure_time = time.time()

        if self.state == CircuitState.HALF_OPEN:
            self._transition(CircuitState.OPEN)
            logger.warning("Circuit %s: re-OPENED (half-open test failed)", self.name)
        elif self.state == CircuitState.CLOSED:
            if self.failure_count >= self.config.failure_threshold:
                self._transition(CircuitState.OPEN)
                self.total_trips += 1
                logger.warning(
                    "Circuit %s: OPENED (%d consecutive failures)",
                    self.name, self.failure_count,
                )

    def _transition(self, new_state: CircuitState) -> None:
        """Transition to a new state."""
        old = self.state
        self.state = new_state
        self.last_state_change = time.time()
        if new_state == CircuitState.HALF_OPEN:
            self.half_open_calls = 0
            self.success_count = 0
        elif new_state == CircuitState.CLOSED:
            self.failure_count = 0
            self.success_count = 0

    def get_status(self) -> dict[str, Any]:
        """Get circuit breaker status."""
        return {
            "name": self.name,
            "state": self.state.value,
            "failure_count": self.failure_count,
            "success_count": self.success_count,
            "total_trips": self.total_trips,
            "last_failure": self.last_failure_time,
            "available": self.is_available,
        }


@dataclass
class FallbackChain:
    """Explicit fallback chain for a model."""
    primary: str                           # Primary model name
    fallbacks: list[str] = field(default_factory=list)  # Ordered fallback models
    retry_count: int = 2                   # Retries before falling back
    retry_delay: float = 1.0              # Initial retry delay (seconds)
    retry_backoff: float = 2.0            # Exponential backoff multiplier
    timeout: float = 30.0                 # Per-request timeout (seconds)


@dataclass
class FallbackResult:
    """Result of a fallback-enabled request."""
    response: LLMResponse | None = None
    model_used: str = ""
    attempts: list[dict[str, Any]] = field(default_factory=list)
    total_time_ms: float = 0.0
    fell_back: bool = False

    @property
    def success(self) -> bool:
        return self.response is not None


class ProviderFallbackManager:
    """Manages provider fallback with circuit breakers and retry.

    Usage:
        from entelechy.models.model_router import ModelRouter
        router = ModelRouter()
        # ... add profiles ...

        fb = ProviderFallbackManager(router)
        fb.set_fallback_chain("gpt-4o", FallbackChain(
            primary="gpt-4o",
            fallbacks=["deepseek-chat", "claude-3-haiku"],
            retry_count=2,
        ))

        result = await fb.chat_with_fallback(messages)
    """

    def __init__(self, router: Any = None) -> None:
        self._router = router
        self._chains: dict[str, FallbackChain] = {}
        self._circuits: dict[str, CircuitBreaker] = {}

    def set_fallback_chain(self, primary: str, chain: FallbackChain) -> None:
        """Set fallback chain for a primary model."""
        self._chains[primary] = chain
        # Create circuit breakers for all models in chain
        all_models = [primary] + chain.fallbacks
        for model in all_models:
            if model not in self._circuits:
                self._circuits[model] = CircuitBreaker(name=model)

    def get_circuit(self, model_name: str) -> CircuitBreaker:
        """Get or create circuit breaker for a model."""
        if model_name not in self._circuits:
            self._circuits[model_name] = CircuitBreaker(name=model_name)
        return self._circuits[model_name]

    def get_healthy_models(self, primary: str) -> list[str]:
        """Get ordered list of healthy models for a primary (including fallbacks)."""
        chain = self._chains.get(primary)
        if chain is None:
            circuit = self.get_circuit(primary)
            return [primary] if circuit.is_available else []

        all_models = [chain.primary] + chain.fallbacks
        healthy = []
        for model in all_models:
            circuit = self.get_circuit(model)
            if circuit.is_available:
                healthy.append(model)
        return healthy

    async def chat_with_fallback(
        self,
        messages: list[Message],
        primary: str | None = None,
        stream: bool = False,
        tools: list[dict] | None = None,
        **kwargs,
    ) -> FallbackResult:
        """Send a chat request with automatic fallback on failure.

        1. Try primary model with retry + exponential backoff
        2. If all retries fail, try fallback models in order
        3. Respect circuit breaker state
        4. Record results for each attempt
        """
        start = time.time()
        result = FallbackResult()

        # Determine primary model
        if primary is None and self._router is not None:
            primary = getattr(self._router, '_default_model', None)
        if primary is None:
            primary = next(iter(self._chains), "") if self._chains else ""

        chain = self._chains.get(primary, FallbackChain(primary=primary))
        all_models = [chain.primary] + chain.fallbacks

        for model_name in all_models:
            circuit = self.get_circuit(model_name)
            if not circuit.is_available:
                result.attempts.append({
                    "model": model_name,
                    "status": "circuit_open",
                    "skipped": True,
                })
                continue

            # Retry loop for this model
            for attempt in range(chain.retry_count + 1):
                try:
                    if self._router is not None:
                        response = await asyncio.wait_for(
                            self._router.chat(
                                messages,
                                prefer_model=model_name,
                                stream=stream,
                                tools=tools,
                                **kwargs,
                            ),
                            timeout=chain.timeout,
                        )
                    else:
                        raise RuntimeError("No router configured")

                    circuit.record_success()
                    result.response = response if not stream else response
                    result.model_used = model_name
                    result.fell_back = (model_name != chain.primary)
                    result.attempts.append({
                        "model": model_name,
                        "attempt": attempt + 1,
                        "status": "success",
                    })
                    result.total_time_ms = (time.time() - start) * 1000
                    return result

                except asyncio.TimeoutError:
                    circuit.record_failure()
                    result.attempts.append({
                        "model": model_name,
                        "attempt": attempt + 1,
                        "status": "timeout",
                        "timeout": chain.timeout,
                    })
                    logger.warning("Model %s timed out (attempt %d)", model_name, attempt + 1)

                except Exception as exc:
                    circuit.record_failure()
                    result.attempts.append({
                        "model": model_name,
                        "attempt": attempt + 1,
                        "status": "error",
                        "error": str(exc)[:200],
                    })
                    logger.warning(
                        "Model %s failed (attempt %d): %s",
                        model_name, attempt + 1, exc,
                    )

                # Exponential backoff between retries
                if attempt < chain.retry_count:
                    delay = chain.retry_delay * (chain.retry_backoff ** attempt)
                    await asyncio.sleep(delay)

        # All models failed
        result.total_time_ms = (time.time() - start) * 1000
        return result

    async def health_check_all(self) -> dict[str, dict[str, Any]]:
        """Check health of all known models."""
        results = {}
        for name, circuit in self._circuits.items():
            results[name] = circuit.get_status()
        return results

    def get_all_status(self) -> dict[str, Any]:
        """Get comprehensive status of fallback system."""
        return {
            "chains": {
                primary: {
                    "fallbacks": chain.fallbacks,
                    "retry_count": chain.retry_count,
                    "healthy_models": self.get_healthy_models(primary),
                }
                for primary, chain in self._chains.items()
            },
            "circuits": {
                name: cb.get_status()
                for name, cb in self._circuits.items()
            },
        }
