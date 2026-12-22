"""Agent-facing tools for the Entelechy skill marketplace (P1-2).

These wrap :class:`entelechy.skills.marketplace.SkillMarketplace` so the agent
itself can discover, search, install, update and run community / built-in skills
as first-class tools. They are registered by
``entelechy.tools.register_builtin_tools``.
"""
from __future__ import annotations

from typing import Any

from entelechy.skills.marketplace import get_marketplace


async def skill_list() -> dict[str, Any]:
    """List all locally available skills (built-in, user, project)."""
    mp = get_marketplace()
    items = mp.list_local()
    return {
        "count": len(items),
        "skills": [s.to_dict() for s in items],
    }


async def skill_search(query: str, limit: int = 20) -> dict[str, Any]:
    """Search the skill marketplace for a query.

    Combines local matches with remote SkillHub results (when reachable).
    Falls back to local-only results when offline.
    """
    mp = get_marketplace()
    res = await mp.search(query, remote=True, limit=limit)
    return res.to_dict()


async def skill_install(slug: str, source: str = "skillhub") -> dict[str, Any]:
    """Install a skill from the marketplace by slug (e.g. 'pdf-tools').

    Requires the SkillHub CLI or a reachable download endpoint. Returns a clear
    message when the environment is offline.
    """
    mp = get_marketplace()
    res = await mp.install(slug, source=source)
    return res.to_dict()


async def skill_uninstall(name: str) -> dict[str, Any]:
    """Uninstall a previously installed skill by name."""
    mp = get_marketplace()
    res = await mp.uninstall(name)
    return res.to_dict()


async def skill_update(name: str) -> dict[str, Any]:
    """Update an installed skill to the latest available version."""
    mp = get_marketplace()
    res = await mp.update(name)
    return res.to_dict()


async def skill_run(name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run a skill by name.

    - If the skill ships an executable (scripts/main.py or scripts/run.sh), it is
      executed in a sandboxed subprocess and the output is returned.
    - Otherwise the skill's SKILL.md instructions + references are returned so the
      agent can act on them directly.
    """
    mp = get_marketplace()
    res = await mp.run(name, args=args)
    return res.to_dict()
