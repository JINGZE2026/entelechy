"""Web search tool — multi-backend real-time search with content enrichment.
from __future__ import annotations

Design goals (fix for "slow + poor results" complaints):
  * Speed: all backends run concurrently and the first successful one wins
    (race); per-backend timeout is short so a blocked endpoint (e.g. a
    rate-limited DuckDuckGo) no longer serially stalls the whole search.
  * Quality: the top results are enriched with the actual page text via the
    existing web_fetch helper, so the agent receives readable content instead
    of bare titles + one-line snippets.
  * Premium API: when TAVILY_API_KEY is present, Tavily (agent-optimized
    search) is used first and returns an answer + content-rich results.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import urllib.parse
from typing import Any, Awaitable, Callable

import httpx

logger = logging.getLogger(__name__)


def _clean_title(raw: str) -> str:
    """Clean a search result title: strip HTML, domain prefixes, and noise.

    Handles patterns like:
      "baidu.comhttps://baike.baidu.com › item › 新疆财经大学"
      "zhihu.comhttps://zhuanlan.zhihu.com › p"
      "site.com › Category › Page Title"
    """
    # Remove HTML tags
    clean = re.sub(r"<[^>]+>", "", raw).strip()
    # Remove leading domain noise: "domain.com" or "domain.cn" etc., possibly followed by a URL
    clean = re.sub(
        r"^[a-z0-9][a-z0-9.-]*\.(com|cn|org|net|edu|gov|io|cc|co|me|info|biz|xyz|top)\s*",
        "", clean, flags=re.I,
    )
    # Remove any embedded URL fragments (https://... without space)
    clean = re.sub(r"https?://\S+", "", clean).strip()
    # Remove arrow separators from SERP breadcrumbs: "› item › sub" → "item - sub"
    clean = re.sub(r"\s*›\s*", " - ", clean)
    # Remove leading dashes/spaces left after stripping
    clean = clean.lstrip("- ").strip()
    # Collapse whitespace
    clean = re.sub(r"\s+", " ", clean).strip()
    # If result is too short or just a fragment like "p" or "item", return empty
    if len(clean) <= 2 and not re.search(r"[\u4e00-\u9fff]", clean):
        return ""
    return clean


# Per-backend timeout (seconds). Short so a blocked endpoint fails fast instead
# of serially stalling the search.
_BACKEND_TIMEOUT = 12.0
# How many top results to enrich with page content (fetched concurrently,
# so 3 costs almost the same wall-clock as 2 but gives the model 50% more
# source material to answer from).
_ENRICH_TOP_N = 5
# Max chars of page content to attach per enriched result.
_ENRICH_CHARS = 5000


async def web_search(
    query: str,
    max_results: int = 10,
    backend: str = "auto",
    fetch_content: bool = True,
    context: dict[str, Any] | None = None,
    queries: list[str] | None = None,
) -> dict[str, Any]:
    """Perform a real-time web search.

    Backends run concurrently (race) and the first non-empty result wins:
      tavily (if TAVILY_API_KEY set) -> baidu -> sogou -> bing -> ddg_lite
      -> ddg_html. Baidu/Sogou are tried first because they stay reachable
      from regions where DuckDuckGo/Bing are blocked or rate-limited.
    When ``fetch_content`` is True, the top results are enriched with the
    actual page text so the agent can synthesize a real answer.
    When ``queries`` (list) is provided, each query runs the full search in
    parallel and the results are merged (deduped by URL) for wider coverage.

    Args:
        query: Search query string.
        max_results: Maximum number of results to return.
        backend: "auto" (try all, race) or a specific backend name
            ("tavily", "baidu", "sogou", "bing", "ddg_lite", "ddg_html").
        fetch_content: If True, attach page content to the top results.
        context: Execution context (unused, interface consistency).
        queries: Optional list of additional queries to run and merge.

    Returns:
        Dict with 'results' list containing title, link, snippet, and
        (when fetched) content.
    """
    # Multi-query mode: run each query's raw search in parallel WITHOUT
    # per-query enrichment, merge and dedupe by URL first, then enrich the
    # merged results once. This avoids fetching the same page repeatedly when
    # different queries surface the same URLs.
    if queries:
        all_queries = [query] + list(queries)

        async def _one_raw(q: str) -> list[dict]:
            try:
                r = await web_search(
                    q, max_results=max_results, backend=backend,
                    fetch_content=False, context=context,
                )
                return r.get("results", [])
            except Exception as exc:
                logger.debug("sub-query failed %s: %s", q, exc)
                return []

        batches = await asyncio.gather(*[_one_raw(q) for q in all_queries])
        merged: list[dict] = []
        seen_links: set[str] = set()
        for batch in batches:
            for item in batch:
                link = item.get("link", "")
                if link and link in seen_links:
                    continue
                if link:
                    seen_links.add(link)
                merged.append(item)
        if merged:
            if fetch_content:
                try:
                    merged = await _enrich_results(merged, len(merged))
                except Exception as exc:
                    logger.warning(
                        "Content enrichment failed (returning raw results): %s", exc
                    )
            try:
                for item in merged:
                    _fill_snippet_from_content(item, query)
                merged = _rerank_by_relevance(query, merged)
            except Exception:
                pass
            top = _number_citations(merged[: max_results * 3])
            return {"query": query, "results": top, "count": len(top)}

    logger.debug("Web search: %s (backend=%s, fetch_content=%s)", query, backend, fetch_content)

    tavily_key = os.environ.get("TAVILY_API_KEY")
    backends: dict[str, Callable[[], Awaitable[list[dict]]]] = {}
    if tavily_key:
        backends["tavily"] = lambda: _search_tavily(query, max_results, tavily_key)
    # Bing + 360 are the most reliable free backends (Baidu/Sogou now serve
    # anti-bot verify pages), so they race first. DDG/Baidu/Sogou remain as
    # fallbacks for regions where Bing/360 are unreachable.
    backends["bing"] = lambda: _search_bing(query, max_results)
    backends["so360"] = lambda: _search_so360(query, max_results)
    backends["ddg_lite"] = lambda: _search_ddg_lite(query, max_results)
    backends["ddg_html"] = lambda: _search_ddg_html(query, max_results)
    backends["baidu"] = lambda: _search_baidu(query, max_results)
    backends["sogou"] = lambda: _search_sogou(query, max_results)

    if backend != "auto":
        if backend not in backends:
            return {"query": query, "results": [], "count": 0,
                    "error": f"Unknown backend: {backend}"}
        try:
            results = await backends[backend]()
            if not results:
                return {"query": query, "results": [], "count": 0,
                        "error": f"Backend '{backend}' returned no results"}
        except Exception as exc:
            return {"query": query, "results": [], "count": 0,
                    "error": f"Search failed: {exc}"}
    else:
        last_error = None
        try:
            results = await _race_backends(backends, timeout=_BACKEND_TIMEOUT)
        except Exception as exc:  # pragma: no cover - defensive
            last_error = exc
            results = []
        if not results:
            return {
                "query": query,
                "results": [],
                "count": 0,
                "error": f"All search backends failed. Last: {last_error}",
            }

    # Enrich top results with page content for higher-quality answers.
    if fetch_content and results:
        try:
            results = await _enrich_results(results, max_results)
        except Exception as exc:
            logger.warning("Content enrichment failed (returning raw results): %s", exc)

    # Post-processing that lifts answer quality without extra network calls:
    # 1) decode HTML entities, drop map/video/ad noise cards
    # 2) fill empty snippets from fetched content (query-anchored sentence)
    # 3) rerank by query relevance so the most useful result comes first.
    try:
        cleaned: list[dict] = []
        for r in results:
            r = dict(r)
            r["title"] = _decode_html(r.get("title", ""))
            r["snippet"] = _decode_html(r.get("snippet", ""))
            if _is_noise_result(r):
                continue
            cleaned.append(r)
        # If every result was filtered as noise, keep the originals rather
        # than returning an empty list (the agent prefers *something*).
        if cleaned:
            results = cleaned
        for r in results:
            _fill_snippet_from_content(r, query)
        results = _rerank_by_relevance(query, results)
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("search post-processing skipped: %s", exc)

    results = _number_citations(results)
    return {"query": query, "results": results, "count": len(results)}


def _number_citations(results: list[dict]) -> list[dict]:
    """给每条结果编号 [1]..[N]，模型引用/前端「参考 N 篇资料」都复用这个序号。"""
    numbered: list[dict] = []
    for i, r in enumerate(results, start=1):
        item = dict(r)
        item["index"] = i
        item["citation"] = f"[{i}]"
        numbered.append(item)
    return numbered


async def _race_backends(
    backends: dict[str, Callable[[], Awaitable[list[dict]]]],
    timeout: float = _BACKEND_TIMEOUT,
) -> list[dict]:
    """Run all backends concurrently; return the first *good-quality* result.

    "Good" means the first result has a real title (>= 4 chars, not a
    fragment like "item - 新疆" that generic fallback parsing produces).
    A backend that returns anti-bot pages or parse garbage must not win the
    race against a backend with real results, so we skip low-quality lists.
    """
    tasks = {asyncio.ensure_future(_safe_run(fn, name)): name
             for name, fn in backends.items()}

    def _is_good(res: list[dict]) -> bool:
        if not res:
            return False
        t = (res[0].get("title") or "").strip()
        if len(t) < 4:
            return False
        # Generic-fallback fragments like "item - 新疆" / "p" / "item"
        if t.lower().startswith(("item", "p -")) or re.match(r"^[a-z0-9_ .-]{1,20}$", t):
            return False
        # Map/video/ad cards are not web results — don't let them win the race.
        if _is_noise_result(res[0]):
            return False
        return True

    try:
        for coro in asyncio.as_completed(list(tasks.keys()), timeout=timeout):
            try:
                res = await coro
            except Exception as exc:  # pragma: no cover - defensive
                logger.debug("backend task error: %s", exc)
                res = None
            if res and _is_good(res):
                for t in tasks:
                    if not t.done():
                        t.cancel()
                return res
    except asyncio.TimeoutError:
        logger.debug("All search backends timed out after %ss", timeout)
    finally:
        for t in tasks:
            if not t.done():
                t.cancel()
    # No good result found — fall back to the first non-empty list if any
    # (so a blocked region still gets *something* instead of an error).
    best: list[dict] = []
    for t in tasks:
        if t.done() and not t.cancelled() and not t.exception():
            try:
                r = t.result()
            except Exception:
                r = None
            if r and len(r) > len(best):
                best = r
    return best


async def _safe_run(fn: Callable[[], Awaitable[list[dict]]], name: str) -> list[dict]:
    """Run a backend with a timeout; return [] on any failure."""
    try:
        r = await asyncio.wait_for(fn(), timeout=_BACKEND_TIMEOUT)
        return r if isinstance(r, list) else []
    except Exception as exc:
        logger.debug("Backend %s failed: %s", name, exc)
        return []


async def _enrich_results(results: list[dict], max_results: int) -> list[dict]:
    """Fetch page content for the top results to improve answer quality.

    Uses the existing web_fetch helper. Failures are non-fatal: a result that
    cannot be fetched simply keeps its snippet.
    """
    # Import lazily to avoid any circular-import surface.
    from entelechy.tools.web_fetch import web_fetch

    top = results[:_ENRICH_TOP_N]
    rest = results[_ENRICH_TOP_N:max_results]

    # Memoize in-flight fetches by URL so duplicate links inside one
    # web_search call (same query or merged multi-query results) are fetched
    # exactly once while still enriching every result entry.
    fetch_tasks: dict[str, asyncio.Task] = {}

    async def _fetch_page(link: str) -> dict[str, Any] | None:
        try:
            # main_only=True: pull the article's main content area, not the
            # homepage nav/news-list noise. This is what makes search results
            # answerable (RAG-grade retrieval, like WorkBuddy/DeepSeek).
            fr = await web_fetch(link, max_length=_ENRICH_CHARS * 2, main_only=True)
            if fr.get("success") and fr.get("content"):
                return fr
        except Exception as exc:
            logger.debug("Enrich fetch failed for %s: %s", link, exc)
        return None

    async def fetch_one(r: dict) -> dict:
        link = r.get("link", "")
        if not link or link.startswith("http://localhost"):
            return r
        try:
            task = fetch_tasks.get(link)
            if task is None:
                task = asyncio.ensure_future(_fetch_page(link))
                fetch_tasks[link] = task
            fr = await task
            if fr:
                enriched = dict(r)
                raw = fr["content"]
                # Compress fetched content before attaching it so the model
                # reads the informative core, not boilerplate (headroom-style
                # context optimization).
                from entelechy.tools.context_compress import compress_for_llm
                enriched["content"] = compress_for_llm(raw, kind="text", max_chars=_ENRICH_CHARS)
                enriched["fetched"] = True
                return enriched
        except Exception as exc:
            logger.debug("Enrich fetch failed for %s: %s", link, exc)
        return r

    try:
        enriched = await asyncio.gather(*[fetch_one(r) for r in top])
    finally:
        for task in fetch_tasks.values():
            if not task.done():
                task.cancel()
    return list(enriched) + rest


# ---------------------------------------------------------------------------
# Post-processing: snippet fill + relevance rerank
# ---------------------------------------------------------------------------

# Words that carry no retrieval signal (common in Chinese/English queries).
_QUERY_STOPWORDS = frozenset({
    "的", "了", "是", "在", "和", "与", "及", "或", "等", "为", "有", "就", "都",
    "什么", "怎么", "如何", "为什么", "多少", "哪里", "哪个", "哪些", "谁",
    "请问", "介绍", "一下", "一个", "关于", "查询", "搜索", "查找", "看看",
    "了解", "知道", "说说", "讲讲", "告诉", "帮我",
    "the", "a", "an", "of", "to", "in", "for", "on", "and", "or", "what",
    "how", "why", "which", "who", "where", "is", "are", "do", "does", "please",
})


def _decode_html(s: str) -> str:
    """Decode common HTML entities that SERPs use in snippets/titles."""
    if not s:
        return s
    s = re.sub(r"&(?:nbsp|ensp|emsp|thinsp);", " ", s)
    s = re.sub(r"&#0*182;|&#0*183;", "·", s)
    s = re.sub(r"&amp;", "&", s)
    s = re.sub(r"&lt;", "<", s)
    s = re.sub(r"&gt;", ">", s)
    s = re.sub(r"&quot;", '"', s)
    s = re.sub(r"&#39;|&apos;", "'", s)
    s = re.sub(r"&#(\d+);", lambda m: chr(int(m.group(1))) if 32 <= int(m.group(1)) <= 0xFFFF else "", s)
    return s


_NOISE_HINTS = ("地图", "视频", "广告", "推广", "地图查询", "公交查询", "驾车")


def _is_noise_result(r: dict) -> bool:
    """Drop map/video/ad cards that pollute web results (e.g. 360 地图/视频)."""
    text = f"{r.get('title', '')} {r.get('link', '')}".lower()
    if any(h in text for h in ("map.so.com", "map.baidu", "amap", "v.youku", "video", "haokan", "map.")):
        return True
    if any(h in r.get("title", "") for h in _NOISE_HINTS):
        return True
    return False


def _query_tokens(query: str) -> set[str]:
    """Extract meaningful query tokens: Latin words (>=3) + CJK bigrams."""
    q = (query or "").lower()
    toks: set[str] = set(re.findall(r"[a-z0-9]{3,}", q))
    cjk = "".join(re.findall(r"[\u4e00-\u9fff]", q))
    for i in range(len(cjk) - 1):
        toks.add(cjk[i : i + 2])
    return {t for t in toks if t not in _QUERY_STOPWORDS}


def _fill_snippet_from_content(r: dict, query: str) -> None:
    """If a result has fetched content but an empty snippet, extract the
    sentence(s) around a query keyword so the agent sees a readable summary
    even when the SERP snippet was missing."""
    if r.get("snippet") or not r.get("content"):
        return
    content = r["content"]
    # Find the first line containing any query token; else the longest line.
    toks = _query_tokens(query)
    lines = [ln.strip() for ln in content.split("\n") if len(ln.strip()) >= 10]
    if not lines:
        return
    best = None
    if toks:
        for ln in lines:
            low = ln.lower()
            if any(t in low for t in toks):
                best = ln
                break
    if best is None:
        best = max(lines, key=len)
    r["snippet"] = best[:200]


def _rerank_by_relevance(query: str, results: list[dict]) -> list[dict]:
    """Reorder results by query-token overlap (title > snippet > content).

    The agent reads results in order, so putting the most relevant page first
    directly improves answer quality — a cheap local stand-in for a reranker.
    """
    if len(results) <= 1:
        return results
    toks = _query_tokens(query)
    if not toks:
        return results

    def score(r: dict) -> float:
        s = 0.0
        title = (r.get("title") or "").lower()
        snippet = (r.get("snippet") or "").lower()
        content = (r.get("content") or "")[:3000].lower()
        for t in toks:
            if t in title:
                s += 3.0
            elif t in snippet:
                s += 1.5
            elif t in content:
                s += 0.5
        return s

    return sorted(results, key=score, reverse=True)


# ---------------------------------------------------------------------------
# Backend 0: Tavily (agent-optimized search API, requires TAVILY_API_KEY)
# ---------------------------------------------------------------------------

async def _search_tavily(query: str, max_results: int, api_key: str) -> list[dict]:
    """Search via Tavily (https://tavily.com). Returns answer + content-rich results."""
    url = "https://api.tavily.com/search"
    payload = {
        "api_key": api_key,
        "query": query,
        "max_results": max_results,
        "search_depth": "advanced",
        "include_answer": True,
        "include_raw_content": False,
    }
    async with httpx.AsyncClient(timeout=12.0, follow_redirects=True, headers={"Accept-Encoding": "identity"}) as client:
        resp = await client.post(url, json=payload)
        resp.raise_for_status()
        data = resp.json()

    results: list[dict] = []
    if data.get("answer"):
        results.append({
            "title": "Tavily Answer",
            "link": "",
            "snippet": data["answer"],
            "answer": True,
        })
    for r in data.get("results", []):
        results.append({
            "title": r.get("title", ""),
            "link": r.get("url", ""),
            "snippet": r.get("content", ""),
            "content": r.get("content", ""),
        })
    return results


# ---------------------------------------------------------------------------
# Backend 1: DuckDuckGo Lite (most stable, minimal JS)
# ---------------------------------------------------------------------------

async def _search_ddg_lite(query: str, max_results: int) -> list[dict]:
    """Search via DuckDuckGo Lite (html.duckduckgo.com/lite)."""
    encoded = urllib.parse.quote_plus(query)
    url = f"https://lite.duckduckgo.com/lite/?q={encoded}"

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/125.0.0.0 Safari/537.36"
        ),
    }

    async with httpx.AsyncClient(timeout=_BACKEND_TIMEOUT, follow_redirects=True, headers={"Accept-Encoding": "identity"}) as client:
        resp = await client.get(url, headers=headers)
        resp.raise_for_status()
        html = resp.text

    return _parse_ddg_lite(html, max_results)


