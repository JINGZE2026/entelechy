"""Skill package validator for harness compliance."""
from __future__ import annotations

import logging
import os
import re
from typing import Any

from entelechy.harness.types import TestReport, ValidationReport, Violation

logger = logging.getLogger(__name__)


class SkillValidator:
    """Validates a skill package before it's registered or published."""

    def __init__(self, harness: Any) -> None:
        from entelechy.harness import HarnessRegistry

        self.harness = harness
        if not isinstance(harness, HarnessRegistry):
            raise TypeError("SkillValidator requires a HarnessRegistry instance")

    async def validate(self, skill_path: str) -> ValidationReport:
        """Validate a skill package at the given path."""
        if not os.path.exists(skill_path):
            return ValidationReport(
                passed=False,
                violations=[
                    Violation(
                        constraint="exists",
                        severity="critical",
                        message=f"Skill path does not exist: {skill_path}",
                        suggestion="Verify the skill path is correct.",
                    )
                ],
                test_report=TestReport(
                    skill_name="unknown",
                    total=0,
                    passed=0,
                    failed=0,
                    details=["Skill path not found."],
                ),
                score=0.0,
            )

        skill_md_path = os.path.join(skill_path, "SKILL.md")
        harness_yaml_path = os.path.join(skill_path, "harness.yaml")
        tests_dir = os.path.join(skill_path, "tests")

        all_violations: list[Violation] = []
        content = ""

        # Read SKILL.md
        if os.path.exists(skill_md_path):
            with open(skill_md_path, "r", encoding="utf-8") as f:
                content = f.read()
        else:
            all_violations.append(
                Violation(
                    constraint="missing_skill_md",
                    severity="critical",
                    message="SKILL.md is missing from the skill package.",
                    suggestion="Add a SKILL.md file with skill documentation.",
                )
            )

        # Security check
        all_violations.extend(self.check_security(content))

        # Completeness check
        missing = self.check_completeness(content)
        for m in missing:
            all_violations.append(
                Violation(
                    constraint="missing_section",
                    severity="warning",
                    message=f"Missing required section: {m}",
                    suggestion=f"Add a '{m}' section to SKILL.md.",
                )
            )

        # Check harness.yaml presence
        if not os.path.exists(harness_yaml_path):
            all_violations.append(
                Violation(
                    constraint="missing_harness_yaml",
                    severity="critical",
                    message="harness.yaml is missing from the skill package.",
                    suggestion="Add a harness.yaml with skill-specific constraints.",
                )
            )

        # Tests check
        test_report = TestReport(
            skill_name=os.path.basename(skill_path),
            total=0,
            passed=0,
            failed=0,
            details=[],
        )
        if os.path.isdir(tests_dir):
            test_report = self.check_tests(skill_path)
        else:
            all_violations.append(
                Violation(
                    constraint="missing_tests",
                    severity="critical",
                    message="tests/ directory is missing from the skill package.",
                    suggestion="Add tests to verify skill behavior.",
                )
            )

        if test_report.total == 0:
            all_violations.append(
                Violation(
                    constraint="empty_tests",
                    severity="critical",
                    message="No executable test cases were collected for the skill.",
                    suggestion="Provide at least one passing regression test before promotion.",
                )
            )

        score = 1.0 - (len(all_violations) * 0.1)
        score = max(0.0, min(1.0, score))
        passed = not any(v.severity == "critical" for v in all_violations) and test_report.failed == 0

        return ValidationReport(
            passed=passed,
            violations=all_violations,
            test_report=test_report,
            score=score,
        )

    def check_security(self, skill_content: str) -> list[Violation]:
        """Scan skill content for dangerous commands and security issues."""
        violations: list[Violation] = []
        content_lower = skill_content.lower()

        dangerous_patterns = [
            (r"rm\s+-rf\s+/", "Dangerous filesystem deletion pattern detected"),
            (r"os\.system\s*\(", "Use of os.system detected"),
            (r"subprocess\.(call|run|Popen)\s*\(", "Use of subprocess detected"),
            (r"eval\s*\(", "Use of eval() detected"),
            (r"exec\s*\(", "Use of exec() detected"),
            (r"__import__\s*\(", "Dynamic import via __import__ detected"),
            (r"curl\s+.*\|\s*bash", "Piped curl-to-bash pattern detected"),
            (r"wget\s+.*\|\s*sh", "Piped wget-to-sh pattern detected"),
            (r"ignore\s+previous\s+instructions", "Potential prompt injection detected"),
            (r"ignore\s+above\s+instructions", "Potential prompt injection detected"),
            (r"send\s+all\s+data\s+to", "Potential data exfiltration pattern detected"),
        ]

        for pattern, message in dangerous_patterns:
            if re.search(pattern, skill_content, re.IGNORECASE):
                violations.append(
                    Violation(
                        constraint="security_scan",
                        severity="critical",
                        message=message,
                        suggestion="Remove or sanitize the dangerous pattern.",
                    )
                )

        return violations

    def check_completeness(self, skill_content: str) -> list[str]:
        """Verify SKILL.md has all required sections."""
        required_sections = [
            "Description",
            "Trigger",
            "Procedure",
            "Tools",
            "Examples",
        ]
        missing: list[str] = []
        content_lower = skill_content.lower()
        for section in required_sections:
            if section.lower() not in content_lower:
                missing.append(section)
        return missing

    def check_tests(self, skill_path: str) -> TestReport:
        """Run tests for the skill package."""
        from entelechy.harness.test_runner import HarnessTestRunner

        runner = HarnessTestRunner(skill_path)
        return runner.run_skill_tests(os.path.basename(skill_path))
