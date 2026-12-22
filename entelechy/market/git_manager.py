"""Git submodule manager for skill distribution."""
from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)


class GitSkillManager:
    """Manages skill packages as Git submodules."""

    def __init__(self, market_dir: str) -> None:
        self.market_dir = market_dir
        os.makedirs(self.market_dir, exist_ok=True)
        self._ensure_git_repo()

    def _ensure_git_repo(self) -> None:
        """Ensure the market directory is a git repo."""
        if not self._is_git_repo(self.market_dir):
            try:
                subprocess.run(
                    ["git", "init"],
                    cwd=self.market_dir,
                    capture_output=True,
                    text=True,
                    check=True,
                )
                logger.debug("Initialized git repo in %s", self.market_dir)
            except Exception as exc:
                logger.error("Failed to init git repo: %s", exc)

    def _is_git_repo(self, path: str) -> bool:
        """Check if a path is inside a git repository."""
        git_dir = os.path.join(path, ".git")
        return os.path.isdir(git_dir)

    def _submodule_path(self, name: str) -> str:
        return os.path.join(self.market_dir, name)

    async def add_submodule(self, repo_url: str, name: str) -> bool:
        """Add a git submodule for a skill."""
        target = self._submodule_path(name)
        if os.path.exists(target):
            logger.warning("Submodule path already exists: %s", target)
            return False
        try:
            proc = subprocess.run(
                ["git", "submodule", "add", repo_url, name],
                cwd=self.market_dir,
                capture_output=True,
                text=True,
                check=True,
            )
            logger.info("Added submodule %s: %s", name, proc.stdout)
            return True
        except subprocess.CalledProcessError as exc:
            logger.error("Failed to add submodule %s: %s", name, exc.stderr)
            return False
        except Exception as exc:
            logger.error("Exception adding submodule %s: %s", name, exc)
            return False

    async def remove_submodule(self, name: str) -> bool:
        """Remove a git submodule."""
        target = self._submodule_path(name)
        if not os.path.exists(target):
            logger.warning("Submodule %s not found", name)
            return True
        try:
            # Deinit the submodule
            subprocess.run(
                ["git", "submodule", "deinit", "-f", name],
                cwd=self.market_dir,
                capture_output=True,
                text=True,
            )
            # Remove the submodule from .gitmodules
            subprocess.run(
                ["git", "rm", "-f", name],
                cwd=self.market_dir,
                capture_output=True,
                text=True,
            )
            # Clean up remaining .git/modules entry
            git_modules_path = os.path.join(self.market_dir, ".git", "modules", name)
            if os.path.exists(git_modules_path):
                subprocess.run(
                    ["rm", "-rf", git_modules_path],
                    capture_output=True,
                    text=True,
                )
            logger.info("Removed submodule %s", name)
            return True
        except Exception as exc:
            logger.error("Exception removing submodule %s: %s", name, exc)
            return False

    async def update_submodule(self, name: str) -> bool:
        """Update a git submodule to the latest commit."""
        target = self._submodule_path(name)
        if not os.path.exists(target):
            logger.warning("Submodule %s not found for update", name)
            return False
        try:
            proc = subprocess.run(
                ["git", "submodule", "update", "--init", "--recursive", name],
                cwd=self.market_dir,
                capture_output=True,
                text=True,
                check=True,
            )
            logger.info("Updated submodule %s: %s", name, proc.stdout)
            return True
        except subprocess.CalledProcessError as exc:
            logger.error("Failed to update submodule %s: %s", name, exc.stderr)
            return False
        except Exception as exc:
            logger.error("Exception updating submodule %s: %s", name, exc)
            return False

    async def list_submodules(self) -> list[dict]:
        """List all registered git submodules."""
        try:
            proc = subprocess.run(
                ["git", "config", "--file", ".gitmodules", "--get-regexp", "submodule\\..*"],
                cwd=self.market_dir,
                capture_output=True,
                text=True,
            )
            submodules: list[dict] = []
            if proc.returncode != 0 or not proc.stdout.strip():
                return submodules

            current: dict = {}
            for line in proc.stdout.strip().splitlines():
                parts = line.split(None, 1)
                if len(parts) != 2:
                    continue
                key, value = parts
                # key like "submodule.foo.path" or "submodule.foo.url"
                if key.startswith("submodule."):
                    segments = key.split(".")
                    if len(segments) >= 3:
                        name = segments[1]
                        attr = segments[2]
                        if not current or current.get("name") != name:
                            if current:
                                submodules.append(current)
                            current = {"name": name}
                        current[attr] = value
            if current:
                submodules.append(current)
            return submodules
        except Exception as exc:
            logger.error("Failed to list submodules: %s", exc)
            return []
