"""Render-level visual self-check for Word (.docx) deliverables.

Mirrors ``pptx_render_audit`` for Word documents.  A pure-Python geometry
audit (page/margin validity, image/table overflow, blank-page risks from
explicit page breaks, empty documents, very small fonts) always runs.
Rendered pixel auditing (LibreOffice -> PDF -> PNG when available, macOS
QuickLook thumbnail as a degraded fallback) is enabled by default and can be
disabled with ``ENTELECHY_DOCX_RENDER=0/off/false/no``.  This module never
raises for missing/malformed files: it returns structured error issues.
"""
from __future__ import annotations

import copy
import logging
import os
import tempfile
from pathlib import Path
from typing import Any

from entelechy.core.pptx_render_audit import (
    _convert_to_pdf,
    _pixel_issues,
    _quicklook_render,
    _rasterize_pdf,
    probe_pptx_renderer,
)
from entelechy.generated import get_generated_dir

logger = logging.getLogger(__name__)

# Word / python-docx defaults: US Letter, 1.25in L/R margins, 1in T/B margins.
_DEFAULT_PAGE_W = 7772400
_DEFAULT_PAGE_H = 10058400
_DEFAULT_MARGIN_X = 1143000
_DEFAULT_MARGIN_Y = 914400
_EMU_PER_TWIP = 635
_EMU_PER_CM = 360000
_RENDER_DISABLED = {"0", "off", "false", "no"}
_MAX_ISSUES = 30
_MIN_FONT_PT = 7.0


def probe_docx_renderer() -> str:
    """Return the strongest available renderer: libreoffice|quicklook|none."""
    return probe_pptx_renderer()


def _emu(value: Any, default: int = 0) -> int:
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _section_issues(doc: Any) -> tuple[list[dict[str, Any]], int, int]:
    issues: list[dict[str, Any]] = []
    usable_widths: list[int] = []
    usable_heights: list[int] = []
    for idx, section in enumerate(doc.sections, start=1):
        page_w = _emu(getattr(section, "page_width", None), _DEFAULT_PAGE_W)
        page_h = _emu(getattr(section, "page_height", None), _DEFAULT_PAGE_H)
        left = _emu(getattr(section, "left_margin", None), _DEFAULT_MARGIN_X)
        right = _emu(getattr(section, "right_margin", None), _DEFAULT_MARGIN_X)
        top = _emu(getattr(section, "top_margin", None), _DEFAULT_MARGIN_Y)
        bottom = _emu(getattr(section, "bottom_margin", None), _DEFAULT_MARGIN_Y)
        if page_w <= 0 or page_h <= 0:
            issues.append({
                "code": "invalid_page_size",
                "severity": "error",
                "message": (
                    f"第 {idx} 节页面尺寸无效"
                    f"（{page_w / _EMU_PER_CM:.1f}×{page_h / _EMU_PER_CM:.1f}cm）"
                ),
            })
            continue
        usable_w = page_w - left - right
        usable_h = page_h - top - bottom
        if left < 0 or right < 0 or top < 0 or bottom < 0 or usable_w <= 0 or usable_h <= 0:
            issues.append({
                "code": "invalid_margins",
                "severity": "error",
                "message": (
                    f"第 {idx} 节页边距无效（可用区域 "
                    f"{usable_w / _EMU_PER_CM:.1f}×{usable_h / _EMU_PER_CM:.1f}cm），"
                    "正文可能被裁切或无法排版"
                ),
            })
            continue
        usable_widths.append(usable_w)
        usable_heights.append(usable_h)
    usable_w = min(usable_widths) if usable_widths else (
        _DEFAULT_PAGE_W - 2 * _DEFAULT_MARGIN_X
    )
    usable_h = min(usable_heights) if usable_heights else (
        _DEFAULT_PAGE_H - 2 * _DEFAULT_MARGIN_Y
    )
    return issues, usable_w, usable_h