def _parse_ddg_lite(html: str, max_results: int) -> list[dict]:
    """Parse DuckDuckGo Lite HTML results.

    DDG Lite renders results in a <table>. Each result has:
      - A link <a> in a <td class="result-link"> (or just a bare <a> with uddg redirect)
      - A snippet in <td class="result-snippet">
    We try multiple patterns since DDG Lite HTML structure varies over time.
    """
    results = []

    # Pattern 1: class="result-link" (canonical)
    p1 = re.compile(
        r'<a[^>]*class="result-link"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
        re.S | re.I,
    )
    # Pattern 2: any <a> inside a result row that links to uddg (DDG redirect)
    p2 = re.compile(
        r'<a[^>]*href="(https?://[^"]*uddg[^"]*)"[^>]*>(.*?)</a>',
        re.S | re.I,
    )
    # Pattern 3: any <a> with class containing "result"
    p3 = re.compile(
        r'<a[^>]*class="[^"]*result[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
        re.S | re.I,
    )

    snippet_pattern = re.compile(
        r'<td[^>]*class="result-snippet"[^>]*>(.*?)</td>',
        re.S | re.I,
    )
    snippets = snippet_pattern.findall(html)

    # Try patterns in order
    titles_links = p1.findall(html) or p2.findall(html) or p3.findall(html)

    for idx, (link, title) in enumerate(titles_links[:max_results]):
        # Skip DDG internal links
        if "duckduckgo.com" in link and "uddg" not in link:
            continue
        # Decode DDG redirect URLs: //duckduckgo.com/l/?uddg=<real_url>
        if "uddg=" in link:
            uddg_match = re.search(r"uddg=([^&]+)", link)
            if uddg_match:
                link = urllib.parse.unquote(uddg_match.group(1))
        clean_title = _clean_title(title)
        snippet = re.sub(r"<[^>]+>", "", snippets[idx]).strip() if idx < len(snippets) else ""
        if clean_title:
            results.append({"title": clean_title, "link": link, "snippet": snippet})

    # Fallback: generic link parsing if structured parsing fails
    if not results:
        return _parse_generic_links(html, max_results)

    return results


