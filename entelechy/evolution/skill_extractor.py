"""Skill extractor: automatically extract reusable skills from successful trajectories."""
from __future__ import annotations

import json
import logging
import re

from entelechy.config import EvolutionConfig
from entelechy.core.agent import AgentResult
from entelechy.memory.skill_memory import SkillMemory, SkillRecord
from entelechy.models.llm_adapter import LLMAdapter, Message

logger = logging.getLogger(__name__)


EXTRACTION_PROMPT_TEMPLATE = """You are an expert skill documentation writer.

Given a successful task trajectory, generate a concise SKILL.md document that captures the reusable procedure.

## User Request
{query}

## Trajectory
{trajectory}

## Instructions
Produce a Markdown document with the following sections:
- **Description**: What this skill does.
- **Trigger Conditions**: When to use this skill (keywords, task types).
- **Standard Procedure**: Step-by-step instructions.
- **Required Tools**: List of tools needed.
- **Example Input/Output**: A concrete example.

Respond ONLY with the Markdown content (no extra commentary)."""


class SkillExtractor:
    """Extracts reusable skills from successful agent trajectories."""

    def __init__(
        self,
        llm_adapter: LLMAdapter,
        skill_memory: SkillMemory,
        config: EvolutionConfig,
    ) -> None:
        self.llm_adapter = llm_adapter
        self.skill_memory = skill_memory
        self.config = config

    async def should_extract(self, agent_result: AgentResult) -> bool:
        """Return True if the task is complex enough and successful."""
        # Check for errors in trace
        if self._has_errors(agent_result):
            return False

        # Use LLM-as-Judge for complexity scoring
        trajectory_text = self._format_trajectory(agent_result)
        scoring_criteria = (
            "Evaluate the complexity of this task trajectory on a scale of 1-10. "
            "Consider: number of steps, tool variety, reasoning depth, and domain knowledge required."
        )
        try:
            judge_result = await self.llm_adapter.judge(
                prompt=f"Task: {trajectory_text}",
                scoring_criteria=scoring_criteria,
            )
            score = judge_result.get("score", 0.0)
            normalized = score / 10.0
            logger.debug(
                "Skill extraction complexity score: %.2f (threshold: %.2f)",
                normalized,
                self.config.complexity_threshold,
            )
            return normalized > self.config.complexity_threshold
        except Exception as exc:
            logger.exception("Complexity judging failed: %s", exc)
            return False

    async def extract(self, agent_result: AgentResult, original_query: str) -> SkillRecord | None:
        """Extract a skill from a successful trajectory and save it."""
        try:
            skill_name = self._generate_skill_name(original_query, agent_result.trace)
            trajectory_text = self._format_trajectory(agent_result)

            prompt = EXTRACTION_PROMPT_TEMPLATE.format(
                query=original_query,
                trajectory=trajectory_text,
            )

            messages = [
                Message(role="system", content="You are a skill documentation writer."),
                Message(role="user", content=prompt),
            ]
            resp = await self.llm_adapter.chat(messages, temperature=0.3, max_tokens=2048)
            skill_content = resp.content.strip()

            # Remove markdown code fences if present
            skill_content = re.sub(r"^```markdown\s*", "", skill_content)
            skill_content = re.sub(r"^```\s*", "", skill_content)
            skill_content = re.sub(r"```\s*$", "", skill_content)
            skill_content = skill_content.strip()

            metadata = {
                "source_query": original_query,
                "iterations": agent_result.iterations,
                "tool_count": len(agent_result.tool_calls),
                "extracted_at": True,  # marker
            }

            record = self.skill_memory.create_skill(
                name=skill_name,
                content=skill_content,
                metadata=metadata,
            )
            logger.info("Extracted skill '%s' from query: %s", skill_name, original_query)
            return record
        except Exception as exc:
            logger.exception("Skill extraction failed: %s", exc)
            return None

    def _generate_skill_name(self, query: str, trace: list[dict]) -> str:
        """Generate a kebab-case skill name from the query."""
        # Take first ~8 words to keep name reasonable
        words = query.split()[:8]
        slug = "-".join(words)
        # Lowercase, replace non-alphanumeric with hyphens, collapse multiple hyphens
        slug = slug.lower()
        slug = re.sub(r"[^a-z0-9\-]+", "-", slug)
        slug = re.sub(r"-+", "-", slug)
        slug = slug.strip("-")
        if not slug:
            slug = "extracted-skill"
        return slug

    def _has_errors(self, agent_result: AgentResult) -> bool:
        """Check if any trace entry contains an error observation."""
        for entry in agent_result.trace:
            obs = entry.get("observation", "")
            if isinstance(obs, str) and obs.startswith("Error:"):
                return True
        if "error" in agent_result.answer.lower() or "failed" in agent_result.answer.lower():
            return True
        return False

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
