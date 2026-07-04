"""Harness types and dataclasses."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Constraint:
    """A single harness constraint."""

    name: str
    category: str  # "tool", "command", "data", "network"
    rule: str  # regex or python expression
    action: str  # "allow", "deny", "confirm", "log"
    severity: str  # "critical", "warning", "info"
    params: dict[str, Any] = field(default_factory=dict)


@dataclass
class Violation:
    """A constraint violation report."""

    constraint: str
    severity: str
    message: str
    suggestion: str


@dataclass
class HarnessResult:
    """Result of a harness check."""

    passed: bool
    violations: list[Violation]
    score: float  # 0-1


@dataclass
class AuditRecord:
    """A single audit log entry."""

    timestamp: str
    action: str
    result: str
    user_id: str
    trace_id: str


@dataclass
class TestSuite:
    """Configuration for the harness test suite."""

    __test__ = False  # Prevent pytest collection
    skill_tests_dir: str = "tests"


@dataclass
class AuditPolicy:
    """Configuration for audit logging."""

    retention_days: int = 90
    log_level: str = "all"  # all, violations_only, none


@dataclass
class HarnessConfig:
    """Complete harness configuration."""

    version: str
    constraints: list[Constraint]
    test_suite: TestSuite
    audit_policy: AuditPolicy


@dataclass
class TestReport:
    """Report of a skill test run."""

    __test__ = False  # Prevent pytest collection
    skill_name: str
    total: int
    passed: int
    failed: int
    details: list[str]


@dataclass
class ValidationReport:
    """Report of a skill validation."""

    passed: bool
    violations: list[Violation]
    test_report: TestReport
    score: float