def _image_issues(doc: Any, usable_w: int, usable_h: int) -> list[dict[str, Any]]:
    from docx.oxml.ns import qn

    issues: list[dict[str, Any]] = []
    for idx, extent in enumerate(doc.element.body.iter(qn("wp:extent")), start=1):
        try:
            cx = int(extent.get("cx") or 0)
            cy = int(extent.get("cy") or 0)
        except (TypeError, ValueError):
            continue
        if cx <= 0 or cy <= 0:
            continue
        problems: list[str] = []
        if usable_w > 0 and cx > usable_w * 1.02:
            problems.append(
                f"宽度 {cx / _EMU_PER_CM:.1f}cm 超过可用页宽 {usable_w / _EMU_PER_CM:.1f}cm"
            )
        if usable_h > 0 and cy > usable_h * 1.02:
            problems.append(
                f"高度 {cy / _EMU_PER_CM:.1f}cm 超过可用页高 {usable_h / _EMU_PER_CM:.1f}cm"
            )
        if problems:
            issues.append({
                "code": "image_overflow",
                "severity": "error",
                "message": f"第 {idx} 张图片{'，'.join(problems)}，渲染后可能被裁切或挤压版面",
            })
    return issues


def _table_issues(doc: Any, usable_w: int) -> list[dict[str, Any]]:
    from docx.oxml.ns import qn

    issues: list[dict[str, Any]] = []
    usable_twips = usable_w / _EMU_PER_TWIP
    for idx, table in enumerate(doc.tables, start=1):
        tbl = table._tbl  # noqa: SLF001
        pct_overflow = False
        widths: list[int] = []
        grid_w = 0
        for col in tbl.iter(qn("w:gridCol")):
            try:
                grid_w += int(col.get(qn("w:w")) or 0)
            except (TypeError, ValueError):
                continue
        if grid_w > 0:
            widths.append(grid_w)
        for tbl_w in tbl.iter(qn("w:tblW")):
            wtype = (tbl_w.get(qn("w:type")) or "dxa").lower()
            try:
                raw = int(tbl_w.get(qn("w:w")) or 0)
            except (TypeError, ValueError):
                raw = 0
            if wtype == "pct" and raw > 5000:
                pct_overflow = True
            elif wtype != "pct" and raw > 0:
                widths.append(raw)
        for tr in tbl.iter(qn("w:tr")):
            row_sum = 0
            for tc_w in tr.iter(qn("w:tcW")):
                wtype = (tc_w.get(qn("w:type")) or "dxa").lower()
                if wtype == "pct":
                    try:
                        if int(tc_w.get(qn("w:w")) or 0) > 5000:
                            pct_overflow = True
                    except (TypeError, ValueError):
                        pass
                    continue
                try:
                    raw = int(tc_w.get(qn("w:w")) or 0)
                except (TypeError, ValueError):
                    raw = 0
                if raw > 0:
                    row_sum += raw
            if row_sum > 0:
                widths.append(row_sum)
        if pct_overflow:
            issues.append({
                "code": "table_too_wide",
                "severity": "error",
                "message": f"第 {idx} 个表格宽度超过可用页宽（宽度比例 > 100%），列可能被裁切",
            })
            continue
        total = max(widths) if widths else 0
        if usable_twips > 0 and total > usable_twips * 1.02:
            issues.append({
                "code": "table_too_wide",
                "severity": "error",
                "message": (
                    f"第 {idx} 个表格宽度约 {total / 1440:.1f} 英寸，"
                    f"超过可用页宽 {usable_twips / 1440:.1f} 英寸，列可能被裁切"
                ),
            })
    return issues


def _body_events(doc: Any) -> list[str]:
    """Flatten body children into ordered ``content`` / ``break`` events."""
    from docx.oxml.ns import qn

    events: list[str] = []
    for child in doc.element.body:
        tag = child.tag
        if tag == qn("w:p"):
            for node in child.iter():
                node_tag = node.tag
                if node_tag == qn("w:t"):
                    if (node.text or "").strip():
                        events.append("content")
                elif node_tag == qn("w:br"):
                    if (node.get(qn("w:type")) or "").lower() == "page":
                        events.append("break")
                elif node_tag in (qn("w:drawing"), qn("w:pict"), qn("w:object")):
                    events.append("content")
        elif tag == qn("w:tbl"):
            events.append("content")
    collapsed: list[str] = []
    for event in events:
        if event == "content" and collapsed and collapsed[-1] == "content":
            continue
        collapsed.append(event)
    return collapsed


