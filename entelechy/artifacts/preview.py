"""产物预览引擎。

优先把 Office 产物转成 PDF（LibreOffice headless），再渲染首页缩略图；
没有 LibreOffice 时退回 macOS Quick Look 缩略图 + 结构化内容预览，
保证"不下载也能判断这份文件能不能交"。

产出全部落在 ``generated/thumbs/``，按源文件 mtime + size 生成缓存键，
源文件一变旧缓存自然失效。
"""

from __future__ import annotations

import csv
import hashlib
import logging
import os
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import quote

from entelechy.generated import get_generated_dir

logger = logging.getLogger(__name__)

MAX_PREVIEW_BYTES = 50 * 1024 * 1024
THUMB_WIDTH = 1200
CACHE_DIR_NAME = "thumbs"
MAX_TABLE_ROWS = 60
MAX_TABLE_COLS = 20
MAX_TEXT_CHARS = 12_000
MAX_SLIDES = 30

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg"}
_OFFICE_EXTS = {".pptx", ".docx", ".xlsx"}
_TABLE_EXTS = {".csv", ".tsv"}
_CONVERTIBLE_EXTS = _OFFICE_EXTS | {".ppt", ".doc", ".xls", ".odp", ".odt", ".ods"}


class ArtifactPreviewError(Exception):
    """无法生成预览。``status`` 用于映射 HTTP 状态码。"""

    def __init__(self, message: str, *, status: int = 400, code: str = "preview_error"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


def _generated_root() -> Path:
    return get_generated_dir().resolve()


def warm_preview_imports() -> None:
    """后台预热解析库，避免首次点开产物时承担 2~3 秒的冷导入成本。"""

    for module in ("docx", "pptx", "openpyxl", "PyPDF2", "PIL.Image"):
        try:
            __import__(module)
        except Exception:
            continue


def _resolve_artifact(name: str) -> Path:
    if not name or "\x00" in name:
        raise ArtifactPreviewError("缺少产物文件名", status=400, code="invalid_name")
    raw = Path(name)
    if raw.is_absolute():
        raise ArtifactPreviewError("产物路径不合法", status=400, code="invalid_name")

    root = _generated_root()
    target = (root / name).resolve()
    if target != root and root not in target.parents:
        raise ArtifactPreviewError("产物路径越界", status=400, code="invalid_name")
    if not target.is_file():
        raise ArtifactPreviewError("产物不存在", status=404, code="not_found")
    return target


def _cache_key(path: Path, stat: os.stat_result) -> str:
    try:
        rel = path.resolve().relative_to(_generated_root()).as_posix()
    except ValueError:
        rel = path.name
    digest = hashlib.sha256(
        f"{rel}:{stat.st_mtime_ns}:{stat.st_size}".encode()
    ).hexdigest()
    return digest[:20]


def _url_for(path: Path) -> str:
    root = _generated_root()
    try:
        rel = path.resolve().relative_to(root)
    except ValueError:
        rel = Path(path.name)
    return "/generated/" + quote(rel.as_posix(), safe="/")


def _cache_dir() -> Path:
    path = _generated_root() / CACHE_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


# ---------------------------------------------------------------------------
# 外部队列
# ---------------------------------------------------------------------------


def _find_soffice() -> str | None:
    env = os.getenv("ENTELECHY_SOFFICE")
    if env and Path(env).is_file():
        return env

    for name in ("soffice", "libreoffice"):
        found = shutil.which(name)
        if found:
            return found

    mac = Path("/Applications/LibreOffice.app/Contents/MacOS/soffice")
    if mac.is_file():
        return str(mac)
    return None


def _find_qlmanage() -> str | None:
    if platform.system() != "Darwin":
        return None
    found = shutil.which("qlmanage")
    if found:
        return found
    mac_path = Path("/usr/bin/qlmanage")
    return str(mac_path) if mac_path.is_file() else None


def get_preview_environment() -> dict[str, Any]:
    """Report LibreOffice / macOS QuickLook availability for packaging checks (W12)."""
    soffice = _find_soffice()
    soffice_source = None
    if soffice:
        if os.getenv("ENTELECHY_SOFFICE") and Path(os.getenv("ENTELECHY_SOFFICE", "")).is_file():
            soffice_source = "env:ENTELECHY_SOFFICE"
        elif soffice.startswith("/Applications/LibreOffice.app"):
            soffice_source = "macos_app"
        else:
            soffice_source = "PATH"
    ql = _find_qlmanage()
    mac = platform.system() == "Darwin"
    dependencies: dict[str, bool] = {}
    for module_name in ("pandas", "matplotlib", "numpy", "docx", "pptx", "openpyxl", "pymupdf", "PyPDF2", "PIL"):
        try:
            __import__(module_name)
            dependencies[module_name] = True
        except Exception:
            dependencies[module_name] = False
    return {
        "libreoffice": {
            "available": bool(soffice),
            "path": soffice,
            "source": soffice_source,
        },
        "quicklook": {
            "available": bool(ql),
            "path": ql,
            "platform": platform.system(),
            "macos_path": "/usr/bin/qlmanage" if Path("/usr/bin/qlmanage").is_file() else None,
        },
        "office_preview": {
            "preferred": "libreoffice" if soffice else ("quicklook" if ql else "structured"),
            "structured_fallback": True,
            "degraded": not bool(soffice),
        },
        "dependencies": dependencies,
        "platform": platform.system(),
    }


def _convert_to_pdf(source: Path, cache_pdf: Path, cache_dir: Path) -> Path | None:
    """LibreOffice 转 PDF；不可用或失败时返回 None。"""

    if cache_pdf.is_file() and cache_pdf.stat().st_size > 0:
        return cache_pdf

    soffice = _find_soffice()
    if not soffice:
        return None

    profile = cache_dir / f"lo-profile-{cache_pdf.stem}"
    profile.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache_dir, prefix="lo-out-") as tmp:
        cmd = [
            soffice,
            "--headless",
            "--norestore",
            "--nologo",
            f"-env:UserInstallation={profile.as_uri()}",
            "--convert-to",
            "pdf",
            "--outdir",
            str(tmp),
            str(source),
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                timeout=90,
                check=False,
                text=True,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.warning("LibreOffice conversion failed: %s", exc)
            return None

        if proc.returncode != 0:
            logger.info("LibreOffice exited %s: %s", proc.returncode, proc.stderr[-300:])
            return None

        produced = sorted(Path(tmp).glob("*.pdf"))
        if not produced:
            return None

        cache_pdf.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(produced[0]), str(cache_pdf))
    return cache_pdf if cache_pdf.is_file() and cache_pdf.stat().st_size > 0 else None


