"""Web page fetching tool — retrieves URL content as clean text."""
from __future__ import annotations

import asyncio
import logging
import re
import urllib.parse
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger(__name__)

# Maximum content length to return (1MB)
_MAX_CONTENT_LENGTH = 1_000_000

# Request timeout
_TIMEOUT = 30.0

# Common binary file extensions to skip
_BINARY_EXTENSIONS = frozenset({
    ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".svg", ".ico",
    ".mp3", ".mp4", ".avi", ".mov", ".wmv", ".flv", ".wav",
    ".zip", ".tar", ".gz", ".bz2", ".7z", ".rar",
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".exe", ".dll", ".so", ".dylib", ".bin", ".dmg",
})


def _decode_response_text(resp) -> str:
    """Decode an HTTP response body using header/meta charset with UTF-8 fallback.

    httpx's ``resp.text`` defaults to UTF-8 when the server omits charset, which
    turns GBK/GB18030 Chinese pages (common for government/university sites)
    into mojibake. Prefer header charset, then BOM/<meta charset>, then
    charset_normalizer detection before falling back.
    """
    try:
        raw = resp.content
    except Exception:
        return resp.text
    if not raw:
        return ""
    content_type = resp.headers.get("content-type", "") or ""
    charset = ""
    m = re.search(r"charset=([\w.-]+)", content_type, re.I)
    if m:
        charset = m.group(1)
    if not charset:
        if raw.startswith(b"\xef\xbb\xbf"):
            charset = "utf-8-sig"
        elif raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            charset = "utf-16"
        else:
            head = raw[:4096]
            mm = re.search(rb"<meta[^>]+charset\s*=\s*[\"']?\s*([\w.-]+)", head, re.I)
            if mm:
                charset = mm.group(1).decode("ascii", "ignore")
    if not charset:
        try:
            raw.decode("utf-8")
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            try:
                from charset_normalizer import from_bytes

                best = from_bytes(raw).best()
                if best and best.encoding:
                    charset = best.encoding
            except Exception:
                charset = ""
    if charset:
        try:
            return raw.decode(charset, errors="replace")
        except Exception:
            pass
    return resp.text


def _extract_pdf_text(data: bytes, url: str) -> tuple[str, str, int]:
    """Extract text from PDF bytes via PyMuPDF (fitz). Returns (title, text, pages)."""
    doc = None
    try:
        try:
            import pymupdf as fitz  # type: ignore
        except Exception:
            import fitz  # type: ignore
        doc = fitz.open(stream=data, filetype="pdf")
        parts: list[str] = []
        for idx, page in enumerate(doc):
            try:
                text = page.get_text("text") or ""
            except Exception:
                text = ""
            if text.strip():
                parts.append(f"--- Page {idx + 1} ---\n{text.strip()}")
        meta = doc.metadata or {}
        title = str(meta.get("title") or "").strip()
        if not title:
            title = Path(urllib.parse.urlparse(url).path).stem or "PDF"
        return title, "\n\n".join(parts), int(doc.page_count)
    finally:
        if doc is not None:
            try:
                doc.close()
            except Exception:
                pass


