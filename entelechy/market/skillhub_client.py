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
from os import PathLike
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger(__name__)

# SkillHub API endpoints
SKILLHUB_API_BASE = "https://www.skillhub.club/api/v1"
SKILLHUB_WEB = "https://skillhub.cn"

# Public catalog API used by skillhub.cn itself (search / download need no key).
SKILLHUB_PUBLIC_BASE = "https://api.skillhub.cn/api/v1"
SKILLHUB_PUBLIC_HEADERS = {
    "Accept": "application/json",
    "User-Agent": "skills-store-cli/2026.8.5",
}

# Official scene taxonomy served by GET /api/v1/categories: (key, zh, en).
SKILLHUB_CATEGORIES: list[tuple[str, str, str]] = [
    ("office-efficiency", "办公效率", "Office"),
    ("content-creation", "内容创作", "Content"),
    ("dev-programming", "开发编程", "Development"),
    ("data-analysis", "数据分析", "Data analysis"),
    ("design-media", "设计多媒体", "Design & media"),
    ("ai-agent", "AI Agent", "AI Agent"),
    ("knowledge-management", "知识管理", "Knowledge"),
    ("business-ops", "商业运营", "Business"),
    ("education", "教育学习", "Education"),
    ("professional", "行业专业", "Professional"),
    ("it-ops-security", "IT 运维与安全", "IT & security"),
    ("life-service", "生活服务", "Lifestyle"),
    ("pay-skill", "Pay Skill", "Pay Skill"),
]
SKILLHUB_CATEGORY_NAMES = {key: zh for key, zh, _en in SKILLHUB_CATEGORIES}

# Public search caps each request at 60 items; browsing the catalog fans out over
# several broad seeds and merges the results (round-robin) so the storefront can
# show hundreds of real skills instead of a single page of 48.
SKILLHUB_PUBLIC_PAGE = 60
SKILLHUB_PUBLIC_CATALOG_LIMIT = 300
SKILLHUB_PUBLIC_SEEDS: list[str] = [
    "", "AI", "数据", "文档", "写作", "PPT", "设计", "开发",
    "办公", "自动化", "视频", "营销", "教育", "代码", "Excel", "PDF",
]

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
    # Public catalog metadata (api.skillhub.cn)
    title: str = ""
    version: str = ""
    namespace: str = ""
    canonical: str = ""
    source: str = ""
    publisher: str = ""
    verified: bool = False
    certified_name: str = ""
    icon_url: str = ""
    homepage: str = ""
    installs: int = 0
    updated_at: int = 0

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
    def _parse_public_skill(data: dict[str, Any]) -> SkillInfo:
        """Parse one item from the public catalog search (api.skillhub.cn)."""
        ns = data.get("namespace") or {}
        pub = data.get("publisher") or {}
        slug = str(data.get("slug") or "")
        handle = str(ns.get("handle") or data.get("owner_name") or "")
        canonical = str(ns.get("canonicalName") or (f"@{handle}/{slug}" if handle and slug else slug))
        raw_desc = str(data.get("summary") or data.get("description_zh") or data.get("description") or "")
        desc = re.sub(r"\s+", " ", raw_desc).strip()
        page_url = f"{SKILLHUB_WEB}/skills/{urllib.parse.quote(canonical, safe='@/')}" if canonical else SKILLHUB_WEB
        display = str(data.get("displayName") or data.get("name") or slug)
        return SkillInfo(
            name=str(data.get("name") or display),
            slug=slug,
            description=desc[:600],
            category=str(data.get("category") or ""),
            score=float(data.get("score") or 0),
            stars=int(data.get("stars") or 0),
            downloads=int(data.get("downloads") or 0),
            author=str(pub.get("name") or ns.get("displayName") or handle),
            tags=[str(t) for t in (data.get("tags") or [])][:8],
            url=page_url,
            requires_api_key=str((data.get("labels") or {}).get("requires_api_key") or "").lower() == "true",
            title=display,
            version=str(data.get("version") or ""),
            namespace=handle,
            canonical=canonical,
            source=str(data.get("source") or "community"),
            publisher=str(pub.get("name") or ""),
            verified=bool(pub.get("verified")),
            certified_name=str(pub.get("certifiedName") or ""),
            icon_url=str(data.get("icon_url") or ""),
            homepage=str(data.get("homepage") or page_url),
            installs=int(data.get("installs") or 0),
            updated_at=int(data.get("updatedAt") or data.get("updated_at") or 0),
            raw=data,
        )

    @staticmethod
    async def _public_search(client: httpx.AsyncClient, query: str, limit: int) -> list[dict[str, Any]]:
        params = {"q": query, "limit": str(limit)}
        resp = await client.get(f"{SKILLHUB_PUBLIC_BASE}/search", params=params)
        resp.raise_for_status()
        data = resp.json()
        results = data.get("results") if isinstance(data, dict) else []
        return [item for item in (results or []) if isinstance(item, dict)]

    async def search_public(self, query: str = "", limit: int = 24) -> SearchResult:
        """Search the public skillhub.cn catalog — no API key or login required."""
        capped = max(1, min(int(limit or 24), SKILLHUB_PUBLIC_CATALOG_LIMIT))
        term = (query or "").strip()
        async with httpx.AsyncClient(timeout=self.timeout, headers=SKILLHUB_PUBLIC_HEADERS) as client:
            if term or capped <= SKILLHUB_PUBLIC_PAGE:
                raw = await self._public_search(client, term, min(capped, SKILLHUB_PUBLIC_PAGE))
                skills = [self._parse_public_skill(item) for item in raw]
                return SearchResult(
                    query=term, skills=skills[:capped], total=len(skills), method="public", source="skillhub"
                )
            responses = await asyncio.gather(
                *[self._public_search(client, seed, SKILLHUB_PUBLIC_PAGE) for seed in SKILLHUB_PUBLIC_SEEDS],
                return_exceptions=True,
            )
        groups: list[list[SkillInfo]] = []
        errors: list[BaseException] = []
        for response in responses:
            if isinstance(response, BaseException):
                errors.append(response)
                continue
            groups.append([self._parse_public_skill(item) for item in response])
        if not groups and errors:
            raise errors[0]
        skills, unique = merge_public_catalog(groups, capped)
        return SearchResult(query="", skills=skills, total=unique, method="public", source="skillhub")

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
# Public download (no key): /api/v1/download -> 302 -> zip on COS
# ---------------------------------------------------------------------------