# ---------------------------------------------------------------------------
# Backend 2: DuckDuckGo HTML (original)
# ---------------------------------------------------------------------------

async def _search_ddg_html(query: str, max_results: int) -> list[dict]:
    """Search via DuckDuckGo HTML."""
    encoded = urllib.parse.quote_plus(query)
    url = f"https://html.duckduckgo.com/html/?q={encoded}"

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/125.0.0.0 Safari/537.36"
        ),
    }

    async with httpx.AsyncClient(timeout=_BACKEND_TIMEOUT, follow_redirects=True, headers={"Accept-Encoding": "identity"}) as client:
        resp = await client.get(url, headers=headers)
        resp.raise_for_status()
        html = resp.text

    return _parse_ddg_html(html, max_results)


def _parse_ddg_html(html: str, max_results: int) -> list[dict]:
    """Parse DuckDuckGo HTML results.

    DDG HTML uses class="result__a" for titles and class="result__snippet" for snippets.
    We also try alternative patterns.
    """
    results = []

    # Pattern 1: class="result__a" (canonical)
    p1 = re.compile(
        r'<a[^>]*class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
        re.S | re.I,
    )
    # Pattern 2: uddg redirect links
    p2 = re.compile(
        r'<a[^>]*href="(https?://[^"]*uddg[^"]*)"[^>]*>(.*?)</a>',
        re.S | re.I,
    )

    snippet_pattern = re.compile(
        r'<a[^>]*class="result__snippet"[^>]*>(.*?)</a>',
        re.S | re.I,
    )

    titles_links = p1.findall(html) or p2.findall(html)
    snippets = snippet_pattern.findall(html)

    for idx, (link, title) in enumerate(titles_links[:max_results]):
        if "duckduckgo.com" in link and "uddg" not in link:
            continue
        # Decode DDG redirect URLs
        if "uddg=" in link:
            uddg_match = re.search(r"uddg=([^&]+)", link)
            if uddg_match:
                link = urllib.parse.unquote(uddg_match.group(1))
        clean_title = _clean_title(title)
        snippet = re.sub(r"<[^>]+]", "", snippets[idx]).strip() if idx < len(snippets) else ""
        if clean_title:
            results.append({"title": clean_title, "link": link, "snippet": snippet})

    if not results:
        return _parse_generic_links(html, max_results)

    return results


