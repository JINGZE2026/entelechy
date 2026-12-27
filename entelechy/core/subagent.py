"""Short-lived, isolated sub-agents for delegated sub-tasks."""
from __future__ import annotations

import copy
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

from entelechy.config import AgentConfig
from entelechy.tools.registry import ToolRegistry, ToolSpec

if TYPE_CHECKING:
    from entelechy.core.native_agent import NativeAgent

logger = logging.getLogger(__name__)


@dataclass
class SubAgentResult:
    """Result of a sub-agent run."""

    answer: str
    iterations: int
    tool_calls: list[dict]
    trace: list[dict]
    parent_trace_ref: str


class SubAgent:
    """A short-lived, isolated sub-agent for a specific sub-task."""

    def __init__(
        self,
        name: str,
        task_description: str,
        tools: list[str],
        parent_agent: "NativeAgent",
        config: AgentConfig,
        max_iterations: int = 5,
    ) -> None:
        self.name = name
        self.task_description = task_description
        self.parent_agent = parent_agent
        self.config = config
        self.max_iterations = max_iterations
        self._trace: list[dict] = []

        # Create fresh ToolRegistry with ONLY the specified tools
        self.registry = ToolRegistry(config.tools)
        for tool_name in tools:
            try:
                parent_spec = parent_agent.registry.get(tool_name)
                self.registry.register_spec(parent_spec)
            except KeyError:
                logger.warning("Tool '%s' not found in parent registry, skipping", tool_name)

        # Create internal NativeAgent with the restricted registry (delayed import
        # to avoid circular dependency with core.native_agent).
        from entelechy.core.native_agent import NativeAgent

        sub_config = copy.copy(config)
        sub_config.max_react_iterations = max_iterations
        # A sub-agent must not gain implicit delegation/background tools. Its
        # registry is intentionally an allow-list assembled above.
        self.agent = NativeAgent(
            sub_config, self.registry, register_agent_tools=False, depth=1
        )

    async def run(self, sub_task: str) -> SubAgentResult:
        """Run the sub-agent on *sub_task* and return the result."""
        try:
            result = await self.agent.run(sub_task)
            self._trace = result.trace
            parent_trace_ref = f"parent_agent:{id(self.parent_agent)}:subagent={self.name}"
            return SubAgentResult(
                answer=result.answer,
                iterations=result.iterations,
                tool_calls=result.tool_calls,
                trace=result.trace,
                parent_trace_ref=parent_trace_ref,
            )
        except Exception as exc:
            logger.exception("Sub-agent %s failed: %s", self.name, exc)
            parent_trace_ref = f"parent_agent:{id(self.parent_agent)}:subagent={self.name}"
            return SubAgentResult(
                answer=f"Sub-agent error: {exc}",
                iterations=0,
                tool_calls=[],
                trace=[],
                parent_trace_ref=parent_trace_ref,
            )
        finally:
            await self.agent.close()

    def get_trace(self) -> list[dict]:
        """Return the trace of the last run."""
        return self._trace