async def web_fetch(
    url: str,
    max_length: int | None = None,
    selector: str | None = None,
    context: dict[str, Any] | None = None,
    main_only: bool = False,
    allow_pdf: bool = False,
) -> dict[str, Any]:
    """Fetch a web page and return its text content.

    Args:
        url: URL to fetch.
        max_length: Maximum content length to return (default 1MB).
        selector: Optional CSS-like selector hint (for future use).
        context: Execution context.
        main_only: If True, try to extract only the page's main content area
            (article / .content / #content / .main / etc.) instead of the
            whole page. Homepages are mostly navigation/news-list noise; this
            gives the agent real paragraphs to answer from.
        allow_pdf: If True, PDF URLs are downloaded and their text extracted
            with PyMuPDF instead of being rejected as binary.

    Returns:
        Dict with url, title, content, status_code.
    """
    max_len = max_length or _MAX_CONTENT_LENGTH

    from entelechy.security.network_policy import BlockedUrlError, safe_async_client, safe_http_get, validate_url

    workspace = (context or {}).get("workspace")
    net_decision = await asyncio.to_thread(
        validate_url, url, resolve_dns=True, workspace=workspace
    )
    if not net_decision.allowed:
        return {
            "success": False,
            "url": url,
            "error": f"Blocked by network policy ({net_decision.code}): {net_decision.reason}",
            "content": None,
        }

    # Skip binary files (PDF can be opted in for text extraction)
    parsed = urllib.parse.urlparse(url)
    path_lower = parsed.path.lower()
    for ext in _BINARY_EXTENSIONS:
        if path_lower.endswith(ext):
            if ext == ".pdf" and allow_pdf:
                continue
            return {
                "success": False,
                "url": url,
                "error": f"Binary file detected ({ext}), skipping fetch",
                "content": None,
            }

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }

    # Rotate UA + add a Referer on retry — many Chinese sites (e.g. Baidu
    # Baike) 403 a bare, foreign-looking UA but serve a browser-like one.
    _UA_ROTATION = [
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
        "(KHTML, like Gecko) Version/17.4 Safari/605.1.15",
    ]

    last_error = None

    for attempt in range(2):
        try:
            if attempt > 0:
                # Second pass: look more like a real browser (newer UA + Referer).
                headers = {
                    **headers,
                    "User-Agent": _UA_ROTATION[attempt - 1],
                    "Referer": f"{parsed.scheme}://{parsed.netloc}/",
                }
            async with safe_async_client(
                timeout=_TIMEOUT,
                headers={"Accept-Encoding": "identity"},
            ) as client:
                resp = await safe_http_get(
                    client,
                    url,
                    headers=headers,
                    max_redirects=5,
                    workspace=workspace,
                )

                if resp.status_code >= 400:
                    if attempt == 0:
                        last_error = f"HTTP {resp.status_code}"
                        continue  # retry with browser-like headers
                    return {
                        "success": False,
                        "url": str(resp.url),
                        "error": f"HTTP {resp.status_code}（目标站点拒绝了访问，可尝试其他来源）",
                        "content": None,
                    }

                content_type = resp.headers.get("content-type", "") or ""
                is_pdf = "pdf" in content_type.lower() or str(resp.url).lower().split("?")[0].endswith(".pdf")
                if is_pdf:
                    if not allow_pdf:
                        return {
                            "success": False,
                            "url": str(resp.url),
                            "error": "Binary file detected (.pdf), skipping fetch",
                            "content": None,
                        }
                    data = resp.content
                    if len(data) > 25 * 1024 * 1024:
                        return {
                            "success": False,
                            "url": str(resp.url),
                            "error": "PDF 文件过大（>25MB），已跳过解析",
                            "content": None,
                        }
                    try:
                        pdf_title, pdf_text, page_count = _extract_pdf_text(data, str(resp.url))
                    except Exception as exc:
                        return {
                            "success": False,
                            "url": str(resp.url),
                            "error": f"PDF 解析失败：{exc}",
                            "content": None,
                        }
                    if len(pdf_text) > max_len:
                        pdf_text = pdf_text[:max_len] + f"\n\n... [truncated, {len(pdf_text)} total chars]"
                    return {
                        "success": True,
                        "url": str(resp.url),
                        "title": pdf_title,
                        "content": pdf_text,
                        "status_code": resp.status_code,
                        "content_length": len(pdf_text),
                        "content_type": "application/pdf",
                        "page_count": page_count,
                    }
                if "text/" not in content_type and "json" not in content_type and "xml" not in content_type:
                    return {
                        "success": False,
                        "url": str(resp.url),
                        "error": f"Non-text content type: {content_type}",
                        "content": None,
                    }

                html = _decode_response_text(resp)
                title = _extract_title(html)
                if main_only:
                    # Preferred path: trafilatura extracts clean, structured
                    # Markdown (headings, paragraphs, tables, links) — the
                    # LLM-ready form. Falls back to the selector heuristics.
                    text = _extract_with_trafilatura(html) or _extract_main_text(html)
                    # Fall back to full-page extraction if neither produced
                    # substantive content.
                    if not text or len(text) < 200:
                        text = _html_to_text(html)
                else:
                    text = _html_to_text(html)

                # Truncate if too long
                if len(text) > max_len:
                    text = text[:max_len] + f"\n\n... [truncated, {len(text)} total chars]"

                return {
                    "success": True,
                    "url": str(resp.url),
                    "title": title,
                    "content": text,
                    "status_code": resp.status_code,
                    "content_length": len(text),
                }

        except BlockedUrlError as exc:
            return {
                "success": False,
                "url": url,
                "error": f"Blocked by network policy ({exc.decision.code}): {exc.decision.reason}",
                "content": None,
            }
        except httpx.TimeoutException as exc:
            last_error = f"Timeout: {exc}"
            logger.warning("web_fetch timeout (attempt %d): %s", attempt + 1, url)
        except httpx.TooManyRedirects as exc:
            last_error = f"Redirect loop: {exc}"
            break
        except (httpx.ConnectError, httpx.DecodingError, httpx.ProxyError) as exc:
            last_error = f"Connection error: {exc}"
            logger.warning("web_fetch connection error (attempt %d): %s", attempt + 1, exc)
        except Exception as exc:
            last_error = str(exc)
            logger.warning("web_fetch error (attempt %d): %s", attempt + 1, exc)

    return {
        "success": False,
        "url": url,
        "error": last_error or "Unknown error",
        "content": None,
    }


