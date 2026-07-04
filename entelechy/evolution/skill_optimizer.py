"""Skill optimizer: improves existing skills based on execution feedback."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from entelechy.config import EvolutionConfig
from entelechy.memory.episodic_store import EpisodicStore, EpisodeRecord
from entelechy.memory.skill_memory import SkillMemory, SkillRecord
from entelechy.models.llm_adapter import LLMAdapter, Message

logger = logging.getLogger(__name__)


OPTIMIZATION_PROMPT_TEMPLATE = """You are an expert skill documentation optimizer.

Given a skill and its execution trajectories (both successful and failed), analyze what works and what doesn't, then produce an improved version of the SKILL.md document.

## Current Skill
{skill_content}

## Successful Trajectories
{successful_trajectories}

## Failed Trajectories
{failed_trajectories}

## Instructions
Produce an improved Markdown document with the following sections:
- **Description**: What this skill does.
- **Trigger Conditions**: When to use this skill.
- **Standard Procedure**: Step-by-step instructions (improved based on feedback).
- **Required Tools**: List of tools needed.
- **Example Input/Output**: A concrete example.
- **Common Pitfalls**: Things to watch out for (based on failures).

Respond ONLY with the Markdown content (no extra commentary)."""


class SkillOptimizer:
    """Optimizes existing skills based on execution feedback."""

    def __init__(
        self,
        llm_adapter: LLMAdapter,
        skill_memory: SkillMemory,
        episodic_store: EpisodicStore,
        config: EvolutionConfig,
    ) -> None:
        self.llm_adapter = llm_adapter
        self.skill_memory = skill_memory
        self.episodic_store = episodic_store
        self.config = config

    async def should_optimize(self, skill_name: str) -> bool:
        """Return True if the skill meets optimization criteria."""
        skill = self.skill_memory.read_skill(skill_name)
        if skill is None:
            return False
        meta = skill.metadata
        use_count = meta.get("use_count", 0)
        success_rate = meta.get("success_rate", 1.0)
        return (
            use_count >= self.config.optimize_min_calls
            or success_rate < self.config.optimize_success_threshold
        )

    async def optimize(self, skill_name: str) -> SkillRecord | None:
        """Optimize a skill and save a new version if the judge score improves."""
        skill = self.skill_memory.read_skill(skill_name)
        if skill is None:
            logger.warning("Skill not found for optimization: %s", skill_name)
            return None

        try:
            # 1. Collect trajectories
            trajectories = await self._collect_skill_trajectories(skill_name)
            if not trajectories:
                logger.info("No trajectories found for skill '%s', skipping optimization", skill_name)
                return None

            # 2. Split into successful vs failed
            successful = [t for t in trajectories if t.get("success", False)]
            failed = [t for t in trajectories if not t.get("success", False)]

            # 3. Build optimization prompt
            prompt = OPTIMIZATION_PROMPT_TEMPLATE.format(
                skill_content=skill.content,
                successful_trajectories=self._format_trajectories(successful),
                failed_trajectories=self._format_trajectories(failed),
            )

            messages = [
                Message(role="system", content="You are a skill documentation optimizer."),
                Message(role="user", content=prompt),
            ]
            resp = await self.llm_adapter.chat(messages, temperature=0.3, max_tokens=2048)
            new_content = resp.content.strip()

            # 4. Score both versions
            old_score = await self._score_skill_version(skill.content)
            new_score = await self._score_skill_version(new_content)

            logger.info(
                "Skill '%s' optimization scores: old=%.2f, new=%.2f",
                skill_name, old_score, new_score,
            )

            if new_score > old_score:
                # 5. Save as new version
                current_version = skill.metadata.get("version", 1)
                new_version = current_version + 1
                now = datetime.now(timezone.utc).isoformat()

                # Calculate updated stats from trajectories
                total = len(trajectories)
                successes = len(successful)
                success_rate = successes / total if total > 0 else 1.0
                avg_tokens = skill.metadata.get("avg_tokens", 0)

                # Build version history entry
                version_entry = {
                    "version": new_version,
                    "created_at": now,
                    "score": new_score,
                }
                versions = skill.metadata.get("versions", [])
                versions.append(version_entry)

                metadata_updates = {
                    "version": new_version,
                    "success_rate": success_rate,
                    "avg_tokens": avg_tokens,
                    "versions": versions,
                }

                updated = self.skill_memory.update_skill(
                    name=skill_name,
                    content=new_content,
                    metadata_updates=metadata_updates,
                )
                logger.info(
                    "Skill '%s' optimized to version %d (score %.2f -> %.2f)",
                    skill_name, new_version, old_score, new_score,
                )
                return updated
            else:
                logger.info(
                    "Skill '%s' optimization rejected: new score %.2f <= old score %.2f",
                    skill_name, new_score, old_score,
                )
                return skill

        except Exception as exc:
            logger.exception("Skill optimization failed for '%s': %s", skill_name, exc)
            return None

    async def _collect_skill_trajectories(self, skill_name: str) -> list[dict]:
        """Collect all episodes that used this skill."""
        try:
            # Quote skill name for SQLite FTS5 to avoid interpreting hyphens as NOT operators
            search_query = f'"{skill_name}"'
            episodes = await self.episodic_store.search(search_query, top_k=50)
            trajectories: list[dict] = []
            for ep in episodes:
                trajectories.append({
                    "id": ep.id,
                    "query": ep.query,
                    "response": ep.response,
                    "trace": ep.trace,
                    "success": ep.success,
                    "timestamp": ep.timestamp,
                })
            return trajectories
        except Exception as exc:
            logger.exception("Failed to collect trajectories for skill '%s': %s", skill_name, exc)
            return []
        """Collect all episodes that used this skill."""
        try:
            episodes = await self.episodic_store.search(skill_name, top_k=50)
            trajectories: list[dict] = []
            for ep in episodes:
                trajectories.append({
                    "id": ep.id,
                    "query": ep.query,
                    "response": ep.response,
                    "trace": ep.trace,
                    "success": ep.success,
                    "timestamp": ep.timestamp,
                })
            return trajectories
        except Exception as exc:
            logger.exception("Failed to collect trajectories for skill '%s': %s", skill_name, exc)
            return []

    async def _score_skill_version(self, skill_content: str) -> float:
        """Score a skill version using LLM-as-Judge."""
        try:
            prompt_template = self.config.judge_prompt_template
            prompt = prompt_template.format(prompt=skill_content)
            result = await self.llm_adapter.judge(
                prompt=prompt,
                scoring_criteria="Evaluate the quality of this skill document on a scale of 0-10.",
            )
            return float(result.get("score", 0.0))
        except Exception as exc:
            logger.exception("Skill scoring failed: %s", exc)
            return 0.0

    def _format_trajectories(self, trajectories: list[dict]) -> str:
        """Format trajectory list into readable string for prompt."""
        if not trajectories:
            return "None"
        lines: list[str] = []
        for i, t in enumerate(trajectories, 1):
            lines.append(f"--- Trajectory {i} ---")
            lines.append(f"Query: {t.get('query', '')}")
            lines.append(f"Response: {t.get('response', '')}")
            lines.append(f"Success: {t.get('success', False)}")
            trace = t.get("trace", [])
            if trace:
                lines.append(f"Trace: {json.dumps(trace, ensure_ascii=False)}")
            lines.append("")
        return "\n".join(lines)
