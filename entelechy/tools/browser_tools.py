"""Agent-facing browser automation tools (P1-4).

Wrap :class:`entelechy.browser.automation.BrowserEngine` so the agent can drive
a real Chromium instance: open pages, screenshot, click, fill forms and extract
content. Each tool degrades gracefully when Playwright / the browser binary is
missing, returning an actionable message rather than raising.

Screenshots are saved to the generated dir and exposed as a ``screenshot_url``
(/generated/<fname>.png) — the agent only sees a small URL, while the frontend
renders the actual page image inline (Codex-style browser cards).
"""
from __future__ import annotations

import time
from typing import Any

from entelechy.browser.automation import get_engine

_NAG = (
    "浏览器引擎不可用：请先安装 `pip install playwright` 并运行 `playwright install chromium`。"
)


def _status_note() -> dict[str, Any]:
    st = get_engine().status()
    return {"ok": False, "action": "browser", "message": st.message}


async def _shot_url(eng, name: str) -> str:
    """Save a screenshot of the current page; return its /generated/ URL (or "")."""
    try:
        path = await eng.save_screenshot(name)
        import os

        fname = os.path.basename(path)
        return f"/generated/{fname}"
    except Exception:
        return ""


async def browser_navigate(url: str) -> dict[str, Any]:
    """Open a URL in the browser and return the page snapshot (title/url/text/links)."""
    eng = get_engine()
    if not eng.is_available():
        return _status_note()
    snap = await eng.open(url)
    shot = await _shot_url(eng, f"nav_{int(time.time())}")
    return {
        "ok": snap.ok,
        "title": snap.title,
        "url": snap.url,
        "text": snap.text[:2000],
        "links": snap.links[:20],
        "error": snap.error,
        "screenshot_url": shot,
    }


async def browser_back() -> dict[str, Any]:
    """Go back one page in history and return the new page snapshot."""
    eng = get_engine()
    if not eng.status().running:
        return {"ok": False, "message": "请先打开网页。"}
    snap = await eng.act("back")
    shot = await _shot_url(eng, f"back_{int(time.time())}")
    return {"ok": snap.ok, "title": snap.title, "url": snap.url, "error": snap.error, "screenshot_url": shot}


async def browser_forward() -> dict[str, Any]:
    """Go forward one page in history and return the new page snapshot."""
    eng = get_engine()
    if not eng.status().running:
        return {"ok": False, "message": "请先打开网页。"}
    snap = await eng.act("forward")
    shot = await _shot_url(eng, f"fwd_{int(time.time())}")
    return {"ok": snap.ok, "title": snap.title, "url": snap.url, "error": snap.error, "screenshot_url": shot}


async def browser_reload() -> dict[str, Any]:
    """Reload the current page and return the fresh snapshot."""
    eng = get_engine()
    if not eng.status().running:
        return {"ok": False, "message": "请先打开网页。"}
    snap = await eng.act("reload")
    shot = await _shot_url(eng, f"reload_{int(time.time())}")
    return {"ok": snap.ok, "title": snap.title, "url": snap.url, "error": snap.error, "screenshot_url": shot}


async def browser_screenshot(name: str = "shot") -> dict[str, Any]:
    """Capture the current page, save a PNG, and return its /generated/ URL."""
    eng = get_engine()
    if not eng.is_available() or eng.status().running is False:
        return {"ok": False, "message": "请先使用 browser_navigate 打开一个网页。"}
    path = await eng.save_screenshot(name)
    import os

    fname = os.path.basename(path)
    return {"ok": True, "path": path, "screenshot_url": f"/generated/{fname}", "message": f"截图已保存：{fname}"}


async def browser_click(selector: str) -> dict[str, Any]:
    """Click an element matched by CSS selector on the current page."""
    eng = get_engine()
    if not eng.status().running:
        return {"ok": False, "message": "请先打开网页。"}
    snap = await eng.click(selector)
    shot = await _shot_url(eng, f"click_{int(time.time())}")
    return {
        "ok": snap.ok,
        "title": snap.title,
        "url": snap.url,
        "text": snap.text[:1500],
        "error": snap.error,
        "screenshot_url": shot,
    }


async def browser_fill(selector: str, text: str) -> dict[str, Any]:
    """Fill an input (CSS selector) with text on the current page."""
    eng = get_engine()
    if not eng.status().running:
        return {"ok": False, "message": "请先打开网页。"}
    snap = await eng.fill(selector, text)
    shot = await _shot_url(eng, f"fill_{int(time.time())}")
    return {
        "ok": snap.ok,
        "title": snap.title,
        "url": snap.url,
        "error": snap.error,
        "screenshot_url": shot,
    }


async def browser_extract() -> dict[str, Any]:
    """Extract the current page's title, URL, visible text and links."""
    eng = get_engine()
    if not eng.status().running:
        return {"ok": False, "message": "请先打开网页。"}
    snap = await eng.extract()
    return {
        "ok": snap.ok,
        "title": snap.title,
        "url": snap.url,
        "text": snap.text[:3000],
        "links": snap.links[:50],
    }


async def browser_close() -> dict[str, Any]:
    """Close the browser and release resources."""
    eng = get_engine()
    await eng.close()
    return {"ok": True, "message": "浏览器已关闭。"}