def _blank_page_issues(events: list[str]) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    if not events:
        return issues
    total_breaks = events.count("break")
    if events[0] == "break":
        issues.append({
            "page": 1,
            "code": "blank_page_risk",
            "severity": "warn",
            "message": "文档开头存在显式分页符，首页可能为空白",
        })
    break_no = 0
    idx = 0
    while idx < len(events):
        if events[idx] != "break":
            idx += 1
            continue
        end = idx
        while end < len(events) and events[end] == "break":
            end += 1
        run_len = end - idx
        if run_len >= 2:
            issues.append({
                "page": break_no + 2,
                "code": "blank_page_risk",
                "severity": "warn",
                "message": f"文档中存在连续 {run_len} 个显式分页符，可能产生空白页",
            })
        break_no += run_len
        idx = end
    if events[-1] == "break" and "content" in events[:-1]:
        trailing_page = total_breaks + 1
        if not any(
            item.get("page") == trailing_page and item.get("code") == "blank_page_risk"
            for item in issues
        ):
            issues.append({
                "page": trailing_page,
                "code": "blank_page_risk",
                "severity": "warn",
                "message": "文档末尾存在显式分页符，末尾可能多出空白页",
            })
    return issues


def _font_issues(doc: Any) -> list[dict[str, Any]]:
    small_runs = 0
    paragraphs = list(doc.paragraphs)
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                paragraphs.extend(cell.paragraphs)
    for para in paragraphs:
        for run in para.runs:
            size = run.font.size
            if size is None:
                continue
            try:
                pt = float(size.pt)
            except Exception:  # noqa: BLE001
                continue
            if 0 < pt < _MIN_FONT_PT:
                small_runs += 1
    style_small = False
    try:
        normal = doc.styles["Normal"]
        if normal is not None and normal.font.size is not None:
            style_small = 0 < float(normal.font.size.pt) < _MIN_FONT_PT
    except Exception:  # noqa: BLE001
        style_small = False
    if small_runs:
        return [{
            "code": "font_too_small",
            "severity": "warn",
            "message": (
                f"存在 {small_runs} 处字号小于 {_MIN_FONT_PT:g}pt 的文本，"
                "打印/预览时可能难以辨认"
            ),
            "count": small_runs,
        }]
    if style_small:
        return [{
            "code": "font_too_small",
            "severity": "warn",
            "message": f"正文默认字号小于 {_MIN_FONT_PT:g}pt，打印/预览时可能难以辨认",
        }]
    return []


def audit_docx_geometry(docx_path: str | Path) -> dict[str, Any]:
    """Pure-Python geometry/layout audit for a DOCX file (no renderer)."""
    path = Path(docx_path)
    if not path.is_file():
        issue = {"code": "file_missing", "severity": "error", "message": "文件不存在"}
        return {"kind": "docx", "issues": [issue], "issue_count": 1, "score": 0, "ok": False}
    issues: list[dict[str, Any]] = []
    try:
        from docx import Document

        doc = Document(str(path))
        section_issues, usable_w, usable_h = _section_issues(doc)
        issues.extend(section_issues)
        issues.extend(_image_issues(doc, usable_w, usable_h))
        issues.extend(_table_issues(doc, usable_w))
        events = _body_events(doc)
        issues.extend(_blank_page_issues(events))
        if not any(event == "content" for event in events):
            issues.append({
                "code": "empty_document",
                "severity": "error",
                "message": "文档没有任何正文内容（空文档）",
            })
        issues.extend(_font_issues(doc))
    except Exception as exc:  # noqa: BLE001
        logger.debug("docx geometry audit failed: %s", exc)
        issue = {
            "code": "docx_unreadable",
            "severity": "error",
            "message": f"无法解析 DOCX 文档: {type(exc).__name__}: {exc}",
        }
        return {"kind": "docx", "issues": [issue], "issue_count": 1, "score": 0, "ok": False}
    errors = [item for item in issues if item.get("severity") == "error"]
    penalty = min(60, len(issues) * 8 + len(errors) * 10)
    return {
        "kind": "docx",
        "issues": issues[:_MAX_ISSUES],
        "issue_count": len(issues),
        "score": max(0, 100 - penalty),
        "ok": len(errors) == 0,
    }


def _render_disabled() -> bool:
    return (
        os.environ.get("ENTELECHY_DOCX_RENDER", "1").strip().lower()
        in _RENDER_DISABLED
    )


_DOCX_AUDIT_CACHE: dict[tuple[str, int, int, str], dict[str, Any]] = {}


