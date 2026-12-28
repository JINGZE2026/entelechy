"""B8: rendered visual self-check for PowerPoint deliverables.

The structural verifier (``artifacts/verifier.py``) checks counts and text but
cannot see whether a slide actually renders to something sensible.  This
module renders the deck (LibreOffice → PDF → PNG when available, macOS Quick
Look thumbnail as a degraded fallback) and audits the pixels (blank slides,
edge clipping) plus shape geometry (elements outside the slide).  It never
raises: missing renderers simply yield ``renderer: "none"``.
"""
from __future__ import annotations

import copy
import logging
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from entelechy.generated import get_generated_dir

logger = logging.getLogger(__name__)


def _find_soffice() -> str | None:
    override = os.environ.get("ENTELECHY_SOFFICE", "").strip()
    if override and Path(override).is_file():
        return override
    for name in ("soffice", "libreoffice"):
        found = shutil.which(name)
        if found:
            return found
    mac = Path("/Applications/LibreOffice.app/Contents/MacOS/soffice")
    return str(mac) if mac.is_file() else None


def _find_qlmanage() -> str | None:
    found = shutil.which("qlmanage")
    if found:
        return found
    mac = Path("/usr/bin/qlmanage")
    return str(mac) if mac.is_file() else None


def probe_pptx_renderer() -> str:
    """Return the strongest available renderer: libreoffice|quicklook|none."""
    if _find_soffice():
        return "libreoffice"
    if _find_qlmanage():
        return "quicklook"
    return "none"


def _geometry_issues(pptx_path: Path) -> list[dict[str, Any]]:
    from pptx import Presentation

    prs = Presentation(str(pptx_path))
    slide_w = int(prs.slide_width or 0)
    slide_h = int(prs.slide_height or 0)
    issues: list[dict[str, Any]] = []
    if not slide_w or not slide_h:
        return issues
    for idx, slide in enumerate(prs.slides, start=1):
        out_of_bounds = False
        zero_size = 0
        for shape in slide.shapes:
            try:
                left = int(shape.left or 0)
                top = int(shape.top or 0)
                width = int(shape.width or 0)
                height = int(shape.height or 0)
            except Exception:  # noqa: BLE001
                continue
            if width <= 0 or height <= 0:
                zero_size += 1
                continue
            if (
                left < -int(slide_w * 0.02)
                or top < -int(slide_h * 0.02)
                or left + width > slide_w + int(slide_w * 0.04)
                or top + height > slide_h + int(slide_h * 0.04)
            ):
                out_of_bounds = True
        if out_of_bounds:
            issues.append({
                "slide": idx, "code": "shape_out_of_bounds", "severity": "warn",
                "message": f"第 {idx} 页有元素超出页面边界，渲染后可能被裁切",
            })
        if zero_size >= 2:
            issues.append({
                "slide": idx, "code": "zero_size_shapes", "severity": "warn",
                "message": f"第 {idx} 页存在 {zero_size} 个零尺寸元素",
            })
    return issues


