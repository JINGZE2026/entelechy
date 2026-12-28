"""Normalization helpers for tolerant PPTX layout payloads."""
from __future__ import annotations

from typing import Any


def normalize_compare_rows(slide_data: dict[str, Any]) -> tuple[str, str, list[dict[str, Any]]]:
    """Return (col_a, col_b, rows) from list or dict shaped compare payloads."""
    raw = slide_data.get("compare") or []
    col_a = slide_data.get("col_a", "A")
    col_b = slide_data.get("col_b", "B")
    if isinstance(raw, dict):
        col_a = col_a if col_a != "A" else raw.get("col_a", "A")
        col_b = col_b if col_b != "B" else raw.get("col_b", "B")
        raw_rows = raw.get("rows") or raw.get("items") or []
        if not raw_rows and any(k in raw for k in ("feature", "a", "b")):
            raw_rows = [raw]
        raw = raw_rows
    rows = [row for row in raw if isinstance(row, dict)] if isinstance(raw, list) else []
    return str(col_a), str(col_b), rows
