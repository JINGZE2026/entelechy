"""Enhanced web interaction tools for Entelechy.

Provides advanced web interaction capabilities including dynamic content
waiting, JavaScript execution, form submission, and more.
"""

from __future__ import annotations

import logging
import json
from typing import Any

import httpx
from bs4 import BeautifulSoup

from entelechy.tools.browser import (
    _is_webbridge_available,
    _webbridge_command,
    _fallback_fetch,
)
from entelechy.tools.web_fetch import web_fetch

logger = logging.getLogger(__name__)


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
            import asyncio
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

            async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
                response = await client.get(last_url)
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
