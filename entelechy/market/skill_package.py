"""Skill package representation on disk."""
from __future__ import annotations

import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)


class SkillPackage:
    """Represents a complete skill package on disk."""

    def __init__(self, path: str) -> None:
        self.path = path
        self._harness_cache: dict | None = None

    def validate_structure(self) -> bool:
        """Check that the package has all required files and directories."""
        if not os.path.isdir(self.path):
            return False
        if not os.path.isfile(os.path.join(self.path, "SKILL.md")):
            return False
        if not os.path.isfile(os.path.join(self.path, "harness.yaml")):
            return False
        if not os.path.isdir(os.path.join(self.path, "tests")):
            return False
        return True

    def get_skill_md(self) -> str:
        """Return the contents of SKILL.md, or empty string if missing."""
        md_path = os.path.join(self.path, "SKILL.md")
        if not os.path.isfile(md_path):
            return ""
        try:
            with open(md_path, "r", encoding="utf-8") as f:
                return f.read()
        except Exception as exc:
            logger.error("Failed to read SKILL.md: %s", exc)
            return ""

    def get_harness_yaml(self) -> dict | None:
        """Return parsed harness.yaml as a dict, or None if missing/invalid."""
        if self._harness_cache is not None:
            return self._harness_cache
        harness_path = os.path.join(self.path, "harness.yaml")
        if not os.path.isfile(harness_path):
            return None
        try:
            import yaml
            with open(harness_path, "r", encoding="utf-8") as f:
                self._harness_cache = yaml.safe_load(f) or {}
            return self._harness_cache
        except Exception as exc:
            logger.error("Failed to parse harness.yaml: %s", exc)
            return None

    def get_tests(self) -> list[str]:
        """Return list of test file paths under tests/."""
        tests_dir = os.path.join(self.path, "tests")
        if not os.path.isdir(tests_dir):
            return []
        test_files: list[str] = []
        for root, _, files in os.walk(tests_dir):
            for fname in files:
                if fname.startswith("test_") and fname.endswith(".py"):
                    test_files.append(os.path.join(root, fname))
        return test_files

    def get_metadata(self) -> dict:
        """Extract metadata from the skill package."""
        metadata: dict = {
            "name": os.path.basename(self.path),
            "path": self.path,
            "has_skill_md": os.path.isfile(os.path.join(self.path, "SKILL.md")),
            "has_harness": os.path.isfile(os.path.join(self.path, "harness.yaml")),
            "has_tests_dir": os.path.isdir(os.path.join(self.path, "tests")),
            "test_files": self.get_tests(),
        }
        harness = self.get_harness_yaml()
        if harness:
            metadata["harness_constraints"] = harness.get("constraints", {})
            metadata["version"] = harness.get("version", "unknown")
            metadata["author"] = harness.get("author", "unknown")
            metadata["description"] = harness.get("description", "")
        return metadata
