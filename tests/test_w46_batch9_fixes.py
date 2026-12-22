"""W46: ninth rectification batch — CSS !important convergence via specificity."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STYLES = ROOT / "client/src/styles"


def test_important_count_converged():
    css = {p.name: p.read_text(encoding="utf-8") for p in sorted(STYLES.glob("*.css"))}
    total = sum(text.count("!important") for text in css.values())
    assert total <= 15, f"!important count regressed: {total}"
    # Theme / panel / chat legacy overrides should no longer need !important.
    assert css["07-themes.css"].count("!important") == 0
    assert css["06-panels.css"].count("!important") == 0
    assert css["03-chat.css"].count("!important") == 0
    # Only keyboard-focus / reduced-motion / workbench a11y exceptions remain.
    assert css["08-a11y.css"].count("!important") <= 1
    assert css["09-workbench.css"].count("!important") <= 4


def test_theme_overrides_use_explicit_specificity():
    theme = (STYLES / "07-themes.css").read_text(encoding="utf-8")
    assert "html[data-theme][data-theme]" in theme
    # Reduced-motion rule must keep !important for accessibility.
    views = (STYLES / "05-views.css").read_text(encoding="utf-8")
    assert "prefers-reduced-motion" in views
    assert "animation-duration: 0.001ms !important" in views
