#!/usr/bin/env python3
"""Static accessibility & visual-readability gate for the Entelechy client.

Checks (zero dependencies, fast enough for CI):
- Buttons have explicit `type` and an accessible name (text, aria-label, title, aria-labelledby).
- <img> has alt text or is aria-hidden.
- No `outline: none` CSS declarations; global :focus-visible rule exists.
- No CSS font-size below 12px.
- No known low-contrast light-theme text greys (#969696/#a1a1a1/#a2a2a2/#8b8b86).
Usage: python3 scripts/a11y_audit.py
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "client" / "src"
STYLES = SRC / "styles"
BANNED_COLORS = ("#969696", "#a1a1a1", "#a2a2a2", "#8b8b86")


def audit_tsx() -> list[str]:
    issues: list[str] = []
    for path in sorted(SRC.rglob("*.tsx")):
        text = path.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(r"<button\b([^>]*)>(.*?)</button>", text, re.S):
            attrs, inner = m.group(1), m.group(2)
            line = text[: m.start()].count("\n") + 1
            rel = path.relative_to(ROOT)
            if "type=" not in attrs:
                issues.append(f"{rel}:{line}: <button> missing explicit type")
            text_content = re.sub(r"<[^>]+>", "", inner).strip()
            has_label = any(k in attrs for k in ("aria-label", "aria-labelledby", "title="))
            if not text_content and not has_label:
                issues.append(f"{rel}:{line}: icon-only <button> missing aria-label/title")
        for m in re.finditer(r"<img\b([^>]*)>", text):
            attrs = m.group(1)
            if "alt=" not in attrs and "aria-hidden" not in attrs:
                line = text[: m.start()].count("\n") + 1
                issues.append(f"{path.relative_to(ROOT)}:{line}: <img> missing alt")
    return issues


def audit_css() -> list[str]:
    issues: list[str] = []
    joined = "\n".join(p.read_text(encoding="utf-8") for p in sorted(STYLES.glob("*.css")))
    if re.search(r"outline\s*:\s*none", joined, re.I):
        issues.append("css: outline: none declaration is forbidden (keyboard focus must stay visible)")
    for p in sorted(STYLES.glob("*.css")):
        css = p.read_text(encoding="utf-8")
        rel = p.relative_to(ROOT)
        for m in re.finditer(r"font-size:\s*([0-9.]+)px", css):
            if float(m.group(1)) < 12:
                line = css[: m.start()].count("\n") + 1
                issues.append(f"{rel}:{line}: font-size below 12px ({m.group(1)}px)")
        for m in re.finditer(r"(?<![-a-z])color:\s*(#[0-9a-fA-F]{3,6})\b", css):
            if m.group(1).lower() in BANNED_COLORS:
                line = css[: m.start()].count("\n") + 1
                issues.append(f"{rel}:{line}: low-contrast text colour {m.group(1)}")
    a11y_css = (STYLES / "layers" / "08-a11y.css").read_text(encoding="utf-8")
    if ":focus-visible" not in a11y_css or "outline: 2px solid var(--accent)" not in a11y_css:
        issues.append("css: global :focus-visible ring missing in 08-a11y.css")
    return issues


def main() -> int:
    issues = audit_tsx() + audit_css()
    if issues:
        print(f"A11Y_AUDIT_FAIL ({len(issues)} issues)")
        for item in issues[:80]:
            print(" -", item)
        return 1
    print("A11Y_AUDIT_PASS (tsx buttons/images + css contrast/font/focus)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
