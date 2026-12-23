"""Skill management system following the SKILL.md specification.

Provides a standardized way to:
- Discover and install skills from registries
- Load and validate SKILL.md-based skill packages
- Execute skills with proper context injection
- Manage skill lifecycle (install, update, remove)
- Support both local and remote skill sources

A Skill is a directory containing:
- SKILL.md: Declarative skill specification
- references/: Reference documentation
- scripts/: Executable scripts
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class SkillSpec:
    """Parsed SKILL.md specification."""
    name: str
    version: str = "1.0.0"
    description: str = ""
    author: str = ""
    triggers: list[str] = field(default_factory=list)  # Keywords that trigger this skill
    tools_required: list[str] = field(default_factory=list)  # Tools this skill needs
    inputs: list[dict[str, str]] = field(default_factory=list)  # Expected inputs
    outputs: list[dict[str, str]] = field(default_factory=list)  # Expected outputs
    instructions: str = ""  # Main instruction body from SKILL.md
    references: list[str] = field(default_factory=list)  # Reference doc filenames
    scripts: list[str] = field(default_factory=list)  # Script filenames
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class SkillInstallResult:
    """Result of a skill install operation."""
    success: bool
    skill_name: str = ""
    message: str = ""
    installed_path: str = ""


class SkillManager:
    """Manages skill discovery, installation, and execution.

    Skills directory structure:
        skills/
        ├── local/           # User-created local skills
        ├── installed/       # Installed from registry
        └── cache/           # Downloaded but not installed

    Usage:
        mgr = SkillManager(workspace="/path/to/project")

        # Install a skill
        result = mgr.install_from_directory("/path/to/skill")

        # Find skills matching a query
        matches = mgr.find_skills("web search")

        # Load a skill for execution
        spec = mgr.load_skill("web-search")

        # Get execution context
        context = mgr.get_execution_context("web-search")
    """

    SKILL_FILENAME = "SKILL.md"
    SKILLS_DIR = "skills"
    MAX_PACKAGE_FILES = 1000
    MAX_PACKAGE_BYTES = 50 * 1024 * 1024
    _SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
    _DANGEROUS_SOURCE_RE = re.compile(
        r"rm\s+-rf\s+/|curl\s+.*\|\s*(?:ba)?sh|wget\s+.*\|\s*(?:ba)?sh"
        r"|os\.system\s*\(|subprocess\.(?:call|run|Popen)\s*\("
        r"|eval\s*\(|exec\s*\(|__import__\s*\(",
        re.IGNORECASE,
    )

    def __init__(self, workspace: str | None = None) -> None:
        self.workspace = workspace or os.getcwd()
        self._skills_dir = os.path.join(self.workspace, self.SKILLS_DIR)
        self._local_dir = os.path.join(self._skills_dir, "local")
        self._installed_dir = os.path.join(self._skills_dir, "installed")
        self._cache_dir = os.path.join(self._skills_dir, "cache")
        self._loaded_skills: dict[str, SkillSpec] = {}

        # Ensure directories exist
        for d in [self._skills_dir, self._local_dir, self._installed_dir, self._cache_dir]:
            os.makedirs(d, exist_ok=True)

    def discover_skills(self) -> list[str]:
        """Find all available skills (local + installed)."""
        skills = []

        for base_dir in [self._local_dir, self._installed_dir]:
            if not os.path.isdir(base_dir):
                continue
            for name in os.listdir(base_dir):
                skill_path = os.path.join(base_dir, name)
                if os.path.isdir(skill_path):
                    skill_md = os.path.join(skill_path, self.SKILL_FILENAME)
                    if os.path.exists(skill_md):
                        skills.append(name)

        return sorted(set(skills))

    def find_skills(self, query: str) -> list[tuple[str, float]]:
        """Find skills matching a query. Returns (name, score) pairs."""
        query_lower = query.lower()
        results = []

        for name in self.discover_skills():
            spec = self.load_skill(name)
            if not spec:
                continue

            score = 0.0

            # Check name match
            if query_lower in name.lower():
                score += 0.5
            if name.lower().startswith(query_lower):
                score += 0.3

            # Check trigger match
            for trigger in spec.triggers:
                if query_lower in trigger.lower():
                    score += 0.4
                    break

            # Check description match
            if query_lower in spec.description.lower():
                score += 0.2

            if score > 0:
                results.append((name, score))

        results.sort(key=lambda x: x[1], reverse=True)
        return results

    def load_skill(self, name: str) -> SkillSpec | None:
        """Load and parse a skill's SKILL.md specification."""
        if name in self._loaded_skills:
            return self._loaded_skills[name]

        # Try local first, then installed
        for base_dir in [self._local_dir, self._installed_dir]:
            skill_path = os.path.join(base_dir, name)
            skill_md = os.path.join(skill_path, self.SKILL_FILENAME)

            if os.path.exists(skill_md):
                spec = self._parse_skill_md(skill_md, skill_path)
                if spec:
                    self._loaded_skills[name] = spec
                    return spec

        return None

    def _parse_skill_md(self, path: str, skill_dir: str) -> SkillSpec | None:
        """Parse a SKILL.md file into a SkillSpec."""
        try:
            content = Path(path).read_text(encoding="utf-8")
        except OSError:
            return None

        spec = SkillSpec(name=os.path.basename(skill_dir))

        # Parse frontmatter-like sections
        # Format:
        # ---
        # name: skill-name
        # version: 1.0.0
        # triggers: [web, search]
        # ---
        # (body text with instructions)

        # Extract frontmatter
        fm_match = re.match(r'^---\s*\n(.*?)\n---\s*\n(.*)', content, re.DOTALL)
        if fm_match:
            frontmatter = fm_match.group(1)
            body = fm_match.group(2).strip()

            # Parse simple key-value frontmatter
            for line in frontmatter.split("\n"):
                if ":" not in line:
                    continue
                key, _, value = line.partition(":")
                key = key.strip().lower()
                value = value.strip()

                if key == "name":
                    spec.name = value
                elif key == "version":
                    spec.version = value
                elif key == "description":
                    spec.description = value
                elif key == "author":
                    spec.author = value
                elif key == "triggers":
                    # Parse list: [a, b, c] or a, b, c
                    triggers = re.findall(r'[\w-]+', value)
                    spec.triggers = triggers
                elif key == "tools":
                    spec.tools_required = re.findall(r'[\w-]+', value)
                elif key == "inputs":
                    spec.inputs = [{"name": v.strip()} for v in value.split(",") if v.strip()]
                elif key == "outputs":
                    spec.outputs = [{"name": v.strip()} for v in value.split(",") if v.strip()]
                elif key in {"license", "license "}:
                    spec.metadata["license"] = value
                elif key in {"allowed-tools", "allowed_tools"}:
                    allowed = re.findall(r'[\w-]+', value)
                    spec.metadata["allowed_tools"] = allowed
                    for tool in allowed:
                        if tool not in spec.tools_required:
                            spec.tools_required.append(tool)
                elif key == "compatibility":
                    spec.metadata["compatibility"] = value
        else:
            # No frontmatter, treat entire content as instructions
            body = content.strip()

        spec.instructions = body

        # Discover references and scripts
        refs_dir = os.path.join(skill_dir, "references")
        if os.path.isdir(refs_dir):
            spec.references = [
                f for f in os.listdir(refs_dir)
                if f.endswith((".md", ".txt", ".json"))
            ]

        scripts_dir = os.path.join(skill_dir, "scripts")
        if os.path.isdir(scripts_dir):
            spec.scripts = [
                f for f in os.listdir(scripts_dir)
                if f.endswith((".py", ".sh", ".js"))
            ]

        return spec

    def install_from_directory(self, source_dir: str, name: str | None = None) -> SkillInstallResult:
        """Install a skill from a local directory.

        Copies the skill directory into the installed skills folder.
        """
        source = Path(source_dir)
        if not source.is_dir():
            return SkillInstallResult(
                success=False,
                message=f"Source directory does not exist: {source_dir}",
            )

        skill_name = name or source.name
        if not self._SAFE_NAME_RE.fullmatch(skill_name):
            return SkillInstallResult(False, skill_name, "Invalid skill name")
        skill_md = source / self.SKILL_FILENAME
        if not skill_md.exists():
            return SkillInstallResult(
                success=False,
                message=f"No {self.SKILL_FILENAME} found in {source_dir}",
            )

        audit_error = self._audit_package(source)
        if audit_error:
            return SkillInstallResult(False, skill_name, audit_error)

        installed_root = Path(self._installed_dir).resolve()
        dest = installed_root / skill_name
        staging = installed_root / f".staging-{uuid.uuid4().hex}"
        backup = installed_root / f".backup-{uuid.uuid4().hex}"

        try:
            shutil.copytree(source, staging)
            # Parse from staging before replacing a known-good installation.
            spec = self._parse_skill_md(str(staging / self.SKILL_FILENAME), str(staging))
            if not spec:
                raise ValueError("Failed to parse installed skill")
            actual_name = skill_name if spec.name == staging.name else (spec.name or skill_name)
            if not self._SAFE_NAME_RE.fullmatch(actual_name):
                raise ValueError("SKILL.md contains an invalid name")
            if actual_name != skill_name:
                dest = installed_root / actual_name
                skill_name = actual_name
            if dest.exists():
                dest.rename(backup)
            staging.rename(dest)
            if backup.exists():
                shutil.rmtree(backup, ignore_errors=True)
        except OSError as exc:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)
            if backup.exists() and not dest.exists():
                backup.rename(dest)
            return SkillInstallResult(
                success=False,
                skill_name=skill_name,
                message=f"Failed to copy skill: {exc}",
            )
        except ValueError as exc:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)
            if backup.exists() and not dest.exists():
                backup.rename(dest)
            return SkillInstallResult(
                success=False,
                skill_name=skill_name,
                message=str(exc),
            )

        # Clear cached version
        self._loaded_skills.pop(skill_name, None)

        return SkillInstallResult(
            success=True,
            skill_name=skill_name,
            message=f"Skill '{skill_name}' v{spec.version} installed successfully",
            installed_path=str(dest),
        )

    def _audit_package(self, source: Path) -> str | None:
        """Perform a fail-closed static audit before copying a skill package."""
        count = 0
        total = 0
        for path in source.rglob("*"):
            count += 1
            if count > self.MAX_PACKAGE_FILES:
                return f"Skill package exceeds {self.MAX_PACKAGE_FILES} entries"
            if path.is_symlink():
                return f"Skill package contains a symbolic link: {path.relative_to(source)}"
            if not path.is_file():
                continue
            try:
                size = path.stat().st_size
            except OSError as exc:
                return f"Cannot inspect skill file: {exc}"
            total += size
            if total > self.MAX_PACKAGE_BYTES:
                return "Skill package exceeds 50 MiB limit"
            if path.suffix.lower() in {".py", ".sh", ".js", ".md"} and size <= 2 * 1024 * 1024:
                try:
                    content = path.read_text(encoding="utf-8", errors="replace")
                except OSError as exc:
                    return f"Cannot read skill file: {exc}"
                if self._DANGEROUS_SOURCE_RE.search(content):
                    return f"Security audit rejected dangerous source: {path.relative_to(source)}"
        return None

    def install_from_url(self, url: str, name: str | None = None) -> SkillInstallResult:
        """Install a skill from a URL (git repo or zip).

        Currently supports git clone. Returns install result.
        """
        skill_name = name or url.rstrip("/").split("/")[-1].replace(".git", "")

        if not (
            url.startswith("https://") or url.startswith("ssh://") or url.startswith("git@")
        ):
            return SkillInstallResult(False, skill_name, "Only HTTPS or SSH git URLs are allowed")
        if not self._SAFE_NAME_RE.fullmatch(skill_name):
            return SkillInstallResult(False, skill_name, "Invalid skill name")

        cache_path = os.path.join(self._cache_dir, f"{skill_name}-{uuid.uuid4().hex}")

        try:
            import subprocess
            result = subprocess.run(
                ["git", "clone", "--depth", "1", url, cache_path],
                capture_output=True,
                timeout=60,
            )
            if result.returncode != 0:
                return SkillInstallResult(
                    success=False,
                    skill_name=skill_name,
                    message=f"git clone failed: {result.stderr.decode()[:200]}",
                )
        except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
            return SkillInstallResult(
                success=False,
                skill_name=skill_name,
                message=f"Failed to download skill: {exc}",
            )

        # Install from the cloned directory
        install_result = self.install_from_directory(cache_path, skill_name)

        # Clean up cache
        try:
            shutil.rmtree(cache_path)
        except OSError:
            pass

        return install_result

    def remove_skill(self, name: str) -> bool:
        """Remove an installed skill."""
        for base_dir in [self._local_dir, self._installed_dir]:
            skill_path = os.path.join(base_dir, name)
            if os.path.isdir(skill_path):
                try:
                    shutil.rmtree(skill_path)
                    self._loaded_skills.pop(name, None)
                    return True
                except OSError as exc:
                    logger.error("Failed to remove skill %s: %s", name, exc)
                    return False
        return False

    def get_execution_context(self, name: str) -> dict[str, Any]:
        """Get the full execution context for a skill.

        Returns instructions, reference content, and available scripts.
        """
        spec = self.load_skill(name)
        if not spec:
            return {}

        # Find the skill directory
        skill_dir = None
        for base_dir in [self._local_dir, self._installed_dir]:
            candidate = os.path.join(base_dir, name)
            if os.path.isdir(candidate):
                skill_dir = candidate
                break

        if not skill_dir:
            return {}

        # Load reference documents
        references = {}
        if spec.references and skill_dir:
            refs_dir = os.path.join(skill_dir, "references")
            for ref_name in spec.references:
                ref_path = os.path.join(refs_dir, ref_name)
                try:
                    references[ref_name] = Path(ref_path).read_text(encoding="utf-8")[:5000]
                except OSError:
                    pass

        return {
            "name": spec.name,
            "version": spec.version,
            "description": spec.description,
            "instructions": spec.instructions,
            "triggers": spec.triggers,
            "tools_required": spec.tools_required,
            "references": references,
            "scripts": spec.scripts,
            "skill_dir": skill_dir,
        }

    def create_skill_template(self, name: str, description: str = "") -> str:
        """Create a new skill template in the local skills directory.

        Returns the path to the created skill directory.
        """
        skill_dir = os.path.join(self._local_dir, name)
        os.makedirs(skill_dir, exist_ok=True)
        os.makedirs(os.path.join(skill_dir, "references"), exist_ok=True)
        os.makedirs(os.path.join(skill_dir, "scripts"), exist_ok=True)

        # Write SKILL.md template
        template = f"""---
name: {name}
version: 1.0.0
description: {description or "A custom skill"}
triggers: [{name}]
tools: []
---

# {name}

{description or "Describe what this skill does and how to use it."}

## Instructions

1. Step-by-step instructions for the skill
2. Include any important context or constraints
3. Define the expected output format

## Examples

- Example usage of this skill
"""
        skill_md_path = os.path.join(skill_dir, self.SKILL_FILENAME)
        Path(skill_md_path).write_text(template, encoding="utf-8")

        return skill_dir

    def get_skill_list(self) -> list[dict[str, Any]]:
        """Get a list of all available skills with their specs."""
        skills = []
        for name in self.discover_skills():
            spec = self.load_skill(name)
            if spec:
                skills.append({
                    "name": spec.name,
                    "version": spec.version,
                    "description": spec.description,
                    "triggers": spec.triggers,
                    "tools": spec.tools_required,
                })
        return skills

    # ------------------------------------------------------------------
    # P1-5: agentskills.io 兼容导出/安装（name/description/license/allowed-tools）
    # ------------------------------------------------------------------
    def _skill_dir_for(self, name: str) -> str | None:
        for base_dir in [self._local_dir, self._installed_dir]:
            candidate = os.path.join(base_dir, name)
            if os.path.exists(os.path.join(candidate, self.SKILL_FILENAME)):
                return candidate
        return None

    def export_agentskills(self, name: str, target_dir: str | Path) -> str:
        """Export a skill in agentskills.io layout (SKILL.md + references/scripts)."""
        import shutil

        spec = self.load_skill(name)
        if spec is None:
            raise ValueError(f"skill not found: {name}")
        source_dir = self._skill_dir_for(spec.name)
        target = Path(target_dir).expanduser()
        target.mkdir(parents=True, exist_ok=True)
        allowed = ", ".join(spec.tools_required or [])
        lines = [
            "---",
            f"name: {spec.name}",
            f"description: {spec.description}",
            f"version: {spec.version}",
        ]
        if spec.author:
            lines.append(f"author: {spec.author}")
        lines.append(f"license: {spec.metadata.get('license') or 'MIT'}")
        if allowed:
            lines.append(f"allowed-tools: {allowed}")
        if spec.triggers:
            lines.append(f"triggers: [{', '.join(spec.triggers)}]")
        lines.extend(["---", "", spec.instructions or "", ""])
        (target / self.SKILL_FILENAME).write_text("\n".join(lines), encoding="utf-8")
        if source_dir:
            for sub in ("references", "scripts"):
                src = Path(source_dir) / sub
                if src.is_dir():
                    dest = target / sub
                    if dest.exists():
                        shutil.rmtree(dest, ignore_errors=True)
                    shutil.copytree(src, dest)
        return str(target)

    def install_agentskills(self, source_dir: str | Path, name: str | None = None) -> SkillInstallResult:
        """Install an agentskills.io package (requires name + description frontmatter)."""
        source = Path(source_dir)
        skill_md = source / self.SKILL_FILENAME
        if not skill_md.is_file():
            return SkillInstallResult(False, name or source.name, f"No {self.SKILL_FILENAME} found in {source_dir}")
        spec = self._parse_skill_md(str(skill_md), str(source))
        if spec is None:
            return SkillInstallResult(False, name or source.name, "Failed to parse SKILL.md")
        if not spec.name or not spec.description:
            return SkillInstallResult(
                False, name or spec.name, "agentskills.io requires both name and description in frontmatter"
            )
        return self.install_from_directory(str(source), name=name)