def audit_docx_render(docx_path: str | Path) -> dict[str, Any]:
    """Geometry audit + optional rendered pixel audit for a DOCX file."""
    path = Path(docx_path)
    try:
        stat = path.stat()
        env_flag = os.environ.get("ENTELECHY_DOCX_RENDER", "1").strip().lower()
        cache_key = (str(path.resolve()), int(stat.st_mtime_ns), int(stat.st_size), env_flag)
        cached = _DOCX_AUDIT_CACHE.get(cache_key)
        if cached is not None:
            return copy.deepcopy(cached)
    except OSError:
        cache_key = None
    if not path.is_file():
        return {
            "ok": False,
            "renderer": "none",
            "rendered_pages": 0,
            "issues": [{
                "page": 0,
                "code": "file_missing",
                "severity": "error",
                "message": "文件不存在",
            }],
            "issue_count": 1,
            "score": 0,
        }
    geometry = audit_docx_geometry(path)
    issues = list(geometry.get("issues") or [])
    total_count = int(geometry.get("issue_count") or len(issues))
    base_ok = bool(geometry.get("ok", True))
    renderer = "none"
    rendered = 0
    pixel_issues: list[dict[str, Any]] = []
    if not _render_disabled():
        try:
            cache = get_generated_dir() / ".render_audit" / path.stem
            cache.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=str(cache), prefix="r-") as tmp_dir:
                tmp = Path(tmp_dir)
                pdf = _convert_to_pdf(path, tmp)
                images: list[Path] = []
                if pdf is not None:
                    renderer = "libreoffice"
                    images = _rasterize_pdf(pdf, tmp)
                if not images:
                    ql_images = _quicklook_render(path, tmp)
                    if ql_images:
                        renderer = "quicklook"
                        images = ql_images
                if images:
                    rendered = len(images)
                    for item in _pixel_issues(images):
                        normalized = dict(item)
                        if "slide" in normalized:
                            normalized["page"] = normalized.pop("slide")
                        pixel_issues.append(normalized)
        except Exception as exc:  # noqa: BLE001
            logger.debug("docx render audit failed: %s", exc)
    issues.extend(pixel_issues)
    total_count += len(pixel_issues)
    errors = [item for item in issues if item.get("severity") == "error"]
    penalty = min(60, total_count * 8 + len(errors) * 10)
    result = {
        "ok": base_ok and len(errors) == 0,
        "renderer": renderer,
        "rendered_pages": rendered,
        "issues": issues[:_MAX_ISSUES],
        "issue_count": total_count,
        "score": max(0, 100 - penalty),
    }
    if cache_key is not None:
        if len(_DOCX_AUDIT_CACHE) >= 64:
            _DOCX_AUDIT_CACHE.pop(next(iter(_DOCX_AUDIT_CACHE)))
        _DOCX_AUDIT_CACHE[cache_key] = copy.deepcopy(result)
    return result


def docx_visual_audit(docx_path: str | Path, render: bool = False) -> dict[str, Any]:
    """Geometry audit + optional rendered audit, merged for tool callers."""
    if render:
        result = audit_docx_render(docx_path)
        result["kind"] = "docx"
        result["render_checked"] = True
        return result
    result = audit_docx_geometry(docx_path)
    result["renderer"] = "none"
    result["rendered_pages"] = 0
    result["render_checked"] = False
    return result


async def audit_docx_visual_async(docx_path: str | Path, render: bool = False) -> dict[str, Any]:
    """Run :func:`docx_visual_audit` in a worker thread (for async callers)."""
    import asyncio

    return await asyncio.to_thread(docx_visual_audit, docx_path, render)


def attach_docx_visual_warnings(
    result: dict[str, Any], audit: dict[str, Any] | None
) -> dict[str, Any]:
    """Attach the audit to a ``make_docx`` result and append actionable warnings."""
    if not audit:
        return result
    result["layout_audit"] = audit
    result["visual_audit"] = audit
    issues = list(audit.get("issues") or [])
    if not issues:
        return result
    first = "；".join(str(item.get("message") or "") for item in issues[:2])
    warnings = list(result.get("warnings") or [])
    warnings.append(
        f"文档版式/视觉自检发现 {audit.get('issue_count', len(issues))} 个问题（{first}），"
        "请调整页边距、表格/图片尺寸或删除多余分页符后重新生成。"
    )
    result["warnings"] = warnings
    return result