# ---------------------------------------------------------------------------
# Backend 3: Bing search scrape
# ---------------------------------------------------------------------------

async def _search_bing(query: str, max_results: int) -> list[dict]:
    """Search via Bing (scrape public results page)."""
    encoded = urllib.parse.quote_plus(query)
    url = f"https://www.bing.com/search?q={encoded}&count={max_results}"

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/125.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }

    async with httpx.AsyncClient(timeout=_BACKEND_TIMEOUT, follow_redirects=True, headers={"Accept-Encoding": "identity"}) as client:
        resp = await client.get(url, headers=headers)
        resp.raise_for_status()
        html = resp.text

    return _parse_bing(html, max_results)


def _parse_bing(html: str, max_results: int) -> list[dict]:
    """Parse Bing search results."""
    results = []
    # Bing uses <li class="b_algo"> for organic results. The class may carry
    # extra tokens (e.g. "b_algo b_algo_group"), so match "b_algo..." loosely.
    algo_pattern = re.compile(
        r'<li class="b_algo[^"]*">(.*?)</li>', re.S | re.I,
    )
    link_pattern = re.compile(
        r'<a[^>]*href="(https?://[^"]+)"[^>]*>(.*?)</a>', re.S | re.I,
    )
    snippet_pattern = re.compile(
        r'<p[^>]*>(.*?)</p>', re.S | re.I,
    )

    for block in algo_pattern.findall(html)[:max_results]:
        links = link_pattern.findall(block)
        if not links:
            continue
        href, title = links[0]
        clean_title = _clean_title(title)
        # Get snippet from <p> tags
        snippets = snippet_pattern.findall(block)
        snippet = re.sub(r"<[^>]+>", "", snippets[0]).strip() if snippets else ""
        if clean_title and not href.startswith("https://www.bing.com"):
            results.append({"title": clean_title, "link": href, "snippet": snippet})

    if not results:
        return _parse_generic_links(html, max_results)

    return results


