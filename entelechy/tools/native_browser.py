"""P1-4 前端中继：让 Agent 直接驱动桌面端 WKWebView「网页」标签。

桌面端（Tauri/React）以长轮询方式连接后端：
  GET  /browser/native/next?wait=20   → 领取一条待执行命令
  POST /browser/native/result         → 回传执行结果

Agent 工具（browser_* / browser_interact）在桌面端在线时优先通过该中继操作
用户可见、带登录态的 WKWebView 页面；桌面端不可用时回退 Playwright / WebBridge /
静态抓取。命令队列与 future 均为进程级单例，线程 / 事件循环无关。
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import json
import logging
import queue
import threading
import time
import uuid
from typing import Any

logger = logging.getLogger(__name__)

# 前端长轮询期间每 0.2s 刷新一次存活时间；超过该窗口没有轮询即视为桌面端离线。
FRONTEND_ALIVE_WINDOW = 12.0


class NativeBrowserRelay:
    """进程级命令队列：Python 侧入队并等待，前端长轮询领取并回传结果。"""

    def __init__(self) -> None:
        self._queue: queue.Queue[dict[str, Any]] = queue.Queue()
        self._pending: dict[str, concurrent.futures.Future[dict[str, Any]]] = {}
        self._lock = threading.Lock()
        self._last_seen: float = 0.0

    # ---- 存活探测 ----
    def note_poll(self) -> None:
        self._last_seen = time.monotonic()

    def frontend_alive(self) -> bool:
        return (time.monotonic() - self._last_seen) <= FRONTEND_ALIVE_WINDOW

    def status(self) -> dict[str, Any]:
        with self._lock:
            pending = len(self._pending)
        return {"frontend_connected": self.frontend_alive(), "pending": pending}

    # ---- 前端长轮询 ----
    async def wait_next(self, timeout: float = 20.0) -> dict[str, Any] | None:
        """等待下一条命令；超时返回 None（长轮询）。等待期间持续刷新存活时间。"""
        deadline = time.monotonic() + max(0.0, float(timeout))
        while True:
            self.note_poll()
            try:
                return self._queue.get_nowait()
            except queue.Empty:
                pass
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            await asyncio.sleep(min(0.2, remaining))

    # ---- 结果回传 ----
    def resolve(self, cmd_id: str, ok: bool, result: Any = None, error: str = "") -> bool:
        # 前端回传结果 = 此刻在线；刷新存活时间，避免长操作完成后紧接着的
        # 下一次工具调用因窗口误判而回退到 Playwright。
        self.note_poll()
        with self._lock:
            fut = self._pending.pop(cmd_id, None)
        if fut is None or fut.done():
            return False
        fut.set_result({"ok": bool(ok), "result": result, "error": str(error or "")})
        return True

    # ---- Python 侧调用 ----
    async def call(
        self,
        op: str,
        args: dict[str, Any] | None = None,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        cmd_id = uuid.uuid4().hex
        fut: concurrent.futures.Future[dict[str, Any]] = concurrent.futures.Future()
        with self._lock:
            self._pending[cmd_id] = fut
        self._queue.put({"id": cmd_id, "op": op, "args": args or {}})
        try:
            return await asyncio.wait_for(asyncio.wrap_future(fut), timeout=max(0.1, float(timeout)))
        except asyncio.TimeoutError:
            with self._lock:
                self._pending.pop(cmd_id, None)
            fut.cancel()
            return {"ok": False, "error": f"桌面浏览器响应超时（{timeout:.0f}s）", "timeout": True}
        finally:
            with self._lock:
                self._pending.pop(cmd_id, None)


_relay: NativeBrowserRelay | None = None


def get_relay() -> NativeBrowserRelay:
    global _relay
    if _relay is None:
        _relay = NativeBrowserRelay()
    return _relay


def reset_relay() -> None:
    """测试用：丢弃单例（清空队列与 pending）。"""
    global _relay
    _relay = None


def native_available() -> bool:
    """桌面端前端中继是否在线（最近有轮询）。"""
    return get_relay().frontend_alive()


def native_status() -> dict[str, Any]:
    return get_relay().status()


# ---------------------------------------------------------------------------
# 注入到 WKWebView 的 JS 片段：统一返回 JSON.stringify(对象) 字符串，
# 前端 browser_eval 拿到原始文本后做二次 JSON.parse 得到结构化结果。
# ---------------------------------------------------------------------------

def js_page_extract(selector: str | None = None) -> str:
    sel = json.dumps(selector) if selector else "null"
    return (
        "(() => {"
        f"const sel = {sel};"
        "const norm = (s) => String(s || '').replace(/\\s+/g, ' ').trim();"
        "let scope = null;"
        "if (sel) {"
        "  try { scope = Array.from(document.querySelectorAll(sel)).slice(0, 50); }"
        "  catch (e) { return JSON.stringify({error: 'invalid selector: ' + sel}); }"
        "}"
        "const raw = scope"
        "  ? scope.map((el) => (el.innerText || el.textContent || '')).join('\\n')"
        "  : (document.body ? (document.body.innerText || document.body.textContent || '') : '');"
        "const links = Array.from(document.querySelectorAll('a[href]')).slice(0, 200)"
        "  .map((a) => a.href || a.getAttribute('href') || '').filter(Boolean);"
        "return JSON.stringify({"
        "  url: location.href,"
        "  title: document.title || '',"
        "  text: norm(raw).slice(0, 20000),"
        "  links: links.slice(0, 100),"
        "  html_length: document.documentElement ? document.documentElement.outerHTML.length : 0"
        "});"
        "})()"
    )


def js_click(selector: str) -> str:
    sel = json.dumps(selector)
    return (
        "(() => {"
        f"const sel = {sel};"
        "let el = null;"
        "try { el = document.querySelector(sel); }"
        "catch (e) { return JSON.stringify({ok:false, error:'invalid selector: ' + sel}); }"
        "if (!el) return JSON.stringify({ok:false, error:'element not found: ' + sel});"
        "try { el.scrollIntoView({block:'center', inline:'nearest'}); } catch (e) {}"
        "try { el.click(); }"
        "catch (e) { return JSON.stringify({ok:false, error:'click failed: ' + String(e)}); }"
        "return JSON.stringify({ok:true, url: location.href, title: document.title || ''});"
        "})()"
    )


def js_fill(selector: str, value: str) -> str:
    sel = json.dumps(selector)
    val = json.dumps(value, ensure_ascii=False)
    return (
        "(() => {"
        f"const sel = {sel}, val = {val};"
        "let el = null;"
        "try { el = document.querySelector(sel); }"
        "catch (e) { return JSON.stringify({ok:false, error:'invalid selector: ' + sel}); }"
        "if (!el) return JSON.stringify({ok:false, error:'element not found: ' + sel});"
        "try { el.focus(); } catch (e) {}"
        "try {"
        "  const proto = (typeof HTMLTextAreaElement !== 'undefined' && el instanceof HTMLTextAreaElement)"
        "    ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;"
        "  const desc = Object.getOwnPropertyDescriptor(proto, 'value');"
        "  if (desc && desc.set) desc.set.call(el, val); else el.value = val;"
        "} catch (e) { el.value = val; }"
        "el.dispatchEvent(new Event('input', {bubbles: true}));"
        "el.dispatchEvent(new Event('change', {bubbles: true}));"
        "return JSON.stringify({ok:true, url: location.href, title: document.title || '', value: el.value});"
        "})()"
    )


def js_scroll(delta: float) -> str:
    return (
        "(() => {"
        f"window.scrollBy(0, {json.dumps(delta)});"
        "return JSON.stringify({ok:true, scrollY: window.scrollY});"
        "})()"
    )


def js_exists(selector: str) -> str:
    sel = json.dumps(selector)
    return (
        "(() => {"
        f"const sel = {sel};"
        "let found = false;"
        "try { found = !!document.querySelector(sel); } catch (e) {}"
        "return JSON.stringify({found: found});"
        "})()"
    )


def js_execute(code: str) -> str:
    payload = json.dumps(code, ensure_ascii=False)
    return (
        "(() => {"
        "try {"
        f"  const __result = eval({payload});"
        "  const __value = (typeof __result === 'undefined') ? null : __result;"
        "  try { return JSON.stringify({ok:true, result: __value}); }"
        "  catch (e) { return JSON.stringify({ok:true, result: String(__value)}); }"
        "} catch (e) {"
        "  return JSON.stringify({ok:false, error: String(e && e.message ? e.message : e)});"
        "}"
        "})()"
    )


def js_form_submit(
    form_selector: str,
    form_data: dict[str, Any],
    submit_selector: str | None = None,
) -> str:
    fs = json.dumps(form_selector)
    submit = json.dumps(submit_selector or "")
    data = json.dumps(form_data or {}, ensure_ascii=False)
    return (
        "(() => {"
        f"const formSel = {fs};"
        f"const submitSel = {submit};"
        f"const data = {data};"
        "let form = null;"
        "try { form = document.querySelector(formSel); } catch (e) {}"
        "if (!form) return JSON.stringify({ok:false, error:'form not found: ' + formSel});"
        "const filled = [];"
        "for (const [sel, val] of Object.entries(data)) {"
        "  let el = null;"
        "  try { el = form.querySelector(sel) || document.querySelector(sel); } catch (e) {}"
        "  if (!el) continue;"
        "  if (el.type === 'checkbox' || el.type === 'radio') el.checked = !!val;"
        "  else el.value = val;"
        "  el.dispatchEvent(new Event('input', {bubbles: true}));"
        "  el.dispatchEvent(new Event('change', {bubbles: true}));"
        "  filled.push(sel);"
        "}"
        "const btn = submitSel ? document.querySelector(submitSel)"
        "  : form.querySelector('button[type=submit], input[type=submit], button');"
        "if (btn) btn.click();"
        "else if (form.requestSubmit) form.requestSubmit();"
        "else form.submit();"
        "return JSON.stringify({ok:true, filled: filled});"
        "})()"
    )


def js_structured_extract(selectors: dict[str, str]) -> str:
    payload = json.dumps(selectors, ensure_ascii=False)
    return (
        "(() => {"
        f"const selectors = {payload};"
        "const read = (selector) => Array.from(document.querySelectorAll(selector)).slice(0, 100).map((el) => ({"
        "  text: (el.innerText || el.textContent || '').trim(),"
        "  html: (el.outerHTML || '').slice(0, 4000),"
        "  href: el.href || null,"
        "  value: el.value !== undefined ? el.value : null,"
        "  attributes: Object.fromEntries(Array.from(el.attributes || []).slice(0, 30).map((a) => [a.name, a.value]))"
        "}));"
        "return JSON.stringify(Object.fromEntries(Object.entries(selectors).map(([key, selector]) => [key, read(selector)])));"
        "})()"
    )


# ---------------------------------------------------------------------------
# 高层封装：工具层只关心这些函数（返回值与 Playwright 引擎的结果形状对齐）
# ---------------------------------------------------------------------------

async def native_navigate(url: str, timeout: float = 45.0) -> dict[str, Any]:
    """让桌面端网页标签导航到 url，并返回页面快照（url/title/text/links）。"""
    res = await get_relay().call("navigate", {"url": url}, timeout=timeout)
    if not res.get("ok"):
        return {"ok": False, "error": str(res.get("error") or "桌面浏览器导航失败")}
    data = res.get("result")
    if not isinstance(data, dict):
        return {"ok": False, "error": "桌面浏览器返回了无效结果"}
    if data.get("ok") is False:
        return {"ok": False, "error": str(data.get("error") or "桌面浏览器导航失败")}
    return {"ok": True, **data}


async def native_eval(script: str, timeout: float = 25.0) -> dict[str, Any]:
    res = await get_relay().call("eval", {"script": script}, timeout=timeout)
    if not res.get("ok"):
        return {"ok": False, "error": str(res.get("error") or "桌面浏览器脚本执行失败")}
    return {"ok": True, "value": res.get("result")}


async def native_page_snapshot(selector: str | None = None, timeout: float = 25.0) -> dict[str, Any]:
    out = await native_eval(js_page_extract(selector), timeout=timeout)
    if not out.get("ok"):
        return out
    val = out.get("value")
    if not isinstance(val, dict):
        return {"ok": False, "error": "页面内容解析失败"}
    if val.get("error"):
        return {"ok": False, "error": str(val.get("error"))}
    return {
        "ok": True,
        "url": str(val.get("url") or ""),
        "title": str(val.get("title") or ""),
        "text": str(val.get("text") or ""),
        "links": [str(x) for x in (val.get("links") or [])][:100],
        "html_length": int(val.get("html_length") or 0),
    }


async def native_click(selector: str, timeout: float = 25.0) -> dict[str, Any]:
    out = await native_eval(js_click(selector), timeout=timeout)
    if not out.get("ok"):
        return out
    val = out.get("value") if isinstance(out.get("value"), dict) else {}
    if not val.get("ok"):
        return {"ok": False, "error": str(val.get("error") or "点击失败")}
    snap = await native_page_snapshot(timeout=timeout)
    return {
        "ok": True,
        "url": str(val.get("url") or snap.get("url") or ""),
        "title": str(val.get("title") or snap.get("title") or ""),
        "text": str(snap.get("text") or ""),
    }


async def native_fill(selector: str, value: str, timeout: float = 25.0) -> dict[str, Any]:
    out = await native_eval(js_fill(selector, value), timeout=timeout)
    if not out.get("ok"):
        return out
    val = out.get("value") if isinstance(out.get("value"), dict) else {}
    if not val.get("ok"):
        return {"ok": False, "error": str(val.get("error") or "填写失败")}
    return {
        "ok": True,
        "url": str(val.get("url") or ""),
        "title": str(val.get("title") or ""),
        "value": str(val.get("value") or ""),
    }


async def native_scroll(delta: float, timeout: float = 15.0) -> dict[str, Any]:
    out = await native_eval(js_scroll(delta), timeout=timeout)
    if not out.get("ok"):
        return out
    val = out.get("value") if isinstance(out.get("value"), dict) else {}
    return {"ok": bool(val.get("ok", True)), "scroll_y": val.get("scrollY")}


async def native_exists(selector: str, timeout: float = 15.0) -> dict[str, Any]:
    out = await native_eval(js_exists(selector), timeout=timeout)
    if not out.get("ok"):
        return out
    val = out.get("value") if isinstance(out.get("value"), dict) else {}
    return {"ok": True, "found": bool(val.get("found"))}


async def native_execute_js(code: str, timeout: float = 25.0) -> dict[str, Any]:
    out = await native_eval(js_execute(code), timeout=timeout)
    if not out.get("ok"):
        return out
    val = out.get("value") if isinstance(out.get("value"), dict) else {}
    if not val.get("ok"):
        return {"ok": False, "error": str(val.get("error") or "脚本执行失败")}
    return {"ok": True, "result": val.get("result")}


async def native_form_submit(
    form_selector: str,
    form_data: dict[str, Any],
    submit_selector: str | None = None,
    timeout: float = 25.0,
) -> dict[str, Any]:
    out = await native_eval(js_form_submit(form_selector, form_data, submit_selector), timeout=timeout)
    if not out.get("ok"):
        return out
    val = out.get("value") if isinstance(out.get("value"), dict) else {}
    if not val.get("ok"):
        return {"ok": False, "error": str(val.get("error") or "表单提交失败")}
    return {"ok": True, "filled": list(val.get("filled") or [])}


async def native_structured_extract(selectors: dict[str, str], timeout: float = 25.0) -> dict[str, Any]:
    out = await native_eval(js_structured_extract(selectors), timeout=timeout)
    if not out.get("ok"):
        return out
    val = out.get("value")
    if not isinstance(val, dict):
        return {"ok": False, "error": "结构化数据解析失败"}
    return {"ok": True, "data": val}


async def native_close(timeout: float = 10.0) -> dict[str, Any]:
    res = await get_relay().call("close", {}, timeout=timeout)
    if not res.get("ok"):
        return {"ok": False, "error": str(res.get("error") or "关闭桌面浏览器失败")}
    return {"ok": True}
