"""Artifact partial edits, local export and external-editor handoff (W11)."""
from __future__ import annotations

import hashlib
import logging
import platform
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Any

from entelechy.artifacts.model import (
    ArtifactEditError,
    ArtifactExportError,
    ArtifactNotFoundError,
    generated_root,
    resolve_generated_name,
)
from entelechy.artifacts.store import ArtifactStore
from entelechy.config import get_config_dir

logger = logging.getLogger(__name__)


def _base_stem(version: dict[str, Any]) -> str:
    lineage = version.get("lineage") or {}
    base = lineage.get("base_name")
    if isinstance(base, str) and base.strip():
        return base.strip()
    return Path(version["name"]).stem


def _next_version_name(version: dict[str, Any], new_version: int, ext: str) -> str:
    base = _base_stem(version)
    candidate = f"{base}_v{new_version}{ext}"
    root = generated_root()
    if (root / candidate).exists():
        candidate = f"{base}_{uuid.uuid4().hex[:4]}_v{new_version}{ext}"
    return candidate


# ---------------------------------------------------------------------------
# DOCX helpers
# ---------------------------------------------------------------------------


def _set_paragraph_text(paragraph, new_text: str) -> None:
    """Replace paragraph text while preserving paragraph style and first run format."""
    runs = list(paragraph.runs)
    if runs:
        runs[0].text = new_text
        for extra in runs[1:]:
            element = extra._r
            element.getparent().remove(element)
    else:
        run = paragraph.add_run()
        run.text = new_text


