"""Enhanced web interaction tools for Entelechy.

Provides advanced web interaction capabilities including dynamic content
waiting, JavaScript execution, form submission, and more.
"""

from __future__ import annotations

import asyncio
import logging
import json
from typing import Any

import httpx
from bs4 import BeautifulSoup

from entelechy.tools.browser import (
    _is_webbridge_available,
    _native_available,
    _webbridge_command,
    _fallback_fetch,
)
from entelechy.tools.web_fetch import web_fetch

logger = logging.getLogger(__name__)


def _engine_running():
    """P1-4：内置真浏览器引擎（Playwright）可用且已打开页面时返回实例。"""
    try:
        from entelechy.browser.automation import get_engine

        eng = get_engine()
        st = eng.status()
        if st.available and st.browser_installed and st.running:
            return eng
    except Exception:
        pass
    return None


async def web_interact(
    action: str,
    selector: str | None = None,
    value: str | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Interact with web page elements.

    Args:
        action: Action to perform (click, fill, scroll, wait, execute_js).
        selector: CSS selector for the target element (optional).
        value: Value for the action (e.g., text to fill, JS code to execute).
        context: Execution context.

    Returns:
        Dict with interaction result.
    """
    # P1-4 前端中继：优先操作桌面端 WKWebView「网页」标签（可见、带登录态）
    if _native_available():
        try:
            from entelechy.tools import native_browser as nb

            if action == "click":
                if not selector:
                    return {"success": False, "error": "Selector required for click action"}
                snap = await nb.native_click(selector)
                if snap.get("ok"):
                    return {
                        "success": True,
                        "engine": "native",
                        "action": "click",
                        "url": snap.get("url") or "",
                        "title": snap.get("title") or "",
                    }
                logger.warning("Native click failed: %s", snap.get("error"))
            elif action == "fill":
                if not selector or not value:
                    return {"success": False, "error": "Selector and value required for fill action"}
                snap = await nb.native_fill(selector, value)
                if snap.get("ok"):
                    return {
                        "success": True,
                        "engine": "native",
                        "action": "fill",
                        "url": snap.get("url") or "",
                        "title": snap.get("title") or "",
                    }
                logger.warning("Native fill failed: %s", snap.get("error"))
            elif action == "scroll":
                scroll_value = str(value or "500")
                try:
                    delta = float(scroll_value)
                except ValueError:
                    delta = 500.0
                if scroll_value.strip().lower() == "up":
                    delta = -abs(delta)
                res = await nb.native_scroll(delta)
                if res.get("ok"):
                    return {
                        "success": True,
                        "engine": "native",
                        "action": "scroll",
                        "scroll_by": scroll_value,
                    }
                logger.warning("Native scroll failed: %s", res.get("error"))
            elif action == "wait":
                wait_time = int(value or "3")
                await asyncio.sleep(wait_time)
                return {"success": True, "action": "wait", "waited": wait_time}
            elif action == "execute_js":
                if not value:
                    return {"success": False, "error": "JavaScript code required for execute_js action"}
                res = await nb.native_execute_js(str(value))
                if res.get("ok"):
                    return {
                        "success": True,
                        "engine": "native",
                        "action": "execute_js",
                        "result": res.get("result"),
                    }
                logger.warning("Native execute_js failed: %s", res.get("error"))
        except Exception as exc:
            logger.warning("Native web_interact(%s) error, falling back: %s", action, exc)
    # P1-4：其次操作真实浏览器引擎里的页面（与 browser_navigate 同一个浏览器会话）
    eng = _engine_running()
    if eng is not None:
        try:
            if action == "click":
                if not selector:
                    return {"success": False, "error": "Selector required for click action"}
                snap = await eng.act("click", selector)
                return {
                    "success": snap.ok,
                    "engine": "playwright",
                    "action": "click",
                    "url": snap.url,
                    "title": snap.title,
                    **({"error": snap.error} if not snap.ok else {}),
                }
            if action == "fill":
                if not selector or not value:
                    return {"success": False, "error": "Selector and value required for fill action"}
                snap = await eng.act("fill", selector, value)
                return {
                    "success": snap.ok,
                    "engine": "playwright",
                    "action": "fill",
                    "url": snap.url,
                    **({"error": snap.error} if not snap.ok else {}),
                }
            if action == "scroll":
                scroll_value = str(value or "500")
                snap = await eng.act("scroll", "down", scroll_value)
                return {
                    "success": snap.ok,
                    "engine": "playwright",
                    "action": "scroll",
                    "scroll_by": scroll_value,
                    **({"error": snap.error} if not snap.ok else {}),
                }
            if action == "wait":
                wait_time = int(value or "3")
                await asyncio.sleep(wait_time)
                return {"success": True, "action": "wait", "waited": wait_time}
            if action == "execute_js":
                if not value:
                    return {"success": False, "error": "JavaScript code required for execute_js action"}
                res = await eng.execute_js(value)
                return {
                    "success": True,
                    "engine": "playwright",
                    "action": "execute_js",
                    "result": (res or {}).get("result", ""),
                }
        except Exception as exc:
            logger.warning("Playwright web_interact(%s) failed, falling back: %s", action, exc)
    if not _is_webbridge_available():
        return {
            "success": False,
            "error": "Web interaction requires WebBridge. Static fallback does not support interaction.",
            "fallback": "Use web_fetch to get static content",
        }

    try:
        if action == "click":
            if not selector:
                return {"success": False, "error": "Selector required for click action"}
            result = await _webbridge_command("click", {"selector": selector})
            return {"success": True, "action": "click", "result": result}

        elif action == "fill":
            if not selector or not value:
                return {"success": False, "error": "Selector and value required for fill action"}
            result = await _webbridge_command("fill", {"selector": selector, "value": value})
            return {"success": True, "action": "fill", "result": result}

        elif action == "scroll":
            scroll_value = value or "500"
            result = await _webbridge_command("execute_js", {"code": f"window.scrollBy(0, {scroll_value})"})
            return {"success": True, "action": "scroll", "scroll_by": scroll_value}

        elif action == "wait":
            wait_time = int(value or "3")
            await asyncio.sleep(wait_time)
            return {"success": True, "action": "wait", "waited": wait_time}

        elif action == "execute_js":
            if not value:
                return {"success": False, "error": "JavaScript code required for execute_js action"}
            result = await _webbridge_command("execute_js", {"code": value})
            return {"success": True, "action": "execute_js", "result": result}

        else:
            return {"success": False, "error": f"Unsupported action: {action}"}

    except Exception as exc:
        logger.error("web_interact failed: %s", exc)
        return {"success": False, "error": str(exc)}


async def web_form_submit(
    form_selector: str,
    form_data: dict[str, str],
    submit_selector: str | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Fill and submit a web form.

    Args:
        form_selector: CSS selector for the form element.
        form_data: Dict of field name/selector -> value.
        submit_selector: CSS selector for the submit button (optional).
        context: Execution context.

    Returns:
        Dict with submission result.
    """
    # P1-4 前端中继：优先在桌面端 WKWebView 网页标签里填表提交
    if _native_available():
        try:
            from entelechy.tools.native_browser import native_form_submit

            res = await native_form_submit(form_selector, form_data, submit_selector)
            if res.get("ok"):
                return {
                    "success": True,
                    "engine": "native",
                    "message": "Form submitted successfully",
                    "form_selector": form_selector,
                    "fields_filled": len(res.get("filled") or []),
                }
            logger.warning("Native web_form_submit failed: %s", res.get("error"))
        except Exception as exc:
            logger.warning("Native web_form_submit error, falling back: %s", exc)
    eng = _engine_running()
    if eng is not None:
        try:
            data_json = json.dumps(form_data, ensure_ascii=False)
            form_json = json.dumps(form_selector)
            submit_json = json.dumps(submit_selector or "")
            script = f"""(() => {{
              const form = document.querySelector({form_json});
              if (!form) return JSON.stringify({{ok: false, error: "form not found: " + {form_json}}});
              const data = {data_json};
              const filled = [];
              for (const [sel, val] of Object.entries(data)) {{
                let el = null;
                try {{ el = form.querySelector(sel) || document.querySelector(sel); }} catch (e) {{}}
                if (!el) continue;
                if (el.type === 'checkbox' || el.type === 'radio') el.checked = !!val;
                else el.value = val;
                el.dispatchEvent(new Event('input', {{bubbles: true}}));
                el.dispatchEvent(new Event('change', {{bubbles: true}}));
                filled.push(sel);
              }}
              const submitSel = {submit_json};
              const btn = submitSel
                ? document.querySelector(submitSel)
                : form.querySelector('button[type=submit], input[type=submit], button');
              if (btn) btn.click();
              else if (form.requestSubmit) form.requestSubmit();
              else form.submit();
              return JSON.stringify({{ok: true, filled: filled}});
            }})()"""
            res = await eng.execute_js(script)
            raw = str((res or {}).get("result", ""))
            payload: dict[str, Any] = {}
            try:
                payload = json.loads(raw) if raw else {}
            except Exception:
                payload = {}
            if payload.get("ok"):
                return {
                    "success": True,
                    "engine": "playwright",
                    "message": "Form submitted successfully",
                    "form_selector": form_selector,
                    "fields_filled": len(payload.get("filled") or []),
                }
            return {
                "success": False,
                "engine": "playwright",
                "error": payload.get("error") or "Form submission failed",
            }
        except Exception as exc:
            logger.warning("Playwright web_form_submit failed, falling back: %s", exc)
    if not _is_webbridge_available():
        return {
            "success": False,
            "error": "Form submission requires WebBridge.",
        }

    try:
        # Navigate to the page containing the form
        # (assuming already navigated)

        # Fill form fields
        for field_selector, value in form_data.items():
            await _webbridge_command("fill", {"selector": field_selector, "value": value})
            logger.info("Filled field: %s", field_selector)

        # Submit form
        if submit_selector:
            await _webbridge_command("click", {"selector": submit_selector})
        else:
            # Try to find and click submit button
            await _webbridge_command("execute_js", {"code": "document.querySelector('form').submit()"})

        return {
            "success": True,
            "message": "Form submitted successfully",
            "form_selector": form_selector,
            "fields_filled": len(form_data),
        }

    except Exception as exc:
        logger.error("web_form_submit failed: %s", exc)
        return {"success": False, "error": str(exc)}


async def web_extract_structured(
    selectors: dict[str, str],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Extract structured data from web page using CSS selectors.

    Args:
        selectors: Dict of field name -> CSS selector.
        context: Execution context.

    Returns:
        Dict with extracted data.
    """
    if not isinstance(selectors, dict) or not selectors:
        return {"success": False, "error": "selectors must be a non-empty mapping"}
    if len(selectors) > 50:
        return {"success": False, "error": "最多支持 50 个 selector"}
    invalid = [
        key for key, selector in selectors.items()
        if not isinstance(key, str) or not key.strip()
        or not isinstance(selector, str) or not selector.strip()
        or len(selector) > 500
    ]
    if invalid:
        return {"success": False, "error": f"无效 selector 字段: {invalid[0]}"}

    try:
        if _native_available():
            from entelechy.tools.native_browser import native_structured_extract

            res = await native_structured_extract(selectors)
            if res.get("ok"):
                return {
                    "success": True,
                    "method": "native",
                    "data": res.get("data") or {},
                    "selectors": selectors,
                }
            logger.warning("Native structured extract failed: %s", res.get("error"))
        if _is_webbridge_available():
            # Evaluate selectors in the live page so dynamic DOM content is
            # extracted accurately instead of returning an opaque snapshot.
            selector_json = json.dumps(selectors, ensure_ascii=False)
            script = f"""(() => {{
              const selectors = {selector_json};
              const read = (selector) => Array.from(document.querySelectorAll(selector)).slice(0, 100).map((el) => ({{
                text: (el.innerText || el.textContent || '').trim(),
                html: (el.outerHTML || '').slice(0, 4000),
                href: el.href || null,
                value: el.value !== undefined ? el.value : null,
                attributes: Object.fromEntries(Array.from(el.attributes || []).slice(0, 30).map((a) => [a.name, a.value]))
              }}));
              return Object.fromEntries(Object.entries(selectors).map(([key, selector]) => [key, read(selector)]));
            }})()"""
            result = await _webbridge_command("execute_js", {"code": script})
            data = result.get("result", result) if isinstance(result, dict) else result
            return {
                "success": True,
                "method": "webbridge",
                "data": data,
                "selectors": selectors,
            }
        else:
            # Use static fallback
            last_url = (context or {}).get("last_url", "")
            if not last_url:
                return {
                    "success": False,
                    "error": "No page loaded. Call web_fetch or browser_navigate first.",
                }

            from entelechy.security.network_policy import safe_http_get

            async with httpx.AsyncClient(timeout=15.0, follow_redirects=False) as client:
                response = await safe_http_get(client, last_url)
                response.raise_for_status()
            soup = BeautifulSoup(response.text, "html.parser")
            data: dict[str, list[dict[str, Any]]] = {}
            for key, selector in selectors.items():
                values = []
                for element in soup.select(selector)[:100]:
                    values.append({
                        "text": element.get_text(" ", strip=True),
                        "html": str(element)[:4000],
                        "href": element.get("href"),
                        "value": element.get("value"),
                        "attributes": {str(k): str(v) for k, v in list(element.attrs.items())[:30]},
                    })
                data[key] = values
            return {
                "success": True,
                "method": "static",
                "data": data,
                "selectors": selectors,
                "url": last_url,
            }

    except Exception as exc:
        logger.error("web_extract_structured failed: %s", exc)
        return {"success": False, "error": str(exc)}


async def web_wait_for_element(
    selector: str,
    timeout: int = 10,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Wait for an element to appear on the page.

    Args:
        selector: CSS selector for the element to wait for.
        timeout: Maximum wait time in seconds.
        context: Execution context.

    Returns:
        Dict with wait result.
    """
    # P1-4 前端中继：在桌面端 WKWebView 网页标签里轮询等待元素
    if _native_available():
        try:
            from entelechy.tools.native_browser import native_exists

            deadline = asyncio.get_running_loop().time() + max(1, int(timeout or 10))
            while True:
                res = await native_exists(selector)
                if not res.get("ok"):
                    logger.warning("Native wait_for_element unavailable: %s", res.get("error"))
                    break
                if res.get("found"):
                    return {
                        "success": True,
                        "engine": "native",
                        "message": f"Element appeared: {selector}",
                    }
                if asyncio.get_running_loop().time() >= deadline:
                    return {
                        "success": False,
                        "engine": "native",
                        "error": f"Timed out after {timeout}s waiting for {selector}",
                    }
                await asyncio.sleep(0.4)
        except Exception as exc:
            logger.warning("Native web_wait_for_element error, falling back: %s", exc)
    eng = _engine_running()
    if eng is not None:
        try:
            deadline = asyncio.get_running_loop().time() + max(1, int(timeout or 10))
            sel_json = json.dumps(selector)
            while True:
                res = await eng.execute_js(f"!!document.querySelector({sel_json})")
                if str((res or {}).get("result", "")).strip().lower() in ("true", "1"):
                    return {
                        "success": True,
                        "engine": "playwright",
                        "message": f"Element appeared: {selector}",
                    }
                if asyncio.get_running_loop().time() >= deadline:
                    return {
                        "success": False,
                        "engine": "playwright",
                        "error": f"Timed out after {timeout}s waiting for {selector}",
                    }
                await asyncio.sleep(0.4)
        except Exception as exc:
            logger.warning("Playwright web_wait_for_element failed, falling back: %s", exc)
    if not _is_webbridge_available():
        return {
            "success": False,
            "error": "Wait for element requires WebBridge.",
        }

    try:
        # Use WebBridge's wait_for capability
        result = await _webbridge_command("wait_for", {"selector": selector, "timeout": timeout})
        return {
            "success": True,
            "message": f"Element appeared: {selector}",
            "result": result,
        }

    except Exception as exc:
        logger.error("web_wait_for_element failed: %s", exc)
        return {"success": False, "error": str(exc)}


async def web_take_snapshot(
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Take a snapshot of the current page (accessibility tree).

    Args:
        context: Execution context.

    Returns:
        Dict with page snapshot.
    """
    try:
        # P1-4 前端中继：优先读取桌面端 WKWebView 网页标签
        if _native_available():
            from entelechy.tools.native_browser import native_page_snapshot

            snap = await native_page_snapshot()
            if snap.get("ok"):
                payload = {
                    "title": snap.get("title") or "",
                    "url": snap.get("url") or "",
                    "text": (snap.get("text") or "")[:5000],
                    "links": (snap.get("links") or [])[:50],
                }
                return {
                    "success": True,
                    "engine": "native",
                    "method": "native",
                    **payload,
                    "snapshot": payload,
                }
            logger.warning("Native snapshot failed: %s", snap.get("error"))
        eng = _engine_running()
        if eng is not None:
            snap = await eng.act("extract")
            if snap.ok:
                return {
                    "success": True,
                    "engine": "playwright",
                    "method": "playwright",
                    "title": snap.title,
                    "url": snap.url,
                    "text": (snap.text or "")[:5000],
                    "links": (snap.links or [])[:50],
                    "snapshot": {
                        "title": snap.title,
                        "url": snap.url,
                        "text": (snap.text or "")[:5000],
                        "links": (snap.links or [])[:50],
                    },
                }
        if _is_webbridge_available():
            result = await _webbridge_command("snapshot", {})
            return {
                "success": True,
                "snapshot": result,
                "method": "webbridge",
            }
        else:
            return {
                "success": False,
                "error": "Snapshot requires WebBridge. Use browser_extract for static content.",
            }

    except Exception as exc:
        logger.error("web_take_snapshot failed: %s", exc)
        return {"success": False, "error": str(exc)}