# ---------------------------------------------------------------------------
# Backend 3.5: 360 Search (so.com — China-reliable, no anti-bot wall)
# ---------------------------------------------------------------------------

async def _search_so360(query: str, max_results: int) -> list[dict]:
    """Search via 360 Search (so.com). Reliable from China, unlike Baidu/Sogou
    which now serve anti-bot verify pages to scripted clients."""
    encoded = urllib.parse.quote_plus(query)
    url = f"https://www.so.com/s?q={encoded}"
    async with httpx.AsyncClient(timeout=_BACKEND_TIMEOUT, follow_redirects=True, headers={"Accept-Encoding": "identity"}) as client:
        for ua in _UAS[:2]:
            html = await _get_html(
                client, url,
                {"User-Agent": ua, "Accept-Language": "zh-CN,zh;q=0.9"},
            )
            if not _looks_blocked(html):
                return _parse_so360(html, max_results)
    return []


def _parse_so360(html: str, max_results: int) -> list[dict]:
    """Parse 360 Search results.

    Structure (verified against live HTML):
      <li class="res-list">
        <h3 class="res-title"><a href="https://www.so.com/link?m=..." data-mdurl="http://real-url">Title</a></h3>
        <div class="res-rich"><p class="res-desc">Snippet…</p>…
    The real destination URL lives in ``data-mdurl`` (the href is a redirect).
    """
    results = []
    # Organic result blocks
    blocks = re.findall(r'<li class="res-list[^"]*"[^>]*>(.*?)</li>', html, re.S | re.I)

    for block in blocks[:max_results]:
        # Real URL from data-mdurl, falling back to the redirect href
        m = re.search(r'data-mdurl="([^"]+)"', block)
        link = m.group(1) if m else None
        if not link:
            m = re.search(r'<a[^>]*href="(https?://[^"]+)"', block)
            link = m.group(1) if m else ""
        if not link or "so.com" in link:
            continue
        # Title inside the anchor (strip <em> highlight tags)
        mt = re.search(r'<h3[^>]*>(.*?)</h3>', block, re.S)
        title = re.sub(r"<[^>]+>", "", mt.group(1)).strip() if mt else ""
        title = _clean_title(title)
        if len(title) < 4:
            continue
        # Snippet from .res-desc
        ms = re.search(r'class="res-desc[^"]*"[^>]*>(.*?)</p>', block, re.S)
        snippet = re.sub(r"<[^>]+>", "", ms.group(1)).strip() if ms else ""
        results.append({"title": title, "link": link, "snippet": snippet})

    if not results:
        return _parse_generic_links(html, max_results)
    return results