def _edit_docx(
    artifact: dict[str, Any],
    payload: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    try:
        from docx import Document
    except ImportError as exc:  # pragma: no cover
        raise ArtifactEditError("缺少文档编辑依赖 python-docx", status=500, code="missing_dependency") from exc

    old_name = artifact["name"]
    old_path = resolve_generated_name(old_name)
    doc = Document(str(old_path))
    paragraphs = list(doc.paragraphs)
    operation = str(payload.get("operation") or "replace_paragraph").strip().lower()
    if operation in {"replace_paragraph", "edit_paragraph", "update_paragraph"}:
        paragraph_index = payload.get("paragraph_index")
        find = payload.get("find")
        text = payload.get("text")
        replace = payload.get("replace")
        target_index: int | None = None
        if paragraph_index is not None:
            try:
                idx = int(paragraph_index)
            except (TypeError, ValueError) as exc:
                raise ArtifactEditError("paragraph_index 必须是整数", status=400) from exc
            if idx < 1 or idx > len(paragraphs):
                raise ArtifactEditError(
                    f"段落索引超出范围: {idx}（共 {len(paragraphs)} 段）", status=400, code="invalid_target"
                )
            target_index = idx - 1
        elif isinstance(find, str) and find:
            for idx, paragraph in enumerate(paragraphs):
                if find in paragraph.text:
                    target_index = idx
                    break
            if target_index is None:
                raise ArtifactEditError(f"未找到匹配段落: {find}", status=404, code="target_not_found")
        else:
            raise ArtifactEditError("需要提供 paragraph_index 或 find", status=400, code="invalid_target")

        paragraph = paragraphs[target_index]
        if text is not None:
            new_text = str(text)
        elif isinstance(find, str) and find and replace is not None:
            new_text = paragraph.text.replace(find, str(replace))
        else:
            raise ArtifactEditError("需要提供 text（或同时提供 find 与 replace）", status=400, code="missing_text")
        before = paragraph.text
        _set_paragraph_text(paragraph, new_text)
        detail = {
            "target": f"paragraph:{target_index + 1}",
            "paragraph_index": target_index + 1,
            "before": before,
            "after": new_text,
        }
        return doc, detail
    raise ArtifactEditError(f"不支持的 DOCX 编辑操作: {operation}", status=400, code="unsupported_operation")


# ---------------------------------------------------------------------------
# PPTX helpers
# ---------------------------------------------------------------------------


def _replace_in_text_frame(frame, find: str, replace: str) -> int:
    count = 0
    for paragraph in frame.paragraphs:
        if find not in paragraph.text:
            continue
        occurrences = paragraph.text.count(find)
        new_text = paragraph.text.replace(find, replace)
        _set_paragraph_text(paragraph, new_text)
        count += occurrences
    return count


def _slide_text_frames(slide) -> list[Any]:
    frames: list[Any] = []
    for shape in slide.shapes:
        if getattr(shape, "has_text_frame", False):
            frames.append(shape.text_frame)
        elif getattr(shape, "has_table", False):
            for row in shape.table.rows:
                for cell in row.cells:
                    frames.append(cell.text_frame)
    return frames


def _edit_pptx(
    artifact: dict[str, Any],
    payload: dict[str, Any],
) -> tuple[Any, dict[str, Any]]:
    try:
        from pptx import Presentation
    except ImportError as exc:  # pragma: no cover
        raise ArtifactEditError("缺少文档编辑依赖 python-pptx", status=500, code="missing_dependency") from exc

    old_name = artifact["name"]
    old_path = resolve_generated_name(old_name)
    prs = Presentation(str(old_path))
    slides = list(prs.slides)
    operation = str(payload.get("operation") or "replace_slide_text").strip().lower()
    if operation not in {"replace_slide_text", "edit_slide", "update_slide"}:
        raise ArtifactEditError(f"不支持的 PPTX 编辑操作: {operation}", status=400, code="unsupported_operation")

    try:
        slide_index = int(payload.get("slide_index"))
    except (TypeError, ValueError) as exc:
        raise ArtifactEditError("需要提供整数 slide_index（1 基）", status=400, code="invalid_target") from exc
    if slide_index < 1 or slide_index > len(slides):
        raise ArtifactEditError(
            f"幻灯片索引超出范围: {slide_index}（共 {len(slides)} 页）", status=400, code="invalid_target"
        )
    slide = slides[slide_index - 1]
    shapes = list(slide.shapes)
    shape_index = payload.get("shape_index")
    text = payload.get("text")
    find = payload.get("find")
    replace = payload.get("replace")

    replacements = 0
    if shape_index is not None:
        try:
            idx = int(shape_index)
        except (TypeError, ValueError) as exc:
            raise ArtifactEditError("shape_index 必须是整数", status=400) from exc
        if idx < 1 or idx > len(shapes):
            raise ArtifactEditError(
                f"形状索引超出范围: {idx}（该页共 {len(shapes)} 个形状）", status=400, code="invalid_target"
            )
        shape = shapes[idx - 1]
        if not getattr(shape, "has_text_frame", False):
            raise ArtifactEditError("目标形状不包含可编辑文本", status=400, code="invalid_target")
        frame = shape.text_frame
        before = frame.text
        if isinstance(find, str) and find:
            replacements = _replace_in_text_frame(frame, find, str(replace or ""))
            if replacements == 0:
                raise ArtifactEditError(f"目标形状未找到文本: {find}", status=404, code="target_not_found")
        elif text is not None:
            frame.text = str(text)
            replacements = 1
        else:
            raise ArtifactEditError("需要提供 text 或 find/replace", status=400, code="missing_text")
        detail = {
            "target": f"slide:{slide_index}/shape:{idx}",
            "slide_index": slide_index,
            "shape_index": idx,
            "before": before,
            "after": frame.text,
            "replacements": replacements,
        }
        return prs, detail

    if isinstance(find, str) and find:
        for frame in _slide_text_frames(slide):
            replacements += _replace_in_text_frame(frame, find, str(replace or ""))
        if replacements == 0:
            raise ArtifactEditError(f"幻灯片未找到文本: {find}", status=404, code="target_not_found")
        detail = {
            "target": f"slide:{slide_index}",
            "slide_index": slide_index,
            "replacements": replacements,
        }
        return prs, detail

    raise ArtifactEditError(
        "需要提供 shape_index + text，或 find + replace",
        status=400,
        code="invalid_target",
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def edit_artifact(
    artifact_id: str,
    payload: dict[str, Any],
    *,
    store: ArtifactStore | None = None,
) -> dict[str, Any]:
    """Apply a partial edit to DOCX/PPTX, producing a new immutable version."""
    store = store or ArtifactStore()
    artifact = store.get_artifact(artifact_id)
    ext = Path(artifact["name"]).suffix.lower()
    if ext == ".docx":
        doc, detail = _edit_docx(artifact, payload)
    elif ext == ".pptx":
        doc, detail = _edit_pptx(artifact, payload)
    else:
        raise ArtifactEditError(
            f"该产物类型不支持局部修改: {ext or 'unknown'}", status=400, code="unsupported_edit"
        )

    new_version = int(artifact["latest_version"]) + 1
    new_name = _next_version_name(artifact["version"], new_version, ext)
    generated_root().mkdir(parents=True, exist_ok=True)
    new_path = generated_root() / new_name
    doc.save(str(new_path))

    operation = str(payload.get("operation") or ("replace_paragraph" if ext == ".docx" else "replace_slide_text"))
    lineage = {
        "parent_version": int(artifact["latest_version"]),
        "operation": operation,
        "base_name": _base_stem(artifact["version"]),
        "target": detail.get("target"),
        "edit": detail,
    }
    return store.add_version(
        artifact_id,
        name=new_name,
        source_run_id=payload.get("source_run_id") or artifact.get("source_run_id"),
        lineage=lineage,
    )


def _rewrite_frame_lines(frame, lines: list[str]) -> None:
    """Replace a frame's paragraphs while preserving the first paragraph's run style."""
    cleaned = [str(line).strip() for line in lines if str(line).strip()]
    if not cleaned:
        return
    paras = list(frame.paragraphs)
    if not paras:
        frame.text = "\n".join(cleaned)
        return
    anchor = paras[0]
    for extra in paras[1:]:
        try:
            extra._p.getparent().remove(extra._p)
        except Exception:
            pass
    _set_paragraph_text(anchor, cleaned[0])
    try:
        f0 = anchor.runs[0].font if anchor.runs else None
    except Exception:
        f0 = None
    for line in cleaned[1:]:
        p = frame.add_paragraph()
        if f0 is not None:
            run = p.add_run()
            run.text = line
            try:
                run.font.size = f0.size
                run.font.bold = f0.bold
                run.font.name = f0.name
            except Exception:
                pass
        else:
            p.text = line


def extract_pptx_slide(
    artifact_id: str,
    slide_index: int,
    *,
    store: ArtifactStore | None = None,
) -> dict[str, Any]:
    """Read title + body lines of one PPTX slide (for AI rewrite preview)."""
    from pptx import Presentation

    store = store or ArtifactStore()
    artifact = store.get_artifact(artifact_id)
    if Path(artifact["name"]).suffix.lower() != ".pptx":
        raise ArtifactEditError("仅 PPTX 产物支持按页改写", status=400, code="unsupported_edit")
    prs = Presentation(str(resolve_generated_name(artifact["name"])))
    slides = list(prs.slides)
    if slide_index < 1 or slide_index > len(slides):
        raise ArtifactEditError(
            f"幻灯片索引超出范围: {slide_index}（共 {len(slides)} 页）", status=400, code="invalid_target"
        )
    slide = slides[slide_index - 1]
    shapes = sorted(
        [sh for sh in slide.shapes if getattr(sh, "has_text_frame", False) and (sh.text_frame.text or "").strip()],
        key=lambda sh: (int(sh.top or 0), int(sh.left or 0)),
    )
    if not shapes:
        return {"title": "", "lines": [], "slide_count": len(slides)}
    title = ""
    body_lines: list[str] = []
    for idx, shape in enumerate(shapes):
        text_lines = [ln.strip() for ln in (shape.text_frame.text or "").splitlines() if ln.strip()]
        if idx == 0:
            title = text_lines[0] if text_lines else ""
            body_lines.extend(text_lines[1:])
        else:
            body_lines.extend(text_lines)
    return {"title": title, "lines": body_lines[:16], "slide_count": len(slides)}


def upgrade_pptx_slide(
    artifact_id: str,
    slide_index: int,
    *,
    title: str,
    bullets: list[str],
    instruction: str = "",
    store: ArtifactStore | None = None,
) -> dict[str, Any]:
    """Apply an AI-rewritten title + bullets to one PPTX slide as a new version."""
    from pptx import Presentation
    from pptx.util import Inches

    store = store or ArtifactStore()
    artifact = store.get_artifact(artifact_id)
    if Path(artifact["name"]).suffix.lower() != ".pptx":
        raise ArtifactEditError("仅 PPTX 产物支持按页改写", status=400, code="unsupported_edit")
    old_path = resolve_generated_name(artifact["name"])
    prs = Presentation(str(old_path))
    slides = list(prs.slides)
    if slide_index < 1 or slide_index > len(slides):
        raise ArtifactEditError(
            f"幻灯片索引超出范围: {slide_index}（共 {len(slides)} 页）", status=400, code="invalid_target"
        )
    slide = slides[slide_index - 1]
    text_shapes = sorted(
        [sh for sh in slide.shapes if getattr(sh, "has_text_frame", False) and (sh.text_frame.text or "").strip()],
        key=lambda sh: (int(sh.top or 0), int(sh.left or 0)),
    )
    before = {"title": "", "lines": []}
    title_shape = None
    body_shape = None
    if text_shapes:
        title_shape = text_shapes[0]
        tlines = [ln.strip() for ln in title_shape.text_frame.text.splitlines() if ln.strip()]
        before["title"] = tlines[0] if tlines else ""
        before["lines"].extend(tlines[1:])
        body_shape = text_shapes[1] if len(text_shapes) > 1 else None
        remaining = text_shapes[2:] if len(text_shapes) > 2 else []
        if body_shape is not None:
            before["lines"].extend(
                [ln.strip() for ln in body_shape.text_frame.text.splitlines() if ln.strip()]
            )
        for extra in remaining:
            before["lines"].extend(
                [ln.strip() for ln in extra.text_frame.text.splitlines() if ln.strip()]
            )
    if title_shape is None and title:
        tb = slide.shapes.add_textbox(Inches(0.55), Inches(0.45), Inches(12.2), Inches(0.9))
        title_shape = tb
    if title_shape is not None and title:
        _rewrite_frame_lines(title_shape.text_frame, [title])
    bullet_lines = [f"• {str(b).strip()}" for b in bullets if str(b).strip()]
    if body_shape is None and bullet_lines:
        tb = slide.shapes.add_textbox(Inches(0.55), Inches(1.75), Inches(12.2), Inches(5.0))
        body_shape = tb
    if body_shape is not None and bullet_lines:
        _rewrite_frame_lines(body_shape.text_frame, bullet_lines)

    ext = ".pptx"
    new_version = int(artifact["latest_version"]) + 1
    new_name = _next_version_name(artifact["version"], new_version, ext)
    generated_root().mkdir(parents=True, exist_ok=True)
    new_path = generated_root() / new_name
    prs.save(str(new_path))
    lineage = {
        "parent_version": int(artifact["latest_version"]),
        "operation": "ai_rewrite_slide",
        "base_name": _base_stem(artifact["version"]),
        "target": f"slide:{slide_index}",
        "instruction": instruction[:300],
        "before": before,
        "after": {"title": title, "lines": bullets[:8]},
    }
    return store.add_version(
        artifact_id,
        name=new_name,
        source_run_id=artifact.get("source_run_id"),
        lineage=lineage,
    )


def _find_soffice() -> str | None:
    for cand in ("soffice", "libreoffice"):
        found = shutil.which(cand)
        if found:
            return found
    for path in (
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
        "/Applications/LibreOffice.app/Contents/MacOS/soffice.bin",
    ):
        if Path(path).is_file():
            return path
    return None


def _convert_with_soffice(soffice: str, source: Path, dest: Path) -> bool:
    try:
        with tempfile.TemporaryDirectory(prefix="entelechy_pdf_") as tmp:
            proc = subprocess.run(
                [soffice, "--headless", "--convert-to", "pdf", "--outdir", tmp, str(source)],
                capture_output=True, text=True, timeout=120,
            )
            candidate = Path(tmp) / f"{source.stem}.pdf"
            if proc.returncode != 0 or not candidate.is_file():
                logger.warning("soffice pdf conversion failed: %s", (proc.stderr or "")[:200])
                return False
            shutil.copy2(candidate, dest)
            return True
    except Exception as exc:
        logger.warning("soffice pdf conversion error: %s", exc)
        return False


def _pptx_slide_blocks(slide) -> list[tuple[int, int, str]]:
    blocks: list[tuple[int, int, str]] = []
    for shape in slide.shapes:
        try:
            top = int(shape.top or 0)
            left = int(shape.left or 0)
            if getattr(shape, "has_text_frame", False):
                text = (shape.text_frame.text or "").strip()
                if text:
                    blocks.append((top, left, text))
            elif getattr(shape, "has_table", False):
                rows: list[str] = []
                for row in shape.table.rows:
                    cells = [(cell.text or "").strip().replace("\n", " ") for cell in row.cells]
                    rows.append(" | ".join(cells))
                if rows:
                    blocks.append((top, left, "\n".join(rows)))
            elif getattr(shape, "has_chart", False):
                chart = shape.chart
                title = ""
                try:
                    if chart.has_title:
                        title = (chart.chart_title.text_frame.text or "").strip()
                except Exception:
                    title = ""
                series_names: list[str] = []
                try:
                    series_names = [str(s.name or "") for s in chart.plots[0].series]
                except Exception:
                    pass
                label = f"[图表] {title or '图表'}"
                if series_names:
                    label += " · " + " / ".join(n for n in series_names if n)
                blocks.append((top, left, label))
        except Exception:
            continue
    blocks.sort(key=lambda item: (item[0], item[1]))
    return blocks


def _pptx_fallback_pdf(source: Path, dest: Path) -> None:
    """Render a simplified text-based PDF for PPTX when LibreOffice is absent."""
    import pymupdf as fitz
    from pptx import Presentation

    prs = Presentation(str(source))
    doc = fitz.open()
    for idx, slide in enumerate(prs.slides, start=1):
        page = doc.new_page(width=960, height=540)
        accent = (0.15, 0.35, 0.74)
        for shape in slide.shapes:
            try:
                if shape.fill.type is not None and shape.fill.type == 1:  # solid
                    rgb = shape.fill.fore_color.rgb
                    accent = (rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0)
                    break
            except Exception:
                continue
        page.draw_rect(fitz.Rect(0, 0, 10, 540), color=None, fill=accent)
        blocks = [b[2] for b in _pptx_slide_blocks(slide)]
        title = blocks[0].splitlines()[0][:90] if blocks else f"第 {idx} 页"
        page.insert_textbox(
            fitz.Rect(48, 42, 912, 104), title,
            fontname="china-s", fontsize=22, color=(0.07, 0.09, 0.15),
        )
        y = 116.0
        for text in blocks[1:]:
            if y >= 500:
                break
            rect = fitz.Rect(48, y, 912, 514)
            rc = page.insert_textbox(
                rect, text, fontname="china-s", fontsize=11, lineheight=1.35,
                color=(0.12, 0.15, 0.22),
            )
            if rc < 0:
                # Overflow: retry once with a slightly smaller font in the remaining box.
                rect2 = fitz.Rect(48, y, 912, 514)
                rc = page.insert_textbox(
                    rect2, text[:1600], fontname="china-s", fontsize=9, lineheight=1.3,
                    color=(0.12, 0.15, 0.22),
                )
                if rc < 0:
                    break
            y = 514 - rc + 10
        page.insert_text(
            (48, 528), f"{idx}", fontsize=9, fontname="helv", color=(0.5, 0.5, 0.5),
        )
    doc.set_metadata({"title": source.stem, "creator": "Entelechy"})
    doc.save(str(dest))
    doc.close()


def export_artifact(
    artifact_id: str,
    *,
    target_dir: str | None = None,
    filename: str | None = None,
    overwrite: bool = False,
    format: str | None = None,
    store: ArtifactStore | None = None,
) -> dict[str, Any]:
    """Copy the current artifact version to a local file (or convert to PDF)."""
    store = store or ArtifactStore()
    artifact = store.get_artifact(artifact_id)
    version = artifact["version"]
    source = resolve_generated_name(version["name"])
    fmt = str(format or "").strip().lower()
    if fmt and fmt not in ("pdf", "original"):
        raise ArtifactExportError("不支持的导出格式（支持 original/pdf）", status=400, code="unsupported_format")
    if fmt == "original":
        fmt = ""

    if target_dir:
        dest_dir = Path(str(target_dir)).expanduser()
    else:
        downloads = Path.home() / "Downloads"
        dest_dir = downloads if downloads.is_dir() else (get_config_dir() / "exports")
    if str(dest_dir) in {"/", "\\"}:
        raise ArtifactExportError("非法导出目录", status=400, code="invalid_target_dir")
    try:
        dest_dir = dest_dir.resolve()
        dest_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ArtifactExportError(f"无法创建导出目录: {exc}", status=400, code="invalid_target_dir") from exc
    if not dest_dir.is_dir():
        raise ArtifactExportError("导出目标不是目录", status=400, code="invalid_target_dir")

    raw_name = str(filename) if filename else ""
    if fmt == "pdf":
        if not raw_name:
            raw_name = Path(str(version["name"])).with_suffix(".pdf").name
        elif not raw_name.lower().endswith(".pdf"):
            raw_name += ".pdf"
    elif not raw_name:
        raw_name = str(version["name"])
    if not raw_name or "/" in raw_name or "\\" in raw_name or raw_name in {".", ".."}:
        raise ArtifactExportError("非法导出文件名", status=400, code="invalid_name")
    dest = (dest_dir / raw_name).resolve()
    if dest.parent != dest_dir:
        raise ArtifactExportError("非法导出文件名", status=400, code="invalid_name")
    if dest.exists() and not overwrite:
        raise ArtifactExportError("目标文件已存在", status=409, code="conflict")
    if fmt == "pdf":
        suffix = source.suffix.lower()
        if suffix not in (".pptx", ".docx"):
            raise ArtifactExportError("PDF 导出仅支持 PPTX / DOCX 产物", status=400, code="unsupported_format")
        soffice = _find_soffice()
        used_soffice = bool(soffice and _convert_with_soffice(soffice, source, dest))
        if not used_soffice:
            if suffix == ".pptx":
                try:
                    _pptx_fallback_pdf(source, dest)
                except Exception as exc:
                    raise ArtifactExportError(f"PDF 导出失败: {exc}", status=500, code="export_failed") from exc
            else:
                raise ArtifactExportError(
                    "DOCX 导出 PDF 需要安装 LibreOffice（当前未检测到）",
                    status=501, code="pdf_requires_libreoffice",
                )
        result: dict[str, Any] = {
            "ok": True,
            "artifact_id": artifact_id,
            "version": int(version["version"]),
            "path": str(dest),
            "filename": dest.name,
            "format": "pdf",
            "mime": "application/pdf",
            "content_hash": hashlib.sha256(dest.read_bytes()).hexdigest(),
            "size": dest.stat().st_size,
            "renderer": "libreoffice" if used_soffice else "pymupdf_text_fallback",
        }
        if not used_soffice:
            result["warning"] = "未检测到 LibreOffice，已生成简化文本版 PDF（版式与图表以文本呈现）"
        return result
    try:
        shutil.copy2(source, dest)
    except OSError as exc:
        raise ArtifactExportError(f"导出失败: {exc}", status=500, code="export_failed") from exc

    return {
        "ok": True,
        "artifact_id": artifact_id,
        "version": int(version["version"]),
        "path": str(dest),
        "filename": dest.name,
        "content_hash": version["content_hash"],
        "size": version["size"],
        "mime": version["mime"],
    }


def handoff_artifact(
    artifact_id: str,
    *,
    dry_run: bool = False,
    store: ArtifactStore | None = None,
) -> dict[str, Any]:
    """Hand a complex edit off to the OS default external editor."""
    store = store or ArtifactStore()
    artifact = store.get_artifact(artifact_id)
    path = resolve_generated_name(artifact["name"])
    system = platform.system()
    if system == "Darwin":
        command = ["open", str(path)]
    elif system == "Windows":
        command = ["cmd", "/c", "start", "", str(path)]
    else:
        command = ["xdg-open", str(path)]
    result: dict[str, Any] = {
        "ok": True,
        "artifact_id": artifact_id,
        "version": int(artifact["latest_version"]),
        "path": str(path),
        "command": command,
        "dry_run": bool(dry_run),
        "external_editor": True,
    }
    if dry_run:
        return result
    try:
        proc = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        result["pid"] = proc.pid
    except Exception as exc:
        logger.info("external editor handoff failed for %s: %s", artifact_id, exc)
        result["ok"] = False
        result["error"] = f"{type(exc).__name__}: {exc}"
    return result
