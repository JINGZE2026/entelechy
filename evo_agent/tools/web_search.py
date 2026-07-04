"""Web search tool implementation."""
from __future__ import annotations

import logging
import urllib.parse
from typing import Any

import httpx

logger = logging.getLogger(__name__)


async def web_search(
    query: str,
    max_results: int = 5,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Perform a web search using DuckDuckGo HTML (no API key required).

    Args:
        query: Search query string.
        max_results: Maximum number of results to return.
        context: Execution context (unused but kept for interface consistency).

    Returns:
        Dict with 'results' list containing title, link, snippet.
    """
    logger.info("Web search: %s", query)
    encoded = urllib.parse.quote_plus(query)
    url = f"https://html.duckduckgo.com/html/?q={encoded}"

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
    }

    async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
        resp = await client.get(url, headers=headers)
        resp.raise_for_status()
        html = resp.text

    results = _parse_ddg_html(html, max_results)
    return {
        "query": query,
        "results": results,
        "count": len(results),
    }


def _parse_ddg_html(html: str, max_results: int) -> list[dict]:
    """Parse DuckDuckGo HTML results."""
    import re

    results = []
    # DDG result blocks
    pattern = re.compile(
        r'<a[^>]*class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
        re.S | re.I,
    )
    snippet_pattern = re.compile(
        r'<a[^>]*class="result__snippet"[^>]*>(.*?)</a>',
        re.S | re.I,
    )

    titles_links = pattern.findall(html)
    snippets = snippet_pattern.findall(html)

    for idx, (link, title) in enumerate(titles_links[:max_results]):
        # Clean HTML tags from title
        clean_title = re.sub(r"<[^>]+>", "", title).strip()
        snippet = re.sub(r"<[^>]+>", "", snippets[idx]).strip() if idx < len(snippets) else ""
        results.append(
            {
                "title": clean_title,
                "link": link,
                "snippet": snippet,
            }
        )

    return results
