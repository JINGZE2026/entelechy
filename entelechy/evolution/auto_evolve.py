"""Auto-evolution triggers: extract skills, optimize, reflect, and register automatically.

The full evolution loop:
  Task Result -> [Success?] -> SkillExtractor -> SkillMemory -> ToolRegistry
              -> [Failure?] -> ReflectionEngine -> AntiPatternLibrary
              -> [Periodic] -> SkillOptimizer -> Harness Validate -> SkillMemory
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Callable

from entelechy.config import EvolutionConfig
from entelechy.core.result import AgentResult
from entelechy.evolution.skill_extractor import SkillExtractor
from entelechy.evolution.promotion_gate import PromotionGate, SkillCandidate
from entelechy.memory.episodic_store import EpisodicStore
from entelechy.memory.skill_memory import SkillMemory
from entelechy.models.llm_adapter import LLMAdapter

logger = logging.getLogger(__name__)

# Optional imports with graceful degradation
try:
    from entelechy.evolution.reflection_engine import ReflectionEngine
except ImportError:
    ReflectionEngine = None  # type: ignore[assignment,misc]

try:
    from entelechy.evolution.skill_optimizer import SkillOptimizer
except ImportError:
    SkillOptimizer = None  # type: ignore[assignment,misc]

try:
    from entelechy.evolution.anti_pattern import AntiPatternLibrary
except ImportError:
    AntiPatternLibrary = None  # type: ignore[assignment,misc]


@dataclass
class AutoEvolutionReport:
    """Report of what auto-evolution did."""

    skill_extracted: bool = False
    skill_name: str | None = None
    skill_registered: bool = False
    candidate_staged: bool = False
    reflection_added: bool = False
    anti_pattern_extracted: bool = False
    episode_saved: bool = False
    optimization_candidates: list[str] = field(default_factory=list)
    optimization_run: bool = False
    optimized_skills: list[str] = field(default_factory=list)

    def summary(self) -> str:
        parts = []
        if self.episode_saved:
            parts.append("episode saved")
        if self.skill_extracted:
            parts.append(f"skill extracted: {self.skill_name}")
        if self.skill_registered:
            parts.append("skill registered to tool registry")
        if self.candidate_staged:
            parts.append("candidate isolated pending promotion")
        if self.reflection_added:
            parts.append("reflection added")
        if self.anti_pattern_extracted:
            parts.append("anti-pattern extracted")
        if self.optimization_run:
            parts.append(f"optimized: {self.optimized_skills}")
        if self.optimization_candidates:
            parts.append(f"optimization candidates: {self.optimization_candidates}")
        return "; ".join(parts) if parts else "no evolution actions"


# Type for skill registration callback
SkillRegisterCallback = Callable[[str, str], bool]
"""Called as (skill_name, skill_content) -> registered_successfully"""


class AutoEvolutionEngine:
    """Automatically triggers evolution based on task outcomes.

    Integrated components:
    - SkillExtractor: extracts reusable skills from successful trajectories
    - ReflectionEngine: analyzes failures and generates improvement strategies
    - AntiPatternLibrary: accumulates negative patterns for immunity
    - SkillOptimizer: improves skills based on execution feedback
    - SkillRegisterCallback: registers new/optimized skills in ToolRegistry
    """

    def __init__(
        self,
        llm: LLMAdapter,
        skill_memory: SkillMemory,
        episodic_store: EpisodicStore,
        config: EvolutionConfig,
        *,
        reflection_engine: ReflectionEngine | None = None,
        skill_optimizer: SkillOptimizer | None = None,
        anti_pattern_lib: AntiPatternLibrary | None = None,
        on_skill_register: SkillRegisterCallback | None = None,
        promotion_gate: PromotionGate | None = None,
    ) -> None:
        self.llm = llm
        self.skill_memory = skill_memory
        self.store = episodic_store
        self.config = config
        self.extractor = SkillExtractor(llm, skill_memory, config)
        self.reflection_engine = reflection_engine
        self.skill_optimizer = skill_optimizer
        self.anti_pattern_lib = anti_pattern_lib
        self.on_skill_register = on_skill_register
        self.promotion_gate = promotion_gate or PromotionGate(skill_memory)

    async def process_result(
        self,
        query: str,
        result: AgentResult,
    ) -> AutoEvolutionReport:
        """Analyze a task result and trigger the full evolution loop."""
        report = AutoEvolutionReport()

        # 0. Save episode (both success and failure)
        try:
            success = not self._has_errors(result)
            episode_id = await self.store.add_episode(
                query=query,
                response=result.answer,
                trace=result.trace,
                success=success,
            )
            if episode_id >= 0:
                report.episode_saved = True
                # Update skill use_count for matched skill
                if success and result.skill_name:
                    self._increment_skill_use_count(result.skill_name, success=True)
        except Exception as exc:
            logger.debug("Episode save failed: %s", exc)

        # 1. If successful and complex, try skill extraction
        if not self._has_errors(result) and result.iterations > 1:
            try:
                should_extract = await self.extractor.should_extract(result)
                if should_extract:
                    skill = await self.extractor.extract(result, query)
                    if skill:
                        report.skill_extracted = True
                        report.skill_name = skill.name
                        logger.info("Auto-extracted skill: %s", skill.name)
                        if isinstance(skill, SkillCandidate):
                            self.promotion_gate.stage(skill)
                            report.candidate_staged = True
            except Exception as exc:
                logger.warning("Auto skill extraction failed: %s", exc)

        # 2. If failed, run reflection + anti-pattern extraction
        if self._has_errors(result):
            try:
                reflection_data = await self._add_reflection(query, result)
                if reflection_data:
                    report.reflection_added = True
                    logger.info("Auto-reflection added for failed task")
                    # Feed reflection into anti-pattern library
                    if self.anti_pattern_lib and reflection_data:
                        try:
                            await self.anti_pattern_lib.extract_from_reflection(reflection_data)
                            report.anti_pattern_extracted = True
                            logger.info("Anti-pattern extracted from reflection")
                        except Exception as exc:
                            logger.debug("Anti-pattern extraction failed: %s", exc)
            except Exception as exc:
                logger.warning("Auto reflection failed: %s", exc)

        # 3. Check for optimization candidates
        try:
            candidates = self._find_optimization_candidates()
            report.optimization_candidates = candidates
        except Exception as exc:
            logger.debug("Optimization check failed: %s", exc)

        return report

    async def run_optimization(self, skill_names: list[str] | None = None) -> list[str]:
        """Actually run optimization on eligible skills.

        Args:
            skill_names: Specific skills to optimize. If None, auto-detect candidates.

        Returns:
            List of skill names that were successfully optimized.
        """
        if self.skill_optimizer is None:
            logger.debug("No SkillOptimizer configured, skipping optimization")
            return []

        if skill_names is None:
            skill_names = self._find_optimization_candidates()

        optimized = []
        for name in skill_names:
            try:
                should = await self.skill_optimizer.should_optimize(name)
                if not should:
                    continue
                new_skill = await self.skill_optimizer.optimize(name)
                if new_skill:
                    optimized.append(name)
                    logger.info("Optimized skill: %s", name)
                    # Register optimized skill
                    if self.on_skill_register:
                        try:
                            self.on_skill_register(new_skill.name, new_skill.content)
                        except Exception as exc:
                            logger.warning("Optimized skill registration failed: %s", exc)
            except Exception as exc:
                logger.warning("Skill optimization failed for '%s': %s", name, exc)

        return optimized

    def _has_errors(self, result: AgentResult) -> bool:
        """Check if the task result contains errors."""
        if "error" in result.answer.lower() or "agent error" in result.answer.lower():
            return True
        for entry in result.trace:
            obs = entry.get("observation", "")
            if isinstance(obs, str) and obs.startswith("Error:"):
                return True
        return False

    async def _add_reflection(self, query: str, result: AgentResult) -> dict | None:
        """Generate and store a reflection from a failed task.

        Uses ReflectionEngine if available, otherwise falls back to inline LLM call.
        Returns reflection data dict for anti-pattern extraction.
        """
        # Prefer the dedicated ReflectionEngine
        if self.reflection_engine is not None:
            try:
                should = await self.reflection_engine.should_reflect(result)
                if should:
                    reflection = await self.reflection_engine.reflect(result, query)
                    return reflection
            except Exception as exc:
                logger.debug("ReflectionEngine failed, falling back: %s", exc)

        # Fallback: inline reflection via LLM
        failure_points = []
        for entry in result.trace:
            obs = entry.get("observation", "")
            if isinstance(obs, str) and obs.startswith("Error:"):
                failure_points.append(obs)

        if not failure_points:
            failure_points = [result.answer[:200]]

        reflection_prompt = (
            f"Task failed: {query}\n"
            f"Failure: {failure_points[0]}\n\n"
            "Analyze the root cause and suggest a strategy to avoid this in the future. "
            "Respond in this format:\n"
            "Root Cause: <why it failed>\n"
            "Strategy: <how to avoid it>"
        )
        from entelechy.models.llm_adapter import Message
        messages = [
            Message(role="system", content="You are a reflection analyst."),
            Message(role="user", content=reflection_prompt),
        ]
        resp = await self.llm.chat(messages, temperature=0.3, max_tokens=512)

        content = resp.content
        root_cause = "Unknown"
        strategy = "Retry with different approach"
        if "Root Cause:" in content:
            root_cause = content.split("Root Cause:")[1].split("\n")[0].strip()
        if "Strategy:" in content:
            strategy = content.split("Strategy:")[1].split("\n")[0].strip()

        try:
            await self.store.add_reflection(
                failure_point=query[:200],
                root_cause=root_cause[:200],
                strategy=strategy[:200],
                query=query,
                response=result.answer[:500],
            )
        except Exception as exc:
            logger.debug("Failed to persist reflection to episodic store: %s", exc)

        return {
            "failure_point": query[:200],
            "root_cause": root_cause[:200],
            "strategy": strategy[:200],
        }

    def _find_optimization_candidates(self) -> list[str]:
        """Find skills that need optimization based on usage stats."""
        candidates = []
        try:
            for skill in self.skill_memory.list_skills():
                use_count = skill.metadata.get("use_count", 0)
                success_rate = skill.metadata.get("success_rate", 1.0)
                if (
                    use_count >= self.config.optimize_min_calls
                    and success_rate < self.config.optimize_success_threshold
                ):
                    candidates.append(skill.name)
        except Exception as exc:
            logger.debug("Failed to list skills for optimization: %s", exc)
        return candidates

    def _increment_skill_use_count(self, skill_name: str, success: bool) -> None:
        """Update skill use_count and success_rate after execution."""
        try:
            skill = self.skill_memory.read_skill(skill_name)
            if skill is None:
                return
            meta = skill.metadata
            use_count = meta.get("use_count", 0) + 1
            old_rate = meta.get("success_rate", 1.0)
            # Running average
            new_rate = old_rate + ((1.0 if success else 0.0) - old_rate) / use_count
            meta["use_count"] = use_count
            meta["success_rate"] = round(new_rate, 4)
            self.skill_memory.update_skill(skill_name, metadata_updates=meta)
        except Exception as exc:
            logger.debug("Failed to update skill stats for '%s': %s", skill_name, exc)
