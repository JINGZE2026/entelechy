"""Tool execution coordinator."""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any

from entelechy.config import AgentConfig
from entelechy.tools.registry import ToolRegistry

logger = logging.getLogger(__name__)


@dataclass
class ExecutionResult:
    """Result of executing a single planned step."""

    success: bool
    output: Any
    tool_used: str | None
    error: str | None


class Executor:
    """Coordinates tool execution for a single plan step."""

    def __init__(self, tool_registry: ToolRegistry, config: AgentConfig) -> None:
        self.registry = tool_registry
        self.config = config

    async def execute_step(self, step: str, context: dict = None) -> ExecutionResult:
        """Execute *step*, parsing any embedded tool call."""
        try:
            tool_name, arguments = self._parse_tool_call(step)
            if tool_name is None:
                # No tool detected – treat step as free-text output
                return ExecutionResult(
                    success=True,
                    output=step,
                    tool_used=None,
                    error=None,
                )

            available = {t.name for t in self.registry.list_tools()}
            if tool_name not in available:
                return ExecutionResult(
                    success=False,
                    output=None,
                    tool_used=tool_name,
                    error=f"Tool '{tool_name}' not found in registry",
                )

            result = await self.registry.execute(
                tool_name,
                arguments,
                context=context,
                user_confirmed=False,
            )
            if result.get("requires_confirmation"):
                return ExecutionResult(
                    success=False,
                    output=None,
                    tool_used=tool_name,
                    error=result["error"],
                )

            return ExecutionResult(
                success=result["success"],
                output=result["result"],
                tool_used=tool_name,
                error=result.get("error"),
            )
        except Exception as exc:
            logger.exception("Step execution failed: %s", exc)
            return ExecutionResult(
                success=False,
                output=None,
                tool_used=None,
                error=f"{type(exc).__name__}: {exc}",
            )

    def _parse_tool_call(self, step: str) -> tuple[str | None, dict]:
        """Extract {"tool": "...", "arguments": {...}} from *step*."""
        # Markdown code block
        m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", step, re.DOTALL)
        if m:
            try:
                data = json.loads(m.group(1))
                if "tool" in data:
                    return data["tool"], data.get("arguments", {})
            except json.JSONDecodeError:
                pass

        # Raw JSON – find outermost braces
        start = step.find("{")
        end = step.rfind("}")
        if start != -1 and end != -1 and end > start:
            try:
                data = json.loads(step[start : end + 1])
                if "tool" in data:
                    return data["tool"], data.get("arguments", {})
            except json.JSONDecodeError:
                pass

        return None, {}
