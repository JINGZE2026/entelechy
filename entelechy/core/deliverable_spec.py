"""Task-derived verification specs (B1).

The independent verifier (``artifacts/verifier.py``) only fires when the model
volunteers ``constraints`` / ``expected_numbers`` — and in real runs it almost
never does, so verification was effectively off.  This module derives a small,
conservative spec from the user's own wording (page/slide counts, requests for
tables, explicit section/sheet lists, concrete numbers with units) so the
generation tools can auto-wire verification by default.
"""
from __future__ import annotations

import re
from typing import Any

_CN_DIGITS = {
    "零": 0, "一": 1, "两": 2, "二": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}


def _cn_to_int(token: str) -> int | None:
    """Parse a small Chinese numeral (up to 99) or an ASCII integer."""
    token = str(token or "").strip()
    if not token:
        return None
    if token.isdigit():
        return int(token)
    if "十" in token:
        left, _, right = token.partition("十")
        tens = _CN_DIGITS.get(left, 1) if left else 1
        ones = _CN_DIGITS.get(right, 0) if right else 0
        return tens * 10 + ones
    if len(token) == 1 and token in _CN_DIGITS:
        return _CN_DIGITS[token]
    return None


_NUM_TOKEN = r"(?:\d{1,2}|[一二两三四五六七八九十]{1,3})"

_SLIDE_RE = re.compile(
    rf"(?<![第\d])({_NUM_TOKEN})\s*(?:页|张|slides?\b|pages?\b)",
    re.IGNORECASE,
)
_MAX_BEFORE_RE = re.compile(r"(?:不超过|最多|至多|不大于|少于|小于|以内|以下|不要超过|别超过)\s*$")

_TABLE_HINT_RE = re.compile(r"(?i)(表格|对比表|明细表|汇总表|数据表|\btable\b)")
_SECTIONS_RE = re.compile(
    r"(?:包含|包括|涵盖)(?:以下)?(?:章节|部分|小节|板块|模块)[：:]\s*([^\n。；;]+)"
)
_SHEETS_RE = re.compile(
    r"(?:工作表|sheet)\s*(?:包括|包含|有)?[：:]\s*([^\n。；;]+)",
    re.IGNORECASE,
)
_MIN_ROWS_RE = re.compile(
    r"(?:至少|不少于|不小于|>=|≥|大于等于)\s*(\d{1,6})\s*(?:行|条记录|条数据|条)"
)
_NUMBER_UNIT_RE = re.compile(
    r"(?<![\d.,])(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*"
    r"(%|％|亿元|万元|万美元|亿元|美元|元|行|条|件|台|辆|吨|万家|万人次|倍)"
)
_ITEM_SPLIT_RE = re.compile(r"[、,，/]|和|及|与")
_ITEM_PREFIX_RE = re.compile(r"^\s*(?:\d+[.、)）]|[（(]\d+[)）]|[一二三四五六七八九十]+[、.)）])\s*")


def _clean_items(raw: str, *, limit: int = 8) -> list[str]:
    text = re.sub(r"[（(][^）)]*[）)]", "", str(raw or ""))
    items: list[str] = []
    for part in _ITEM_SPLIT_RE.split(text):
        item = _ITEM_PREFIX_RE.sub("", part).strip().strip("等。. ")
        if not item or len(item) > 14 or len(item) < 2:
            continue
        if item not in items:
            items.append(item)
    if len(items) < 2 or len(items) > limit:
        return []
    return items


def _derived_slide_bounds(text: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for match in _SLIDE_RE.finditer(text):
        value = _cn_to_int(match.group(1))
        if value is None or not (2 <= value <= 80):
            continue
        before = text[max(0, match.start() - 8):match.start()]
        after = text[match.end():match.end() + 4]
        if _MAX_BEFORE_RE.search(before) or after.startswith(("以内", "以下", "内")):
            out["max_slides"] = min(out.get("max_slides", value), value)
        else:
            out["min_slides"] = max(out.get("min_slides", value), value)
    return out


def derive_constraints(task: str, kind: str) -> dict[str, Any]:
    """Derive conservative verifier constraints from the user's task text.

    ``kind`` is a lowercase file extension (``docx`` / ``pptx`` / ``xlsx``).
    Only explicit, low-ambiguity signals are used; when nothing matches the
    result is an empty dict and verification behaves as before.
    """
    text = str(task or "")
    kind = str(kind or "").lower().lstrip(".")
    out: dict[str, Any] = {}
    if not text.strip():
        return out

    if kind == "pptx":
        out.update(_derived_slide_bounds(text))
    if kind == "docx":
        if _TABLE_HINT_RE.search(text):
            out["min_tables"] = 1
        m = _SECTIONS_RE.search(text)
        if m:
            sections = _clean_items(m.group(1))
            if sections:
                out["required_sections"] = sections
    if kind == "xlsx":
        m = _MIN_ROWS_RE.search(text)
        if m:
            rows = int(m.group(1))
            if 1 <= rows <= 100000:
                out["min_rows"] = rows
        m = _SHEETS_RE.search(text)
        if m:
            sheets = _clean_items(m.group(1))
            if sheets:
                out["required_sheets"] = sheets
    return out


def derive_expected_numbers(task: str, *, limit: int = 12) -> list[str]:
    """Extract concrete numbers with units (currency/percent/counts) from the task."""
    text = str(task or "")
    out: list[str] = []
    for m in _NUMBER_UNIT_RE.finditer(text):
        raw = m.group(1).replace(",", "")
        unit = m.group(2)
        if len(raw) > 14:
            continue
        # Verifier numbers keep a trailing "%" but never currency/count units.
        token = f"{raw}%" if unit in {"%", "％"} else raw
        if token in out:
            continue
        out.append(token)
        if len(out) >= limit:
            break
    return out[:limit]


def merge_constraints(
    explicit: dict[str, Any] | None, derived: dict[str, Any] | None
) -> dict[str, Any]:
    """Explicit constraints win; derived only fill gaps (min_* take the max)."""
    merged: dict[str, Any] = {}
    explicit = dict(explicit or {})
    derived = dict(derived or {})
    merged.update(derived)
    merged.update(explicit)
    for key in ("min_slides", "min_tables", "min_rows", "min_paragraphs", "min_citations"):
        if key in explicit and key in derived:
            try:
                merged[key] = max(int(explicit[key]), int(derived[key]))
            except (TypeError, ValueError):
                merged[key] = explicit[key]
    return merged


def merge_numbers(
    explicit: list[Any] | None, derived: list[Any] | None
) -> list[str] | None:
    """Combine explicit and derived expected numbers (explicit first, deduped)."""
    merged: list[str] = []
    for source in (explicit, derived):
        for item in source or []:
            text = str(item).strip()
            if text and text not in merged:
                merged.append(text)
    return merged or None
