"""Task decomposition planner using LLM."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass

from entelechy.config import AgentConfig
from entelechy.models.llm_adapter import LLMAdapter, Message

logger = logging.getLogger(__name__)


@dataclass
class PlanResult:
    """Result of task planning."""

    steps: list[str]  # Ordered list of step descriptions
    reasoning: str  # Why this plan was chosen


class Planner:
    """Decomposes a high-level task into concrete steps via LLM."""

    def __init__(self, llm_adapter: LLMAdapter, config: AgentConfig) -> None:
        self.llm = llm_adapter
        self.config = config

    async def plan(self, task_description: str, context: dict = None) -> PlanResult:
        """Break *task_description* into ordered steps."""
        try:
            system_prompt = (
                "You are a task decomposition planner. Break down the given task into concrete, "
                "ordered steps. Respond ONLY in valid JSON format with keys 'steps' (list of strings) "
                "and 'reasoning' (string explaining why this plan was chosen)."
            )
            user_prompt = f"Task: {task_description}\n\nContext: {json.dumps(context or {})}"
            messages = [
                Message(role="system", content=system_prompt),
                Message(role="user", content=user_prompt),
            ]
            resp = await self.llm.chat(messages, temperature=0.3, max_tokens=1024)

            content = resp.content.strip()
            # Strip markdown fences if present
            if content.startswith("```"):
                lines = content.split("\n")
                if lines[0].startswith("```"):
                    lines = lines[1:]
                if lines and lines[-1].strip() == "```":
                    lines = lines[:-1]
                content = "\n".join(lines).strip()

            data = json.loads(content)
            steps = data.get("steps", [])
            reasoning = data.get("reasoning", "")
            if not isinstance(steps, list):
                steps = [str(steps)]
            steps = [str(s) for s in steps]
            return PlanResult(steps=steps, reasoning=reasoning)
        except Exception as exc:
            logger.exception("Planning failed: %s", exc)
            return PlanResult(
                steps=[task_description],
                reasoning=f"Fallback due to error: {exc}",
            )
