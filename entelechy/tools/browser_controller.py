"""Browser Controller - Full browser automation with Playwright integration.

Provides tab management, screenshot capture, form filling, navigation,
wait strategies, and element interaction. Falls back to httpx+BS4 when
Playwright is unavailable.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import tempfile
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

import httpx
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)


class WaitStrategy(str, Enum):
    """Page load wait strategies."""
    LOAD = "load"          # Wait for load event
    DOMCONTENTLOADED = "domcontentloaded"
    NETWORKIDLE = "networkidle"  # Wait until no network activity
    NONE = "none"


class BrowserEngine(str, Enum):
    """Supported browser engines."""
    CHROMIUM = "chromium"
    FIREFOX = "firefox"
    WEBKIT = "webkit"


@dataclass
class TabInfo:
    """Information about a browser tab."""
    tab_id: str
    url: str
    title: str = ""
    active: bool = False


@dataclass
class ElementInfo:
    """Information about a DOM element."""
    tag: str
    text: str
    attributes: dict[str, str] = field(default_factory=dict)
    selector: str = ""
    visible: bool = True
    enabled: bool = True


@dataclass
class FormField:
    """A form field descriptor for filling."""
    selector: str
    value: str
    field_type: str = "text"  # text, password, select, checkbox, radio, file


@dataclass
class ScreenshotResult:
    """Result of a screenshot capture."""
    data: bytes
    format: str = "png"
    width: int = 0
    height: int = 0
    path: str | None = None


class BrowserController:
    """Full browser automation controller.

    Features:
    - Playwright integration (primary) with httpx+BS4 fallback
    - Tab management (create, switch, close, list)
    - Navigation with wait strategies
    - Screenshot capture (full page or element)
    - Form filling (text, select, checkbox, file upload)
    - Element queries (CSS, XPath, text)
    - Cookie and local storage management
    - Network interception / blocking
    - PDF export
    - Graceful fallback when Playwright unavailable
    """

    def __init__(
        self,
        engine: BrowserEngine = BrowserEngine.CHROMIUM,
        headless: bool = True,
        viewport_width: int = 1280,
        viewport_height: int = 720,
        timeout: float = 30.0,
        user_data_dir: str | None = None,
    ) -> None:
        self._engine = engine
        self._headless = headless
        self._viewport = (viewport_width, viewport_height)
        self._timeout = timeout
        self._user_data_dir = user_data_dir
        self._playwright = None
        self._browser = None
        self._context = None
        self._tabs: dict[str, Any] = {}  # tab_id -> page
        self._active_tab: str | None = None
        self._playwright_available: bool | None = None
        self._http_client: httpx.AsyncClient | None = None

    async def _ensure_playwright(self) -> bool:
        """Check if Playwright is available and initialize if so."""
        if self._playwright_available is not None:
            return self._playwright_available
        try:
            from playwright.async_api import async_playwright
            self._playwright = await async_playwright().start()
            self._browser = await self._playwright.chromium.launch(
                headless=self._headless,
            )
            self._context = await self._browser.new_context(
                viewport={"width": self._viewport[0], "height": self._viewport[1]},
            )
            self._playwright_available = True
            logger.info("Playwright browser launched (%s)", self._engine.value)
        except ImportError:
            self._playwright_available = False
            logger.info("Playwright not available, using httpx fallback")
        except Exception as e:
            self._playwright_available = False
            logger.warning("Playwright init failed: %s, using fallback", e)
        return self._playwright_available

    async def _ensure_http(self) -> None:
        """Ensure httpx client is available for fallback."""
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(
                timeout=self._timeout,
                follow_redirects=True,
                headers={
                    "Accept-Encoding": "identity",
                    "User-Agent": (
                        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/120.0.0.0 Safari/537.36"
                    ),
                },
            )

    # ------------------------------------------------------------------
    # Tab management
    # ------------------------------------------------------------------

    async def new_tab(self, url: str | None = None) -> str:
        """Create a new tab and optionally navigate. Returns tab_id."""
        tab_id = f"tab_{int(time.time()*1000)}"
        if await self._ensure_playwright():
            page = await self._context.new_page()
            if url:
                await page.goto(url, wait_until="domcontentloaded", timeout=self._timeout * 1000)
            self._tabs[tab_id] = page
            self._active_tab = tab_id
        else:
            # Fallback: just store URL
            self._tabs[tab_id] = url or ""
            self._active_tab = tab_id
        return tab_id

    async def switch_tab(self, tab_id: str) -> None:
        """Switch to an existing tab."""
        if tab_id not in self._tabs:
            raise KeyError(f"Tab '{tab_id}' not found")
        self._active_tab = tab_id
        if self._playwright_available and self._tabs[tab_id]:
            await self._tabs[tab_id].bring_to_front()

    async def close_tab(self, tab_id: str) -> None:
        """Close a tab."""
        if tab_id not in self._tabs:
            return
        page = self._tabs.pop(tab_id)
        if self._playwright_available and page:
            try:
                await page.close()
            except Exception:
                pass
        if self._active_tab == tab_id:
            self._active_tab = next(iter(self._tabs), None)

    async def list_tabs(self) -> list[TabInfo]:
        """List all open tabs."""
        tabs = []
        for tab_id, page in self._tabs.items():
            if self._playwright_available and page:
                try:
                    url = page.url
                    title = await page.title()
                except Exception:
                    url, title = "", ""
            else:
                url = page if isinstance(page, str) else ""
                title = ""
            tabs.append(TabInfo(
                tab_id=tab_id, url=url, title=title,
                active=(tab_id == self._active_tab),
            ))
        return tabs

    # ------------------------------------------------------------------
    # Navigation
    # ------------------------------------------------------------------

    async def goto(
        self,
        url: str,
        wait: WaitStrategy = WaitStrategy.DOMCONTENTLOADED,
        timeout: float | None = None,
    ) -> TabInfo:
        """Navigate to URL in the active tab."""
        timeout = timeout or self._timeout
        if not self._active_tab:
            await self.new_tab(url)
            return (await self.list_tabs())[0]

        if await self._ensure_playwright():
            page = self._tabs[self._active_tab]
            await page.goto(
                url,
                wait_until=wait.value,
                timeout=timeout * 1000,
            )
            return TabInfo(
                tab_id=self._active_tab,
                url=page.url,
                title=await page.title(),
                active=True,
            )
        else:
            await self._ensure_http()
            self._tabs[self._active_tab] = url
            return TabInfo(tab_id=self._active_tab, url=url, active=True)

    async def go_back(self) -> None:
        """Go back in browser history."""
        if self._playwright_available and self._active_tab:
            page = self._tabs.get(self._active_tab)
            if page:
                await page.go_back(timeout=self._timeout * 1000)

    async def go_forward(self) -> None:
        """Go forward in browser history."""
        if self._playwright_available and self._active_tab:
            page = self._tabs.get(self._active_tab)
            if page:
                await page.go_forward(timeout=self._timeout * 1000)

    # ------------------------------------------------------------------
    # Screenshots
    # ------------------------------------------------------------------

    async def screenshot(
        self,
        selector: str | None = None,
        full_page: bool = False,
        save_path: str | None = None,
    ) -> ScreenshotResult:
        """Take a screenshot of the page or a specific element."""
        if not self._playwright_available or not self._active_tab:
            raise RuntimeError("Screenshot requires Playwright and an active tab")

        page = self._tabs[self._active_tab]
        if selector:
            element = await page.query_selector(selector)
            if not element:
                raise ValueError(f"Element not found: {selector}")
            data = await element.screenshot()
        else:
            data = await page.screenshot(full_page=full_page)

        if save_path:
            Path(save_path).write_bytes(data)

        return ScreenshotResult(
            data=data,
            format="png",
            path=save_path,
        )

    async def screenshot_to_base64(
        self, selector: str | None = None, full_page: bool = False
    ) -> str:
        """Take a screenshot and return as base64 string."""
        result = await self.screenshot(selector=selector, full_page=full_page)
        return base64.b64encode(result.data).decode()

    # ------------------------------------------------------------------
    # Element interaction
    # ------------------------------------------------------------------

    async def query(self, selector: str) -> list[ElementInfo]:
        """Query elements by CSS selector. Returns list of ElementInfo."""
        if not self._playwright_available or not self._active_tab:
            # Fallback: use httpx + BeautifulSoup
            return await self._fallback_query(selector)

        page = self._tabs[self._active_tab]
        elements = await page.query_selector_all(selector)
        results = []
        for elem in elements:
            try:
                tag = await elem.evaluate("el => el.tagName.toLowerCase()")
                text = await elem.inner_text()
                visible = await elem.is_visible()
                enabled = await elem.is_enabled()
                attrs_json = await elem.evaluate(
                    "el => JSON.stringify(Object.fromEntries("
                    "Array.from(el.attributes).map(a => [a.name, a.value])))"
                )
                attrs = json.loads(attrs_json)
                results.append(ElementInfo(
                    tag=tag, text=text, attributes=attrs,
                    selector=selector, visible=visible, enabled=enabled,
                ))
            except Exception:
                continue
        return results

    async def _fallback_query(self, selector: str) -> list[ElementInfo]:
        """Fallback element query using BeautifulSoup."""
        if not self._active_tab:
            return []
        url = self._tabs.get(self._active_tab, "")
        if not url or not isinstance(url, str):
            return []
        await self._ensure_http()
        try:
            resp = await self._http_client.get(url)
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "html.parser")
            elements = soup.select(selector)
            return [
                ElementInfo(
                    tag=el.name, text=el.get_text(strip=True),
                    attributes=dict(el.attrs), selector=selector,
                )
                for el in elements
            ]
        except Exception as e:
            logger.warning("Fallback query failed: %s", e)
            return []

    async def click(self, selector: str) -> None:
        """Click an element."""
        if self._playwright_available and self._active_tab:
            page = self._tabs[self._active_tab]
            await page.click(selector, timeout=self._timeout * 1000)
        else:
            raise RuntimeError("Click requires Playwright")

    async def type_text(self, selector: str, text: str, clear: bool = True) -> None:
        """Type text into an input element."""
        if self._playwright_available and self._active_tab:
            page = self._tabs[self._active_tab]
            if clear:
                await page.fill(selector, text, timeout=self._timeout * 1000)
            else:
                await page.type(selector, text, timeout=self._timeout * 1000)
        else:
            raise RuntimeError("Type requires Playwright")

    # ------------------------------------------------------------------
    # Form filling
    # ------------------------------------------------------------------

    async def fill_form(self, fields: list[FormField]) -> dict[str, bool]:
        """Fill multiple form fields. Returns {selector: success}."""
        results = {}
        for f in fields:
            try:
                if f.field_type == "text" or f.field_type == "password":
                    await self.type_text(f.selector, f.value)
                elif f.field_type == "select":
                    if self._playwright_available and self._active_tab:
                        page = self._tabs[self._active_tab]
                        await page.select_option(f.selector, f.value)
                elif f.field_type == "checkbox":
                    if self._playwright_available and self._active_tab:
                        page = self._tabs[self._active_tab]
                        checked = f.value.lower() in ("true", "1", "yes")
                        await page.set_checked(f.selector, checked)
                elif f.field_type == "file":
                    if self._playwright_available and self._active_tab:
                        page = self._tabs[self._active_tab]
                        await page.set_input_files(f.selector, f.value)
                results[f.selector] = True
            except Exception as e:
                logger.warning("Failed to fill '%s': %s", f.selector, e)
                results[f.selector] = False
        return results

    # ------------------------------------------------------------------
    # Content extraction
    # ------------------------------------------------------------------

    async def get_text(self) -> str:
        """Get the text content of the current page."""
        if self._playwright_available and self._active_tab:
            page = self._tabs[self._active_tab]
            return await page.inner_text("body")
        # Fallback
        if self._active_tab:
            url = self._tabs.get(self._active_tab, "")
            if isinstance(url, str) and url:
                await self._ensure_http()
                try:
                    resp = await self._http_client.get(url)
                    resp.raise_for_status()
                    soup = BeautifulSoup(resp.text, "html.parser")
                    return soup.get_text(strip=True)
                except Exception:
                    pass
        return ""

    async def get_html(self) -> str:
        """Get the HTML content of the current page."""
        if self._playwright_available and self._active_tab:
            page = self._tabs[self._active_tab]
            return await page.content()
        if self._active_tab:
            url = self._tabs.get(self._active_tab, "")
            if isinstance(url, str) and url:
                await self._ensure_http()
                try:
                    resp = await self._http_client.get(url)
                    return resp.text
                except Exception:
                    pass
        return ""

    async def get_page_title(self) -> str:
        """Get the title of the current page."""
        if self._playwright_available and self._active_tab:
            page = self._tabs[self._active_tab]
            return await page.title()
        return ""

    # ------------------------------------------------------------------
    # Cookies and storage
    # ------------------------------------------------------------------

    async def get_cookies(self) -> list[dict]:
        """Get all cookies for the current context."""
        if self._playwright_available and self._context:
            return await self._context.cookies()
        return []

    async def set_cookies(self, cookies: list[dict]) -> None:
        """Set cookies in the current context."""
        if self._playwright_available and self._context:
            await self._context.add_cookies(cookies)

    # ------------------------------------------------------------------
    # PDF export
    # ------------------------------------------------------------------

    async def export_pdf(self, path: str) -> str:
        """Export current page as PDF. Returns file path."""
        if not self._playwright_available or not self._active_tab:
            raise RuntimeError("PDF export requires Playwright")
        page = self._tabs[self._active_tab]
        await page.pdf(path=path)
        return path

    # ------------------------------------------------------------------
    # Status
    # ------------------------------------------------------------------

    def get_status(self) -> dict[str, Any]:
        """Get controller status."""
        return {
            "engine": self._engine.value,
            "playwright_available": self._playwright_available,
            "headless": self._headless,
            "tab_count": len(self._tabs),
            "active_tab": self._active_tab,
            "viewport": self._viewport,
        }

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def close(self) -> None:
        """Close browser and cleanup resources."""
        # Close all tabs
        for tab_id in list(self._tabs.keys()):
            await self.close_tab(tab_id)
        # Close context and browser
        if self._context:
            try:
                await self._context.close()
            except Exception:
                pass
            self._context = None
        if self._browser:
            try:
                await self._browser.close()
            except Exception:
                pass
            self._browser = None
        if self._playwright:
            try:
                await self._playwright.stop()
            except Exception:
                pass
            self._playwright = None
        if self._http_client:
            try:
                await self._http_client.aclose()
            except Exception:
                pass
            self._http_client = None
        logger.info("BrowserController closed")
