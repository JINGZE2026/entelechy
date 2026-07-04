"""Harness configuration loader."""
from __future__ import annotations

import logging
import os
from typing import Any

from entelechy.harness.types import AuditPolicy, Constraint, HarnessConfig, TestSuite

logger = logging.getLogger(__name__)


class HarnessConfigLoader:
    """Loads harness configuration from YAML or dict."""

    @staticmethod
    def load(path: str) -> HarnessConfig:
        """Load harness configuration from a YAML file."""
        if not os.path.exists(path):
            raise FileNotFoundError(f"Harness config not found: {path}")

        try:
            import yaml
        except ImportError:
            # Fallback to JSON if yaml not available
            import json
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        else:
            with open(path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f)

        return HarnessConfigLoader.from_dict(data)

    @staticmethod
    def from_dict(data: dict[str, Any]) -> HarnessConfig:
        """Build HarnessConfig from a dict."""
        version = str(data.get("version", "1.0"))

        constraints: list[Constraint] = []
        for c in data.get("constraints", []):
            constraints.append(
                Constraint(
                    name=str(c.get("name", "")),
                    category=str(c.get("category", "")),
                    rule=str(c.get("rule", "")),
                    action=str(c.get("action", "deny")),
                    severity=str(c.get("severity", "warning")),
                    params=c.get("params", {}),
                )
            )

        test_suite = TestSuite(
            skill_tests_dir=str(data.get("test_suite", {}).get("skill_tests_dir", "tests")),
        )

        audit_data = data.get("audit_policy", {})
        audit_policy = AuditPolicy(
            retention_days=int(audit_data.get("retention_days", 90)),
            log_level=str(audit_data.get("log_level", "all")),
        )

        return HarnessConfig(
            version=version,
            constraints=constraints,
            test_suite=test_suite,
            audit_policy=audit_policy,
        )
