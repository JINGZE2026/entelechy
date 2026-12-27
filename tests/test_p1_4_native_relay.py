"""P1-4 前端中继守卫：让 Agent 直接驱动桌面端 WKWebView「网页」标签。

覆盖：
  * 进程级命令队列（长轮询领取 / 结果回传 / 超时 / 存活窗口）；
  * /browser/native/next、/browser/native/result 与 /browser/status 暴露中继状态；
  * 前端在线时 browser_* / browser_interact 走 native 中继（engine="native"）；
  * 中继报错或离线时回退原有 Playwright / WebBridge / 静态抓取链路。
"""
from __future__ import annotations

import asyncio
import concurrent.futures

import pytest

from entelechy.tools import native_browser as nb


@pytest.fixture(autouse=True)
def _fresh_relay():
    nb.reset_relay()
    yield
    nb.reset_relay()


def _page(url: str = "https://example.com/", title: str = "Example Domain") -> dict:
    return {
        "ok": True,
        "result": {
            "url": url,
            "title": title,
            "text": "hello native world",
            "links": ["https://example.com/a", "https://example.com/b"],
            "html_length": 1234,
        },
    }


def _make_frontend_handler(page: dict | None = None, *, fail_navigate: bool = False):
    """假桌面前端：按脚本特征回传结果，验证 Python 侧编排而不启动 WKWebView。"""

    page = page or {
        "url": "https://example.com/",
        "title": "Example Domain",
        "text": "hello native world",
        "links": ["https://example.com/a", "https://example.com/b"],
        "html_length": 1234,
    }

    def handle(op: dict) -> tuple[bool, object, str]:
        kind = op.get("op")
        args = op.get("args") or {}
        if kind == "navigate":
            if fail_navigate:
                return False, None, "navigation failed"
            return True, page, ""
        if kind == "close":
            return True, {"closed": True}, ""
        if kind == "eval":
            script = str(args.get("script") or "")
            if "el.click()" in script:
                return True, {"ok": True, "url": page["url"], "title": page["title"]}, ""
            if "const filled = [];" in script:
                return True, {"ok": True, "filled": ["#q"]}, ""
            if "const __result = eval(" in script:
                return True, {"ok": True, "result": "42"}, ""
            if "window.scrollBy" in script:
                return True, {"ok": True, "scrollY": 120}, ""
            if "found = !!document.querySelector" in script:
                return True, {"found": True}, ""
            if "Object.fromEntries(Object.entries(selectors)" in script:
                return True, {"title": [{"text": "Example Domain", "html": "<h1>Example</h1>", "href": None, "value": None, "attributes": {}}]}, ""
            if "document.title || ''" in script and "links:" in script:
                return True, page, ""
            if "el.dispatchEvent(new Event('input'" in script:
                return True, {"ok": True, "url": page["url"], "title": page["title"], "value": "hello"}, ""
            return False, None, "unexpected script"
        return False, None, f"unknown op: {kind}"

    return handle


async def _run_frontend(handler, *, until: asyncio.Event | None = None):
    """后台假前端：长轮询领取命令并回传结果，直到 until 被 set 或任务取消。"""
    relay = nb.get_relay()
    while True:
        if until is not None and until.is_set():
            return
        op = await relay.wait_next(0.05)
        if op is None:
            continue
        ok, result, error = handler(op)
        relay.resolve(op["id"], ok, result, error)


async def _start_frontend(handler):
    """启动假前端并标记在线（模拟桌面端已在长轮询）。"""
    relay = nb.get_relay()
    relay.note_poll()
    task = asyncio.create_task(_run_frontend(handler))
    await asyncio.sleep(0)
    return task


