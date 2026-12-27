#!/usr/bin/env python3
"""Standalone Playwright worker process for the browser engine.

The frozen desktop sidecar cannot reliably import compiled Playwright
dependencies (``greenlet``) from a separately-created virtualenv that may use a
different Python minor version.  Instead, the backend spawns this script with
the virtualenv's own interpreter and talks to it over newline-delimited JSON on
stdin/stdout.  Playwright therefore always runs in the environment it was
installed into, regardless of the sidecar's embedded Python version.

Protocol (one JSON object per line):
  request : {"id": <int>, "cmd": "<name>", "args": {...}}
  response: {"id": <int>, "ok": true, "result": <any>}
            {"id": <int>, "ok": false, "error": "<message>"}
"""
from __future__ import annotations

import base64
import json
import sys
import traceback

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0 Safari/537.36"
)


def _normalize_url(url: str) -> str:
    url = (url or "").strip()
    if url and not url.startswith(("http://", "https://", "about:", "data:", "file:")):
        url = "https://" + url
    return url


def _url_allowed(url: str) -> bool:
    """Per-request SSRF guard for browser navigations and redirect hops."""
    if not url or url.startswith(("about:", "data:")):
        return True
    try:
        from entelechy.security.network_policy import validate_url

        return validate_url(url, resolve_dns=True).allowed
    except ImportError:
        pass
    try:
        import ipaddress
        import socket
        from urllib.parse import urlparse

        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return False
        host = parsed.hostname.lower().rstrip(".")
        if host in {"localhost", "localhost.localdomain"} or host.endswith((".localhost", ".local", ".internal")):
            return False
        for info in socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM):
            ip = ipaddress.ip_address(str(info[4][0]).split("%")[0])
            if getattr(ip, "ipv4_mapped", None) is not None:
                ip = ip.ipv4_mapped
            if not ip.is_global or ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_reserved:
                return False
        return True
    except Exception:
        return False


