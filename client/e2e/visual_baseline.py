"""Visual regression baseline for key desktop surfaces (mock API, built dist).

Usage (requires playwright + Pillow, e.g. system Python with Edge/Chromium):
    python3 client/e2e/visual_baseline.py --update   # rewrite baseline PNGs
    python3 client/e2e/visual_baseline.py            # compare against baseline

Checks chat light, the new-tab workspace (dark) and the terminal tab. Pixel changes
above a 1% ratio threshold fail with VISUAL_BASELINE_FAIL. Baseline images live
in ``client/e2e/visual-baseline/``.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

from w09_ui_smoke import MockBackend, free_port, start_static_server

BASELINE = Path(__file__).resolve().parent / "visual-baseline"
VIEWPORT = {"width": 1440, "height": 900}
DIFF_THRESHOLD = 0.01
SHOTS = [
    {"name": "chat-light.png", "theme": "light", "wait": ".composer textarea"},
    {"name": "workbench-dark.png", "theme": "dark", "open_workspace": True, "wait": ".ws-newtab__search"},
    {"name": "terminal-light.png", "theme": "light", "open_workspace": True, "clicks": ["text=打开终端"], "wait": ".wbt-log"},
]


def diff_ratio(expected: Path, actual: Path) -> float:
    from PIL import Image, ImageChops

    a = Image.open(expected).convert("RGB")
    b = Image.open(actual).convert("RGB")
    if a.size != b.size:
        return 1.0
    diff = ImageChops.difference(a, b).convert("L")
    hist = diff.histogram()
    total = sum(hist)
    changed = sum(hist[13:])  # ignore subtle antialiasing differences <= 12
    return changed / total if total else 0.0


def main() -> int:
    parser = argparse.ArgumentParser(description="Visual baseline update/check")
    parser.add_argument("--update", action="store_true", help="rewrite baseline screenshots")
    parser.add_argument("--out", default=str(BASELINE), help="baseline directory")
    args = parser.parse_args()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    port = free_port()
    server = start_static_server(port)
    mock = MockBackend()
    api_re = re.compile(r"^http://localhost:8000/.*")
    failures: list[str] = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="msedge", headless=True)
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
                target = out_dir / shot["name"]
                if args.update:
                    page.screenshot(path=str(target))
                    print(f"updated {target.name}")
                elif not target.is_file():
                    failures.append(f"{shot['name']}: baseline missing")
                else:
                    current = out_dir / f".current-{shot['name']}"
                    page.screenshot(path=str(current))
                    ratio = diff_ratio(target, current)
                    current.unlink(missing_ok=True)
                    ok = ratio <= DIFF_THRESHOLD
                    print(f"{'PASS' if ok else 'FAIL'} {shot['name']} diff={ratio:.4f}")
                    if not ok:
                        failures.append(f"{shot['name']}: diff ratio {ratio:.4f} > {DIFF_THRESHOLD}")
                context.close()
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=5)

    if failures:
        print("VISUAL_BASELINE_FAIL: " + "; ".join(failures), file=sys.stderr)
        return 1
    print("VISUAL_BASELINE_UPDATED" if args.update else "VISUAL_BASELINE_PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
