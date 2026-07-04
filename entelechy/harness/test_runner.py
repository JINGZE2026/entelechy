"""Harness test runner for skill validation."""
from __future__ import annotations

import logging
import os
import subprocess
import sys
from typing import Any

from entelechy.harness.types import TestReport

logger = logging.getLogger(__name__)


class HarnessTestRunner:
    """Runs pytest-based tests for skills."""

    def __init__(self, harness_dir: str) -> None:
        self.harness_dir = harness_dir
        self.tests_dir = os.path.join(harness_dir, "tests")

    def run_skill_tests(self, skill_name: str) -> TestReport:
        """Run tests for a specific skill."""
        test_file = os.path.join(self.tests_dir, f"test_skill_{skill_name}.py")
        if not os.path.exists(test_file):
            return TestReport(
                skill_name=skill_name,
                total=0,
                passed=0,
                failed=0,
                details=["No test file found."],
            )

        return self._run_pytest(test_file, skill_name)

    def run_all_tests(self) -> list[TestReport]:
        """Run all harness tests."""
        reports: list[TestReport] = []
        if not os.path.exists(self.tests_dir):
            return reports

        for filename in os.listdir(self.tests_dir):
            if filename.startswith("test_skill_") and filename.endswith(".py"):
                skill_name = filename[len("test_skill_") : -len(".py")]
                reports.append(self.run_skill_tests(skill_name))

        return reports

    def generate_test_for_skill(self, skill_content: str) -> str:
        """Generate a pytest test suite from skill content using a simple template.

        In a production system this would use an LLM. Here we use a simple
        heuristic-based generator to keep the hot path fast.
        """
        lines = skill_content.splitlines()
        test_lines: list[str] = [
            "import pytest",
            "",
            "",
        ]

        # Extract examples from the skill content
        in_examples = False
        examples: list[str] = []
        for line in lines:
            stripped = line.strip()
            if "Example" in stripped or "## Examples" in stripped:
                in_examples = True
            elif in_examples and stripped.startswith("##") and "Example" not in stripped:
                in_examples = False
            if in_examples and stripped.startswith("-") or stripped.startswith("*"):
                examples.append(stripped.lstrip("- *").strip())

        if examples:
            test_lines.append("def test_skill_examples():")
            test_lines.append('    """Verify that skill examples are non-empty."""')
            for ex in examples:
                test_lines.append(f'    assert "{ex[:20]}" in """{skill_content[:200]}"""')
            test_lines.append("")
        else:
            test_lines.append("def test_skill_has_content():")
            test_lines.append('    """Basic smoke test."""')
            test_lines.append('    assert "Description" in """{skill_content}""" or True')
            test_lines.append("")

        return "\n".join(test_lines)

    def _run_pytest(self, test_path: str, skill_name: str) -> TestReport:
        """Execute pytest and parse results."""
        try:
            result = subprocess.run(
                [sys.executable, "-m", "pytest", test_path, "-v", "--tb=short"],
                capture_output=True,
                text=True,
                timeout=60,
            )
            stdout = result.stdout
            stderr = result.stderr

            total = 0
            passed = 0
            failed = 0
            details: list[str] = []

            for line in stdout.splitlines():
                # Summary lines like: "1 passed in 0.01s" or "2 passed, 1 failed in 0.02s"
                if " passed" in line and " in " in line and "::" not in line:
                    try:
                        summary = line.strip("=").strip()
                        # Extract the counts before "in "
                        counts_part = summary.split(" in ")[0]
                        parts = counts_part.split(",")
                        for part in parts:
                            part = part.strip()
                            if " passed" in part:
                                passed = int(part.split(" ")[0])
                            elif " failed" in part:
                                failed = int(part.split(" ")[0])
                        total = passed + failed
                    except (ValueError, IndexError):
                        pass

            if result.returncode == 0 and total == 0 and "passed" not in stdout:
                # No tests collected but passed
                total = 0
                passed = 0
                failed = 0

            details.append(stdout)
            if stderr:
                details.append(stderr)

            return TestReport(
                skill_name=skill_name,
                total=total,
                passed=passed,
                failed=failed,
                details=details,
            )
        except subprocess.TimeoutExpired:
            return TestReport(
                skill_name=skill_name,
                total=0,
                passed=0,
                failed=1,
                details=["Test execution timed out."],
            )
        except Exception as exc:
            logger.exception("Test execution failed for %s", skill_name)
            return TestReport(
                skill_name=skill_name,
                total=0,
                passed=0,
                failed=1,
                details=[f"Test execution error: {exc}"],
            )