@pytest.mark.asyncio
async def test_relay_queue_and_liveness():
    relay = nb.get_relay()
    assert relay.frontend_alive() is False

    async def poll():
        return await relay.wait_next(0.3)

    poll_task = asyncio.create_task(poll())
    await asyncio.sleep(0.05)
    assert relay.frontend_alive() is True  # 长轮询等待期间持续刷新存活
    call_task = asyncio.create_task(relay.call("eval", {"script": "1+1"}, timeout=2.0))
    op = await poll_task
    assert op is not None and op["op"] == "eval" and op["args"] == {"script": "1+1"}
    assert relay.resolve(op["id"], True, {"value": 2}, "") is True
    res = await call_task
    assert res == {"ok": True, "result": {"value": 2}, "error": ""}
    # 重复回传同一命令返回 False（不会重复完成 future）
    assert relay.resolve(op["id"], True, 1, "") is False


@pytest.mark.asyncio
async def test_relay_call_timeout_returns_error():
    relay = nb.get_relay()
    out = await relay.call("eval", {"script": "1"}, timeout=0.15)
    assert out["ok"] is False
    assert out.get("timeout") is True
    assert "超时" in out["error"]


def test_api_native_next_and_result_and_status(monkeypatch):
    from fastapi.testclient import TestClient

    from entelechy import api_server
    from entelechy.browser.automation import BrowserStatus

    class FakeEngine:
        def status(self):
            return BrowserStatus(available=False, browser_installed=False, running=False, message="off")

    monkeypatch.setattr(api_server, "get_browser_engine", lambda: FakeEngine())
    previous = api_server._api_state.get("config")
    api_server._api_state["config"] = api_server.AgentConfig()
    try:
        client = TestClient(api_server.create_app())

        status = client.get("/browser/status")
        assert status.status_code == 200
        body = status.json()
        assert body["native"]["frontend_connected"] is False
        assert body["native"]["pending"] == 0

        # 空队列长轮询立即返回（wait=0）
        empty = client.get("/browser/native/next?wait=0")
        assert empty.status_code == 200 and empty.json()["op"] is None

        # 入队后 next 能领取到命令
        relay = nb.get_relay()
        fut: concurrent.futures.Future = concurrent.futures.Future()
        relay._pending["cmd-1"] = fut
        relay._queue.put({"id": "cmd-1", "op": "eval", "args": {"script": "1"}})
        polled = client.get("/browser/native/next?wait=0")
        assert polled.status_code == 200
        assert polled.json()["op"]["id"] == "cmd-1"

        # 结果回传完成 pending future
        posted = client.post("/browser/native/result", json={"id": "cmd-1", "ok": True, "result": {"value": 42}})
        assert posted.status_code == 200 and posted.json()["resolved"] is True
        assert fut.result() == {"ok": True, "result": {"value": 42}, "error": ""}

        assert client.post("/browser/native/result", json={"ok": True}).status_code == 400

        # 桌面端轮询过 → 状态可见（用 wait=0 刷新存活）
        after = client.get("/browser/native/next?wait=0")
        assert after.status_code == 200
        status2 = client.get("/browser/status").json()
        assert status2["native"]["frontend_connected"] is True
    finally:
        if previous is None:
            api_server._api_state.pop("config", None)
        else:
            api_server._api_state["config"] = previous


@pytest.mark.asyncio
async def test_browser_tools_use_native_relay_when_frontend_online(monkeypatch):
    from entelechy.tools import browser as browser_mod

    handler = _make_frontend_handler()
    seen_ops: list[str] = []

    def recording_handler(op: dict):
        seen_ops.append(str(op.get("op")))
        return handler(op)

    task = await _start_frontend(recording_handler)
    try:
        nav = await browser_mod.browser_navigate("https://example.com")
        assert nav["success"] is True and nav["engine"] == "native"
        assert nav["title"] == "Example Domain"
        assert nav["url"] == "https://example.com/"
        assert nav["text"] == "hello native world"
        assert nav["links"][:2] == ["https://example.com/a", "https://example.com/b"]

        clicked = await browser_mod.browser_click("#submit")
        assert clicked["success"] is True and clicked["engine"] == "native"
        assert clicked["url"] == "https://example.com/"

        filled = await browser_mod.browser_fill("#q", "hello")
        assert filled["success"] is True and filled["engine"] == "native"

        extracted = await browser_mod.browser_extract()
        assert extracted["success"] is True and extracted["engine"] == "native"
        assert extracted["title"] == "Example Domain"
        assert extracted["text"] == "hello native world"

        closed = await browser_mod.browser_close()
        assert closed["success"] is True and closed["closed"] is True
        assert "close" in seen_ops  # 原生中继确实收到了关闭命令
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


