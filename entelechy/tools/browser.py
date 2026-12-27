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


def _engine():
    """P1-4：内置真浏览器引擎（Playwright/Chromium worker）。未安装时返回 None。"""
    try:
        from entelechy.browser.automation import get_engine

        return get_engine()
    except Exception:
        return None


def _engine_ready() -> bool:
    """引擎可用且 Chromium 已就位（可以做真正的页面操作）。"""
    eng = _engine()
    if eng is None:
        return False
    try:
        st = eng.status()
        return bool(st.available and st.browser_installed)
    except Exception:
        return False


def _engine_running() -> bool:
    eng = _engine()
    if eng is None:
        return False
    try:
        st = eng.status()
        return bool(st.available and st.browser_installed and st.running)
    except Exception:
        return False


def _native_available() -> bool:
    """P1-4 前端中继：桌面端 WKWebView「网页」标签的中继通道是否在线。"""
    try:
        from entelechy.tools.native_browser import native_available

        return native_available()
    except Exception:
        return False


async def _native_wait_for(selector: str, timeout: float = 10.0) -> bool:
    """在原生网页标签里轮询等待元素出现（browser_navigate 的 wait_for 参数）。"""
    import asyncio

    from entelechy.tools.native_browser import native_exists

    deadline = asyncio.get_running_loop().time() + max(0.5, float(timeout))
    while True:
        res = await native_exists(selector)
        if res.get("ok") and res.get("found"):
            return True
        if asyncio.get_running_loop().time() >= deadline:
            return False
        await asyncio.sleep(0.3)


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
    from entelechy.security.network_policy import BlockedUrlError, safe_http_get

    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=False, headers={"Accept-Encoding": "identity"}) as client:
            resp = await safe_http_get(client, url, headers=headers)
            resp.raise_for_status()
            html = resp.text
    except BlockedUrlError as exc:
        return {"success": False, "blocked": True, "error": f"Blocked by network policy ({exc.decision.code}): {exc.decision.reason}"}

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
    from entelechy.security.network_policy import validate_url

    net_decision = validate_url(url, resolve_dns=True)
    if not net_decision.allowed:
        return {
            "success": False,
            "blocked": True,
            "error": f"Blocked by network policy ({net_decision.code}): {net_decision.reason}",
        }
    # P1-4 前端中继：优先驱动桌面端可见的 WKWebView「网页」标签（带登录态）
    if _native_available():
        try:
            from entelechy.tools.native_browser import native_navigate

            snap = await native_navigate(url)
            if snap.get("ok"):
                if wait_for:
                    await _native_wait_for(wait_for, timeout=10.0)
                logger.info("Native WKWebView navigate: %s", url)
                return {
                    "success": True,
                    "engine": "native",
                    "url": snap.get("url") or url,
                    "title": snap.get("title") or "",
                    "text": (snap.get("text") or "")[:5000],
                    "links": (snap.get("links") or [])[:20],
                    "html_length": int(snap.get("html_length") or 0),
                }
            logger.warning("Native navigate failed: %s", snap.get("error"))
        except Exception as exc:
            logger.warning("Native navigate error, falling back: %s", exc)
    # P1-4：其次真实浏览器引擎（Playwright/Chromium），能真正渲染/登录/执行 JS
    if _engine_ready():
        try:
            from entelechy.browser.automation import get_engine

            snap = await get_engine().open(url)
            if snap.ok:
                logger.info("Playwright navigate: %s", url)
                return {
                    "success": True,
                    "engine": "playwright",
                    "url": snap.url or url,
                    "title": snap.title,
                    "text": (snap.text or "")[:5000],
                    "links": (snap.links or [])[:20],
                    "html_length": len(snap.html or ""),
                }
            logger.warning("Playwright navigate failed: %s", snap.error)
        except Exception as exc:
            logger.warning("Playwright navigate error, falling back: %s", exc)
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
    if _native_available():
        try:
            from entelechy.tools.native_browser import native_click

            snap = await native_click(selector)
            if snap.get("ok"):
                logger.info("Native WKWebView click: %s", selector)
                return {
                    "success": True,
                    "engine": "native",
                    "url": snap.get("url") or "",
                    "title": snap.get("title") or "",
                    "text": (snap.get("text") or "")[:1500],
                }
            logger.warning("Native click failed: %s", snap.get("error"))
        except Exception as exc:
            logger.warning("Native click error, falling back: %s", exc)
    if _engine_running():
        try:
            from entelechy.browser.automation import get_engine

            snap = await get_engine().act("click", selector)
            logger.info("Playwright click: %s", selector)
            return {
                "success": snap.ok,
                "engine": "playwright",
                "url": snap.url,
                "title": snap.title,
                "text": (snap.text or "")[:1500],
                **({"error": snap.error} if not snap.ok else {}),
            }
        except Exception as exc:
            logger.warning("Playwright click error, falling back: %s", exc)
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
    if _native_available():
        try:
            from entelechy.tools.native_browser import native_fill

            snap = await native_fill(selector, value)
            if snap.get("ok"):
                logger.info("Native WKWebView fill: %s", selector)
                return {
                    "success": True,
                    "engine": "native",
                    "url": snap.get("url") or "",
                    "title": snap.get("title") or "",
                }
            logger.warning("Native fill failed: %s", snap.get("error"))
        except Exception as exc:
            logger.warning("Native fill error, falling back: %s", exc)
    if _engine_running():
        try:
            from entelechy.browser.automation import get_engine

            snap = await get_engine().act("fill", selector, value)
            logger.info("Playwright fill: %s", selector)
            return {
                "success": snap.ok,
                "engine": "playwright",
                "url": snap.url,
                "title": snap.title,
                **({"error": snap.error} if not snap.ok else {}),
            }
        except Exception as exc:
            logger.warning("Playwright fill error, falling back: %s", exc)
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
    if _engine_running():
        try:
            from entelechy.browser.automation import get_engine

            path = await get_engine().save_screenshot(selector or "browser")
            logger.info("Playwright screenshot: %s", path)
            return {"success": True, "engine": "playwright", "path": path, "filename": Path(path).name}
        except Exception as exc:
            logger.warning("Playwright screenshot error, falling back: %s", exc)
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
    if _native_available():
        try:
            from entelechy.tools.native_browser import native_page_snapshot

            snap = await native_page_snapshot(selector)
            if snap.get("ok"):
                logger.info("Native WKWebView extract: %s", snap.get("url"))
                return {
                    "success": True,
                    "engine": "native",
                    "title": snap.get("title") or "",
                    "url": snap.get("url") or "",
                    "text": (snap.get("text") or "")[:5000],
                    "links": (snap.get("links") or [])[:50],
                    "elements": [],
                }
            logger.warning("Native extract failed: %s", snap.get("error"))
        except Exception as exc:
            logger.warning("Native extract error, falling back: %s", exc)
    if _engine_running():
        try:
            from entelechy.browser.automation import get_engine

            snap = await get_engine().act("extract")
            if snap.ok:
                logger.info("Playwright extract: %s", snap.url)
                return {
                    "success": True,
                    "engine": "playwright",
                    "title": snap.title,
                    "url": snap.url,
                    "text": (snap.text or "")[:5000],
                    "links": (snap.links or [])[:50],
                    "elements": [],
                }
            logger.warning("Playwright extract failed: %s", snap.error)
        except Exception as exc:
            logger.warning("Playwright extract error, falling back: %s", exc)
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

    原生中继在线时先关闭桌面端网页标签；Playwright 引擎在运行则一并收尾。
    WebBridge 是无连接 CDP 代理，无需额外释放。返回状态对象。
    """
    closed_native = False
    if _native_available():
        try:
            from entelechy.tools.native_browser import native_close

            res = await native_close()
            closed_native = bool(res.get("ok"))
            if closed_native:
                logger.info("Native WKWebView tab closed")
        except Exception as exc:
            logger.warning("Native close error: %s", exc)
    if _engine_ready():
        try:
            from entelechy.browser.automation import get_engine

            await get_engine().close()
            logger.info("Playwright browser closed")
            return {"success": True, "closed": True, "engine": "playwright"}
        except Exception as exc:
            logger.warning("Playwright close error: %s", exc)
    if closed_native:
        return {"success": True, "closed": True, "engine": "native"}
    return {
        "success": True,
        "closed": True,
        "note": "WebBridge is connectionless; no persistent session to close.",
    }