# ---------------------------------------------------------------------------
# Backend 4: Baidu (China-reliable, reachable when DDG/Bing are blocked)
# ---------------------------------------------------------------------------

_UAS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
]


def _looks_blocked(html: str) -> bool:
    """Heuristic: search engines return a tiny anti-bot/verify page when throttled."""
    if not html or len(html) < 3000:
        return True
    low = html.lower()
    return any(k in low for k in ("antispider", "网络不给力", "请验证", "verify you", "captcha", "dosprotect"))


async def _get_html(client: "httpx.AsyncClient", url: str, headers: dict) -> str:
    """Fetch a search page with a single UA retry; raise on failure."""
    try:
        resp = await client.get(url, headers=headers)
        resp.raise_for_status()
        return resp.text
    except Exception:
        # Retry once with a different UA (helps with intermittent throttling).
        headers = {**headers, "User-Agent": _UAS[2]}
        resp = await client.get(url, headers=headers)
        resp.raise_for_status()
        return resp.text


async def _search_baidu(query: str, max_results: int) -> list[dict]:
    """Search via Baidu (scrape public results page)."""
    encoded = urllib.parse.quote_plus(query)
    url = f"https://www.baidu.com/s?wd={encoded}"
    async with httpx.AsyncClient(timeout=_BACKEND_TIMEOUT, follow_redirects=True, headers={"Accept-Encoding": "identity"}) as client:
        for ua in _UAS[:2]:
            html = await _get_html(
                client, url,
                {"User-Agent": ua, "Accept-Language": "zh-CN,zh;q=0.9"},
            )
            if not _looks_blocked(html):
                return _parse_baidu(html, max_results)
    return []


