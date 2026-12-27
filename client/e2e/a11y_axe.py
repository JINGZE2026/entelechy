"""Axe-core accessibility gate for key desktop surfaces (mock API, built dist).

Usage (requires playwright + axe-core from client/node_modules):
    python3 client/e2e/a11y_axe.py

Runs axe-core (WCAG 2.0/2.1 A + AA) against the built frontend served with the
deterministic MockBackend on light/dark chat and the terminal workbench tab.
Fails with A11Y_AXE_FAIL when any serious/critical violation is found.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

from w09_ui_smoke import MockBackend, free_port, start_static_server

CLIENT_DIR = Path(__file__).resolve().parent.parent
AXE_JS = Path(os.environ.get("AXE_CORE_PATH") or CLIENT_DIR / "node_modules" / "axe-core" / "axe.min.js")
VIEWPORT = {"width": 1440, "height": 900}
BLOCKING_IMPACTS = {"serious", "critical"}
SHOTS = [
    {"name": "chat-light", "theme": "light", "wait": ".composer textarea"},
    {"name": "chat-dark", "theme": "dark", "wait": ".composer textarea"},
    {"name": "newtab-light", "theme": "light", "open_workspace": True, "wait": ".ws-newtab__search"},
    {"name": "newtab-dark", "theme": "dark", "open_workspace": True, "wait": ".ws-newtab__search"},
    {"name": "terminal-light", "theme": "light", "open_workspace": True, "clicks": ["text=打开终端"], "wait": ".wbt-log"},
]


def _launch(p):
    try:
        return p.chromium.launch(channel="msedge", headless=True)
    except Exception:
        return p.chromium.launch(headless=True)


def main() -> int:
    if not AXE_JS.is_file():
        print(f"A11Y_AXE_FAIL: axe-core not found at {AXE_JS} (run npm install in client/)", file=sys.stderr)
        return 1

    port = free_port()
    server = start_static_server(port)
    mock = MockBackend()
    api_re = re.compile(r"^http://localhost:8000/.*")
    failures: list[str] = []
    try:
        with sync_playwright() as p:
            browser = _launch(p)
            for shot in SHOTS:
                context = browser.new_context(viewport=VIEWPORT, reduced_motion="reduce")
                page = context.new_page()
                page.add_init_script(
                    "localStorage.setItem('entelechy_api', 'http://localhost:8000');"
                    "localStorage.setItem('entelechy_theme_v2', %s);"
                    % json.dumps(shot["theme"])
                )
                page.route(api_re, mock.handle)
                page.goto(f"http://127.0.0.1:{port}/", wait_until="domcontentloaded")
                page.wait_for_selector(".composer textarea", timeout=15000)
                if shot.get("open_workspace"):
                    # 首页隐藏顶栏：用 ⌘⇧B 进入标签工作区（与命令面板 / 快捷键一致）。
                    page.evaluate(
                        "() => window.dispatchEvent(new KeyboardEvent('keydown', { key: 'B', metaKey: true, shiftKey: true }))"
                    )
                for selector in shot.get("clicks", []):
                    page.click(selector)
                page.wait_for_selector(shot["wait"], timeout=15000)
                page.wait_for_timeout(450)
                page.add_script_tag(path=str(AXE_JS))
                violations = page.evaluate(
                    """async () => {
                        const res = await axe.run(document, {
                            runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'] },
                        });
                        return res.violations.map((v) => ({
                            id: v.id,
                            impact: v.impact,
                            help: v.help,
                            nodes: v.nodes.slice(0, 3).map((n) => ({
                                target: (n.target || []).join(' '),
                                summary: (n.failureSummary || '').split('\\n')[0],
                            })),
                        }));
                    }"""
                )
                blocking = [v for v in violations if v.get("impact") in BLOCKING_IMPACTS]
                print(
                    f"{'FAIL' if blocking else 'PASS'} {shot['name']} "
                    f"violations={len(violations)} blocking={len(blocking)}"
                )
                for v in violations:
                    mark = "BLOCK" if v.get("impact") in BLOCKING_IMPACTS else "minor"
                    print(f"  [{mark}] {v['id']} ({v.get('impact')}): {v.get('help')}")
                    for node in v.get("nodes", []):
                        print(f"    - {node['target']}: {node['summary']}")
                if blocking:
                    failures.append(f"{shot['name']}: " + ", ".join(sorted({v["id"] for v in blocking})))
                context.close()
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=5)

    if failures:
        print("A11Y_AXE_FAIL: " + "; ".join(failures), file=sys.stderr)
        return 1
    print("A11Y_AXE_PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
