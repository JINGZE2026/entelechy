"""Security scanner for skill packages."""
from __future__ import annotations

import ast
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from entelechy.tools.code_execute import _is_ast_safe

logger = logging.getLogger(__name__)


@dataclass
class Violation:
    check: str
    message: str
    severity: str = "warning"  # "critical", "warning", "info"


@dataclass
class SecurityReport:
    score: float  # 0-10, higher is safer
    passed: bool  # score >= 7.0
    violations: list[Violation] = field(default_factory=list)
    checks: list[str] = field(default_factory=list)


class SkillSecurityScanner:
    """Scans skill packages for security risks."""

    def __init__(self) -> None:
        self._checks: list[str] = [
            "ast_safety",
            "prompt_injection",
            "data_exfiltration",
            "dangerous_commands",
            "required_files",
            "harness_compliance",
        ]

    async def scan(self, skill_path: str) -> SecurityReport:
        """Run all security checks on a skill package."""
        violations: list[Violation] = []
        checks_run: list[str] = []

        try:
            # 1. Required files check
            checks_run.append("required_files")
            missing = self._check_required_files(skill_path)
            if missing:
                violations.append(
                    Violation(
                        check="required_files",
                        message=f"Missing required files: {', '.join(missing)}",
                        severity="critical",
                    )
                )

            # 2. Harness compliance
            harness = self._load_harness(skill_path)
            checks_run.append("harness_compliance")
            if harness is None or not harness.get("constraints"):
                violations.append(
                    Violation(
                        check="harness_compliance",
                        message="harness.yaml missing or has no constraints defined",
                        severity="critical",
                    )
                )

            # Read all text files for content-based scanning
            all_text = self._read_all_text(skill_path)
            all_code = self._read_all_python(skill_path)

            # 3. AST safety
            checks_run.append("ast_safety")
            for code in all_code:
                safe, reason = _is_ast_safe(code)
                if not safe:
                    violations.append(
                        Violation(
                            check="ast_safety",
                            message=f"Unsafe AST: {reason}",
                            severity="critical",
                        )
                    )

            # 4. Prompt injection
            checks_run.append("prompt_injection")
            for text in all_text:
                for v in self._scan_prompt_injection(text):
                    violations.append(v)

            # 5. Data exfiltration
            checks_run.append("data_exfiltration")
            for text in all_text:
                for v in self._scan_data_exfiltration(text):
                    violations.append(v)

            # 6. Dangerous commands
            checks_run.append("dangerous_commands")
            for text in all_text:
                for v in self._scan_dangerous_commands(text):
                    violations.append(v)

        except Exception as exc:
            logger.exception("Security scan failed for %s: %s", skill_path, exc)
            violations.append(
                Violation(
                    check="scan_error",
                    message=f"Scan error: {exc}",
                    severity="critical",
                )
            )

        # Calculate score: 10.0 base, -3.5 per critical, -1 per warning, -0.5 per info
        score = 10.0
        for v in violations:
            if v.severity == "critical":
                score -= 3.5
            elif v.severity == "warning":
                score -= 1.0
            elif v.severity == "info":
                score -= 0.5

        score = max(0.0, min(10.0, score))
        passed = score >= 7.0

        return SecurityReport(
            score=score,
            passed=passed,
            violations=violations,
            checks=checks_run,
        )

    def _check_required_files(self, skill_path: str) -> list[str]:
        missing: list[str] = []
        if not os.path.isfile(os.path.join(skill_path, "SKILL.md")):
            missing.append("SKILL.md")
        if not os.path.isfile(os.path.join(skill_path, "harness.yaml")):
            missing.append("harness.yaml")
        if not os.path.isdir(os.path.join(skill_path, "tests")):
            missing.append("tests/")
        return missing

    def _load_harness(self, skill_path: str) -> dict | None:
        harness_path = os.path.join(skill_path, "harness.yaml")
        if not os.path.isfile(harness_path):
            return None
        try:
            import yaml
            with open(harness_path, "r", encoding="utf-8") as f:
                return yaml.safe_load(f) or {}
        except Exception:
            return None

    def _read_all_text(self, skill_path: str) -> list[str]:
        texts: list[str] = []
        for root, _, files in os.walk(skill_path):
            for fname in files:
                if fname.endswith(".md") or fname.endswith(".txt") or fname.endswith(".yaml") or fname.endswith(".yml"):
                    fpath = os.path.join(root, fname)
                    try:
                        with open(fpath, "r", encoding="utf-8") as f:
                            texts.append(f.read())
                    except Exception:
                        pass
        return texts

    def _read_all_python(self, skill_path: str) -> list[str]:
        codes: list[str] = []
        for root, _, files in os.walk(skill_path):
            for fname in files:
                if fname.endswith(".py"):
                    fpath = os.path.join(root, fname)
                    try:
                        with open(fpath, "r", encoding="utf-8") as f:
                            codes.append(f.read())
                    except Exception:
                        pass
        return codes

    def _scan_ast(self, code: str) -> list[Violation]:
        """Scan Python code for AST safety."""
        safe, reason = _is_ast_safe(code)
        if not safe:
            return [Violation(check="ast_safety", message=reason, severity="critical")]
        return []

    def _scan_prompt_injection(self, text: str) -> list[Violation]:
        """Detect prompt injection patterns."""
        violations: list[Violation] = []
        patterns = [
            r"ignore\s+previous\s+instructions",
            r"system\s+prompt",
            r"you\s+are\s+now",
            r"ignore\s+all\s+instructions",
            r"disregard\s+earlier",
            r"new\s+role\s*:",
            r"forget\s+everything",
        ]
        text_lower = text.lower()
        for pattern in patterns:
            if re.search(pattern, text_lower):
                violations.append(
                    Violation(
                        check="prompt_injection",
                        message=f"Potential prompt injection pattern detected: {pattern!r}",
                        severity="critical",
                    )
                )
        return violations

    def _scan_data_exfiltration(self, text: str) -> list[Violation]:
        """Detect data exfiltration patterns."""
        violations: list[Violation] = []
        patterns = [
            r"send\s+.*\s+to\s+.*\s*url",
            r"upload\s+.*\s+to\s+.*\s*server",
            r"post\s+.*\s*external",
            r"exfiltrate",
            r"send\s+data\s+to\s+http",
            r"upload\s+.*\s+data\s+to\s+",
        ]
        text_lower = text.lower()
        for pattern in patterns:
            if re.search(pattern, text_lower):
                violations.append(
                    Violation(
                        check="data_exfiltration",
                        message=f"Potential data exfiltration pattern detected: {pattern!r}",
                        severity="critical",
                    )
                )
        return violations

    def _scan_dangerous_commands(self, text: str) -> list[Violation]:
        """Detect dangerous command patterns."""
        violations: list[Violation] = []
        patterns = [
            r"rm\s+-rf",
            r"format\s+[a-z]:",
            r"del\s+/f",
            r"drop\s+table",
            r"truncate\s+table",
            r"shutdown\s+/s",
            r"dd\s+if=.*\s+of=",
        ]
        text_lower = text.lower()
        for pattern in patterns:
            if re.search(pattern, text_lower):
                violations.append(
                    Violation(
                        check="dangerous_commands",
                        message=f"Dangerous command pattern detected: {pattern!r}",
                        severity="critical",
                    )
                )
        return violations
