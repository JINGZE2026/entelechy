"""SkillHub client — search, browse, recommend and install skills from skillhub.cn.

SkillHub is a Chinese-optimized AI Skills marketplace with 71,000+ skills.
API docs: https://www.skillhub.club/docs/api

Features:
- Semantic search for skills matching user queries
- Catalog browsing with category/sort filtering
- Skill recommendation based on context
- Install command generation
- No-API-key mode (limited search via skillhub.cn web scrape)
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import urllib.parse
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

import httpx

logger = logging.getLogger(__name__)

# SkillHub API endpoints
SKILLHUB_API_BASE = "https://www.skillhub.club/api/v1"
SKILLHUB_WEB = "https://skillhub.cn"

# skillhub.cn web search (no API key needed, fallback)
SKILLHUB_WEB_SEARCH = "https://skillhub.cn/api/skills/search"


class SearchMethod(str, Enum):
    HYBRID = "hybrid"
    EMBEDDING = "embedding"
    FULLTEXT = "fulltext"


@dataclass
class SkillInfo:
    """A skill from SkillHub."""
    name: str
    slug: str = ""
    description: str = ""
    category: str = ""
    score: float = 0.0
    stars: int = 0
    downloads: int = 0
    install_cmd: str = ""
    author: str = ""
    tags: list[str] = field(default_factory=list)
    url: str = ""
    requires_api_key: bool = False
    platforms: list[str] = field(default_factory=list)
    raw: dict = field(default_factory=dict)

    @property
    def display_name(self) -> str:
        return self.name or self.slug

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "slug": self.slug,
            "description": self.description,
            "category": self.category,
            "score": self.score,
            "stars": self.stars,
            "downloads": self.downloads,
            "install_cmd": self.install_cmd,
            "author": self.author,
            "tags": self.tags,
            "url": self.url,
        }


@dataclass
class SearchResult:
    """Result from a SkillHub search."""
    query: str
    skills: list[SkillInfo]
    total: int = 0
    method: str = "hybrid"
    source: str = "api"


class SkillHubClient:
    """Client for SkillHub Skills API.

    Requires an API key for full API access.
    Falls back to web scraping if no key is configured.
    """

    def __init__(self, api_key: str | None = None, timeout: float = 10.0):
        self.api_key = api_key
        self.timeout = timeout
        self._headers: dict[str, str] = {}
        if api_key:
            self._headers["Authorization"] = f"Bearer {api_key}"

    # ------------------------------------------------------------------
    # Search
    # ------------------------------------------------------------------

    async def search(
        self,
        query: str,
        limit: int = 10,
        category: str | None = None,
        method: SearchMethod = SearchMethod.HYBRID,
    ) -> SearchResult:
        """Search for skills matching a query.

        Args:
            query: Search query (natural language or keywords).
            limit: Max results (1-100).
            category: Filter by category (e.g. "development", "writing").
            method: Search method.

        Returns:
            SearchResult with matching SkillInfo list.
        """
        # Try API first if we have a key
        if self.api_key:
            try:
                return await self._search_api(query, limit, category, method)
            except Exception as exc:
                logger.debug("SkillHub API search failed: %s, trying web fallback", exc)

        # Fallback: web scrape search
        return await self._search_web(query, limit)

    async def _search_api(
        self,
        query: str,
        limit: int,
        category: str | None,
        method: SearchMethod,
    ) -> SearchResult:
        """Search via the SkillHub REST API."""
        payload: dict[str, Any] = {
            "query": query,
            "limit": limit,
            "method": method.value,
        }
        if category:
            payload["category"] = category

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(
                f"{SKILLHUB_API_BASE}/skills/search",
                json=payload,
                headers=self._headers,
            )
            resp.raise_for_status()
            data = resp.json()

        skills = [self._parse_api_skill(s) for s in data.get("skills", [])]
        return SearchResult(
            query=query,
            skills=skills,
            total=data.get("total", len(skills)),
            method=method.value,
            source="api",
        )

    async def _search_web(self, query: str, limit: int) -> SearchResult:
        """Fallback: search skillhub.cn web (no API key)."""
        encoded = urllib.parse.quote_plus(query)
        url = f"{SKILLHUB_WEB}/search?q={encoded}"
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/125.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "zh-CN,zh;q=0.9",
        }

        try:
            async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
                resp = await client.get(url, headers=headers)
                resp.raise_for_status()
                html = resp.text
        except Exception as exc:
            logger.debug("SkillHub web search failed: %s", exc)
            return SearchResult(query=query, skills=[], source="web")

        # Parse skill cards from HTML
        skills = self._parse_web_skills(html, limit)
        return SearchResult(
            query=query, skills=skills, total=len(skills), source="web",
        )

    # ------------------------------------------------------------------
    # Catalog
    # ------------------------------------------------------------------

    async def catalog(
        self,
        limit: int = 50,
        offset: int = 0,
        sort: str = "composite",
        category: str | None = None,
    ) -> SearchResult:
        """Browse the SkillHub catalog."""
        if not self.api_key:
            logger.warning("SkillHub catalog requires API key")
            return SearchResult(query="catalog", skills=[], source="none")

        params: dict[str, Any] = {"limit": limit, "offset": offset, "sort": sort}
        if category:
            params["category"] = category

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.get(
                f"{SKILLHUB_API_BASE}/skills/catalog",
                params=params,
                headers=self._headers,
            )
            resp.raise_for_status()
            data = resp.json()

        skills = [self._parse_api_skill(s) for s in data.get("skills", [])]
        return SearchResult(
            query="catalog",
            skills=skills,
            total=data.get("total", len(skills)),
            source="api",
        )

    # ------------------------------------------------------------------
    # Recommend
    # ------------------------------------------------------------------

    async def recommend(
        self,
        query: str,
        limit: int = 5,
        installed: list[str] | None = None,
    ) -> list[SkillInfo]:
        """Get skill recommendations for a user query.

        Searches SkillHub and filters out already-installed skills.
        """
        result = await self.search(query, limit=limit + 5)
        installed_set = set(installed or [])
        recommendations = [
            s for s in result.skills
            if s.slug not in installed_set and s.name not in installed_set
        ]
        return recommendations[:limit]

    # ------------------------------------------------------------------
    # Install command
    # ------------------------------------------------------------------

    def get_install_command(self, skill: SkillInfo) -> str:
        """Generate the install command for a skill."""
        if skill.install_cmd:
            return skill.install_cmd
        slug = skill.slug or skill.name.lower().replace(" ", "-")
        return f"skillhub install {slug}"

    # ------------------------------------------------------------------
    # Parsing helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_api_skill(data: dict) -> SkillInfo:
        """Parse a skill from API response."""
        return SkillInfo(
            name=data.get("name", ""),
            slug=data.get("slug", data.get("id", "")),
            description=data.get("description", ""),
            category=data.get("category", ""),
            score=float(data.get("score", data.get("aiScore", 0))),
            stars=int(data.get("stars", 0)),
            downloads=int(data.get("downloads", data.get("installCount", 0))),
            install_cmd=data.get("installCmd", ""),
            author=data.get("author", data.get("owner", "")),
            tags=data.get("tags", []),
            url=data.get("url", f"{SKILLHUB_WEB}/skills/{data.get('slug', data.get('id', ''))}"),
            requires_api_key=data.get("requiresApiKey", False),
            platforms=data.get("platforms", []),
            raw=data,
        )

    @staticmethod
    def _parse_web_skills(html: str, limit: int) -> list[SkillInfo]:
        """Parse skill cards from skillhub.cn HTML."""
        skills = []
        # Look for skill card patterns: name, description, slug
        # Common patterns in the HTML: skill cards with links to /skills/slug
        card_pattern = re.compile(
            r'<a[^>]*href="/skills/([^"]+)"[^>]*>(.*?)</a>',
            re.S | re.I,
        )
        desc_pattern = re.compile(
            r'<p[^>]*class="[^"]*desc[^"]*"[^>]*>(.*?)</p>',
            re.S | re.I,
        )
        # Alternative: look for JSON-LD or __NEXT_DATA__
        next_data = re.search(r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
        if next_data:
            try:
                nd = json.loads(next_data.group(1))
                # Navigate to skill list in Next.js data
                props = nd.get("props", {}).get("pageProps", {})
                for key in ("skills", "results", "list", "items"):
                    if key in props:
                        for s in props[key][:limit]:
                            skills.append(SkillInfo(
                                name=s.get("name", ""),
                                slug=s.get("slug", s.get("id", "")),
                                description=s.get("description", "")[:200],
                                category=s.get("category", ""),
                                score=float(s.get("score", s.get("aiScore", 0))),
                                downloads=int(s.get("downloads", s.get("installCount", 0))),
                                url=f"{SKILLHUB_WEB}/skills/{s.get('slug', s.get('id', ''))}",
                            ))
                        break
            except (json.JSONDecodeError, KeyError):
                pass

        # Fallback: parse HTML cards
        if not skills:
            seen = set()
            descriptions = desc_pattern.findall(html)
            for idx, (slug, title) in enumerate(card_pattern.findall(html)):
                clean_title = re.sub(r"<[^>]+>", "", title).strip()
                if not clean_title or slug in seen or "login" in slug:
                    continue
                seen.add(slug)
                desc = ""
                if idx < len(descriptions):
                    desc = re.sub(r"<[^>]+>", "", descriptions[idx]).strip()[:200]
                skills.append(SkillInfo(
                    name=clean_title,
                    slug=slug,
                    description=desc,
                    url=f"{SKILLHUB_WEB}/skills/{slug}",
                    install_cmd=f"skillhub install {slug}",
                ))
                if len(skills) >= limit:
                    break

        return skills


# ---------------------------------------------------------------------------
# Convenience functions
# ---------------------------------------------------------------------------

_default_client: SkillHubClient | None = None


def get_skillhub_client(api_key: str | None = None) -> SkillHubClient:
    """Get or create the default SkillHub client."""
    global _default_client
    if _default_client is None or (api_key and api_key != _default_client.api_key):
        _default_client = SkillHubClient(api_key=api_key)
    return _default_client


async def search_skills(
    query: str,
    limit: int = 10,
    api_key: str | None = None,
) -> SearchResult:
    """Quick search for skills matching a query."""
    client = get_skillhub_client(api_key)
    return await client.search(query, limit=limit)


async def recommend_skills(
    query: str,
    limit: int = 5,
    api_key: str | None = None,
    installed: list[str] | None = None,
) -> list[SkillInfo]:
    """Quick skill recommendations for a query."""
    client = get_skillhub_client(api_key)
    return await client.recommend(query, limit=limit, installed=installed)
