"""Evolution scheduler: runs daily background evolution tasks."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone

from entelechy.config import AgentConfig
from entelechy.evolution.skill_extractor import SkillExtractor
from entelechy.evolution.skill_optimizer import SkillOptimizer
from entelechy.harness import HarnessRegistry
from entelechy.memory.skill_memory import SkillMemory

logger = logging.getLogger(__name__)


@dataclass
class EvolutionReport:
    """Report summarizing an evolution cycle."""

    period_start: str
    period_end: str
    new_skills: list[str]
    optimized_skills: list[str]
    total_skills: int
    avg_success_rate: float
    reflection_count: int
    report_md: str


class EvolutionScheduler:
    """Schedules and runs periodic evolution cycles."""

    def __init__(
        self,
        skill_extractor: SkillExtractor,
        skill_optimizer: SkillOptimizer,
        reflection_engine,
        skill_memory: SkillMemory,
        config: AgentConfig,
        harness: HarnessRegistry | None = None,
    ) -> None:
        self.skill_extractor = skill_extractor
        self.skill_optimizer = skill_optimizer
        self.reflection_engine = reflection_engine
        self.skill_memory = skill_memory
        self.config = config
        self.harness = harness

    async def run_evolution_cycle(self, since_hours: float = 24.0) -> EvolutionReport:
        """Run a full evolution cycle: optimize eligible skills and collect stats."""
        period_start = datetime.now(timezone.utc).isoformat()
        new_skills: list[str] = []
        optimized_skills: list[str] = []
        reflection_count = 0

        try:
            # Scan all skills and optimize eligible ones
            all_skills = self.skill_memory.list_skills()
            for skill in all_skills:
                if await self.skill_optimizer.should_optimize(skill.name):
                    logger.info("Optimizing skill: %s", skill.name)
                    result = await self.skill_optimizer.optimize(skill.name)
                    if result is not None and result.metadata.get("version", 1) > skill.metadata.get("version", 1):
                        # Validate optimized skill with harness
                        if self.harness is not None:
                            report = await self.harness.skill_validator.validate(result.path)
                            if not report.passed:
                                logger.warning("Skill %s failed harness validation after optimization, skipping.", skill.name)
                                continue
                        optimized_skills.append(skill.name)

            # Collect statistics
            total_skills = len(all_skills)
            success_rates = [
                s.metadata.get("success_rate", 1.0)
                for s in all_skills
                if s.metadata.get("success_rate") is not None
            ]
            avg_success_rate = sum(success_rates) / len(success_rates) if success_rates else 1.0

        except Exception as exc:
            logger.exception("Evolution cycle failed: %s", exc)
            total_skills = 0
            avg_success_rate = 0.0

        period_end = datetime.now(timezone.utc).isoformat()

        report = EvolutionReport(
            period_start=period_start,
            period_end=period_end,
            new_skills=new_skills,
            optimized_skills=optimized_skills,
            total_skills=total_skills,
            avg_success_rate=avg_success_rate,
            reflection_count=reflection_count,
            report_md="",
        )
        report.report_md = self._build_markdown(report)
        return report

    async def generate_report(self) -> EvolutionReport:
        """Generate a current snapshot report without running optimizations."""
        try:
            all_skills = self.skill_memory.list_skills()
            total_skills = len(all_skills)
            success_rates = [
                s.metadata.get("success_rate", 1.0)
                for s in all_skills
                if s.metadata.get("success_rate") is not None
            ]
            avg_success_rate = sum(success_rates) / len(success_rates) if success_rates else 1.0

            # Identify new skills (version == 1 and recently created)
            new_skills = [
                s.name for s in all_skills
                if s.metadata.get("version", 1) == 1
            ]

            # Identify optimized skills (version > 1)
            optimized_skills = [
                s.name for s in all_skills
                if s.metadata.get("version", 1) > 1
            ]

        except Exception as exc:
            logger.exception("Report generation failed: %s", exc)
            total_skills = 0
            avg_success_rate = 0.0
            new_skills = []
            optimized_skills = []

        now = datetime.now(timezone.utc).isoformat()
        report = EvolutionReport(
            period_start=now,
            period_end=now,
            new_skills=new_skills,
            optimized_skills=optimized_skills,
            total_skills=total_skills,
            avg_success_rate=avg_success_rate,
            reflection_count=0,
            report_md="",
        )
        report.report_md = self._build_markdown(report)
        return report

    def _build_markdown(self, report: EvolutionReport) -> str:
        """Build a Markdown formatted evolution report."""
        lines: list[str] = []
        lines.append("# Evolution Report")
        lines.append("")
        lines.append(f"**Period:** {report.period_start} → {report.period_end}")
        lines.append("")
        lines.append("## Summary")
        lines.append(f"- **Total Skills:** {report.total_skills}")
        lines.append(f"- **Average Success Rate:** {report.avg_success_rate:.2%}")
        lines.append(f"- **Reflections:** {report.reflection_count}")
        lines.append("")
        lines.append("## New Skills")
        if report.new_skills:
            for name in report.new_skills:
                lines.append(f"- {name}")
        else:
            lines.append("_No new skills in this period._")
        lines.append("")
        lines.append("## Optimized Skills")
        if report.optimized_skills:
            for name in report.optimized_skills:
                lines.append(f"- {name}")
        else:
            lines.append("_No skills were optimized in this period._")
        lines.append("")
        lines.append("## Success Rate Trend")
        lines.append(f"Overall average success rate: **{report.avg_success_rate:.2%}**")
        lines.append("")
        lines.append("---")
        lines.append("*Generated by Entelechy Evolution Engine*")
        return "\n".join(lines)