def merge_public_catalog(groups: list[list[SkillInfo]], limit: int) -> tuple[list[SkillInfo], int]:
    """Round-robin merge seed result pages into one de-duplicated catalog.

    Returns ``(skills[:limit], unique_total)``. Round-robin keeps the mixed seeds
    (categories/use-cases) evenly represented instead of letting one seed dominate.
    """
    seen: set[str] = set()
    merged: list[SkillInfo] = []
    depth = max((len(group) for group in groups), default=0)
    for index in range(depth):
        for group in groups:
            if index >= len(group):
                continue
            item = group[index]
            key = item.canonical or (f"@{item.namespace}/{item.slug}" if item.namespace else item.slug or item.name)
            if key in seen:
                continue
            seen.add(key)
            merged.append(item)
    return merged[: max(1, int(limit))], len(seen)


async def download_skill_zip(slug: str, namespace: str = "", version: str = "") -> bytes:
    """Download a skill zip from the public catalog (follows the 302 to COS)."""
    params: dict[str, str] = {"slug": slug}
    if namespace:
        params["namespace"] = namespace
    if version:
        params["version"] = version
    async with httpx.AsyncClient(
        timeout=40.0, follow_redirects=True, headers=SKILLHUB_PUBLIC_HEADERS
    ) as client:
        resp = await client.get(f"{SKILLHUB_PUBLIC_BASE}/download", params=params)
        resp.raise_for_status()
        return resp.content


def extract_skill_zip(data: bytes, dest: PathLike | str) -> Path:
    """Safely extract a skill zip into ``dest``; returns the folder holding SKILL.md."""
    import io
    import shutil as _shutil
    import zipfile

    dest_path = Path(dest)
    if dest_path.exists():
        _shutil.rmtree(dest_path, ignore_errors=True)
    dest_path.mkdir(parents=True, exist_ok=True)
    root = dest_path.resolve()
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = info.filename.replace("\\", "/").lstrip("/")
            if not name or ".." in Path(name).parts:
                continue
            out = (dest_path / name).resolve()
            if root not in out.parents:
                continue
            out.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(out, "wb") as dst:
                _shutil.copyfileobj(src, dst)
    if (dest_path / "SKILL.md").is_file():
        return dest_path
    for child in sorted(dest_path.iterdir()):
        if child.is_dir() and (child / "SKILL.md").is_file():
            return child
    for md in sorted(dest_path.glob("*/*/SKILL.md")):
        return md.parent
    return dest_path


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
