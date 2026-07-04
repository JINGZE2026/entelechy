"""Harness Engineering: Central registry for all harness constraints, rules, tests, and audit logs."""
from __future__ import annotations

import json
import logging
import os
import uuid
from datetime import datetime, timezone
from typing import Any

from entelechy.harness.types import (
    AuditRecord,
    HarnessConfig,
    HarnessResult,
    TestReport,
    ValidationReport,
)

logger = logging.getLogger(__name__)


class HarnessRegistry:
    """Central registry for all harness constraints, rules, tests, and audit logs."""

    def __init__(self, harness_dir: str = "harness") -> None:
        self.harness_dir = harness_dir
        self._config: HarnessConfig | None = None
        self._rule_engine = None
        self._test_runner = None
        self._audit_logger = None
        self._skill_validator = None

    @property
    def config(self) -> HarnessConfig | None:
        return self._config

    @property
    def skill_validator(self) -> Any:
        """Lazy accessor for skill validator."""
        self._ensure_loaded()
        return self._skill_validator

    def _ensure_loaded(self) -> None:
        """Lazy-load harness configuration."""
        if self._config is not None:
            return

        from entelechy.harness.audit_logger import AuditLogger
        from entelechy.harness.config_loader import HarnessConfigLoader
        from entelechy.harness.rule_engine import RuleEngine
        from entelechy.harness.skill_validator import SkillValidator
        from entelechy.harness.test_runner import HarnessTestRunner

        # Try to load from harness.yaml, otherwise create default
        harness_yaml_path = os.path.join(self.harness_dir, "harness.yaml")
        if os.path.exists(harness_yaml_path):
            self._config = HarnessConfigLoader.load(harness_yaml_path)
        else:
            from entelechy.harness.types import AuditPolicy, Constraint, TestSuite
            self._config = HarnessConfig(
                version="1.0",
                constraints=list[Constraint](),
                test_suite=TestSuite(),
                audit_policy=AuditPolicy(),
            )

        self._rule_engine = RuleEngine(self._config.constraints)
        self._test_runner = HarnessTestRunner(self.harness_dir)
        self._audit_logger = AuditLogger(os.path.join(self.harness_dir, "audit"))
        self._skill_validator = SkillValidator(self)

    def load_harness(self, path: str) -> HarnessConfig:
        """Load a harness configuration from a file."""
        from entelechy.harness.audit_logger import AuditLogger
        from entelechy.harness.config_loader import HarnessConfigLoader
        from entelechy.harness.rule_engine import RuleEngine
        from entelechy.harness.skill_validator import SkillValidator
        from entelechy.harness.test_runner import HarnessTestRunner

        self._config = HarnessConfigLoader.load(path)
        self._rule_engine = RuleEngine(self._config.constraints)
        self._test_runner = HarnessTestRunner(self.harness_dir)
        self._audit_logger = AuditLogger(os.path.join(self.harness_dir, "audit"))
        self._skill_validator = SkillValidator(self)
        return self._config

    def get_constraint(self, name: str) -> Any | None:
        """Retrieve a constraint by name."""
        self._ensure_loaded()
        if self._config is None:
            return None
        for c in self._config.constraints:
            if c.name == name:
                return c
        return None

    async def check_all(self, action: str, context: dict[str, Any] | None = None) -> HarnessResult:
        """Run all harness checks against the given action."""
        self._ensure_loaded()
        if self._rule_engine is None:
            return HarnessResult(passed=True, violations=[], score=1.0)
        return self._rule_engine.evaluate(action, context or {})

    def run_tests(self, skill_name: str) -> TestReport:
        """Run harness tests for a skill."""
        self._ensure_loaded()
        if self._test_runner is None:
            return TestReport(skill_name=skill_name, total=0, passed=0, failed=0, details=[])
        return self._test_runner.run_skill_tests(skill_name)

    def log_audit(self, action: str, result: dict[str, Any], user_id: str | None = None) -> None:
        """Log an audit record."""
        self._ensure_loaded()
        if self._audit_logger is None:
            return

        record = AuditRecord(
            timestamp=datetime.now(timezone.utc).isoformat(),
            action=action,
            result=json.dumps(result),
            user_id=user_id or "system",
            trace_id=str(uuid.uuid4()),
        )
        self._audit_logger.log(record)

    def get_audit_trail(self, since: str | None = None) -> list[AuditRecord]:
        """Retrieve audit records since the given ISO timestamp."""
        self._ensure_loaded()
        if self._audit_logger is None:
            return []
        return self._audit_logger.query(since=since)