def _convert_to_pdf(pptx_path: Path, out_dir: Path, timeout: int = 60) -> Path | None:
    soffice = _find_soffice()
    if not soffice:
        return None
    profile = out_dir / "lo-profile"
    profile.mkdir(parents=True, exist_ok=True)
    cmd = [
        soffice, "--headless", "--norestore", "--nologo",
        f"-env:UserInstallation={profile.as_uri()}",
        "--convert-to", "pdf", "--outdir", str(out_dir), str(pptx_path),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("soffice render failed: %s", exc)
        return None
    if proc.returncode != 0:
        return None
    pdfs = sorted(out_dir.glob("*.pdf"))
    return pdfs[0] if pdfs else None


def _rasterize_pdf(pdf: Path, out_dir: Path, max_slides: int = 20) -> list[Path]:
    try:
        import pymupdf as fitz  # type: ignore
    except ImportError:
        try:
            import fitz  # type: ignore
        except ImportError:
            return []
    images: list[Path] = []
    try:
        doc = fitz.open(str(pdf))
        try:
            for idx in range(min(doc.page_count, max_slides)):
                page = doc.load_page(idx)
                pix = page.get_pixmap(matrix=fitz.Matrix(1.2, 1.2), alpha=False)
                target = out_dir / f"slide_{idx + 1:02d}.png"
                pix.save(str(target))
                images.append(target)
        finally:
            doc.close()
    except Exception as exc:  # noqa: BLE001
        logger.debug("rasterize failed: %s", exc)
    return images


def _pixel_issues(images: list[Path]) -> list[dict[str, Any]]:
    try:
        from PIL import Image
    except ImportError:
        return []
    issues: list[dict[str, Any]] = []
    for idx, img_path in enumerate(images, start=1):
        try:
            with Image.open(img_path) as img:
                small = img.convert("RGB")
                small.thumbnail((240, 240))
                width, height = small.size
                pixels = small.load()
                corners = [pixels[0, 0], pixels[width - 1, 0], pixels[0, height - 1], pixels[width - 1, height - 1]]
                background = max(set(corners), key=corners.count)
                total = max(1, width * height)
                non_bg = 0
                edge_non_bg = 0
                margin_x = max(1, int(width * 0.015))
                margin_y = max(1, int(height * 0.015))
                for y in range(height):
                    for x in range(width):
                        r, g, b = pixels[x, y]
                        if abs(r - background[0]) + abs(g - background[1]) + abs(b - background[2]) > 36:
                            non_bg += 1
                            if x < margin_x or x >= width - margin_x or y < margin_y or y >= height - margin_y:
                                edge_non_bg += 1
                frac = non_bg / total
                edge_frac = edge_non_bg / total
                if frac < 0.004:
                    issues.append({
                        "slide": idx, "code": "rendered_blank", "severity": "error",
                        "message": f"第 {idx} 页渲染后几乎空白（非背景像素 {frac * 100:.2f}%）",
                    })
                elif edge_frac > 0.06:
                    issues.append({
                        "slide": idx, "code": "edge_clipping_risk", "severity": "warn",
                        "message": f"第 {idx} 页边缘非背景像素偏多（{edge_frac * 100:.1f}%），疑似内容溢出/被裁切",
                    })
        except Exception:  # noqa: BLE001
            continue
    return issues


def _quicklook_render(pptx_path: Path, out_dir: Path, timeout: int = 15) -> list[Path]:
    ql = _find_qlmanage()
    if not ql:
        return []
    try:
        subprocess.run(
            [ql, "-t", "-s", "1000", "-o", str(out_dir), str(pptx_path)],
            capture_output=True, timeout=timeout, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("quicklook render failed: %s", exc)
        return []
    return sorted(out_dir.glob("*.png"))[:1]


_AUDIT_CACHE: dict[tuple[str, int, int, str], dict[str, Any]] = {}


def audit_pptx_render(pptx_path: str | Path) -> dict[str, Any]:
    """Render + audit a PPTX deck; returns a structured verdict."""
    path = Path(pptx_path)
    try:
        stat = path.stat()
        env_flag = os.environ.get("ENTELECHY_PPT_RENDER", "1").strip().lower()
        cache_key = (str(path.resolve()), int(stat.st_mtime_ns), int(stat.st_size), env_flag)
        cached = _AUDIT_CACHE.get(cache_key)
        if cached is not None:
            return copy.deepcopy(cached)
    except OSError:
        cache_key = None
    if not path.is_file():
        return {
            "ok": False, "renderer": "none", "rendered_slides": 0,
            "issues": [{"slide": 0, "code": "file_missing", "severity": "error", "message": "文件不存在"}],
            "issue_count": 1, "score": 0,
        }
    issues: list[dict[str, Any]] = []
    try:
        issues.extend(_geometry_issues(path))
    except Exception as exc:  # noqa: BLE001
        logger.debug("pptx geometry audit failed: %s", exc)

    renderer = "none"
    rendered = 0
    if os.environ.get("ENTELECHY_PPT_RENDER", "1").strip().lower() not in {"0", "off", "false", "no"}:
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
                    issues.extend(_pixel_issues(images))
        except Exception as exc:  # noqa: BLE001
            logger.debug("pptx render audit failed: %s", exc)

    errors = [item for item in issues if item.get("severity") == "error"]
    penalty = min(60, len(issues) * 8 + len(errors) * 10)
    result = {
        "ok": len(errors) == 0,
        "renderer": renderer,
        "rendered_slides": rendered,
        "issues": issues[:30],
        "issue_count": len(issues),
        "score": max(0, 100 - penalty),
    }
    if cache_key is not None:
        if len(_AUDIT_CACHE) >= 64:
            _AUDIT_CACHE.pop(next(iter(_AUDIT_CACHE)))
        _AUDIT_CACHE[cache_key] = copy.deepcopy(result)
    return result
