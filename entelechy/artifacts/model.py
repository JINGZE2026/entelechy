"""Artifact data model helpers (W11): errors, hashing, capability and validation.

Artifact files live under the shared generated-artifacts directory.  Every
version is immutable; edits produce a new file + version record with lineage.
"""
from __future__ import annotations

import hashlib
import mimetypes
from pathlib import Path
from typing import Any
from urllib.parse import quote

from entelechy.generated import get_generated_dir

MIME_BY_EXT: dict[str, str] = {
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".html": "text/html",
    ".htm": "text/html",
    ".pdf": "application/pdf",
    ".csv": "text/csv",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".md": "text/markdown",
    ".txt": "text/plain",
}

EDITABLE_EXTS = {".docx", ".pptx"}


class ArtifactError(Exception):
    """Base artifact error carrying an HTTP status code and stable code."""

    def __init__(self, message: str, *, status: int = 400, code: str = "artifact_error"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


class ArtifactNotFoundError(ArtifactError):
    def __init__(self, artifact_id: str):
        super().__init__(f"Artifact not found: {artifact_id}", status=404, code="not_found")


class ArtifactEditError(ArtifactError):
    def __init__(self, message: str, *, status: int = 400, code: str = "edit_error"):
        super().__init__(message, status=status, code=code)


class ArtifactExportError(ArtifactError):
    def __init__(self, message: str, *, status: int = 400, code: str = "export_error"):
        super().__init__(message, status=status, code=code)


def generated_root() -> Path:
    return get_generated_dir().resolve()


def resolve_generated_name(name: str, *, must_exist: bool = True) -> Path:
    """Resolve a file name inside the generated dir without path traversal."""
    if not name or "\x00" in name:
        raise ArtifactError("缺少产物文件名", status=400, code="invalid_name")
    raw = Path(name)
    if raw.is_absolute():
        raise ArtifactError("产物路径不合法", status=400, code="invalid_name")
    root = generated_root()
    target = (root / name).resolve()
    if target != root and root not in target.parents:
        raise ArtifactError("产物路径越界", status=400, code="invalid_name")
    if must_exist and not target.is_file():
        raise ArtifactError("产物不存在", status=404, code="not_found")
    return target


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def mime_for_name(name: str) -> str:
    ext = Path(name).suffix.lower()
    return MIME_BY_EXT.get(ext) or mimetypes.guess_type(name)[0] or "application/octet-stream"


def uri_for_name(name: str) -> str:
    try:
        rel = resolve_generated_name(name).relative_to(generated_root())
        return "/generated/" + quote(rel.as_posix(), safe="/")
    except Exception:
        return "/generated/" + quote(Path(name).name)


def preview_capabilities_for(name: str) -> dict[str, Any]:
    ext = Path(name).suffix.lower()
    if ext == ".docx":
        return {
            "kind": "document",
            "inline_preview": True,
            "preview_renderer": "artifact_preview",
            "editable": ["paragraph"],
            "export": True,
            "external_editor": True,
        }
    if ext == ".pptx":
        return {
            "kind": "slides",
            "inline_preview": True,
            "preview_renderer": "artifact_preview",
            "editable": ["slide"],
            "export": True,
            "external_editor": True,
        }
    if ext == ".xlsx":
        return {
            "kind": "table",
            "inline_preview": True,
            "preview_renderer": "artifact_preview",
            "editable": [],
            "export": True,
            "external_editor": True,
        }
    if ext in {".html", ".htm"}:
        return {
            "kind": "html",
            "inline_preview": True,
            "preview_renderer": "artifact_preview",
            "editable": [],
            "export": True,
            "external_editor": True,
        }
    if ext == ".pdf":
        return {
            "kind": "pdf",
            "inline_preview": True,
            "preview_renderer": "artifact_preview",
            "editable": [],
            "export": True,
            "external_editor": True,
        }
    if ext in {".png", ".jpg", ".jpeg", ".webp", ".gif"}:
        return {
            "kind": "image",
            "inline_preview": True,
            "preview_renderer": "artifact_preview",
            "editable": [],
            "export": True,
            "external_editor": True,
        }
    return {
        "kind": "file",
        "inline_preview": False,
        "preview_renderer": None,
        "editable": [],
        "export": True,
        "external_editor": True,
    }


def validate_artifact_structure(path: Path) -> tuple[str, dict[str, Any]]:
    """Lightweight structural sanity check (W12 adds independent verifiers)."""
    ext = path.suffix.lower()
    meta: dict[str, Any] = {}
    try:
        if ext == ".docx":
            from docx import Document

            doc = Document(str(path))
            meta = {
                "paragraph_count": len(doc.paragraphs),
                "table_count": len(doc.tables),
            }
            if not doc.paragraphs and not doc.tables:
                return "warning", meta
            return "structural_ok", meta
        if ext == ".pptx":
            from pptx import Presentation

            prs = Presentation(str(path))
            slides = list(prs.slides)
            meta = {"slide_count": len(slides)}
            if not slides:
                return "warning", meta
            return "structural_ok", meta
        if ext == ".xlsx":
            import openpyxl

            wb = openpyxl.load_workbook(str(path), read_only=True)
            try:
                meta = {"sheet_names": list(wb.sheetnames)}
            finally:
                wb.close()
            return ("structural_ok" if meta["sheet_names"] else "warning"), meta
        if ext == ".pdf":
            try:
                import pymupdf

                doc = pymupdf.open(str(path))
                try:
                    meta = {"page_count": doc.page_count}
                finally:
                    doc.close()
                return ("structural_ok" if meta["page_count"] > 0 else "warning"), meta
            except ImportError:
                return "unverified", meta
        if ext in {".html", ".htm", ".md", ".txt", ".csv"}:
            size = path.stat().st_size
            meta = {"size": size}
            return ("structural_ok" if size > 0 else "warning"), meta
        if ext in {".png", ".jpg", ".jpeg", ".webp", ".gif"}:
            from PIL import Image

            with Image.open(path) as img:
                meta = {"width": img.size[0], "height": img.size[1], "format": img.format}
            return "structural_ok", meta
        return "unverified", meta
    except Exception as exc:
        meta["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
        return "failed", meta
