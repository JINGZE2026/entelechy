"""Reflection engine: generate reflections on task failures."""
from __future__ import annotations

import json
import logging

from entelechy.config import EvolutionConfig
from entelechy.core.result import AgentResult
from entelechy.evolution.anti_pattern import AntiPatternLibrary
from entelechy.memory.episodic_store import EpisodicStore
from entelechy.models.llm_adapter import LLMAdapter, Message

logger = logging.getLogger(__name__)


REFLECTION_PROMPT_TEMPLATE = """You are an expert self-reflection analyst for an AI agent.

Given a failed task trajectory, analyze what went wrong and how to improve.

## User Request
{query}

## Trajectory
{trajectory}

## Instructions
Respond ONLY in valid JSON format with these exact keys:
- "failure_point": Which step failed (e.g., "Iteration 2: tool execution").
- "root_cause": Why it failed (e.g., "Incorrect parameter type").
- "strategy": Concrete improvement strategy (e.g., "Add schema validation before calling tool").

JSON:"""


class ReflectionEngine:
    """Generates reflections on failed agent trajectories."""

    def __init__(
        self,
        llm_adapter: LLMAdapter,
        episodic_store: EpisodicStore,
        config: EvolutionConfig,
        anti_pattern_lib: AntiPatternLibrary | None = None,
    ) -> None:
        self.llm_adapter = llm_adapter
        self.episodic_store = episodic_store
        self.config = config
        self.anti_pattern_lib = anti_pattern_lib

    async def should_reflect(self, agent_result: AgentResult) -> bool:
        """Return True if the trajectory indicates a failure worth reflecting on."""
        for entry in agent_result.trace:
            observation = entry.get("observation", "")
            if isinstance(observation, str) and observation.startswith("Error:"):
                return True
        answer_lower = agent_result.answer.lower()
        if "error" in answer_lower or "failed" in answer_lower:
            return True
        # Detect explicit user correction (simple heuristic: answer mentions "correction" or "correct")
        if "correction" in answer_lower or "user corrected" in answer_lower:
            return True
        return False

    async def reflect(self, agent_result: AgentResult, original_query: str) -> dict | None:
        """Save the failed episode, generate a reflection, and persist it."""
        try:
            # 1. Save episode as failure
            episode_id = await self.episodic_store.add_episode(
                query=original_query,
                response=agent_result.answer,
                trace=agent_result.trace,
                success=False,
            )
            if episode_id < 0:
                logger.error("Failed to save episode for reflection")
                return None

            # 2. Build reflection prompt
            trajectory_text = self._format_trajectory(agent_result)
            prompt = REFLECTION_PROMPT_TEMPLATE.format(
                query=original_query,
                trajectory=trajectory_text,
            )
            messages = [
                Message(role="system", content="You are a failure-analysis expert."),
                Message(role="user", content=prompt),
            ]
            resp = await self.llm_adapter.chat(messages, temperature=0.2, max_tokens=1024)

            # 3. Parse JSON response
            reflection_data = self._parse_reflection_json(resp.content)
            if reflection_data is None:
                logger.warning("Failed to parse reflection JSON from LLM response")
                return None

            # 4. Save reflection
            await self.episodic_store.add_reflection(
                episode_id=episode_id,
                failure_point=reflection_data["failure_point"],
                root_cause=reflection_data["root_cause"],
                strategy=reflection_data["strategy"],
                linked_skill=None,
            )

            result = {
                "episode_id": episode_id,
                "failure_point": reflection_data["failure_point"],
                "root_cause": reflection_data["root_cause"],
                "strategy": reflection_data["strategy"],
            }

            if self.anti_pattern_lib:
                anti_pattern = await self.anti_pattern_lib.extract_from_reflection(result)
                logger.info("Extracted anti-pattern #%d: %s", anti_pattern.id, anti_pattern.pattern)

            logger.info("Reflection saved for episode %d", episode_id)
            return result
        except Exception as exc:
            logger.exception("Reflection generation failed: %s", exc)
            return None

    def _format_trajectory(self, agent_result: AgentResult) -> str:
        """Format the agent trace into a readable string."""
        lines: list[str] = []
        lines.append(f"Answer: {agent_result.answer}")
        lines.append(f"Iterations: {agent_result.iterations}")
        lines.append(f"Tool calls: {json.dumps(agent_result.tool_calls, ensure_ascii=False)}")
        lines.append("")
        for entry in agent_result.trace:
            lines.append(f"--- Iteration {entry.get('iteration', '?')} ---")
            lines.append(f"Thought: {entry.get('thought', '')}")
            lines.append(f"Action Type: {entry.get('action_type', '')}")
            lines.append(f"Action Content: {entry.get('action_content', '')}")
            if "observation" in entry:
                lines.append(f"Observation: {entry['observation']}")
            lines.append("")
        return "\n".join(lines)

    def _parse_reflection_json(self, content: str) -> dict | None:
        """Parse reflection JSON from LLM response, handling markdown fences."""
        text = content.strip()
        # Remove markdown code fences
        if text.startswith("```"):
            lines = text.splitlines()
            # Drop first line (```json or ```)
            lines = lines[1:]
            # Drop last line if it starts with ```
            if lines and lines[-1].startswith("```"):
                lines = lines[:-1]
            text = "\n".join(lines).strip()

        try:
            data = json.loads(text)
            required = {"failure_point", "root_cause", "strategy"}
            if not required.issubset(data.keys()):
                logger.warning("Reflection JSON missing required keys: %s", data.keys())
                return None
            return {
                "failure_point": str(data["failure_point"]),
                "root_cause": str(data["root_cause"]),
                "strategy": str(data["strategy"]),
            }
        except (json.JSONDecodeError, TypeError) as exc:
            logger.warning("Reflection JSON parse error: %s", exc)
            return None
