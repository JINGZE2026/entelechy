"""Multi-model router with intelligent routing, fallback chains, and cost control.

Supports:
- Multiple provider configurations simultaneously
- Task-type based routing (reasoning, chat, code, vision)
- Fallback chains (primary -> secondary -> tertiary)
- Cost-aware routing (cheapest model that can handle the task)
- Context-window aware routing (auto-pick model with enough capacity)
- Per-request model override
- Streaming support
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Literal

from .llm_adapter import LLMAdapter, LLMResponse, Message, create_adapter, ToolCall

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Routing types
# ---------------------------------------------------------------------------

class TaskType(str, Enum):
    """Task type for routing decisions."""
    CHAT = "chat"           # General conversation
    REASONING = "reasoning" # Deep thinking / math / logic
    CODE = "code"           # Code generation / debugging
    VISION = "vision"       # Image understanding
    EMBEDDING = "embedding" # Embedding generation
    JUDGE = "judge"         # LLM-as-judge evaluation


@dataclass
class ModelProfile:
    """Profile for a specific model configuration."""
    name: str                          # Friendly name (e.g. "deepseek-chat")
    provider: str                      # Provider key (e.g. "deepseek")
    adapter: LLMAdapter                # Configured adapter instance
    context_window: int = 8_192        # Max context tokens
    cost_per_1k_input: float = 0.0     # USD per 1K input tokens
    cost_per_1k_output: float = 0.0    # USD per 1K output tokens
    supports_vision: bool = False      # Can handle image inputs
    supports_tools: bool = True        # Supports function calling
    supports_streaming: bool = True    # Supports streaming
    reasoning_model: bool = False      # Is a reasoning/thinking model
    priority: int = 0                  # Higher = preferred (default 0)
    tags: list[str] = field(default_factory=list)  # Custom tags


@dataclass
class RoutingDecision:
    """Result of a routing decision."""
    profile: ModelProfile
    task_type: TaskType
    reason: str  # Why this model was chosen
    fallback_chain: list[str] = field(default_factory=list)  # Remaining fallback model names


@dataclass
class UsageRecord:
    """Track token usage and cost per model."""
    model_name: str
    input_tokens: int = 0
    output_tokens: int = 0
    total_cost_usd: float = 0.0
    request_count: int = 0
    failure_count: int = 0
    last_failure_time: float = 0.0


# ---------------------------------------------------------------------------
# Model Router
# ---------------------------------------------------------------------------

class ModelRouter:
    """Intelligent multi-model router.

    Usage:
        router = ModelRouter()
        router.add_profile(ModelProfile(
            name="deepseek-chat",
            provider="deepseek",
            adapter=create_adapter(config1),   # selects the right backend
            ...
        ))
        router.add_profile(ModelProfile(
            name="claude-opus-5",
            provider="anthropic",
            adapter=create_adapter(config2),   # -> AnthropicAdapter (native /v1/messages)
            ...
        ))

        # Route and call
        response = await router.chat(messages, task_type=TaskType.CODE)

        # Or just get the routing decision
        decision = router.route(messages, task_type=TaskType.REASONING)
    """

    # Cool-down period after a model failure (seconds)
    FAILURE_COOLDOWN = 60.0
    # Max consecutive failures before disabling a model
    MAX_CONSECUTIVE_FAILURES = 5

    def __init__(self) -> None:
        self._profiles: dict[str, ModelProfile] = {}
        self._task_routing: dict[TaskType, list[str]] = {
            task: [] for task in TaskType
        }
        self._usage: dict[str, UsageRecord] = {}
        self._default_model: str | None = None

    # -- Profile management --

    def add_profile(self, profile: ModelProfile) -> None:
        """Register a model profile."""
        self._profiles[profile.name] = profile
        self._usage[profile.name] = UsageRecord(model_name=profile.name)
        if self._default_model is None:
            self._default_model = profile.name
        logger.info(
            "Registered model profile: %s (provider=%s, ctx=%d, vision=%s, reasoning=%s)",
            profile.name, profile.provider, profile.context_window,
            profile.supports_vision, profile.reasoning_model,
        )

    def remove_profile(self, name: str) -> None:
        """Remove a model profile."""
        self._profiles.pop(name, None)
        self._usage.pop(name, None)
        for task in TaskType:
            if name in self._task_routing[task]:
                self._task_routing[task].remove(name)
        if self._default_model == name:
            self._default_model = next(iter(self._profiles), None)

    def set_task_routing(self, task_type: TaskType, model_names: list[str]) -> None:
        """Set preferred models for a task type (ordered by priority)."""
        valid = [n for n in model_names if n in self._profiles]
        self._task_routing[task_type] = valid
        logger.info("Task routing for %s: %s", task_type.value, valid)

    def set_default(self, model_name: str) -> None:
        """Set the default model."""
        if model_name in self._profiles:
            self._default_model = model_name
        else:
            logger.warning("Cannot set default to unknown model: %s", model_name)

    @property
    def available_models(self) -> list[str]:
        """List available model names."""
        return list(self._profiles.keys())

    # -- Routing logic --

    def route(
        self,
        messages: list[Message],
        task_type: TaskType = TaskType.CHAT,
        prefer_model: str | None = None,
        require_vision: bool = False,
        require_tools: bool = False,
        min_context: int | None = None,
        prefer_cheap: bool = False,
    ) -> RoutingDecision | None:
        """Decide which model to use for a request.

        Priority:
        1. Explicit prefer_model (if available and healthy)
        2. Task-type specific routing list
        3. Reasoning task -> reasoning models
        4. Vision required -> vision-capable models
        5. Cost-aware (prefer_cheap) or priority-based
        6. Default model
        """
        candidates = list(self._profiles.values())

        # Filter by health
        candidates = [p for p in candidates if self._is_healthy(p.name)]

        # Filter by requirements
        if require_vision:
            candidates = [p for p in candidates if p.supports_vision]
        if require_tools:
            candidates = [p for p in candidates if p.supports_tools]
        if min_context:
            candidates = [p for p in candidates if p.context_window >= min_context]

        if not candidates:
            logger.warning("No healthy models match requirements")
            return None

        # 1. Explicit preference
        if prefer_model and prefer_model in {p.name for p in candidates}:
            chosen = next(p for p in candidates if p.name == prefer_model)
            return RoutingDecision(
                profile=chosen,
                task_type=task_type,
                reason=f"explicit preference: {prefer_model}",
                fallback_chain=[p.name for p in candidates if p.name != prefer_model],
            )

        # 2. Task-type routing
        task_models = self._task_routing.get(task_type, [])
        for tm in task_models:
            if tm in {p.name for p in candidates}:
                chosen = next(p for p in candidates if p.name == tm)
                others = [p.name for p in candidates if p.name != tm]
                return RoutingDecision(
                    profile=chosen,
                    task_type=task_type,
                    reason=f"task routing: {task_type.value} -> {tm}",
                    fallback_chain=others,
                )

        # 3. Reasoning task preference
        if task_type == TaskType.REASONING:
            reasoning = [p for p in candidates if p.reasoning_model]
            if reasoning:
                chosen = max(reasoning, key=lambda p: p.priority)
                others = [p.name for p in candidates if p.name != chosen.name]
                return RoutingDecision(
                    profile=chosen,
                    task_type=task_type,
                    reason=f"reasoning model: {chosen.name}",
                    fallback_chain=others,
                )

        # 4. Vision requirement
        if require_vision:
            vision = [p for p in candidates if p.supports_vision]
            if vision:
                chosen = max(vision, key=lambda p: p.priority)
                others = [p.name for p in candidates if p.name != chosen.name]
                return RoutingDecision(
                    profile=chosen,
                    task_type=task_type,
                    reason=f"vision model: {chosen.name}",
                    fallback_chain=others,
                )

        # 5. Cost-aware or priority
        if prefer_cheap:
            chosen = min(candidates, key=lambda p: p.cost_per_1k_input)
            reason = f"cheapest model: {chosen.name} (${chosen.cost_per_1k_input}/1k)"
        else:
            chosen = max(candidates, key=lambda p: p.priority)
            reason = f"highest priority: {chosen.name} (pri={chosen.priority})"

        others = [p.name for p in candidates if p.name != chosen.name]
        return RoutingDecision(
            profile=chosen,
            task_type=task_type,
            reason=reason,
            fallback_chain=others,
        )

    # -- Chat with routing + fallback --

    async def chat(
        self,
        messages: list[Message],
        task_type: TaskType = TaskType.CHAT,
        stream: bool = False,
        tools: list[dict] | None = None,
        prefer_model: str | None = None,
        require_vision: bool = False,
        require_tools: bool = False,
        min_context: int | None = None,
        prefer_cheap: bool = False,
        max_fallbacks: int = 3,
        **overrides,
    ) -> LLMResponse | AsyncIterator[str]:
        """Route and send a chat request with automatic fallback on failure."""
        decision = self.route(
            messages, task_type, prefer_model,
            require_vision, require_tools, min_context, prefer_cheap,
        )
        if decision is None:
            raise RuntimeError("No available model for this request")

        # Try primary model
        primary_name = decision.profile.name
        try:
            result = await self._call_adapter(
                decision.profile, messages, stream, tools, **overrides,
            )
            self._record_success(primary_name, result if not stream else None)
            return result
        except Exception as exc:
            logger.warning("Primary model %s failed: %s", primary_name, exc)
            self._record_failure(primary_name)

        # Try fallbacks
        tried = {primary_name}
        for fb_name in decision.fallback_chain[:max_fallbacks]:
            if fb_name in tried:
                continue
            tried.add(fb_name)
            fb_profile = self._profiles.get(fb_name)
            if fb_profile is None or not self._is_healthy(fb_name):
                continue
            try:
                logger.info("Falling back to %s", fb_name)
                result = await self._call_adapter(
                    fb_profile, messages, stream, tools, **overrides,
                )
                self._record_success(fb_name, result if not stream else None)
                return result
            except Exception as exc:
                logger.warning("Fallback model %s failed: %s", fb_name, exc)
                self._record_failure(fb_name)

        raise RuntimeError(f"All models failed: tried {tried}")

    async def _call_adapter(
        self,
        profile: ModelProfile,
        messages: list[Message],
        stream: bool,
        tools: list[dict] | None,
        **overrides,
    ) -> LLMResponse | AsyncIterator[str]:
        """Call a specific adapter."""
        if stream and not profile.supports_streaming:
            stream = False
        if tools and not profile.supports_tools:
            tools = None
        return await profile.adapter.chat(
            messages, stream=stream, tools=tools, **overrides,
        )

    # -- Health & usage tracking --

    def _is_healthy(self, model_name: str) -> bool:
        """Check if a model is healthy (not in cooldown after failures)."""
        usage = self._usage.get(model_name)
        if usage is None:
            return True
        if usage.failure_count >= self.MAX_CONSECUTIVE_FAILURES:
            # Check if cooldown has passed
            if time.time() - usage.last_failure_time > self.FAILURE_COOLDOWN:
                usage.failure_count = 0  # Reset after cooldown
                return True
            return False
        return True

    def _record_success(
        self,
        model_name: str,
        response: LLMResponse | None,
    ) -> None:
        """Record a successful request."""
        usage = self._usage.get(model_name)
        if usage is None:
            return
        usage.request_count += 1
        usage.failure_count = 0  # Reset on success
        if response and isinstance(response, LLMResponse):
            if response.usage:
                inp = response.usage.get("prompt_tokens", 0)
                out = response.usage.get("completion_tokens", 0)
                usage.input_tokens += inp
                usage.output_tokens += out
                profile = self._profiles.get(model_name)
                if profile:
                    cost = (inp / 1000 * profile.cost_per_1k_input +
                            out / 1000 * profile.cost_per_1k_output)
                    usage.total_cost_usd += cost

    def _record_failure(self, model_name: str) -> None:
        """Record a failed request."""
        usage = self._usage.get(model_name)
        if usage is None:
            return
        usage.failure_count += 1
        usage.last_failure_time = time.time()

    def get_usage_summary(self) -> dict[str, dict]:
        """Get usage summary for all models."""
        result = {}
        for name, usage in self._usage.items():
            result[name] = {
                "requests": usage.request_count,
                "failures": usage.failure_count,
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "cost_usd": round(usage.total_cost_usd, 6),
                "healthy": self._is_healthy(name),
            }
        return result

    # -- Bulk close --

    async def close_all(self) -> None:
        """Close all adapter connections."""
        for profile in self._profiles.values():
            try:
                await profile.adapter.close()
            except Exception:
                pass