def _parse_baidu(html: str, max_results: int) -> list[dict]:
    """Parse Baidu results.

    Baidu exposes each organic result's real destination URL in the ``mu``
    attribute of its container, while the visible title sits in an ``<h3
    class="t">`` and the snippet in a ``<div class="c-abstract">``. We pair
    them by document order and only keep links that look like organic results
    (skipping navigation/footer which lack a real ``mu`` URL).
    """
    # Restrict to organic result containers so footer/nav <h3>s are ignored.
    blocks = re.findall(r'<div class="c-container"[^>]*>(.*?)(?:</div>\s*){2}', html, re.S)
    mus = re.findall(r'\bmu="(https?://[^"]+)"', html)
    titles_raw = re.findall(r'<h3[^>]*class="t"[^>]*>(.*?)</h3>', html, re.S)
    titles = [_clean_title(t) for t in titles_raw]
    snippets = re.findall(r'<div class="c-abstract[^"]*"[^>]*>(.*?)</div>', html, re.S)
    snippets = [re.sub(r"<[^>]+>", "", s).strip() for s in snippets]

    results = []
    for i, title in enumerate(titles[:max_results]):
        if not title:
            continue
        link = mus[i] if i < len(mus) else ""
        if not link or "baidu.com" in link:
            continue
        snippet = snippets[i] if i < len(snippets) else ""
        results.append({"title": title, "link": link, "snippet": snippet})
    if not results:
        return _parse_generic_links(html, max_results)
    return results