class Worker:
    def __init__(self) -> None:
        self._pw = None
        self._browser = None
        self._context = None
        self._pages: dict[str, object] = {}
        self._active = ""
        self._seq = 0

    def ensure(self) -> None:
        if self._browser is not None:
            return
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=True, args=["--no-sandbox"])
        self._context = self._browser.new_context(
            viewport={"width": 1280, "height": 900},
            user_agent=UA,
        )
        # Repair servers that omit charset from both Content-Type and <meta>:
        # Chromium then falls back to windows-1252 and UTF-8 Chinese text turns
        # into mojibake.  For HTML documents with no declared charset but valid
        # UTF-8 bytes, re-fulfill with `; charset=utf-8` attached.
        self._context.route("**/*", self._handle_route)

    def _handle_route(self, route) -> None:
        try:
            request = route.request
        except Exception:
            return route.continue_()
        if not _url_allowed(getattr(request, "url", "") or ""):
            try:
                return route.abort("blockedbyclient")
            except Exception:
                return
        if getattr(request, "resource_type", "") != "document":
            return route.continue_()
        try:
            response = route.fetch()
            headers = dict(response.headers or {})
            content_type = ""
            for key, value in headers.items():
                if key.lower() == "content-type":
                    content_type = value
                    break
            if "text/html" in content_type.lower() and "charset=" not in content_type.lower():
                body = response.body()
                head = body[:8192].lower()
                if b"charset=" not in head:
                    try:
                        body.decode("utf-8")
                    except UnicodeDecodeError:
                        pass
                    else:
                        new_headers = {
                            k: v for k, v in headers.items() if k.lower() != "content-type"
                        }
                        new_headers["content-type"] = content_type + "; charset=utf-8"
                        route.fulfill(response=response, headers=new_headers, body=body)
                        return
            route.fulfill(response=response)
        except Exception as exc:
            sys.stderr.write(f"[browser-worker] charset route fallback: {exc}\n")
            try:
                route.continue_()
            except Exception:
                pass

    def _new_page(self):
        page = self._context.new_page()
        page.set_default_timeout(20000)
        return page

    def _active_page(self):
        page = self._pages.get(self._active)
        if page is None:
            self.ensure()
            self._seq += 1
            tid = f"t{self._seq}"
            page = self._new_page()
            self._pages[tid] = page
            self._active = tid
        return page

    def _goto(self, page, url: str) -> None:
        url = _normalize_url(url)
        if not url or url == "about:blank":
            return
        if not _url_allowed(url):
            sys.stderr.write(f"[browser-worker] blocked URL by network policy: {url}\n")
            return
        try:
            page.goto(url, wait_until="domcontentloaded")
            page.wait_for_timeout(800)
        except Exception as exc:  # navigation errors shouldn't kill the engine
            sys.stderr.write(f"[browser-worker] navigate failed: {exc}\n")

    def _snapshot(self, page=None, include_screenshot: bool = True) -> dict:
        page = page or self._active_page()
        try:
            title = page.title()
            url = page.url
            try:
                text = page.inner_text("body") or ""
            except Exception:
                text = ""
            try:
                links = page.eval_on_selector_all(
                    "a[href]", "els => els.map(e => e.href).filter(Boolean)"
                )
            except Exception:
                links = []
            shot = ""
            if include_screenshot:
                raw = page.screenshot(full_page=True)
                shot = "data:image/png;base64," + base64.b64encode(raw).decode("ascii")
            return {
                "ok": True,
                "title": title,
                "url": url,
                "text": text[:8000],
                "links": links[:200],
                "screenshot": shot,
                "error": "",
            }
        except Exception as exc:
            return {
                "ok": False,
                "title": "",
                "url": "",
                "text": "",
                "links": [],
                "screenshot": "",
                "error": str(exc),
            }

    def _tab_dict(self, tid: str) -> dict:
        page = self._pages.get(tid)
        title = ""
        url = ""
        if page is not None:
            try:
                title = page.title()
                url = page.url
            except Exception:
                pass
        return {"id": tid, "title": title or "(空标签)", "url": url, "active": tid == self._active}

    def _tabs_list(self) -> list[dict]:
        return [self._tab_dict(tid) for tid in list(self._pages.keys())]

    # ---- commands -----------------------------------------------------
    def cmd_open(self, args: dict) -> dict:
        page = self._active_page()
        self._goto(page, args.get("url", ""))
        return self._snapshot(page)

    def cmd_act(self, args: dict) -> dict:
        action = (args.get("action") or "").lower()
        target = str(args.get("target") or "")
        value = str(args.get("value") or "")
        page = self._active_page()
        if action in ("open", "goto", "navigate"):
            self._goto(page, target or value)
            return self._snapshot(page)
        if action == "click":
            page.click(target, timeout=10000)
            page.wait_for_timeout(500)
            return self._snapshot(page)
        if action in ("click_at", "click_xy"):
            x, y = int(target), int(value or 0)
            page.mouse.click(x, y)
            return self._snapshot(page)
        if action == "fill":
            page.fill(target, value, timeout=10000)
            page.wait_for_timeout(300)
            return self._snapshot(page)
        if action == "scroll":
            amount = int(value or 600)
            dy = amount if target in ("", "down") else -abs(amount)
            page.evaluate(f"window.scrollBy(0, {dy})")
            page.wait_for_timeout(300)
            return self._snapshot(page)
        if action in ("back", "go_back"):
            page.go_back()
            return self._snapshot(page)
        if action in ("forward", "go_forward"):
            page.go_forward()
            return self._snapshot(page)
        if action == "reload":
            page.reload()
            return self._snapshot(page)
        if action == "screenshot":
            return self._snapshot(page)
        if action == "extract":
            return self._snapshot(page)
        if action == "extract_links":
            snap = self._snapshot(page, include_screenshot=False)
            try:
                data = page.evaluate(
                    """() => Array.from(document.querySelectorAll('a[href]')).map(a => ({
                        href: a.href, text: (a.innerText || a.textContent || '').trim().slice(0, 100)
                    })).filter(x => x.href && !x.href.startsWith('javascript:'))"""
                ) or []
                snap["links"] = [d.get("href", "") for d in data]
                snap["text"] = "\n".join(
                    f"• {d.get('text') or '(无文字)'} → {d.get('href')}" for d in data[:300]
                ) or snap["text"]
            except Exception as exc:
                sys.stderr.write(f"[browser-worker] extract_links failed: {exc}\n")
            return snap
        if action == "extract_images":
            snap = self._snapshot(page, include_screenshot=False)
            try:
                srcs = page.eval_on_selector_all(
                    "img[src]", "els => els.map(e => e.src).filter(Boolean)"
                ) or []
                snap["links"] = list(srcs)
                snap["text"] = "\n".join(f"• {s}" for s in srcs[:300]) or snap["text"]
            except Exception as exc:
                sys.stderr.write(f"[browser-worker] extract_images failed: {exc}\n")
            return snap
        if action == "extract_forms":
            snap = self._snapshot(page, include_screenshot=False)
            try:
                data = page.evaluate(
                    """() => Array.from(document.querySelectorAll('input,textarea,select,button')).map(el => {
                        const lbl = el.labels && el.labels[0] ? el.labels[0].innerText.trim() : '';
                        return { tag: el.tagName.toLowerCase(), type: el.type || '', name: el.name || '',
                                 id: el.id || '', placeholder: el.placeholder || '',
                                 value: el.value || '', text: (el.innerText||'').trim().slice(0,60), label: lbl };
                    })"""
                ) or []
                snap["text"] = "\n".join(
                    f"• <{d.get('tag')}{' type=' + d['type'] if d.get('type') else ''}> "
                    f"name={d.get('name')} id={d.get('id')} "
                    f"placeholder={d.get('placeholder')} label={d.get('label')} "
                    f"value={d.get('value') or d.get('text')}"
                    for d in data
                ) or snap["text"]
            except Exception as exc:
                sys.stderr.write(f"[browser-worker] extract_forms failed: {exc}\n")
            return snap
        if action == "js":
            result = page.evaluate(target or value)
            snap = self._snapshot(page, include_screenshot=False)
            snap["text"] = str(result)
            snap["links"] = []
            return snap
        return self._snapshot(page)

    def cmd_screenshot(self, args: dict) -> dict:
        page = self._active_page()
        raw = page.screenshot(full_page=bool(args.get("full_page", True)))
        return {"screenshot": "data:image/png;base64," + base64.b64encode(raw).decode("ascii")}

    def cmd_html(self, args: dict) -> dict:
        page = self._active_page()
        return {"html": page.content()}

    def cmd_tabs(self, args: dict) -> list:
        return self._tabs_list()

    def cmd_new_tab(self, args: dict) -> dict:
        self.ensure()
        self._seq += 1
        tid = f"t{self._seq}"
        page = self._new_page()
        self._pages[tid] = page
        self._active = tid
        url = args.get("url") or "about:blank"
        if url and url != "about:blank":
            self._goto(page, url)
        return self._tab_dict(tid)

    def cmd_close_tab(self, args: dict) -> dict:
        tid = str(args.get("tab_id") or "")
        page = self._pages.pop(tid, None)
        if page is not None:
            try:
                page.close()
            except Exception:
                pass
        if self._active == tid:
            self._active = next(iter(self._pages), "")
        return {"ok": True, "tabs": self._tabs_list()}

    def cmd_switch_tab(self, args: dict) -> dict:
        tid = str(args.get("tab_id") or "")
        if tid in self._pages:
            self._active = tid
        return {"ok": True, "tabs": self._tabs_list()}

    def cmd_close(self, args: dict) -> dict:
        try:
            if self._context is not None:
                self._context.close()
        except Exception:
            pass
        try:
            if self._browser is not None:
                self._browser.close()
        except Exception:
            pass
        try:
            if self._pw is not None:
                self._pw.stop()
        except Exception:
            pass
        self._pw = None
        self._browser = None
        self._context = None
        self._pages = {}
        self._active = ""
        self._seq = 0
        return {"ok": True}


def main() -> None:
    worker = Worker()
    commands = {
        "open": worker.cmd_open,
        "act": worker.cmd_act,
        "screenshot": worker.cmd_screenshot,
        "html": worker.cmd_html,
        "tabs": worker.cmd_tabs,
        "new_tab": worker.cmd_new_tab,
        "close_tab": worker.cmd_close_tab,
        "switch_tab": worker.cmd_switch_tab,
        "close": worker.cmd_close,
    }
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        req_id = None
        try:
            req = json.loads(line)
            req_id = req.get("id")
            cmd = req.get("cmd", "")
            fn = commands.get(cmd)
            if fn is None:
                raise ValueError(f"unknown command: {cmd}")
            result = fn(req.get("args") or {})
            resp = {"id": req_id, "ok": True, "result": result}
        except Exception as exc:
            traceback.print_exc(file=sys.stderr)
            resp = {"id": req_id, "ok": False, "error": f"{type(exc).__name__}: {exc}"}
        try:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
        except BrokenPipeError:
            break


if __name__ == "__main__":
    main()