def _pdf_meta(pdf_path: Path, cache_png: Path) -> tuple[int | None, Path | None]:
    """返回 (页数, 首页 PNG)。优先 PyMuPDF，失败再用 Quick Look。"""

    pages: int | None = None
    try:
        import pymupdf as fitz  # type: ignore
    except ImportError:
        try:
            import fitz  # type: ignore
        except ImportError:
            fitz = None  # type: ignore

    if fitz is not None:
        try:
            doc = fitz.open(str(pdf_path))
            pages = int(doc.page_count)
            if pages > 0 and (not cache_png.is_file() or cache_png.stat().st_size == 0):
                page = doc.load_page(0)
                width = float(page.rect.width) or 1.0
                scale = max(1.0, min(3.0, THUMB_WIDTH / width))
                pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
                pix.save(str(cache_png))
            doc.close()
            if cache_png.is_file() and cache_png.stat().st_size > 0:
                return pages, cache_png
        except Exception as exc:  # pragma: no cover - 由具体 PDF 决定
            logger.debug("PyMuPDF render failed: %s", exc)

    if pages is None:
        try:
            from PyPDF2 import PdfReader

            pages = len(PdfReader(str(pdf_path)).pages)
        except Exception:
            pages = None

    thumb = _quicklook_thumb(pdf_path, cache_png) if not cache_png.is_file() else cache_png
    return pages, thumb


def _quicklook_thumb(source: Path, target_png: Path) -> Path | None:
    ql = _find_qlmanage()
    if not ql:
        return None
    if target_png.is_file() and target_png.stat().st_size > 0:
        return target_png

    with tempfile.TemporaryDirectory(dir=_cache_dir(), prefix="ql-") as tmp:
        cmd = [ql, "-t", "-s", str(THUMB_WIDTH), "-o", tmp, str(source)]
        try:
            subprocess.run(cmd, capture_output=True, timeout=30, check=False)
        except (OSError, subprocess.SubprocessError) as exc:
            logger.debug("Quick Look thumbnail failed: %s", exc)
            return None

        candidates = sorted(Path(tmp).glob("*.png"))
        if not candidates:
            return None
        target_png.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(candidates[0]), str(target_png))
    return target_png if target_png.is_file() and target_png.stat().st_size > 0 else None