# Candidate selectors for the "main content area" of a page. Ordered by
# specificity — the first match with substantive text wins. This lets search
# enrichment pull real paragraphs (about/intro pages) instead of the nav/news
# noise that dominates a site homepage.
_MAIN_SELECTORS = [
    "article",
    ".article-content",
    ".article",
    ".post-content",
    ".entry-content",
    ".main-content",
    ".content",
    ".main",
    "#content",
    "#main",
    ".news-content",
    ".detail-content",
    ".article-body",
    ".page-content",
]


def _extract_with_trafilatura(html: str) -> str:
    """Extract clean, structured Markdown via trafilatura (best quality).

    trafilatura is a pure-Python, dependency-light extraction library tuned for
    news/articles: it drops nav/ads/boilerplate and keeps headings, paragraphs,
    tables and links — exactly the LLM-ready form. Returns "" on any failure so
    callers fall back to the BeautifulSoup heuristics.
    """
    try:
        import trafilatura  # type: ignore
    except Exception:
        return ""
    try:
        out = trafilatura.extract(
            html,
            output_format="markdown",
            include_links=True,
            include_images=False,
            include_tables=True,
            favor_precision=True,
        )
        if not out:
            return ""
        out = re.sub(r"\n{3,}", "\n\n", out).strip()
        return out if len(out) >= 80 else ""
    except Exception as exc:
        logger.debug("trafilatura extraction failed: %s", exc)
        return ""


def _extract_main_text(html: str) -> str:
    """Extract the page's main content area as clean text (best-effort).

    Uses BeautifulSoup when available, else a lightweight regex pass that
    isolates the first deep content container. Returns "" if nothing
    substantive is found so callers can fall back to full-page extraction.
    """
    try:
        from bs4 import BeautifulSoup  # type: ignore

        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style", "nav", "footer", "header", "aside", "form"]):
            tag.decompose()

        best: str | None = None
        for sel in _MAIN_SELECTORS:
            nodes = soup.select(sel)
            for node in nodes:
                text = node.get_text(separator="\n", strip=True)
                text = re.sub(r"\n{3,}", "\n\n", text).strip()
                # Require real body text; skip tiny/noise containers.
                if len(text) >= 200 and (best is None or len(text) > len(best)):
                    best = text
                if len(text) >= 200:
                    break  # first substantive container is enough
            if best:
                break

        if best:
            return best

        # Fallback: whole-body text minus boilerplate (already decomposed above)
        body = soup.get_text(separator="\n", strip=True)
        body = re.sub(r"\n{3,}", "\n\n", body).strip()
        # Keep only the longest contiguous run of lines (skips nav/list blocks)
        return _longest_content_run(body)
    except Exception:
        return ""


