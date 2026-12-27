"""Plugin-based tool registry with dynamic registration and guardrails."""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from entelechy.tools.profiles import (
    RETIRED_TOOLS,
    estimate_schema_tokens,
    filter_by_profile,
    profiles_for,
    resolve_tool_metadata,
)

logger = logging.getLogger(__name__)

ToolHandler = Callable[..., Awaitable[Any]]


@dataclass
class ToolSpec:
    """Specification for a registered tool."""

    name: str
    description: str
    parameters: dict[str, Any]  # JSON Schema object
    handler: ToolHandler
    requires_confirm: bool = False
    category: str = "general"
    source: str = "builtin"
    examples: list[dict] = field(default_factory=list)
    # W03 execution metadata
    read_only: bool = False
    side_effect_scope: str = "unknown"
    retry_policy: str = "manual"
    idempotency_support: bool = False
    sandbox_requirement: str = "none"
    tool_version: str = "1"
    profiles: list[str] = field(default_factory=list)
    metadata_complete: bool = False
    # Optional per-tool wall-clock budget (seconds).  Falls back to the
    # registry-wide ``tools.default_timeout`` when unset.  Long-running
    # flagship tools (deep_research) must declare their own budget instead of
    # being cut off by the 60s default.
    timeout: float | None = None
    # C2: per-tool token budget for the result replayed to the model.
    # None falls back to the run policy's ``result_token_budget``.
    result_token_budget: int | None = None
    # Phase 1 tool contract: canonical output shape, explicit path fields,
    # cooperative cancellation and opt-in concurrency safety.
    output_schema: dict[str, Any] | None = None
    path_fields: tuple[str, ...] = ()
    cancelable: bool = False
    is_concurrency_safe: Callable[[dict[str, Any]], bool] | None = None

    def to_openai_function(self) -> dict:
        """Convert to OpenAI function-calling format."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class ScopedToolRegistry:
    """Read-only registry view restricted to a set of tool names."""

    def __init__(self, base: "ToolRegistry", allowed: Any = None) -> None:
        self._base = base
        self._allowed = (
            {str(name) for name in allowed if str(name).strip()}
            if allowed is not None else None
        )

    def _visible(self, spec: Any) -> bool:
        return self._allowed is None or str(getattr(spec, "name", "")) in self._allowed

    def get(self, name: str) -> ToolSpec:
        if self._allowed is not None and str(name) not in self._allowed:
            raise KeyError(f"Tool '{name}' is outside this agent's scope")
        return self._base.get(name)

    def list_tools(
        self, category: str | None = None, profile: str | None = None
    ) -> list[ToolSpec]:
        return [
            spec for spec in self._base.list_tools(category=category, profile=profile)
            if self._visible(spec)
        ]

    def to_openai_functions(self, profile: str | None = None) -> list[dict]:
        return [spec.to_openai_function() for spec in self.list_tools(profile=profile)]

    def profile_stats(self, profile: str = "core") -> dict[str, Any]:
        tools = self.list_tools(profile=profile)
        return {
            "profile": profile,
            "count": len(tools),
            "schema_tokens": estimate_schema_tokens([t.to_openai_function() for t in tools]),
            "tool_names": sorted(t.name for t in tools),
        }

    async def execute(self, name: str, arguments: dict[str, Any], context: dict[str, Any] | None = None, user_confirmed: bool = False) -> dict[str, Any]:
        if self._allowed is not None and str(name) not in self._allowed:
            return {"success": False, "result": None, "error": f"Tool '{name}' is outside this agent's scope"}
        return await self._base.execute(
            name, arguments, context=context, user_confirmed=user_confirmed
        )

    def __getattr__(self, item: str) -> Any:
        return getattr(self._base, item)


class ToolRegistry:
    """Central registry for all tools available to the agent."""

    def __init__(self, tool_config) -> None:
        self._tools: dict[str, ToolSpec] = {}
        self._config = tool_config

    def register(
        self,
        name: str,
        description: str,
        parameters: dict[str, Any] | None = None,
        requires_confirm: bool | None = None,
        category: str = "general",
        source: str = "builtin",
        examples: list[dict] | None = None,
        *,
        read_only: bool | None = None,
        side_effect_scope: str | None = None,
        retry_policy: str | None = None,
        idempotency_support: bool | None = None,
        sandbox_requirement: str | None = None,
        tool_version: str = "1",
        profiles: list[str] | None = None,
        timeout: float | None = None,
        output_schema: dict[str, Any] | None = None,
        path_fields: tuple[str, ...] | None = None,
        cancelable: bool = False,
        is_concurrency_safe: Callable[[dict[str, Any]], bool] | None = None,
    ) -> Callable[[ToolHandler], ToolHandler]:
        """Decorator to register a tool handler.

        Metadata fields default to the deterministic W03 classification in
        ``entelechy.tools.profiles``; callers may override any field explicitly.
        """
        if name in RETIRED_TOOLS:
            # P0 工具收敛：已下线的内置工具不再暴露给模型；实现仍在
            # entelechy/tools/ 中可直接 import 调用。
            logger.debug("Retired built-in tool skipped: %s", name)

            def _skip(handler: ToolHandler) -> ToolHandler:
                return handler

            return _skip

        def decorator(handler: ToolHandler) -> ToolHandler:
            confirm = (
                requires_confirm
                if requires_confirm is not None
                else (name in self._config.require_confirm_for)
            )
            # Built-ins are registered through register_builtin_tools(); any
            # other registration is a runtime/custom tool and defaults to the
            # compact core profile instead of the admin-only fallback.
            is_builtin = bool(getattr(self, "_registering_builtins", False)) and source == "builtin"
            meta_source = "builtin" if is_builtin else ("custom" if source == "builtin" else source)
            meta = resolve_tool_metadata(name, category, bool(confirm), meta_source)
            spec = ToolSpec(
                name=name,
                description=description,
                parameters=parameters or {"type": "object", "properties": {}},
                handler=handler,
                requires_confirm=confirm,
                category=category,
                source=source,
                examples=examples or [],
                read_only=meta["read_only"] if read_only is None else read_only,
                side_effect_scope=meta["side_effect_scope"] if side_effect_scope is None else side_effect_scope,
                retry_policy=meta["retry_policy"] if retry_policy is None else retry_policy,
                idempotency_support=meta["idempotency_support"] if idempotency_support is None else idempotency_support,
                sandbox_requirement=meta["sandbox_requirement"] if sandbox_requirement is None else sandbox_requirement,
                tool_version=tool_version,
                profiles=list(profiles) if profiles is not None else list(meta["profiles"]),
                metadata_complete=bool(meta["metadata_complete"]) if side_effect_scope is None else True,
                timeout=float(timeout) if timeout else None,
                output_schema=output_schema,
                path_fields=tuple(path_fields or ()),
                cancelable=bool(cancelable),
                is_concurrency_safe=is_concurrency_safe,
            )
            self._tools[name] = spec
            logger.debug("Registered tool: %s", name)
            return handler

        return decorator

    def register_spec(self, spec: ToolSpec) -> None:
        """Register a pre-built ToolSpec, filling missing W03 metadata."""
        if spec.side_effect_scope == "unknown":
            meta = resolve_tool_metadata(spec.name, spec.category, spec.requires_confirm, spec.source)
            spec.read_only = meta["read_only"]
            spec.side_effect_scope = meta["side_effect_scope"]
            spec.retry_policy = meta["retry_policy"]
            spec.idempotency_support = meta["idempotency_support"]
            spec.sandbox_requirement = meta["sandbox_requirement"]
            spec.profiles = list(meta["profiles"])
            spec.metadata_complete = bool(meta["metadata_complete"])
        elif not spec.profiles:
            spec.profiles = profiles_for(spec.name, spec.category, spec.source)
        self._tools[spec.name] = spec

    def unregister(self, name: str) -> bool:
        """Remove a dynamically registered tool and report whether it existed."""
        return self._tools.pop(name, None) is not None

    def register_skill(self, skill_name: str, skill_content: str) -> None:
        """Register an evolution-extracted skill as a pseudo-tool in the registry.

        The skill becomes callable as a tool with name ``skill_<name>``.
        Its description is derived from the first line of the skill content.
        """
        tool_name = f"skill_{skill_name}"
        # Extract a short description from the skill markdown
        desc_lines = [l.strip() for l in skill_content.split("\n") if l.strip() and not l.startswith("#")]
        description = desc_lines[0][:200] if desc_lines else f"Auto-extracted skill: {skill_name}"
        spec = ToolSpec(
            name=tool_name,
            description=description,
            parameters={"type": "object", "properties": {"query": {"type": "string", "description": "Input for the skill"}}},
            handler=None,  # Skills are resolved by skill_manager, not direct handler
            requires_confirm=False,
            category="evolved_skill",
            source="evolved_skill",
            examples=[],
        )
        self._tools[tool_name] = spec
        logger.debug("Registered evolved skill as tool: %s", tool_name)

    def get(self, name: str) -> ToolSpec:
        if name not in self._tools:
            raise KeyError(f"Tool '{name}' not found in registry")
        return self._tools[name]

    def scoped(self, allowed: Any = None) -> ScopedToolRegistry:
        """Return a filtered view for one agent/sub-agent."""
        return ScopedToolRegistry(self, allowed)

    def list_tools(self, category: str | None = None, profile: str | None = None) -> list[ToolSpec]:
        tools = list(self._tools.values())
        if category:
            tools = [t for t in tools if t.category == category]
        if profile:
            tools = filter_by_profile(tools, profile)
        return tools

    def catalog_summary(self) -> dict[str, Any]:
        """Return stable counts for the client capability catalog."""
        by_source: dict[str, int] = {}
        by_category: dict[str, int] = {}
        by_profile: dict[str, int] = {}
        for spec in self._tools.values():
            by_source[spec.source] = by_source.get(spec.source, 0) + 1
            by_category[spec.category] = by_category.get(spec.category, 0) + 1
            for profile in spec.profiles or ["core"]:
                by_profile[profile] = by_profile.get(profile, 0) + 1
        return {
            "count": len(self._tools),
            "by_source": dict(sorted(by_source.items())),
            "by_category": dict(sorted(by_category.items())),
            "by_profile": dict(sorted(by_profile.items())),
            "metadata_incomplete": sorted(
                s.name for s in self._tools.values() if not s.metadata_complete
            ),
        }

    def profile_stats(self, profile: str = "core") -> dict[str, Any]:
        """Count and estimated schema tokens for one profile."""
        tools = filter_by_profile(list(self._tools.values()), profile)
        schemas = [t.to_openai_function() for t in tools]
        return {
            "profile": profile,
            "count": len(tools),
            "schema_tokens": estimate_schema_tokens(schemas),
            "tool_names": sorted(t.name for t in tools),
        }

    def all_profile_stats(self) -> dict[str, dict[str, Any]]:
        return {
            name: self.profile_stats(name)
            for name in ("core", "office", "coding", "web", "computer", "experimental", "admin")
        }

    def to_openai_functions(self, profile: str | None = None) -> list[dict]:
        """Export tools in OpenAI function format (optionally profile-filtered)."""
        return [t.to_openai_function() for t in filter_by_profile(list(self._tools.values()), profile)]

    async def execute(
        self,
        name: str,
        arguments: dict[str, Any],
        context: dict[str, Any] | None = None,
        user_confirmed: bool = False,
    ) -> dict[str, Any]:
        """Execute a tool with guardrails.

        Args:
            name: Tool name.
            arguments: Parsed arguments dict.
            context: Optional execution context.
            user_confirmed: Whether user has explicitly confirmed.

        Returns:
            Dict with keys: success (bool), result (Any), error (str|None).
        """
        spec = self.get(name)

        # Confirmation guardrail
        if spec.requires_confirm and not user_confirmed:
            return {
                "success": False,
                "result": None,
                "error": f"Tool '{name}' requires user confirmation. Set user_confirmed=True after user approves.",
                "requires_confirmation": True,
            }

        try:
            # Inject timeout for async handlers.  A tool may declare its own
            # wall-clock budget (long-running research / analysis flows);
            # everything else falls back to the registry default.
            timeout = float(getattr(spec, "timeout", None) or self._config.default_timeout)
            if asyncio.iscoroutinefunction(spec.handler):
                result = await asyncio.wait_for(
                    spec.handler(**arguments, context=context),
                    timeout=timeout,
                )
            else:
                # Sync handler in thread pool — use running loop (safer in async context)
                loop = asyncio.get_running_loop()
                result = await asyncio.wait_for(
                    loop.run_in_executor(None, lambda: spec.handler(**arguments, context=context)),
                    timeout=timeout,
                )
            return {
                "success": True,
                "result": result,
                "error": None,
            }
        except asyncio.TimeoutError:
            logger.error("Tool '%s' timed out after %.1fs", name, timeout)
            return {
                "success": False,
                "result": None,
                "error": f"Tool '{name}' timed out after {timeout}s",
            }
        except Exception as exc:
            logger.exception("Tool '%s' execution failed", name)
            return {
                "success": False,
                "result": None,
                "error": f"{type(exc).__name__}: {exc}",
            }

    def get_tool_schemas_json(self, profile: str | None = None) -> str:
        """Return tool schemas as a JSON string (optionally profile-filtered)."""
        schemas = {
            spec.name: {
                "description": spec.description,
                "parameters": spec.parameters,
            }
            for spec in filter_by_profile(list(self._tools.values()), profile)
        }
        return json.dumps(schemas, indent=2, ensure_ascii=False)