# ---------------------------------------------------------------------------
# 结构化回退
# ---------------------------------------------------------------------------


def _cell(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r", "").strip()
    return text[:300]


def _trim_row(row: list[str]) -> list[str]:
    while row and not row[-1]:
        row.pop()
    return row


def _extract_table(path: Path, ext: str) -> tuple[list[list[str]], bool]:
    rows: list[list[str]] = []
    truncated = False

    if ext in _TABLE_EXTS:
        delimiter = "\t" if ext == ".tsv" else ","
        last_error: Exception | None = None
        for encoding in ("utf-8-sig", "gb18030", "utf-8"):
            try:
                with path.open("r", encoding=encoding, newline="") as handle:
                    reader = csv.reader(handle, delimiter=delimiter)
                    for index, row in enumerate(reader):
                        if index >= MAX_TABLE_ROWS:
                            truncated = True
                            break
                        rows.append(_trim_row([_cell(v) for v in row[:MAX_TABLE_COLS]]))
                break
            except UnicodeDecodeError as exc:
                last_error = exc
        if not rows and last_error is not None:
            raise ArtifactPreviewError("无法解码表格文件", code="decode_error")
        return rows, truncated

    from openpyxl import load_workbook

    workbook = load_workbook(filename=str(path), read_only=True, data_only=True)
    try:
        sheet = workbook.worksheets[0]
        truncated = bool(sheet.max_row and sheet.max_row > MAX_TABLE_ROWS)
        for index, row in enumerate(
            sheet.iter_rows(max_row=MAX_TABLE_ROWS, max_col=MAX_TABLE_COLS, values_only=True)
        ):
            if index >= MAX_TABLE_ROWS:
                truncated = True
                break
            rows.append(_trim_row([_cell(v) for v in row]))
    finally:
        workbook.close()
    return rows, truncated


def _extract_docx(path: Path) -> tuple[list[str], bool]:
    from docx import Document

    doc = Document(str(path))
    paragraphs: list[str] = []
    truncated = False

    for para in doc.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        paragraphs.append(text)
        if sum(len(p) for p in paragraphs) >= MAX_TEXT_CHARS or len(paragraphs) >= 300:
            truncated = True
            break

    for table in doc.tables:
        for row in table.rows:
            line = " | ".join(cell.text.strip() for cell in row.cells)
            if line.strip():
                paragraphs.append(line)
            if len(paragraphs) >= 300:
                truncated = True
                break
        if truncated:
            break

    return paragraphs, truncated


def _extract_pptx(path: Path) -> tuple[list[dict[str, Any]], bool]:
    from pptx import Presentation

    deck = Presentation(str(path))
    slides: list[dict[str, Any]] = []
    truncated = len(deck.slides) > MAX_SLIDES

    for index, slide in enumerate(deck.slides):
        if index >= MAX_SLIDES:
            break
        title = ""
        lines: list[str] = []
        try:
            title_shape = slide.shapes.title
        except Exception:
            title_shape = None
        title_id = getattr(title_shape, "shape_id", None)

        for shape in slide.shapes:
            text = getattr(shape, "text", "") or ""
            text = text.strip()
            if not text:
                continue
            is_title = title_id is not None and getattr(shape, "shape_id", None) == title_id
            if is_title and not title:
                title = text.splitlines()[0][:200]
                rest = "\n".join(text.splitlines()[1:]).strip()
                if rest:
                    lines.append(rest[:800])
            else:
                lines.append(text[:800])

        slides.append({"title": title or f"第 {index + 1} 页", "lines": lines[:8]})

    return slides, truncated


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------


def build_artifact_preview(name: str) -> dict[str, Any]:
    """生成一个足以判断"能不能交"的预览描述。"""

    path = _resolve_artifact(name)
    stat = path.stat()
    size = stat.st_size
    ext = path.suffix.lower()
    key = _cache_key(path, stat)
    cache_dir = _cache_dir()

    result: dict[str, Any] = {
        "name": path.name,
        "ext": ext.lstrip("."),
        "size": size,
        "modified_at": stat.st_mtime,
        "download_url": _url_for(path),
        "renderer": "native",
        "truncated": False,
        "warning": None,
    }

    if ext in {".html", ".htm"}:
        result.update(kind="html", url=_url_for(path))
        return result

    if ext in _IMAGE_EXTS:
        result.update(kind="image", url=_url_for(path))
        if size > MAX_PREVIEW_BYTES:
            result["warning"] = "图片超过 50MB，仅提供下载"
        return result

    if ext == ".pdf":
        if size > MAX_PREVIEW_BYTES:
            result.update(kind="unsupported", warning="文件超过 50MB，仅提供下载")
            return result
        pages, thumb = _pdf_meta(path, cache_dir / f"{key}-p1.png")
        result.update(
            kind="pdf",
            url=_url_for(path),
            pdf_url=_url_for(path),
            pages=pages,
            renderer="native",
        )
        if thumb:
            result["thumb_url"] = _url_for(thumb)
        return result

    if size > MAX_PREVIEW_BYTES:
        result.update(kind="unsupported", warning="文件超过 50MB，仅提供下载")
        return result

    if ext in _TABLE_EXTS or ext == ".xlsx":
        try:
            rows, truncated = _extract_table(path, ext)
        except ArtifactPreviewError:
            raise
        except Exception as exc:
            logger.info("table preview failed: %s", exc)
            result.update(kind="unsupported", warning="表格解析失败，请下载查看")
            return result
        result.update(
            kind="table",
            rows=rows,
            row_count=len(rows),
            truncated=truncated,
            renderer="structured",
        )
        if ext == ".xlsx":
            thumb = _quicklook_thumb(path, cache_dir / f"{key}-p1.png")
            if thumb:
                result["thumb_url"] = _url_for(thumb)
        return result

    # Office：先尝试转 PDF，失败再回退结构化预览 / Quick Look 缩略图。
    if ext in _OFFICE_EXTS:
        cache_pdf = cache_dir / f"{key}.pdf"
        pdf = _convert_to_pdf(path, cache_pdf, cache_dir)
        if pdf is not None:
            pages, thumb = _pdf_meta(pdf, cache_dir / f"{key}-p1.png")
            result.update(
                kind="pdf",
                pdf_url=_url_for(pdf),
                pages=pages,
                renderer="libreoffice",
            )
            if thumb:
                result["thumb_url"] = _url_for(thumb)
            return result

        thumb = _quicklook_thumb(path, cache_dir / f"{key}-p1.png")
        if thumb:
            result["thumb_url"] = _url_for(thumb)
            result["renderer"] = "quicklook"

        try:
            if ext == ".pptx":
                slides, truncated = _extract_pptx(path)
                result.update(kind="slides", slides=slides, slide_count=len(slides), truncated=truncated)
            elif ext == ".docx":
                paragraphs, truncated = _extract_docx(path)
                result.update(kind="text", paragraphs=paragraphs, truncated=truncated)
            else:
                rows, truncated = _extract_table(path, ext)
                result.update(kind="table", rows=rows, row_count=len(rows), truncated=truncated)
        except Exception as exc:
            logger.info("structured preview failed for %s: %s", path.name, exc)
            if not thumb:
                result.update(kind="unsupported", warning="预览生成失败，请下载查看")
                return result

        if not result.get("warning"):
            result["warning"] = "未检测到 LibreOffice，已使用结构化预览"
        result["renderer"] = "structured" if result["renderer"] == "native" else result["renderer"]
        return result

    # 旧版 Office / OpenDocument：没有结构化解析器，只能先转 PDF。
    if ext in _CONVERTIBLE_EXTS:
        cache_pdf = cache_dir / f"{key}.pdf"
        pdf = _convert_to_pdf(path, cache_pdf, cache_dir)
        if pdf is not None:
            pages, thumb = _pdf_meta(pdf, cache_dir / f"{key}-p1.png")
            result.update(
                kind="pdf",
                pdf_url=_url_for(pdf),
                pages=pages,
                renderer="libreoffice",
            )
            if thumb:
                result["thumb_url"] = _url_for(thumb)
            return result
        result.update(kind="unsupported", warning="该格式需要 LibreOffice 才能预览，请下载查看")
        return result

    result.update(kind="unsupported", warning="该格式暂不支持预览，请下载查看")
    return result
