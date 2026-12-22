"""SkillHub API client for Entelechy.

Provides integration with SkillHub (https://skillhub.cn) as the
priority skill marketplace.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger(__name__)

# SkillHub API endpoint
SKILLHUB_API_BASE = "https://skillhub.cn/api/v1"

# Local SkillHub CLI config path
SKILLHUB_CONFIG_PATH = Path.home() / ".skillhub" / "config.json"


class SkillHubClient:
    """Client for interacting with SkillHub API."""

    def __init__(self, api_key: str | None = None, timeout: float = 30.0):
        self.api_key = api_key
        self.timeout = timeout
        self._client = httpx.AsyncClient(
            timeout=timeout,
            headers=self._build_headers(),
        )

    def _build_headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "Entelechy/0.1.0",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    async def search_skills(
        self,
        query: str,
        category: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Search skills on SkillHub.

        Args:
            query: Search query string.
            category: Optional category filter.
            limit: Maximum number of results.

        Returns:
            List of skill metadata dicts.
        """
        try:
            params = {"q": query, "limit": limit}
            if category:
                params["category"] = category

            resp = await self._client.get(
                f"{SKILLHUB_API_BASE}/skills/search",
                params=params,
            )
            resp.raise_for_status()
            data = resp.json()
            return data.get("skills", [])

        except httpx.HTTPStatusError as exc:
            logger.error("SkillHub search failed: %s", exc)
            return []
        except Exception as exc:
            logger.error("SkillHub search error: %s", exc)
            return []

    async def get_skill_detail(self, skill_id: str) -> dict[str, Any] | None:
        """Get detailed information about a skill.

        Args:
            skill_id: Skill identifier.

        Returns:
            Skill detail dict, or None if not found.
        """
        try:
            resp = await self._client.get(
                f"{SKILLHUB_API_BASE}/skills/{skill_id}",
            )
            resp.raise_for_status()
            return resp.json()

        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                logger.warning("Skill not found: %s", skill_id)
            else:
                logger.error("SkillHub get skill detail failed: %s", exc)
            return None
        except Exception as exc:
            logger.error("SkillHub get skill detail error: %s", exc)
            return None

    async def install_skill(
        self,
        skill_id: str,
        target_dir: str | Path,
    ) -> dict[str, Any]:
        """Install a skill from SkillHub.

        Args:
            skill_id: Skill identifier.
            target_dir: Directory to install the skill.

        Returns:
            Result dict with success status.
        """
        try:
            # Get skill detail first
            detail = await self.get_skill_detail(skill_id)
            if not detail:
                return {
                    "success": False,
                    "error": f"Skill not found: {skill_id}",
                }

            # Download skill package
            download_url = detail.get("download_url")
            if not download_url:
                return {
                    "success": False,
                    "error": "No download URL provided",
                }

            resp = await self._client.get(download_url, follow_redirects=True)
            resp.raise_for_status()

            # Save skill package
            target_path = Path(target_dir) / f"{skill_id}.skill"
            target_path.parent.mkdir(parents=True, exist_ok=True)
            target_path.write_bytes(resp.content)

            return {
                "success": True,
                "skill_id": skill_id,
                "path": str(target_path),
                "metadata": detail,
            }

        except Exception as exc:
            logger.error("SkillHub install skill failed: %s", exc)
            return {"success": False, "error": str(exc)}

    async def list_categories(self) -> list[dict[str, Any]]:
        """List all skill categories on SkillHub.

        Returns:
            List of category dicts.
        """
        try:
            resp = await self._client.get(f"{SKILLHUB_API_BASE}/categories")
            resp.raise_for_status()
            data = resp.json()
            return data.get("categories", [])

        except Exception as exc:
            logger.error("SkillHub list categories failed: %s", exc)
            return []

    async def close(self) -> None:
        """Close the HTTP client."""
        await self._client.aclose()


def load_skillhub_config() -> dict[str, Any]:
    """Load SkillHub configuration from local config file.

    Returns:
        Config dict, or empty dict if not found.
    """
    if not SKILLHUB_CONFIG_PATH.exists():
        return {}

    try:
        return json.loads(SKILLHUB_CONFIG_PATH.read_text())
    except Exception as exc:
        logger.error("Failed to load SkillHub config: %s", exc)
        return {}


def save_skillhub_config(config: dict[str, Any]) -> None:
    """Save SkillHub configuration to local config file.

    Args:
        config: Config dict to save.
    """
    try:
        SKILLHUB_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        SKILLHUB_CONFIG_PATH.write_text(json.dumps(config, indent=2))
    except Exception as exc:
        logger.error("Failed to save SkillHub config: %s", exc)


async def check_skillhub_cli() -> bool:
    """Check if SkillHub CLI is installed.

    Returns:
        True if CLI is available, False otherwise.
    """
    try:
        import subprocess
        result = subprocess.run(
            ["skillhub", "--version"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return result.returncode == 0
    except Exception:
        return False
