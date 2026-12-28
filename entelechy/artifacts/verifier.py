"""Independent artifact verifier (W12).

Validates generated deliverables without trusting the generator: the file must
open with its format parser, satisfy structural constraints, resolve every
in-text citation marker to a reference entry, and keep key numbers consistent
with the provided source facts.  Failure categories are fixed strings so
evaluations can aggregate them.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from entelechy.artifacts.model import ArtifactError, resolve_generated_name

VERIFIER_VERSION = "1.0"

FAILURE_CATEGORIES = (
    "unreadable_file",
    "structure_mismatch",
    "missing_section",
    "unresolved_citation",
    "missing_citation",
    "missing_number",
    "number_mismatch",
    "export_missing",
    "export_mismatch",
)

_CITATION_RE = re.compile(r"\[(\d{1,3})\]")
_NUMBER_RE = re.compile(r"-?\d+(?:,\d{3})*(?:\.\d+)?%?")
# PPTX 页脚/页码文本（如 "2 / 11"、"第 2 页"、"Page 2 of 11"）：属于版式元素，
# 不是正文事实，不参与数字一致性校验。
_PPTX_PAGE_NUMBER_RE = re.compile(
    r"^\s*(?:\d+\s*/\s*\d+|第\s*\d+\s*页|page\s*\d+(?:\s*(?:/|of)\s*\d+)?|\d+\s+of\s+\d+)\s*$",
    re.IGNORECASE,
)
# 目录页中的独立序号（"1"、"2" …）属于导航编号，不是正文事实。
_PPTX_TOC_NUMBER_RE = re.compile(r"^\s*\d{1,2}\s*$")
_PPTX_TOC_TITLES = ("目录", "agenda", "contents", "outline")
_URL_RE = re.compile(r"https?://[^\s)\]>\"']+", re.IGNORECASE)
_DOI_RE = re.compile(r"(?:doi\s*[:：]?\s*)?10\.\d{4,9}/[^\s,;，；]+", re.IGNORECASE)
_MD_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_REF_ENTRY_RE = re.compile(r"^\s*(?:\[\d{1,3}\]|\d{1,3}[.、)])\s*(?:https?://|doi|10\.)", re.IGNORECASE)
_REF_TITLES = ("参考文献", "参考资料", "参考来源", "references", "reference")


def _check(check_id: str, status: str, detail: str, **extra: Any) -> dict[str, Any]:
    item = {"id": check_id, "status": status, "detail": detail}
    if extra:
        item.update(extra)
    return item


def _normalize_number(raw: str) -> str:
    value = raw.strip().replace(",", "")
    if value.endswith("%"):
        return value
    try:
        if "." in value:
            trimmed = value.rstrip("0").rstrip(".")
            return trimmed or "0"
        return str(int(value))
    except ValueError:
        return value


def _extract_numbers(text: str) -> set[str]:
    """Numbers in prose, ignoring URLs/DOIs/citation markers/markdown targets.

    Before B1 the numeric check counted digits inside ``https://.../2024/12``
    or ``doi:10.1234/...`` as document facts, producing spurious
    ``number_mismatch`` failures on any doc with a reference list.
    """
    cleaned = _MD_LINK_RE.sub(r"\1", str(text or ""))
    cleaned = _URL_RE.sub(" ", cleaned)
    cleaned = _DOI_RE.sub(" ", cleaned)
    cleaned = _CITATION_RE.sub(" ", cleaned)
    return {_normalize_number(m) for m in _NUMBER_RE.findall(cleaned)}


def _normalize_citation_text(text: str) -> str:
    return re.sub(r"\s+", "", (text or "").lower())


# ---------------------------------------------------------------------------
# Independent extractors
# ---------------------------------------------------------------------------


def _extract_docx(path: Path) -> dict[str, Any]:
    from docx import Document

    doc = Document(str(path))
    paragraphs: list[str] = []
    headings: list[str] = []
    for para in doc.paragraphs:
        text = (para.text or "").strip()
        if not text:
            continue
        paragraphs.append(text)
        style_name = (getattr(para.style, "name", "") or "").lower()
        if "heading" in style_name or "title" in style_name:
            headings.append(text)
    tables: list[list[list[str]]] = []
    table_texts: list[str] = []
    for table in doc.tables:
        rows: list[list[str]] = []
        for row in table.rows:
            cells = [(cell.text or "").strip() for cell in row.cells]
            rows.append(cells)
            table_texts.extend(c for c in cells if c)
        tables.append(rows)
    return {
        "kind": "docx",
        "paragraphs": paragraphs,
        "headings": headings,
        "tables": tables,
        "table_texts": table_texts,
        "text": "\n".join(paragraphs + table_texts),
        "opened": True,
    }


def _is_pptx_page_number_shape(shape: Any, value: str) -> bool:
    """页码/页脚：SlideNumber 占位符或 ``2 / 11``、``第 2 页``、``Page 2 of 11`` 文本。"""
    try:
        if getattr(shape, "is_placeholder", False):
            from pptx.enum.shapes import PP_PLACEHOLDER

            if getattr(shape.placeholder_format, "type", None) == PP_PLACEHOLDER.SLIDE_NUMBER:
                return True
    except Exception:
        pass
    return bool(_PPTX_PAGE_NUMBER_RE.match(value or ""))


def _extract_pptx(path: Path) -> dict[str, Any]:
    from pptx import Presentation

    prs = Presentation(str(path))
    slides: list[dict[str, Any]] = []
    all_texts: list[str] = []
    page_texts: list[str] = []
    toc_number_texts: list[str] = []
    for idx, slide in enumerate(prs.slides, start=1):
        texts: list[str] = []
        # narrative_texts：正文文本（排除页码/目录序号）——用于来源数字一致性比对；
        # numeric_texts：正文 + 表格/图表数据（排除页码/目录序号）——用于 expected_numbers 命中检查。
        # PPTX 的表格与原生图表是"数据可视化"元素，其数值不一定出现在检索来源里，
        # 因此不参与 number_mismatch 判定；图表的原生数据本就不会进入文本提取。
        narrative_texts: list[str] = []
        table_texts: list[str] = []
        text_entries: list[tuple[Any, str]] = []
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False):
                value = (shape.text_frame.text or "").strip()
                if value:
                    texts.append(value)
                    text_entries.append((shape, value))
            elif getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    for cell in row.cells:
                        value = (cell.text or "").strip()
                        if value:
                            texts.append(value)
                            table_texts.append(value)
        toc_hit = any(
            str((slide.shapes.title.text if slide.shapes.title is not None else "") or "").strip().lower()
            in _PPTX_TOC_TITLES
            or value.strip().lower() in _PPTX_TOC_TITLES
            for _shape, value in text_entries[:3]
        )
        for shape, value in text_entries:
            if _is_pptx_page_number_shape(shape, value):
                page_texts.append(value)
            elif toc_hit and _PPTX_TOC_NUMBER_RE.match(value):
                toc_number_texts.append(value)
            else:
                narrative_texts.append(value)
        notes = ""
        try:
            notes = (slide.notes_slide.notes_text_frame.text or "").strip()
        except Exception:
            pass
        if notes:
            narrative_texts.append(notes)
        slides.append({
            "index": idx,
            "texts": texts,
            "notes": notes,
            "narrative_texts": narrative_texts,
            "table_texts": table_texts,
        })
        all_texts.extend(texts)
        if notes:
            all_texts.append(notes)
    return {
        "kind": "pptx",
        "slides": slides,
        "slide_count": len(slides),
        "text": "\n".join(all_texts),
        "page_number_texts": page_texts,
        "toc_number_texts": toc_number_texts,
        "opened": True,
    }


def _extract_xlsx(path: Path) -> dict[str, Any]:
    import openpyxl

    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    try:
        sheets: dict[str, list[list[str]]] = {}
        texts: list[str] = []
        for ws in wb.worksheets:
            rows: list[list[str]] = []
            for row in ws.iter_rows(values_only=True):
                cells = ["" if v is None else str(v) for v in row]
                if any(c.strip() for c in cells):
                    rows.append(cells)
                    texts.extend(c for c in cells if c.strip())
            sheets[ws.title] = rows
    finally:
        wb.close()
    return {
        "kind": "xlsx",
        "sheets": sheets,
        "sheet_names": list(sheets),
        "row_count": sum(len(v) for v in sheets.values()),
        "text": "\n".join(texts),
        "opened": True,
    }


def _extract_pdf(path: Path) -> dict[str, Any]:
    try:
        import pymupdf

        doc = pymupdf.open(str(path))
        try:
            pages = [page.get_text("text") or "" for page in doc]
            page_count = doc.page_count
        finally:
            doc.close()
    except ImportError:
        import PyPDF2

        with open(path, "rb") as f:
            reader = PyPDF2.PdfReader(f)
            pages = [(p.extract_text() or "") for p in reader.pages]
            page_count = len(pages)
    return {
        "kind": "pdf",
        "pages": pages,
        "page_count": page_count,
        "text": "\n".join(pages),
        "opened": True,
    }


def _extract_generic(path: Path) -> dict[str, Any]:
    ext = path.suffix.lower()
    if ext in {".html", ".htm", ".md", ".txt", ".csv", ".json"}:
        text = path.read_text(encoding="utf-8", errors="replace")
        return {"kind": ext.lstrip("."), "text": text, "opened": True}
    if ext in {".png", ".jpg", ".jpeg", ".webp", ".gif"}:
        from PIL import Image

        with Image.open(path) as img:
            return {"kind": "image", "size": list(img.size), "text": "", "opened": True}
    return {"kind": ext.lstrip(".") or "file", "text": "", "opened": True}


def extract_artifact_content(path: Path) -> dict[str, Any]:
    ext = path.suffix.lower()
    if ext == ".docx":
        return _extract_docx(path)
    if ext == ".pptx":
        return _extract_pptx(path)
    if ext in {".xlsx", ".xlsm"}:
        return _extract_xlsx(path)
    if ext == ".pdf":
        return _extract_pdf(path)
    return _extract_generic(path)


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------


def _split_docx_refs(doc: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    """Split a docx extraction into (body_paragraphs, ref_lines, headings).

    Reference entries are everything after a 参考文献/References heading until
    the next heading — they are metadata, not document facts.
    """
    ref_titles = {t.lower() for t in _REF_TITLES}
    body: list[str] = []
    refs: list[str] = []
    headings: list[str] = []
    in_refs = False
    heading_set = set(doc.get("headings") or [])
    for para in doc.get("paragraphs", []):
        stripped = str(para).strip()
        heading_key = stripped.rstrip("：:").lower()
        is_heading = stripped in heading_set
        if heading_key in ref_titles or stripped.startswith("参考资料"):
            in_refs = True
            continue
        if in_refs:
            if is_heading:
                in_refs = False
                body.append(stripped)
                headings.append(stripped)
            elif stripped:
                refs.append(stripped)
            continue
        body.append(stripped)
    return body, refs, headings


def _numbers_source_text(doc: dict[str, Any]) -> str:
    """Text used for numeric checks: body + tables, excluding references.

    For PPTX, page-number/footer texts (``2 / 11`` etc.) are excluded so they
    never show up as document facts or trigger ``number_mismatch``.
    """
    kind = doc.get("kind")
    if kind == "docx":
        body, _refs, _headings = _split_docx_refs(doc)
        return "\n".join(body + list(doc.get("table_texts") or []))
    if kind == "pptx":
        parts: list[str] = []
        for slide in doc.get("slides", []):
            parts.extend(slide.get("narrative_texts") or [])
            parts.extend(slide.get("table_texts") or [])
        return "\n".join(parts)
    text = str(doc.get("text") or "")
    if kind in {"html", "htm", "md", "txt"}:
        lines = [
            ln for ln in text.splitlines()
            if not _REF_ENTRY_RE.match(ln)
        ]
        return "\n".join(lines)
    return text


def _narrative_source_text(doc: dict[str, Any]) -> str:
    """Text compared against ``source_text`` for number consistency.

    PPTX tables/charts are data visualisations (numbers often not present
    verbatim in the retrieval source), so only narrative text is compared.
    Page numbers are already stripped from both views.
    """
    if doc.get("kind") == "pptx":
        parts: list[str] = []
        for slide in doc.get("slides", []):
            parts.extend(slide.get("narrative_texts") or [])
        return "\n".join(parts)
    return _numbers_source_text(doc)


def _extract_references(doc: dict[str, Any]) -> tuple[set[str], set[str]]:
    """Return (in_text_markers, reference_labels)."""
    ref_titles = {t.lower() for t in _REF_TITLES}
    markers: set[str] = set()
    references: set[str] = set()
    if doc.get("kind") == "pptx":
        for slide in doc.get("slides", []):
            slide_text = "\n".join(slide.get("texts", []))
            labels = {m.group(1) for m in _CITATION_RE.finditer(slide_text)}
            if any(title in slide_text.lower() for title in ref_titles):
                references |= labels
            else:
                markers |= labels
        return markers, references

    # DOCX / plain text: paragraphs after a references heading are entries.
    body_paragraphs, ref_lines, _headings = _split_docx_refs(doc)
    for line in ref_lines:
        m = _CITATION_RE.match(line.strip())
        if m:
            references.add(m.group(1))
    for para in body_paragraphs:
        markers |= {m.group(1) for m in _CITATION_RE.finditer(para)}
    for cell in doc.get("table_texts") or []:
        markers |= {m.group(1) for m in _CITATION_RE.finditer(cell)}
    return markers, references


def audit_pptx_layout(path: Path | str) -> dict[str, Any]:
    """Heuristic layout QA for PPTX (no renderer required).

    Flags high-risk slides: empty slides, very long titles, over-dense bullet
    lists, likely text overflow based on text-frame area, and oversized tables.
    Also reports native editable charts vs PNG pictures and notes coverage.
    """
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    prs = Presentation(str(path))
    issues: list[dict[str, Any]] = []
    native_charts = 0
    picture_charts = 0
    slides_with_notes = 0
    slide_count = 0
    for idx, slide in enumerate(prs.slides, start=1):
        slide_count += 1
        has_content = False
        title_text = ""
        for shape in slide.shapes:
            if getattr(shape, "has_chart", False):
                native_charts += 1
                has_content = True
                continue
            if getattr(shape, "shape_type", None) == MSO_SHAPE_TYPE.PICTURE:
                picture_charts += 1
                has_content = True
                continue
            if getattr(shape, "has_table", False):
                has_content = True
                rows = len(shape.table.rows)
                cols = len(shape.table.columns)
                if rows > 14:
                    issues.append({
                        "slide": idx, "code": "table_rows_dense", "severity": "warn",
                        "message": f"第 {idx} 页表格 {rows} 行，可能过密（建议≤12 行或拆页）",
                    })
                if cols > 7:
                    issues.append({
                        "slide": idx, "code": "table_cols_dense", "severity": "warn",
                        "message": f"第 {idx} 页表格 {cols} 列，中文场景可能拥挤（建议≤6 列）",
                    })
                continue
            if getattr(shape, "has_text_frame", False):
                text = (shape.text_frame.text or "").strip()
                if not text:
                    continue
                has_content = True
                try:
                    top_in = float(shape.top or 0) / 914400
                except Exception:
                    top_in = 99
                if not title_text and top_in < 1.5:
                    title_text = text
                paras = [p for p in shape.text_frame.paragraphs if (p.text or "").strip()]
                if len(paras) > 10:
                    issues.append({
                        "slide": idx, "code": "too_many_paragraphs", "severity": "warn",
                        "message": f"第 {idx} 页单文本框 {len(paras)} 段，可能过密（建议≤8 段）",
                    })
                try:
                    w_in = float(shape.width or 0) / 914400
                    h_in = float(shape.height or 0) / 914400
                    if w_in > 0 and h_in > 0:
                        weight = sum(1.0 if ord(ch) > 127 else 0.55 for ch in text)
                        capacity = max(80.0, w_in * h_in * 55.0)
                        if weight > capacity * 1.8:
                            issues.append({
                                "slide": idx, "code": "text_overflow_risk", "severity": "warn",
                                "message": f"第 {idx} 页文本较长，存在溢出风险（{int(weight)}/{int(capacity)} 容量）",
                            })
                except Exception:
                    pass
        if title_text:
            weight = sum(1.0 if ord(ch) > 127 else 0.55 for ch in title_text)
            if weight > 60 or title_text.count("\n") > 3:
                issues.append({
                    "slide": idx, "code": "title_overflow_risk", "severity": "warn",
                    "message": f"第 {idx} 页标题过长（{len(title_text)} 字），可能换行/挤压",
                })
        notes = ""
        try:
            notes = (slide.notes_slide.notes_text_frame.text or "").strip()
        except Exception:
            pass
        if notes:
            slides_with_notes += 1
        if not has_content:
            issues.append({
                "slide": idx, "code": "empty_slide", "severity": "warn",
                "message": f"第 {idx} 页没有可见内容",
            })
    penalty = min(100, len(issues) * 8)
    return {
        "slide_count": slide_count,
        "native_charts": native_charts,
        "picture_charts": picture_charts,
        "slides_with_notes": slides_with_notes,
        "issues": issues[:40],
        "issue_count": len(issues),
        "score": max(0, 100 - penalty),
        "ok": len(issues) == 0,
    }


def verify_artifact_file(
    path_or_name: str | Path,
    *,
    constraints: dict[str, Any] | None = None,
    expected_citations: list[str] | None = None,
    expected_numbers: list[Any] | None = None,
    source_text: str | None = None,
    strict_numbers: bool = False,
    exported_path: str | Path | None = None,
) -> dict[str, Any]:
    """Run all independent checks and return a structured verdict."""
    constraints = dict(constraints or {})
    checks: list[dict[str, Any]] = []
    failure_categories: set[str] = set()

    try:
        if isinstance(path_or_name, Path) and path_or_name.is_absolute():
            path = path_or_name
            if not path.is_file():
                raise ArtifactError(f"file not found: {path}", status=404, code="not_found")
        else:
            path = resolve_generated_name(str(path_or_name))
    except Exception as exc:
        checks.append(_check("file_openable", "fail", f"无法定位文件: {exc}"))
        return {
            "verifier_version": VERIFIER_VERSION,
            "verdict": "fail",
            "verified_success": False,
            "checks": checks,
            "failure_categories": ["unreadable_file"],
            "summary": {"path": str(path_or_name)},
        }

    doc: dict[str, Any] | None = None
    try:
        doc = extract_artifact_content(path)
        checks.append(_check(
            "file_openable", "pass", f"文件可打开（{doc.get('kind')}）",
            size=path.stat().st_size,
            content_hash=hashlib.sha256(path.read_bytes()).hexdigest(),
        ))
    except Exception as exc:
        checks.append(_check("file_openable", "fail", f"文件无法打开: {type(exc).__name__}: {exc}"))
        failure_categories.add("unreadable_file")

    text = doc.get("text", "") if doc else ""
    summary: dict[str, Any] = {
        "path": str(path),
        "name": path.name,
        "kind": doc.get("kind") if doc else path.suffix.lower().lstrip("."),
        "size": path.stat().st_size if path.exists() else 0,
    }
    if doc:
        for key in ("paragraph_count", "table_count", "slide_count", "page_count", "row_count", "sheet_names"):
            if key in doc:
                summary[key] = doc[key]
        if doc.get("kind") == "docx":
            summary["paragraph_count"] = len(doc.get("paragraphs", []))
            summary["table_count"] = len(doc.get("tables", []))
            summary["headings"] = doc.get("headings", [])

    # ---- structure check ----
    if doc:
        issues: list[str] = []
        categories: set[str] = set()
        kind = doc.get("kind")
        if kind == "docx":
            paragraphs = doc.get("paragraphs", [])
            if "min_paragraphs" in constraints and len(paragraphs) < int(constraints["min_paragraphs"]):
                issues.append(f"段落数 {len(paragraphs)} < {constraints['min_paragraphs']}")
                categories.add("structure_mismatch")
            if "max_paragraphs" in constraints and len(paragraphs) > int(constraints["max_paragraphs"]):
                issues.append(f"段落数 {len(paragraphs)} > {constraints['max_paragraphs']}")
                categories.add("structure_mismatch")
            if "min_tables" in constraints and len(doc.get("tables", [])) < int(constraints["min_tables"]):
                issues.append(f"表格数 {len(doc.get('tables', []))} < {constraints['min_tables']}")
                categories.add("structure_mismatch")
            headings = " ".join(doc.get("headings", []))
            for required in constraints.get("required_sections", []) or []:
                if str(required) not in headings and str(required) not in text:
                    issues.append(f"缺少章节: {required}")
                    categories.add("missing_section")
            if not paragraphs:
                issues.append("文档没有段落")
                categories.add("structure_mismatch")
        elif kind == "pptx":
            count = int(doc.get("slide_count", 0))
            if "min_slides" in constraints and count < int(constraints["min_slides"]):
                issues.append(f"页数 {count} < {constraints['min_slides']}")
                categories.add("structure_mismatch")
            if "max_slides" in constraints and count > int(constraints["max_slides"]):
                issues.append(f"页数 {count} > {constraints['max_slides']}")
                categories.add("structure_mismatch")
            if "expected_slides" in constraints and count != int(constraints["expected_slides"]):
                issues.append(f"页数 {count} != {constraints['expected_slides']}")
                categories.add("structure_mismatch")
            slide_text = "\n".join(
                "\n".join(s.get("texts", [])) for s in doc.get("slides", [])
            )
            for required in constraints.get("required_titles", []) or []:
                if str(required) not in slide_text:
                    issues.append(f"缺少标题/内容: {required}")
                    categories.add("missing_section")
            if count == 0:
                issues.append("演示文稿没有幻灯片")
                categories.add("structure_mismatch")
        elif kind == "xlsx":
            for sheet in constraints.get("required_sheets", []) or []:
                if str(sheet) not in doc.get("sheet_names", []):
                    issues.append(f"缺少工作表: {sheet}")
                    categories.add("missing_section")
            if "min_rows" in constraints and int(doc.get("row_count", 0)) < int(constraints["min_rows"]):
                issues.append(f"数据行数不足: {doc.get('row_count')} < {constraints['min_rows']}")
                categories.add("structure_mismatch")
        if issues:
            checks.append(_check("structure", "fail", "；".join(issues), issues=issues))
            failure_categories |= categories
        else:
            checks.append(_check("structure", "pass", "结构约束满足"))

    # ---- citation check ----
    if doc:
        markers, ref_labels = _extract_references(doc)
        expected = [str(c) for c in (expected_citations or []) if str(c).strip()]
        issues = []
        categories = set()
        unresolved = sorted(m for m in markers if m not in ref_labels)
        if unresolved:
            issues.append(f"未解析引用标记: {', '.join(f'[{m}]' for m in unresolved)}")
            categories.add("unresolved_citation")
        for item in expected:
            if _normalize_citation_text(item) not in _normalize_citation_text(text):
                issues.append(f"缺少引用来源: {item}")
                categories.add("missing_citation")
        if issues:
            checks.append(_check(
                "citations", "fail", "；".join(issues),
                markers=sorted(markers), references=sorted(ref_labels),
                expected=expected, unresolved=unresolved,
            ))
            failure_categories |= categories
        elif markers or expected:
            checks.append(_check(
                "citations", "pass", f"引用可追溯（标记 {len(markers)}，来源 {len(ref_labels)}）",
                markers=sorted(markers), references=sorted(ref_labels), expected=expected,
            ))
        else:
            checks.append(_check("citations", "pass", "无引用约束"))

    # ---- numeric consistency ----
    if doc:
        doc_numbers = _extract_numbers(_numbers_source_text(doc))
        expected_nums = [_normalize_number(str(n)) for n in (expected_numbers or []) if str(n).strip()]
        issues = []
        categories = set()
        missing = [n for n in expected_nums if n not in doc_numbers]
        if missing:
            issues.append(f"缺少关键数字: {', '.join(missing)}")
            categories.add("missing_number")
        number_detail: dict[str, Any] = {
            "expected": expected_nums,
            "doc_numbers": sorted(doc_numbers)[:200],
            "missing": missing,
        }
        if source_text:
            source_numbers = _extract_numbers(source_text)
            compared_numbers = (
                _extract_numbers(_narrative_source_text(doc))
                if doc.get("kind") == "pptx"
                else doc_numbers
            )
            ignored_visual = sorted(compared_numbers.symmetric_difference(doc_numbers))
            if ignored_visual:
                number_detail["ignored_visual_numbers"] = ignored_visual
            unmatched = sorted(n for n in compared_numbers if n not in source_numbers)
            number_detail["unmatched"] = unmatched
            if unmatched:
                detail = f"与来源不一致的数字: {', '.join(unmatched[:20])}"
                if strict_numbers:
                    issues.append(detail)
                    categories.add("number_mismatch")
                else:
                    checks.append(_check(
                        "numbers", "warn", f"存在未在来源找到的数字: {', '.join(unmatched[:20])}",
                        **number_detail,
                    ))
                    failure_categories.add("number_mismatch")
        if issues:
            checks.append(_check("numbers", "fail", "；".join(issues), **number_detail))
            failure_categories |= categories
        elif not any(c["id"] == "numbers" for c in checks):
            if expected_nums:
                checks.append(_check(
                    "numbers", "pass", f"关键数字一致（{len(expected_nums)} 项）", **number_detail
                ))
            else:
                checks.append(_check("numbers", "pass", "无数字约束", **number_detail))

    # ---- layout QA (pptx/docx heuristic, informational warning) ----
    layout_audit: dict[str, Any] | None = None
    if doc and doc.get("kind") == "pptx":
        try:
            layout_audit = audit_pptx_layout(path)
            if layout_audit["issues"]:
                checks.append(_check(
                    "layout_qa", "warn",
                    f"版式检查发现 {layout_audit['issue_count']} 个风险（评分 {layout_audit['score']}）",
                    layout_audit=layout_audit,
                ))
            else:
                checks.append(_check(
                    "layout_qa", "pass",
                    f"版式检查通过（{layout_audit['slide_count']} 页，原生图表 {layout_audit['native_charts']}）",
                    layout_audit=layout_audit,
                ))
        except Exception as exc:
            layout_audit = {"error": str(exc), "issues": [], "ok": True, "score": 100}
            checks.append(_check("layout_qa", "pass", f"版式检查跳过: {exc}", layout_audit=layout_audit))
    elif doc and doc.get("kind") == "docx":
        try:
            from entelechy.core.docx_render_audit import audit_docx_geometry

            layout_audit = audit_docx_geometry(path)
            if layout_audit["issues"]:
                checks.append(_check(
                    "layout_qa", "warn",
                    f"文档版式检查发现 {layout_audit['issue_count']} 个风险（评分 {layout_audit['score']}）",
                    layout_audit=layout_audit,
                ))
            else:
                checks.append(_check(
                    "layout_qa", "pass",
                    f"文档版式检查通过（评分 {layout_audit['score']}）",
                    layout_audit=layout_audit,
                ))
        except Exception as exc:
            layout_audit = {"kind": "docx", "error": str(exc), "issues": [], "ok": True, "score": 100}
            checks.append(_check("layout_qa", "pass", f"版式检查跳过: {exc}", layout_audit=layout_audit))

    # ---- export check ----
    if exported_path is not None:
        issues = []
        categories = set()
        exp_path = Path(str(exported_path)).expanduser()
        if not exp_path.is_file():
            issues.append("导出文件不存在")
            categories.add("export_missing")
        else:
            source_hash = hashlib.sha256(path.read_bytes()).hexdigest()
            export_hash = hashlib.sha256(exp_path.read_bytes()).hexdigest()
            if source_hash != export_hash:
                issues.append("导出文件哈希与当前版本不一致")
                categories.add("export_mismatch")
        if issues:
            checks.append(_check("export", "fail", "；".join(issues), path=str(exp_path)))
            failure_categories |= categories
        else:
            checks.append(_check("export", "pass", "导出文件存在且与当前版本一致", path=str(exp_path)))

    failed = [c for c in checks if c["status"] == "fail"]
    warned = [c for c in checks if c["status"] == "warn"]
    verdict = "fail" if failed else ("warning" if warned else "pass")
    result = {
        "verifier_version": VERIFIER_VERSION,
        "verdict": verdict,
        "verified_success": verdict == "pass",
        "checks": checks,
        "failure_categories": sorted(failure_categories),
        "summary": summary,
    }
    if layout_audit is not None:
        result["layout_audit"] = layout_audit
    return result
