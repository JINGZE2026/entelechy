"""Browser automation tool — WebBridge (CDP) with httpx+BeautifulSoup fallback."""
from __future__ import annotations

import base64
import logging
import tempfile
from pathlib import Path
from typing import Any

import httpx
from bs4 import BeautifulSoup

from entelechy.security.browser_policy import browser_permission_blocked, check_browser_url

logger = logging.getLogger(__name__)

WEBBRIDGE_URL = "http://127.0.0.1:10086/command"


def _is_webbridge_available() -> bool:
    """Check if Kimi WebBridge is running."""
    try:
        import urllib.request
        with urllib.request.urlopen(WEBBRIDGE_URL, timeout=0.5) as resp:
            return resp.status == 200
    except Exception:
        return False


async def _webbridge_command(action: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    """Send a CDP-style command to Kimi WebBridge."""
    payload = {"action": action, "args": args or {}}
    async with httpx.AsyncClient(timeout=30.0, headers={"Accept-Encoding": "identity"}) as client:
        resp = await client.post(WEBBRIDGE_URL, json=payload)
        resp.raise_for_status()
        return resp.json()


async def _fallback_fetch(url: str) -> dict[str, Any]:
    """Lightweight static fetch using httpx + BeautifulSoup."""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
    }
    async with httpx.AsyncClient(timeout=15.0, follow_redirects=True, headers={"Accept-Encoding": "identity"}) as client:
        resp = await client.get(url, headers=headers)
        resp.raise_for_status()
        html = resp.text

    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.string.strip() if soup.title and soup.title.string else ""
    text = soup.get_text(separator="\n", strip=True)
    links = [{"text": a.get_text(strip=True), "href": a.get("href", "")} for a in soup.find_all("a")]
    return {
        "url": url,
        "title": title,
        "text": text[:5000] if text else "",
        "links": links[:20],
        "html_length": len(html),
    }


async def browser_navigate(
    url: str,
    wait_for: str | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Navigate to a URL.

    Args:
        url: Target URL.
        wait_for: CSS selector to wait for (WebBridge only).
        context: Execution context.

    Returns:
        Dict with page info.
    """
    denial = check_browser_url(url)
    if denial:
        return {"success": False, "blocked": True, "error": denial}
    if _is_webbridge_available():
        try:
            result = await _webbridge_command("navigate", {"url": url})
            logger.info("WebBridge navigate: %s", url)
            return result
        except Exception as exc:
            logger.warning("WebBridge navigate failed, falling back: %s", exc)
    else:
        logger.info("WebBridge unavailable, using httpx fallback for navigate")

    return await _fallback_fetch(url)


async def browser_click(
    selector: str,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Click an element by CSS selector.

    Args:
        selector: CSS selector for the element.
        context: Execution context.

    Returns:
        Dict with success status.
    """
    denial = browser_permission_blocked("click")
    if denial:
        return {"success": False, "blocked": True, "error": denial}
    if _is_webbridge_available():
        try:
            result = await _webbridge_command("click", {"selector": selector})
            logger.info("WebBridge click: %s", selector)
            return result
        except Exception as exc:
            logger.warning("WebBridge click failed, falling back: %s", exc)
    else:
        logger.info("WebBridge unavailable, click not supported in fallback mode")

    return {
        "success": False,
        "error": "Click requires WebBridge. Static fallback does not support click.",
    }


async def browser_fill(
    selector: str,
    value: str,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Fill an input field by CSS selector.

    Args:
        selector: CSS selector for the input element.
        value: Text to fill.
        context: Execution context.

    Returns:
        Dict with success status.
    """
    denial = browser_permission_blocked("fill")
    if denial:
        return {"success": False, "blocked": True, "error": denial}
    if _is_webbridge_available():
        try:
            result = await _webbridge_command("fill", {"selector": selector, "value": value})
            logger.info("WebBridge fill: %s", selector)
            return result
        except Exception as exc:
            logger.warning("WebBridge fill failed, falling back: %s", exc)
    else:
        logger.info("WebBridge unavailable, fill not supported in fallback mode")

    return {
        "success": False,
        "error": "Fill requires WebBridge. Static fallback does not support fill.",
    }


async def browser_screenshot(
    selector: str | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Take a screenshot of the page or an element.

    Args:
        selector: Optional CSS selector to screenshot a specific element.
        context: Execution context.

    Returns:
        Dict with screenshot path or base64 data.
    """
    if _is_webbridge_available():
        try:
            result = await _webbridge_command("screenshot", {"selector": selector} if selector else {})
            logger.info("WebBridge screenshot taken")
            # If result contains base64 image data, save to temp file
            if isinstance(result, dict) and "data" in result:
                b64 = result["data"]
                img_bytes = base64.b64decode(b64)
                tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
                tmp.write(img_bytes)
                tmp.close()
                return {"success": True, "path": tmp.name}
            return result
        except Exception as exc:
            logger.warning("WebBridge screenshot failed, falling back: %s", exc)
    else:
        logger.info("WebBridge unavailable, screenshot not supported in fallback mode")

    return {
        "success": False,
        "error": "Screenshot requires WebBridge. Static fallback does not support screenshots.",
    }


async def browser_extract(
    selector: str | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Extract structured data from the current page.

    Args:
        selector: Optional CSS selector to scope extraction.
        context: Execution context.

    Returns:
        Dict with extracted text, links, and page metadata.
    """
    if _is_webbridge_available():
        try:
            result = await _webbridge_command("snapshot", {})
            logger.info("WebBridge snapshot extracted")
            # Parse accessibility tree if present
            if isinstance(result, dict):
                return {
                    "success": True,
                    "title": result.get("title", ""),
                    "url": result.get("url", ""),
                    "elements": result.get("elements", []),
                    "raw": result,
                }
            return {"success": True, "raw": result}
        except Exception as exc:
            logger.warning("WebBridge extract failed, falling back: %s", exc)
    else:
        logger.info("WebBridge unavailable, using httpx fallback for extract")

    # Fallback: extract from the last navigated URL stored in context or do a generic empty extraction
    last_url = (context or {}).get("last_url", "")
    if last_url:
        denial = check_browser_url(last_url)
        if denial:
            return {"success": False, "blocked": True, "error": denial}
        data = await _fallback_fetch(last_url)
        return {"success": True, **data}

    return {
        "success": False,
        "error": "No page loaded. Call browser_navigate first.",
    }


async def browser_close(context: dict[str, Any] | None = None) -> dict[str, Any]:
    """Close the current browser session.

    WebBridge is a connectionless CDP proxy, so there is nothing to tear down
    beyond releasing the local httpx pool. Returns a status object.
    """
    return {
        "success": True,
        "closed": True,
        "note": "WebBridge is connectionless; no persistent session to close.",
    }
