"""Decentralized skill market with Git Submodule support and security scanning."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Any

from entelechy.market.git_manager import GitSkillManager
from entelechy.market.security_scanner import SecurityReport, SkillSecurityScanner, Violation
from entelechy.market.skill_package import SkillPackage
from entelechy.memory.skill_memory import SkillMemory, SkillRecord

logger = logging.getLogger(__name__)


@dataclass
class MarketResult:
    success: bool
    message: str
    skill_name: str | None = None
    violations: list[Violation] = field(default_factory=list)


@dataclass
class MarketSkill:
    name: str
    version: str
    description: str
    author: str
    repo_url: str
    installed: bool = False
    security_score: float = 0.0
    test_passed: bool = False


@dataclass
class TestReport:
    passed: bool
    output: str
    errors: str
    exit_code: int


class SkillMarket:
    """Decentralized skill market with Git Submodule support and security scanning."""

    def __init__(self, market_dir: str = "market", skill_memory: SkillMemory | None = None) -> None:
        self.market_dir = market_dir
        self.skill_memory = skill_memory
        self.git_manager = GitSkillManager(market_dir)
        self.security_scanner = SkillSecurityScanner()
        os.makedirs(self.market_dir, exist_ok=True)

    async def install(self, repo_url: str, name: str | None = None) -> MarketResult:
        """Install a skill from a git repository."""
        skill_name = name or self._extract_name_from_url(repo_url)
        skill_path = os.path.join(self.market_dir, skill_name)

        try:
            # Add submodule
            ok = await self.git_manager.add_submodule(repo_url, skill_name)
            if not ok:
                return MarketResult(
                    success=False,
                    message=f"Failed to clone submodule for {skill_name}",
                    skill_name=skill_name,
                )

            # Validate structure
            pkg = SkillPackage(skill_path)
            if not pkg.validate_structure():
                # Rollback: remove submodule
                await self.git_manager.remove_submodule(skill_name)
                return MarketResult(
                    success=False,
                    message=f"Invalid skill package structure for {skill_name}",
                    skill_name=skill_name,
                )

            # Security scan
            report = await self.security_scanner.scan(skill_path)
            if not report.passed:
                # Rollback: remove submodule
                await self.git_manager.remove_submodule(skill_name)
                return MarketResult(
                    success=False,
                    message=f"Security scan failed for {skill_name} (score={report.score:.1f})",
                    skill_name=skill_name,
                    violations=report.violations,
                )

            # Install into skill_memory if provided
            if self.skill_memory is not None:
                market_skill = self._package_to_market_skill(pkg, repo_url)
                market_skill.installed = True
                market_skill.security_score = report.score
                self.skill_memory.install_from_market(market_skill)

            return MarketResult(
                success=True,
                message=f"Installed {skill_name} from {repo_url}",
                skill_name=skill_name,
                violations=report.violations,
            )
        except Exception as exc:
            logger.exception("Install failed for %s: %s", skill_name, exc)
            return MarketResult(
                success=False,
                message=f"Install failed: {exc}",
                skill_name=skill_name,
            )

    async def uninstall(self, name: str) -> MarketResult:
        """Uninstall a skill from the market."""
        try:
            ok = await self.git_manager.remove_submodule(name)
            if not ok:
                return MarketResult(
                    success=False,
                    message=f"Failed to remove submodule {name}",
                    skill_name=name,
                )
            return MarketResult(
                success=True,
                message=f"Uninstalled {name}",
                skill_name=name,
            )
        except Exception as exc:
            logger.exception("Uninstall failed for %s: %s", name, exc)
            return MarketResult(
                success=False,
                message=f"Uninstall failed: {exc}",
                skill_name=name,
            )

    async def list_installed(self) -> list[MarketSkill]:
        """List all installed market skills."""
        skills: list[MarketSkill] = []
        try:
            submodules = await self.git_manager.list_submodules()
            for sub in submodules:
                name = sub.get("name", "")
                path = sub.get("path", name)
                url = sub.get("url", "")
                skill_path = os.path.join(self.market_dir, path)
                pkg = SkillPackage(skill_path)
                meta = pkg.get_metadata()
                skills.append(
                    MarketSkill(
                        name=name,
                        version=meta.get("version", "unknown"),
                        description=meta.get("description", ""),
                        author=meta.get("author", "unknown"),
                        repo_url=url,
                        installed=True,
                        security_score=0.0,
                        test_passed=False,
                    )
                )
        except Exception as exc:
            logger.exception("Failed to list installed skills: %s", exc)
        return skills

    async def scan_security(self, name: str) -> SecurityReport:
        """Run a security scan on an installed skill."""
        skill_path = os.path.join(self.market_dir, name)
        if not os.path.exists(skill_path):
            return SecurityReport(
                score=0.0,
                passed=False,
                violations=[
                    Violation(
                        check="existence",
                        message=f"Skill {name} not found in market",
                        severity="critical",
                    )
                ],
                checks=["existence"],
            )
        return await self.security_scanner.scan(skill_path)

    async def run_tests(self, name: str) -> TestReport:
        """Run pytest on the skill's test suite."""
        skill_path = os.path.join(self.market_dir, name)
        tests_dir = os.path.join(skill_path, "tests")
        if not os.path.isdir(tests_dir):
            return TestReport(
                passed=False,
                output="",
                errors=f"No tests directory found for {name}",
                exit_code=1,
            )

        try:
            import subprocess as sp
            proc = sp.run(
                ["python3", "-m", "pytest", tests_dir, "-v"],
                capture_output=True,
                text=True,
                cwd=skill_path,
            )
            passed = proc.returncode == 0
            return TestReport(
                passed=passed,
                output=proc.stdout,
                errors=proc.stderr,
                exit_code=proc.returncode,
            )
        except Exception as exc:
            logger.exception("Test run failed for %s: %s", name, exc)
            return TestReport(
                passed=False,
                output="",
                errors=str(exc),
                exit_code=1,
            )

    async def publish(self, local_skill_path: str, repo_url: str | None = None) -> MarketResult:
        """Publish a local skill to the market (validate then optionally push)."""
        name = os.path.basename(os.path.normpath(local_skill_path))
        try:
            pkg = SkillPackage(local_skill_path)
            if not pkg.validate_structure():
                return MarketResult(
                    success=False,
                    message=f"Invalid skill package structure at {local_skill_path}",
                    skill_name=name,
                )

            report = await self.security_scanner.scan(local_skill_path)
            if not report.passed:
                return MarketResult(
                    success=False,
                    message=f"Security scan failed for {name} (score={report.score:.1f})",
                    skill_name=name,
                    violations=report.violations,
                )

            return MarketResult(
                success=True,
                message=f"Skill {name} is ready for publishing to {repo_url or 'remote'}",
                skill_name=name,
                violations=report.violations,
            )
        except Exception as exc:
            logger.exception("Publish failed for %s: %s", name, exc)
            return MarketResult(
                success=False,
                message=f"Publish failed: {exc}",
                skill_name=name,
            )

    async def update(self, name: str) -> MarketResult:
        """Update a skill to the latest version via git submodule update."""
        try:
            ok = await self.git_manager.update_submodule(name)
            if not ok:
                return MarketResult(
                    success=False,
                    message=f"Failed to update submodule {name}",
                    skill_name=name,
                )
            return MarketResult(
                success=True,
                message=f"Updated {name}",
                skill_name=name,
            )
        except Exception as exc:
            logger.exception("Update failed for %s: %s", name, exc)
            return MarketResult(
                success=False,
                message=f"Update failed: {exc}",
                skill_name=name,
            )

    async def discover(self, registry_url: str | None = None) -> list[MarketSkill]:
        """Discover available skills from a registry."""
        # MVP: return installed skills as a basic registry view
        return await self.list_installed()

    def _extract_name_from_url(self, repo_url: str) -> str:
        """Extract a skill name from a git repo URL."""
        base = repo_url.rstrip("/")
        if base.endswith(".git"):
            base = base[:-4]
        return os.path.basename(base)

    def _package_to_market_skill(self, pkg: SkillPackage, repo_url: str) -> MarketSkill:
        meta = pkg.get_metadata()
        return MarketSkill(
            name=meta.get("name", "unknown"),
            version=meta.get("version", "unknown"),
            description=meta.get("description", ""),
            author=meta.get("author", "unknown"),
            repo_url=repo_url,
            installed=False,
            security_score=0.0,
            test_passed=False,
        )