@pytest.mark.asyncio
async def test_browser_interact_uses_native_relay(monkeypatch):
    from entelechy.tools import web_enhanced as web_mod

    monkeypatch.setattr(web_mod, "_is_webbridge_available", lambda: False)
    handler = _make_frontend_handler()
    task = await _start_frontend(handler)
    try:
        js = await web_mod.web_interact(action="execute_js", value="1 + 41")
        assert js["success"] is True and js["engine"] == "native"
        assert js["result"] == "42"

        scrolled = await web_mod.web_interact(action="scroll", value="300")
        assert scrolled["success"] is True and scrolled["engine"] == "native"

        clicked = await web_mod.web_interact(action="click", selector="#go")
        assert clicked["success"] is True and clicked["action"] == "click"

        filled = await web_mod.web_interact(action="fill", selector="#q", value="hello")
        assert filled["success"] is True and filled["action"] == "fill"

        snap = await web_mod.web_take_snapshot()
        assert snap["success"] is True and snap["method"] == "native"
        assert snap["snapshot"]["title"] == "Example Domain"

        waited = await web_mod.web_wait_for_element("#ready", timeout=1)
        assert waited["success"] is True and waited["engine"] == "native"

        submitted = await web_mod.web_form_submit("#f", {"#q": "hello"})
        assert submitted["success"] is True and submitted["fields_filled"] == 1

        structured = await web_mod.web_extract_structured({"title": "h1"})
        assert structured["success"] is True and structured["method"] == "native"
        assert structured["data"]["title"][0]["text"] == "Example Domain"
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


@pytest.mark.asyncio
async def test_native_failure_falls_back_to_static_fetch(monkeypatch):
    from entelechy.tools import browser as browser_mod

    handler = _make_frontend_handler(fail_navigate=True)
    task = await _start_frontend(handler)

    class OffEngine:
        def status(self):
            from entelechy.browser.automation import BrowserStatus

            return BrowserStatus(available=False, browser_installed=False, running=False, message="off")

    monkeypatch.setattr("entelechy.browser.automation.get_engine", lambda: OffEngine())
    monkeypatch.setattr(browser_mod, "_is_webbridge_available", lambda: False)

    async def _fake_fetch(url: str):
        return {"url": url, "title": "static", "text": "t", "links": [], "html_length": 10}

    monkeypatch.setattr(browser_mod, "_fallback_fetch", _fake_fetch)
    try:
        out = await browser_mod.browser_navigate("https://example.com")
        assert out["title"] == "static"
        assert "engine" not in out
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


@pytest.mark.asyncio
async def test_native_offline_does_not_hijack_playwright(monkeypatch):
    """前端未轮询（中继离线）时保持原 Playwright 引擎优先，不产生行为回归。"""
    from entelechy.browser.automation import BrowserStatus, PageSnapshot
    from entelechy.tools import browser as browser_mod

    class FakeEngine:
        def __init__(self):
            self.calls = []

        def status(self):
            return BrowserStatus(available=True, browser_installed=True, running=True, message="fake")

        async def open(self, url: str):
            self.calls.append(("open", url))
            return PageSnapshot(ok=True, url=url, title="engine", text="from playwright", html="<html></html>")

    eng = FakeEngine()
    monkeypatch.setattr("entelechy.browser.automation.get_engine", lambda: eng)
    out = await browser_mod.browser_navigate("https://example.com")
    assert out["engine"] == "playwright"
    assert out["title"] == "engine"
    assert ("open", "https://example.com") in eng.calls