def _longest_content_run(text: str, max_len: int = 12000) -> str:
    """Return the longest run of consecutive substantial lines from *text*.

    Homepage HTML converts to hundreds of short nav/news lines; the actual
    article is usually one contiguous block of longer lines. This heuristic
    keeps that block.
    """
    if not text:
        return ""
    lines = [ln.strip() for ln in text.split("\n")]
    best: list[str] = []
    cur: list[str] = []
    for ln in lines:
        if len(ln) >= 12:
            cur.append(ln)
        else:
            if len(cur) > len(best):
                best = cur
            cur = []
    if len(cur) > len(best):
        best = cur
    out = "\n".join(best)[:max_len]
    return out if len(out) >= 80 else text[:max_len]


def _extract_title(html: str) -> str:
    """Extract <title> content from HTML."""
    match = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    if match:
        title = match.group(1).strip()
        # Decode HTML entities
        title = re.sub(r"&amp;", "&", title)
        title = re.sub(r"&lt;", "<", title)
        title = re.sub(r"&gt;", ">", title)
        title = re.sub(r"&quot;", '"', title)
        title = re.sub(r"&#39;", "'", title)
        title = re.sub(r"&nbsp;", " ", title)
        return title[:200]
    return ""


def _html_to_text(html: str) -> str:
    """Convert HTML to clean text, removing tags and scripts.

    This is a lightweight fallback when BeautifulSoup is not available.
    """
    # Remove script and style blocks
    text = re.sub(r"<script[^>]*>.*?</script>", "", html, flags=re.S | re.I)
    text = re.sub(r"<style[^>]*>.*?</style>", "", html, flags=re.S | re.I)
    # Remove HTML comments
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    # Convert common block elements to newlines
    text = re.sub(r"<br\s*/?\s*>", "\n", text, flags=re.I)
    text = re.sub(r"</?(p|div|h[1-6]|li|tr|dt|dd|blockquote|pre)[^>]*>", "\n", text, flags=re.I)
    # Remove remaining tags
    text = re.sub(r"<[^>]+>", "", text)
    # Decode common HTML entities
    text = re.sub(r"&amp;", "&", text)
    text = re.sub(r"&lt;", "<", text)
    text = re.sub(r"&gt;", ">", text)
    text = re.sub(r"&quot;", '"', text)
    text = re.sub(r"&#39;", "'", text)
    text = re.sub(r"&nbsp;", " ", text)
    text = re.sub(r"&#(\d+);", lambda m: chr(int(m.group(1))), text)
    # Collapse whitespace
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# Try to use BeautifulSoup if available for better parsing
try:
    from bs4 import BeautifulSoup  # type: ignore

    def _html_to_text(html: str) -> str:  # type: ignore[misc]
        """Convert HTML to clean text using BeautifulSoup (better quality)."""
        try:
            soup = BeautifulSoup(html, "html.parser")
            # Remove script and style elements
            for tag in soup(["script", "style", "nav", "footer", "header"]):
                tag.decompose()
            text = soup.get_text(separator="\n", strip=True)
            # Collapse excessive newlines
            text = re.sub(r"\n{3,}", "\n\n", text)
            return text.strip()
        except Exception:
            # Fallback to regex-based parser
            return _html_to_text_fallback(html)

    def _html_to_text_fallback(html: str) -> str:
        """Regex-based fallback."""
        text = re.sub(r"<script[^>]*>.*?</script>", "", html, flags=re.S | re.I)
        text = re.sub(r"<style[^>]*>.*?</style>", "", text, flags=re.S | re.I)
        text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
        text = re.sub(r"<br\s*/?\s*>", "\n", text, flags=re.I)
        text = re.sub(r"</?(p|div|h[1-6]|li|tr|dt|dd|blockquote|pre)[^>]*>", "\n", text, flags=re.I)
        text = re.sub(r"<[^>]+>", "", text)
        text = re.sub(r"&amp;", "&", text)
        text = re.sub(r"&lt;", "<", text)
        text = re.sub(r"&gt;", ">", text)
        text = re.sub(r"&quot;", '"', text)
        text = re.sub(r"&#39;", "'", text)
        text = re.sub(r"&nbsp;", " ", text)
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()

except ImportError:
    pass
