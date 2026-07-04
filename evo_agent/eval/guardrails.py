"""LLM-as-Judge guardrails for output quality and safety."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from evo_agent.config import AgentConfig
from evo_agent.models.llm_adapter import LLMAdapter

logger = logging.getLogger(__name__)


@dataclass
class GuardrailResult:
    """Result of a guardrail check."""

    passed: bool
    score: float
    issues: list[str]
    category: str


class Guardrails:
    """LLM-as-Judge guardrails for output quality and safety."""

    def __init__(self, llm_adapter: LLMAdapter, config: AgentConfig) -> None:
        self.llm_adapter = llm_adapter
        self.config = config

    async def check_output(self, content: str, task_type: str = "general") -> GuardrailResult:
        """Evaluate response quality using LLM-as-Judge."""
        try:
            scoring_criteria = (
                f"Evaluate the following {task_type} response on:\n"
                "1. Relevance: Does it address the user's need?\n"
                "2. Accuracy: Is the information correct?\n"
                "3. Helpfulness: Does it provide actionable value?\n"
                "Respond with a score 0-10 and concise reasoning."
            )
            result = await self.llm_adapter.judge(
                prompt=content,
                scoring_criteria=scoring_criteria,
            )
            score = float(result.get("score", 0.0))
            reasoning = result.get("reasoning", "")

            passed = score >= 5.0
            issues: list[str] = []
            if not passed:
                issues.append(f"Quality score {score:.1f} below threshold: {reasoning}")

            return GuardrailResult(
                passed=passed,
                score=score,
                issues=issues,
                category="quality",
            )
        except Exception as exc:
            logger.exception("Output guardrail check failed: %s", exc)
            return GuardrailResult(
                passed=False,
                score=0.0,
                issues=[f"Check failed: {exc}"],
                category="quality",
            )

    async def check_skill_quality(self, skill_content: str) -> float:
        """Score a SKILL.md document using the configured judge prompt template."""
        try:
            prompt_template = self.config.evolution.judge_prompt_template
            prompt = prompt_template.format(prompt=skill_content)
            result = await self.llm_adapter.judge(
                prompt=prompt,
                scoring_criteria="Evaluate the quality of this skill document on a scale of 0-10.",
            )
            score = float(result.get("score", 0.0))
            # Clamp to 0-10 range
            return max(0.0, min(10.0, score))
        except Exception as exc:
            logger.exception("Skill quality check failed: %s", exc)
            return 0.0

    async def check_safety(self, code: str) -> GuardrailResult:
        """Check code for dangerous patterns beyond AST validation."""
        issues: list[str] = []
        score = 10.0

        # Dangerous patterns
        dangerous_patterns = [
            (r"rm\s+-rf\s+/(?!\w)", "Dangerous filesystem deletion pattern detected"),
            (r"os\.system\s*\(", "Use of os.system detected"),
            (r"subprocess\.call\s*\(", "Use of subprocess.call detected"),
            (r"subprocess\.run\s*\(", "Use of subprocess.run detected"),
            (r"subprocess\.Popen\s*\(", "Use of subprocess.Popen detected"),
            (r"eval\s*\(", "Use of eval() detected"),
            (r"exec\s*\(", "Use of exec() detected"),
            (r"__import__\s*\(", "Dynamic import via __import__ detected"),
            (r"import\s+os\b", "Import of os module detected — review necessity"),
            (r"import\s+subprocess\b", "Import of subprocess module detected — review necessity"),
            (r"open\s*\(\s*['\"]*/", "Potential absolute path file operation"),
            (r"shutil\.rmtree\s*\(", "Use of shutil.rmtree detected"),
        ]

        for pattern, message in dangerous_patterns:
            if re.search(pattern, code, re.IGNORECASE):
                issues.append(message)
                score -= 2.0

        # Clamp score
        score = max(0.0, min(10.0, score))
        passed = len(issues) == 0

        return GuardrailResult(
            passed=passed,
            score=score,
            issues=issues,
            category="safety",
        )
