"""Independent quality gate and repair-loop policy around the rubric."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from entelechy.core.quality_rubric import RubricReport, evaluate_rubric


@dataclass
class QualityGate:
    """Evaluate real artifacts through the deterministic domain rubric."""

    def evaluate(
        self,
        task_type: str,
        *,
        workspace: str | None = None,
        task_text: str = "",
        invocations: Iterable[dict[str, Any]] | None = None,
        plan_hints: Iterable[str] = (),
        answer: str = "",
    ) -> RubricReport:
        return evaluate_rubric(
            task_type,
            workspace=workspace,
            task_text=task_text,
            invocations=invocations,
            plan_hints=plan_hints,
            answer=answer,
        )


@dataclass(frozen=True)
class RepairLoop:
    max_attempts: int = 2

    def can_repair(self, attempts: int) -> bool:
        return int(attempts) < max(0, int(self.max_attempts))

    def feedback(self, report: RubricReport, attempt: int) -> str:
        return report.repair_feedback(attempt, self.max_attempts)
