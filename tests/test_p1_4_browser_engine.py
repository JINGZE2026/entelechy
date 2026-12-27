"""P1-4: browser_* 工具接入真实浏览器引擎（Playwright/Chromium）的守卫测试。

验证：
  * 引擎可用时 browser_navigate / click / fill / extract / screenshot / close
    直接驱动真实浏览器（返回 engine="playwright" 与页面数据）；
  * browser_interact 的 click/fill/scroll/execute_js/snapshot/wait_for_element/submit_form
    走同一个真实浏览器会话；
  * 引擎不可用时退回原有 WebBridge / 静态抓取链路（行为不回归）。
"""
from __future__ import annotations

import json

import pytest

from entelechy.browser.automation import BrowserStatus, PageSnapshot


class FakeEngine:
    """记录调用的假引擎：不启动 Chromium，只验证工具层的编排。"""

    def __init__(self, *, running: bool = True, available: bool = True, ok: bool = True) -> None:
        self.running = running
        self.available = available
        self.ok = ok
        self.calls: list[tuple] = []

    def status(self) -> BrowserStatus:
        return BrowserStatus(
            available=self.available,
            browser_installed=self.available,
            running=self.running,
            message="fake",
        )

    def _snap(self, **kw) -> PageSnapshot:
        base = dict(
            title="Example Domain",
            url="https://example.com/",
            text="hello world",
            html="<html></html>",
            links=["https://example.com/a", "https://example.com/b"],
            screenshot="",
            ok=self.ok,
            error="" if self.ok else "boom",
        )
        base.update(kw)
        return PageSnapshot(**base)

    async def open(self, url: str) -> PageSnapshot:
        self.calls.append(("open", url))
        return self._snap(url=url)

    async def act(self, action: str, target: str = "", value: str = "") -> PageSnapshot:
        self.calls.append(("act", action, target, value))
        return self._snap()

    async def execute_js(self, code: str) -> dict:
        self.calls.append(("js", code))
        if "JSON.stringify({ok: true, filled" in code:
            return {"result": json.dumps({"ok": True, "filled": ["#q"]})}
        if "!!document.querySelector" in code:
            return {"result": "True"}
        return {"result": "42"}

    async def save_screenshot(self, name: str = "shot", full_page: bool = True) -> str:
        self.calls.append(("screenshot", name))
        return "/tmp/fake-shot.png"

    async def close(self) -> None:
        self.calls.append(("close",))


@pytest.fixture
def fake_engine(monkeypatch):
    eng = FakeEngine()
    monkeypatch.setattr("entelechy.browser.automation.get_engine", lambda: eng)
    monkeypatch.setattr("entelechy.tools.browser._is_webbridge_available", lambda: False)
    return eng


@pytest.mark.asyncio
async def test_navigate_uses_real_engine(fake_engine: FakeEngine):
    from entelechy.tools.browser import browser_navigate

    out = await browser_navigate("https://example.com")
    assert out["success"] is True
    assert out["engine"] == "playwright"
    assert out["title"] == "Example Domain"
    assert out["text"] == "hello world"
    assert out["links"] == ["https://example.com/a", "https://example.com/b"]
    assert ("open", "https://example.com") in fake_engine.calls


@pytest.mark.asyncio
async def test_click_fill_extract_screenshot_close_use_engine(fake_engine: FakeEngine):
    from entelechy.tools.browser import (
        browser_click,
        browser_close,
        browser_extract,
        browser_fill,
        browser_screenshot,
    )

    clicked = await browser_click("#submit")
    assert clicked["success"] is True and clicked["engine"] == "playwright"
    assert ("act", "click", "#submit", "") in fake_engine.calls

    filled = await browser_fill("#q", "hello")
    assert filled["success"] is True and filled["engine"] == "playwright"
    assert ("act", "fill", "#q", "hello") in fake_engine.calls

    extracted = await browser_extract()
    assert extracted["success"] is True
    assert extracted["title"] == "Example Domain"
    assert extracted["text"] == "hello world"
    assert extracted["links"]

    shot = await browser_screenshot()
    assert shot["success"] is True
    assert shot["path"] == "/tmp/fake-shot.png"
    assert shot["filename"] == "fake-shot.png"

    closed = await browser_close()
    assert closed["success"] is True and closed["closed"] is True
    assert ("close",) in fake_engine.calls


@pytest.mark.asyncio
async def test_engine_failure_reports_error_not_fake_success(monkeypatch):
    eng = FakeEngine(ok=False)
    monkeypatch.setattr("entelechy.browser.automation.get_engine", lambda: eng)
    from entelechy.tools.browser import browser_click

    out = await browser_click("#missing")
    assert out["success"] is False
    assert out["error"] == "boom"


@pytest.mark.asyncio
async def test_engine_unavailable_falls_back_to_static_fetch(monkeypatch):
    from entelechy.tools import browser as browser_mod

    eng = FakeEngine(available=False, running=False)
    monkeypatch.setattr("entelechy.browser.automation.get_engine", lambda: eng)
    monkeypatch.setattr(browser_mod, "_is_webbridge_available", lambda: False)

    async def _fake_fetch(url: str):
        return {"url": url, "title": "static", "text": "t", "links": [], "html_length": 10}

    monkeypatch.setattr(browser_mod, "_fallback_fetch", _fake_fetch)
    out = await browser_mod.browser_navigate("https://example.com")
    assert out["title"] == "static"
    assert "engine" not in out
    assert eng.calls == []


@pytest.mark.asyncio
async def test_interact_merged_tool_drives_engine(fake_engine: FakeEngine):
    from entelechy.tools.web_enhanced import (
        web_form_submit,
        web_interact,
        web_take_snapshot,
        web_wait_for_element,
    )

    js = await web_interact(action="execute_js", value="1 + 41")
    assert js["success"] is True and js["engine"] == "playwright"
    assert js["result"] == "42"

    scrolled = await web_interact(action="scroll", value="300")
    assert scrolled["success"] is True
    assert ("act", "scroll", "down", "300") in fake_engine.calls

    snap = await web_take_snapshot()
    assert snap["success"] is True and snap["method"] == "playwright"
    assert snap["snapshot"]["title"] == "Example Domain"

    waited = await web_wait_for_element("#ready", timeout=1)
    assert waited["success"] is True

    submitted = await web_form_submit("#f", {"#q": "hello"})
    assert submitted["success"] is True
    assert submitted["fields_filled"] == 1
