"""Harness rule engine for evaluating constraints."""
from __future__ import annotations

import logging
import re
from typing import Any

from entelechy.harness.types import Constraint, HarnessResult, Violation

logger = logging.getLogger(__name__)


class RuleEngine:
    """Evaluates harness constraints against actions."""

    def __init__(self, constraints: list[Constraint]) -> None:
        self.constraints = constraints

    def evaluate(self, action: str, context: dict[str, Any]) -> HarnessResult:
        """Evaluate all constraints against an action and context."""
        violations: list[Violation] = []
        score = 1.0
        tool_name = context.get("tool", "")
        arguments = context.get("arguments", {})

        for constraint in self.constraints:
            matched = False

            if constraint.category == "tool":
                matched = self._match_tool(constraint, tool_name, arguments)
            elif constraint.category == "command":
                matched = self._match_regex(constraint.rule, action)
            elif constraint.category == "data":
                matched = self._match_regex(constraint.rule, action)
            elif constraint.category == "network":
                matched = self._match_regex(constraint.rule, action)
            else:
                # Fallback: regex match against action
                matched = self._match_regex(constraint.rule, action)

            if matched:
                if constraint.action == "deny":
                    score -= 0.5
                    violations.append(
                        Violation(
                            constraint=constraint.name,
                            severity=constraint.severity,
                            message=f"Constraint '{constraint.name}' denied the action.",
                            suggestion="Review the action or adjust the harness rule.",
                        )
                    )
                elif constraint.action == "confirm":
                    score -= 0.1
                    violations.append(
                        Violation(
                            constraint=constraint.name,
                            severity=constraint.severity,
                            message=f"Constraint '{constraint.name}' requires user confirmation before proceeding.",
                            suggestion="User confirmation is required before proceeding.",
                        )
                    )
                elif constraint.action == "log":
                    # No violation, just log
                    pass
                # "allow" action means no violation

        # Clamp score to 0-1
        score = max(0.0, min(1.0, score))
        # confirm violations require user sign-off but don't block unless critical
        has_confirm = any(v.constraint in [
            c.name for c in self.constraints if c.action == "confirm"
        ] for v in violations)
        has_critical_deny = any(v.severity == "critical" for v in violations)
        # 'confirm' action: passed=True (allows execution but flags for confirmation)
        # 'deny' action with critical severity: passed=False (blocks execution)
        passed = not has_critical_deny and score > 0.0

        return HarnessResult(passed=passed, violations=violations, score=score)

    def _match_regex(self, rule: str, text: str) -> bool:
        """Match a regex rule against text."""
        try:
            return bool(re.search(rule, text, re.IGNORECASE))
        except re.error:
            logger.warning("Invalid regex rule: %s", rule)
            return False

    def _match_tool(self, constraint: Constraint, tool_name: str, arguments: dict[str, Any]) -> bool:
        """Match a tool constraint against tool name and arguments."""
        # Rule is the tool name to match
        if tool_name and re.search(constraint.rule, tool_name, re.IGNORECASE):
            return True
        # Also check if the rule appears in any argument string value
        for val in arguments.values():
            if isinstance(val, str) and re.search(constraint.rule, val, re.IGNORECASE):
                return True
        return False