# ---------------------------------------------------------------------------
# Backend 5: Sogou (secondary China-reliable fallback)
# ---------------------------------------------------------------------------

async def _search_sogou(query: str, max_results: int) -> list[dict]:
    """Search via Sogou (scrape public results page)."""
    encoded = urllib.parse.quote_plus(query)
    url = f"https://www.sogou.com/web?query={encoded}"
    async with httpx.AsyncClient(timeout=_BACKEND_TIMEOUT, follow_redirects=True, headers={"Accept-Encoding": "identity"}) as client:
        for ua in _UAS[:2]:
            html = await _get_html(
                client, url,
                {"User-Agent": ua, "Accept-Language": "zh-CN,zh;q=0.9"},
            )
            if not _looks_blocked(html):
                return _parse_sogou(html, max_results)
    return []


def _parse_sogou(html: str, max_results: int) -> list[dict]:
    """Parse Sogou organic results only (skip footer/nav <h3>s)."""
    # Organic results live inside result wrappers; restrict parsing to those so
    # we don't scoop up footer links.
    blocks = re.findall(r'<div class="(?:vrwrap|rb)[^"]*"[^>]*>(.*?)</div>\s*</div>', html, re.S)
    if not blocks:
        blocks = [html]
    mus = re.findall(r'\bmu="(https?://[^"]+)"', html)
    items = re.findall(r"<h3[^>]*>(.*?)</h3>", html, re.S)
    results = []
    for i, it in enumerate(items[:max_results]):
        m = re.search(r'href="(https?://[^"]+)"', it)
        if not m:
            continue
        title = _clean_title(it)
        link = mus[i] if i < len(mus) else m.group(1)
        if title and "sogou.com" not in link and len(title) > 3:
            results.append({"title": title, "link": link, "snippet": ""})
    if not results:
        return _parse_generic_links(html, max_results)
    return results


# ---------------------------------------------------------------------------
# Fallback: generic link extraction
# ---------------------------------------------------------------------------

def _parse_generic_links(html: str, max_results: int) -> list[dict]:
    """Last-resort: extract any https links with surrounding text as title."""
    results = []
    pattern = re.compile(
        r'<a[^>]*href="(https?://[^"]+)"[^>]*>(.*?)</a>', re.S | re.I,
    )
    seen = set()
    for link, title in pattern.findall(html):
        clean = _clean_title(title)
        # Skip navigation/script links
        skip_domains = ("bing.com", "duckduckgo.com", "microsoft.com", "google.com",
                        "javascript:", "#", "go.microsoft")
        if any(d in link.lower() for d in skip_domains):
            continue
        if clean and len(clean) > 3 and link not in seen:
            seen.add(link)
            results.append({"title": clean, "link": link, "snippet": ""})
            if len(results) >= max_results:
                break
    return results
