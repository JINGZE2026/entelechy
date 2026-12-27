"""Helpers for tests asserting the bundled CSS layout (9 loaded semantic modules)."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "client" / "src"
STYLES = SRC / "styles"

BUNDLES: list[tuple[str, list[str]]] = [
    ("01-foundation.css", ["01-tokens.css", "02-base.css"]),
    ("02-chat-components.css", ["03-chat.css", "04-components.css"]),
    ("03-views-panels.css", ["05-views.css", "06-panels.css"]),
    ("04-themes-a11y.css", ["07-themes.css", "08-a11y.css"]),
    ("05-workbench-paper.css", ["09-workbench.css", "10-paper.css"]),
    ("06-precision-polish.css", ["11-precision.css", "12-screens.css", "13-panels.css", "14-polish.css"]),
    ("07-taskflow-detail.css", ["15-taskflow.css", "16-realtime.css", "17-detail.css", "18-trae-align.css"]),
    (
        "08-workspace-browser.css",
        [
            "19-workspace-tabs.css", "20-welcome.css", "21-preview-align.css",
            "22-doubao-align.css", "23-collapsed.css", "24-browser.css",
        ],
    ),
    ("09-capability.css", ["25-capability.css"]),
]

LAYER_TO_BUNDLE: dict[str, str] = {
    layer: bundle for bundle, layers in BUNDLES for layer in layers
}


def bundle_imports() -> list[str]:
    text = (SRC / "styles.css").read_text(encoding="utf-8")
    return re.findall(r'@import "\./styles/([^"]+)";', text)


def layer_bundle(layer: str) -> str:
    return (STYLES / LAYER_TO_BUNDLE[layer]).read_text(encoding="utf-8")


def assert_layer_order(*layers: str) -> None:
    """Assert layers remain in the given cascade order across the 9 bundles.

    Layers in different bundles are ordered by the bundle import order; layers
    in the same bundle are ordered by the ``layer:`` marker inside the bundle.
    """
    positions: list[tuple[int, int]] = []
    for layer in layers:
        bundle = LAYER_TO_BUNDLE[layer]
        bundle_idx = [name for name, _ in BUNDLES].index(bundle)
        text = (STYLES / bundle).read_text(encoding="utf-8")
        inner_idx = text.index(f"layer: {layer}")
        positions.append((bundle_idx, inner_idx))
    assert positions == sorted(positions) and len(set(positions)) == len(positions), positions
