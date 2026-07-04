"""Plugin-based tool registry with dynamic registration and guardrails."""
from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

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
    examples: list[dict] = field(default_factory=list)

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
        examples: list[dict] | None = None,
    ) -> Callable[[ToolHandler], ToolHandler]:
        """Decorator to register a tool handler.

        Args:
            name: Unique tool name.
            description: Human-readable description for the LLM.
            parameters: JSON Schema for the tool's arguments.
            requires_confirm: Whether user confirmation is required.
            category: Tool category for organization.
            examples: Example invocations.
        """
        def decorator(handler: ToolHandler) -> ToolHandler:
            spec = ToolSpec(
                name=name,
                description=description,
                parameters=parameters or {"type": "object", "properties": {}},
                handler=handler,
                requires_confirm=requires_confirm
                if requires_confirm is not None
                else (name in self._config.require_confirm_for),
                category=category,
                examples=examples or [],
            )
            self._tools[name] = spec
            logger.info("Registered tool: %s", name)
            return handler

        return decorator

    def register_spec(self, spec: ToolSpec) -> None:
        """Register a pre-built ToolSpec."""
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec:
        if name not in self._tools:
            raise KeyError(f"Tool '{name}' not found in registry")
        return self._tools[name]

    def list_tools(self, category: str | None = None) -> list[ToolSpec]:
        tools = list(self._tools.values())
        if category:
            tools = [t for t in tools if t.category == category]
        return tools

    def to_openai_functions(self) -> list[dict]:
        """Export all tools in OpenAI function format."""
        return [t.to_openai_function() for t in self._tools.values()]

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
            # Inject timeout for async handlers
            timeout = self._config.default_timeout
            if asyncio.iscoroutinefunction(spec.handler):
                result = await asyncio.wait_for(
                    spec.handler(**arguments, context=context),
                    timeout=timeout,
                )
            else:
                # Sync handler in thread pool
                loop = asyncio.get_event_loop()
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

    def get_tool_schemas_json(self) -> str:
        """Return all tool schemas as a JSON string."""
        schemas = {
            name: {
                "description": spec.description,
                "parameters": spec.parameters,
            }
            for name, spec in self._tools.items()
        }
        return json.dumps(schemas, indent=2, ensure_ascii=False)
