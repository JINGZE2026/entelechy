"""Lightweight context compression layer for tool outputs before they reach the LLM.

Inspired by headroom (chopratejas/headroom): compress tool outputs, logs, JSON
blobs and page content before the model reads them — same answers, fewer tokens.
This is a dependency-free, deterministic implementation (no HF model download),
so it ships inside the Entelechy sidecar without bloating the app.

Three compression strategies, chosen by content kind:

- ``json``:   parse as JSON if possible; compact structure, sample long arrays,
              drop duplicate/empty fields, then re-serialize compactly.
- ``text``:   collapse blank lines, drop exact-duplicate consecutive lines,
              keep the informative head + tail, ellipsize the middle.
- ``code``:   keep the last N lines (errors/result usually at the end) plus any
              traceback/error lines, dedupe repeated stack frames.
"""
from __future__ import annotations

import json
import logging
import re

logger = logging.getLogger(__name__)

# ---- public API -------------------------------------------------------------


def compress_for_llm(text: str, kind: str = "text", max_chars: int = 4000) -> str:
    """Compress ``text`` for LLM consumption, keeping the informative core.

    Args:
        text: Raw tool output / page content / JSON dump.
        kind: "json" | "text" | "code". Guessed from content when omitted/unknown.
        max_chars: Target maximum length of the returned string.

    Returns:
        Compressed string, never longer than ``max_chars`` (unless the input
        is already under it, in which case it is returned normalized).
    """
    if not text:
        return ""
    kind = _guess_kind(text) if kind not in ("json", "text", "code") else kind

    if kind == "json":
        out = _compress_json(text, max_chars)
    elif kind == "code":
        out = _compress_code(text, max_chars)
    else:
        out = _compress_text(text, max_chars)

    if len(out) > max_chars:
        out = out[:max_chars] + "\n…[已压缩]"
    return out


# ---- strategies --------------------------------------------------------------


def _guess_kind(text: str) -> str:
    stripped = text.lstrip()
    if stripped.startswith(("{", "[")):
        try:
            json.loads(text)
            return "json"
        except Exception:
            pass
    if re.search(r"(Traceback|Error:|File \"|\.py\b|^>>>|SyntaxError|TypeError)", text, re.M):
        return "code"
    return "text"


def _compress_json(text: str, max_chars: int) -> str:
    try:
        data = json.loads(text)
    except Exception:
        return _compress_text(text, max_chars)

    def _shrink(obj, depth: int = 0) -> object:
        """Recursively compact: sample arrays, drop empty/duplicate fields."""
        if depth > 4:
            return "..."
        if isinstance(obj, dict):
            out: dict[str, object] = {}
            seen: set[str] = set()
            for k, v in obj.items():
                if v is None or v == "" or v == [] or v == {}:
                    continue
                key = f"{k}:{type(v).__name__}"
                if key in seen:
                    continue
                seen.add(key)
                out[k] = _shrink(v, depth + 1)
                if len(out) >= 40:  # cap fields per object
                    out["..."] = f"+{len(obj) - len(out) + 1} fields omitted"
                    break
            return out
        if isinstance(obj, list):
            if len(obj) > 12:
                head = [_shrink(x, depth + 1) for x in obj[:6]]
                tail = [_shrink(x, depth + 1) for x in obj[-3:]]
                return head + [f"...({len(obj) - 9} items omitted)"] + tail
            return [_shrink(x, depth + 1) for x in obj]
        if isinstance(obj, str) and len(obj) > 300:
            return obj[:300] + "..."
        return obj

    try:
        compact = json.dumps(_shrink(data), ensure_ascii=False, separators=(",", ":"))
    except Exception:
        return _compress_text(text, max_chars)
    if len(compact) > max_chars:
        compact = compact[:max_chars] + "..."
    return compact


def _compress_text(text: str, max_chars: int) -> str:
    """Collapse blanks, dedupe consecutive lines, keep informative head+tail."""
    lines = [ln.rstrip() for ln in text.split("\n")]
    # collapse 3+ blank lines to one
    cleaned: list[str] = []
    blank_run = 0
    for ln in lines:
        if not ln.strip():
            blank_run += 1
            if blank_run > 2:
                continue
        else:
            blank_run = 0
        cleaned.append(ln)

    # dedupe exact consecutive repeats (common in logs)
    deduped: list[str] = []
    for ln in cleaned:
        if deduped and ln == deduped[-1] and len(ln) > 8:
            continue
        deduped.append(ln)

    joined = "\n".join(deduped).strip()
    if len(joined) <= max_chars:
        return joined

    # Keep head + tail, ellipsize middle. Head is structural (headings/first
    # lines), tail often holds the actual result/answer.
    head_chars = int(max_chars * 0.6)
    tail_chars = max_chars - head_chars - 20
    head = joined[:head_chars]
    tail = joined[-tail_chars:] if tail_chars > 0 else ""
    return f"{head}\n\n…[中间内容已压缩，全文 {len(joined)} 字符]…\n\n{tail}"


def _compress_code(text: str, max_chars: int) -> str:
    """Keep errors + tail. Stack frames are deduped to fight recursive logs."""
    lines = text.split("\n")

    # Find the error tail: last occurrence of traceback/error block.
    error_idx = -1
    for i, ln in enumerate(lines):
        if re.search(r"(Traceback \(|Error:|Exception:|raise |AssertionError)", ln):
            error_idx = i

    if error_idx >= 0:
        # Keep everything from the start of the error block (plus a bit before)
        start = max(0, error_idx - 3)
        out = "\n".join(lines[start:])
    else:
        # No error: keep last ~25 lines (result usually at the end)
        out = "\n".join(lines[-25:])

    # Dedupe consecutive repeated frames (infinite recursion / repeated logs)
    deduped: list[str] = []
    for ln in out.split("\n"):
        if deduped and ln == deduped[-1] and len(ln) > 8:
            continue
        deduped.append(ln)
    out = "\n".join(deduped)

    if len(out) > max_chars:
        out = out[:max_chars] + "\n…[已压缩]"
    return out
