"""Lightweight preflight for generated HTML/JS deliverables.

Catches inline-script syntax errors (the classic "one mismatched quote kills
every interaction and leaves reveal-animated sections invisible" failure)
right after ``file_write`` / ``make_html`` returns, so the agent can repair the
file inside the same run instead of shipping a broken page.

Uses ``node --check`` when a Node.js binary is available.  When Node is absent
the check degrades to ``ok=None`` ("unavailable") and never blocks the write.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

_SCRIPT_RE = re.compile(r"<script\b([^>]*)>(.*?)</script\s*>", re.IGNORECASE | re.DOTALL)
_SRC_ATTR_RE = re.compile(r"\bsrc\s*=", re.IGNORECASE)
_TYPE_ATTR_RE = re.compile(r"""\btype\s*=\s*["']?([^"'\s>]+)""", re.IGNORECASE)
_SKIP_TYPES = {"application/json", "application/ld+json", "importmap", "speculationrules"}
_NODE_CANDIDATES = (
    "/usr/local/bin/node",
    "/opt/homebrew/bin/node",
    "/usr/bin/node",
)


def _node_bin() -> str | None:
    override = os.environ.get("ENTELECHY_NODE_BIN")
    if override and Path(override).is_file():
        return override
    found = shutil.which("node")
    if found:
        return found
    for candidate in _NODE_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    return None


def _check_with_node(node: str, source: str, *, module: bool = False) -> tuple[bool, str]:
    suffix = ".mjs" if module else ".js"
    fd, tmp = tempfile.mkstemp(prefix="entelechy_web_check_", suffix=suffix)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(source)
        proc = subprocess.run(
            [node, "--check", tmp],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        if proc.returncode == 0:
            return True, ""
        stderr = (proc.stderr or proc.stdout or "syntax check failed").strip()
        # Keep the message compact: drop the temp path and code-frame noise.
        lines = [ln.replace(tmp, "inline-script") for ln in stderr.splitlines() if ln.strip()]
        message = "\n".join(lines[:6])
        return False, message
    except subprocess.TimeoutExpired:
        return False, "node --check timed out"
    except OSError as exc:
        return False, f"node --check failed to start: {exc}"
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _summarize_error(raw: str) -> str:
    """Extract the most useful line (SyntaxError/ReferenceError) from node output."""
    for line in raw.splitlines():
        if "Error" in line:
            return line.strip()[:240]
    lines = [ln for ln in raw.splitlines() if ln.strip()]
    return lines[-1][:240] if lines else "syntax error"


def verify_html_text(html: str, *, filename: str = "index.html") -> dict[str, Any]:
    """Validate every inline classic/module script in an HTML document."""
    scripts: list[tuple[int, str, bool, int]] = []
    for idx, match in enumerate(_SCRIPT_RE.finditer(html), start=1):
        attrs = match.group(1) or ""
        body = match.group(2) or ""
        if _SRC_ATTR_RE.search(attrs):
            continue
        type_match = _TYPE_ATTR_RE.search(attrs)
        script_type = (type_match.group(1) if type_match else "").strip().lower()
        if script_type in _SKIP_TYPES:
            continue
        if not body.strip():
            continue
        line_offset = html[: match.start(2)].count("\n") + 1
        scripts.append((idx, body, script_type == "module", line_offset))

    result: dict[str, Any] = {
        "ok": True,
        "engine": "none",
        "checked": 0,
        "errors": [],
        "filename": filename,
    }
    if not scripts:
        return result
    node = _node_bin()
    if not node:
        result.update({
            "ok": None,
            "engine": "unavailable",
            "checked": 0,
            "note": "未检测到 Node.js，跳过内联脚本语法校验；请手动确认页面可打开且交互正常。",
        })
        return result

    errors: list[dict[str, Any]] = []
    for idx, body, is_module, line_offset in scripts:
        ok, raw = _check_with_node(node, body, module=is_module)
        if not ok:
            message = _summarize_error(raw)
            reported_line = None
            m = re.search(r"inline-script:(\d+)", raw)
            if m:
                reported_line = line_offset + int(m.group(1)) - 1
            errors.append({
                "block": idx,
                "line": reported_line,
                "message": message,
            })
    result["engine"] = "node"
    result["checked"] = len(scripts)
    if errors:
        result["ok"] = False
        result["errors"] = errors
        result["hint"] = (
            "生成页面的内联 JavaScript 存在语法错误：整段脚本都不会执行，交互（菜单/折叠/按钮）"
            "及依赖脚本显现的区块会失效。请修复后用 file_write 重新写入，直到校验通过。"
        )
    return result


def verify_js_text(source: str, *, filename: str = "script.js", module: bool = False) -> dict[str, Any]:
    result: dict[str, Any] = {"ok": True, "engine": "none", "checked": 0, "errors": [], "filename": filename}
    if not source.strip():
        return result
    node = _node_bin()
    if not node:
        result.update({"ok": None, "engine": "unavailable", "note": "未检测到 Node.js，跳过 JS 语法校验。"})
        return result
    ok, raw = _check_with_node(node, source, module=module)
    result["engine"] = "node"
    result["checked"] = 1
    if not ok:
        result["ok"] = False
        reported = None
        m = re.search(r"inline-script:(\d+)", raw)
        if m:
            reported = int(m.group(1))
        result["errors"] = [{"block": 1, "line": reported, "message": _summarize_error(raw)}]
        result["hint"] = "JavaScript 语法校验未通过，请修复后再交付。"
    return result


def verify_web_file(path: str | Path) -> dict[str, Any] | None:
    """Return a verification report for .html/.htm/.js/.mjs files, else None."""
    target = Path(path)
    suffix = target.suffix.lower()
    if suffix not in {".html", ".htm", ".js", ".mjs"}:
        return None
    try:
        text = target.read_text(encoding="utf-8")
    except OSError as exc:
        return {"ok": None, "engine": "unavailable", "errors": [], "filename": target.name,
                "note": f"无法读取文件进行校验：{exc}"}
    if suffix in {".js", ".mjs"}:
        return verify_js_text(text, filename=target.name, module=suffix == ".mjs")
    return verify_html_text(text, filename=target.name)
