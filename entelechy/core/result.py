"""Agent result dataclass — extracted to avoid circular imports."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class AgentResult:
    """Final result of a ReAct agent run."""

    answer: str
    iterations: int
    tool_calls: list[dict]
    trace: list[dict]  # Full trajectory for skill extraction
    skill_name: str | None = None  # Name of the skill used, if any
