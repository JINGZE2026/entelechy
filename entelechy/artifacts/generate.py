"""DOCX / PPTX artifact generation with templates and citations (W11)."""
from __future__ import annotations

import logging
import os
import uuid
from pathlib import Path
from typing import Any

from entelechy.artifacts.model import ArtifactError, generated_root
from entelechy.artifacts.store import ArtifactStore
from entelechy.artifacts.templates import get_template, template_colors

logger = logging.getLogger(__name__)


def _slug(text: str) -> str:
    keep: list[str] = []
    for ch in (text or "artifact"):
        if ch.isalnum() or ch in ("-", "_", " "):
            keep.append(ch)
        else:
            keep.append("_")
    value = "_".join("".join(keep).split()).strip("_")[:48]
    return value or "artifact"


def normalize_citations(citations: list[Any] | None) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for idx, item in enumerate(citations or [], start=1):
        text = str(item or "").strip()
        if not text:
            continue
        normalized = text if text.startswith("[") else f"[{idx}] {text}"
        if normalized in seen:
            continue
        seen.add(normalized)
        result.append(normalized)
    return result


def _base_name(title: str) -> str:
    return f"{_slug(title)}_{uuid.uuid4().hex[:6]}"


def _validate_explicit_name(filename: str | None, ext: str) -> str | None:
    if not filename:
        return None
    raw = Path(str(filename))
    if raw.is_absolute() or raw.name != str(filename) or raw.suffix.lower() not in ("", ext):
        raise ArtifactError("非法文件名", status=400, code="invalid_name")
    stem = raw.stem or _slug("artifact")
    return f"{_slug(stem)}{ext}" if raw.suffix.lower() != ext else f"{_slug(stem)}{ext}"


def create_docx_artifact(
    spec: dict[str, Any],
    *,
    template: str | None = None,
    store: ArtifactStore | None = None,
    source_run_id: str | None = None,
    source_files: list[str] | None = None,
    filename: str | None = None,
) -> dict[str, Any]:
    """Generate a DOCX artifact with sections, tables and a references section."""
    try:
        from docx import Document
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Pt, RGBColor
    except ImportError as exc:  # pragma: no cover
        raise ArtifactError("缺少文档生成依赖 python-docx", status=500, code="missing_dependency") from exc

    store = store or ArtifactStore()
    tmpl = get_template("docx", template)
    title = str(spec.get("title") or "未命名文档").strip() or "未命名文档"
    subtitle = str(spec.get("subtitle") or "").strip()
    author = str(spec.get("author") or "").strip()
    sections = spec.get("sections") or []
    raw_citations: list[Any] = list(spec.get("citations") or [])
    for sec in sections:
        if isinstance(sec, dict):
            raw_citations.extend(sec.get("citations") or [])
    citations = normalize_citations(raw_citations)
    accent = RGBColor.from_string(tmpl.get("accent", "2659BD"))

    doc = Document()
    normal = doc.styles["Normal"]
    try:
        normal.font.name = "PingFang SC"
        normal.font.size = Pt(11)
    except Exception:
        pass

    title_para = doc.add_heading(title, level=0)
    for run in title_para.runs:
        run.font.color.rgb = accent
    if subtitle:
        para = doc.add_paragraph()
        para.alignment = WD_ALIGN_PARAGRAPH.LEFT
        run = para.add_run(subtitle)
        run.italic = True
        run.font.color.rgb = RGBColor(96, 108, 128)
    if author:
        doc.add_paragraph(author)

    def _add_paragraphs(value: Any) -> None:
        if isinstance(value, str):
            lines = value.split("\n")
        elif isinstance(value, list):
            lines = value
        else:
            lines = []
        for line in lines:
            text = str(line).strip() if not isinstance(line, dict) else str(line.get("text") or "").strip()
            if text:
                doc.add_paragraph(text)

    for sec in sections:
        if not isinstance(sec, dict):
            _add_paragraphs(str(sec))
            continue
        heading = str(sec.get("heading") or sec.get("title") or "").strip()
        if heading:
            h = doc.add_heading(heading, level=1)
            for run in h.runs:
                run.font.color.rgb = accent
        _add_paragraphs(sec.get("paragraphs") or sec.get("body") or sec.get("content") or [])
        bullets = sec.get("bullets") or []
        if isinstance(bullets, str):
            bullets = [b for b in bullets.split("\n") if b.strip()]
        for bullet in bullets:
            doc.add_paragraph(str(bullet), style="List Bullet")
        table_spec = sec.get("table")
        if isinstance(table_spec, dict):
            headers = [str(h) for h in (table_spec.get("headers") or [])]
            rows = table_spec.get("rows") or []
            cols = len(headers) or (len(rows[0]) if rows else 1)
            table = doc.add_table(rows=1 + len(rows), cols=max(1, cols))
            try:
                table.style = "Light Grid Accent 1"
            except Exception:
                pass
            for c, text in enumerate(headers[:cols]):
                table.rows[0].cells[c].text = text
            for r, row in enumerate(rows, start=1):
                for c, value in enumerate(row[:cols]):
                    table.rows[r].cells[c].text = str(value)

    if citations:
        heading = doc.add_heading("参考资料", level=1)
        for run in heading.runs:
            run.font.color.rgb = accent
        for citation in citations:
            doc.add_paragraph(citation)

    try:
        doc.core_properties.title = title
        doc.core_properties.author = author or "Entelechy"
        doc.core_properties.comments = (
            f"template={tmpl['id']}; source_run_id={source_run_id or ''}; "
            f"source_files={','.join(source_files or [])}"
        )
    except Exception:
        pass

    generated_root().mkdir(parents=True, exist_ok=True)
    base = _base_name(title)
    explicit = _validate_explicit_name(filename, ".docx")
    name = explicit or f"{base}_v1.docx"
    path = generated_root() / name
    if path.exists() and explicit:
        name = f"{Path(name).stem}_{uuid.uuid4().hex[:4]}.docx"
        path = generated_root() / name
    doc.save(str(path))

    return store.create_artifact(
        title=title,
        name=name,
        kind="docx",
        source_run_id=source_run_id,
        lineage={
            "operation": "generate",
            "template": tmpl["id"],
            "base_name": base if not explicit else Path(name).stem.rsplit("_v", 1)[0],
            "source_files": list(source_files or []),
            "citations": citations,
        },
        metadata={
            "template": tmpl["id"],
            "template_name": tmpl["name"],
            "citations_count": len(citations),
            "source_files": list(source_files or []),
        },
    )


# ---------------------------------------------------------------------------
# PPTX
# ---------------------------------------------------------------------------


def _set_bg(slide, rgb: tuple[int, int, int]) -> None:
    from pptx.dml.color import RGBColor

    try:
        fill = slide.background.fill
        fill.solid()
        fill.fore_color.rgb = RGBColor(*rgb)
    except Exception:
        pass


def _add_textbox(slide, left, top, width, height, text: str, *, size: int = 18, bold: bool = False,
                 color: tuple[int, int, int] = (20, 30, 45), align=None):
    from pptx.dml.color import RGBColor
    from pptx.util import Pt

    box = slide.shapes.add_textbox(left, top, width, height)
    frame = box.text_frame
    frame.word_wrap = True
    para = frame.paragraphs[0]
    if align is not None:
        para.alignment = align
    run = para.add_run()
    run.text = text
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = RGBColor(*color)
    return box


def _add_bullets_box(slide, left, top, width, height, bullets: list[str], *, size: int = 18,
                     heading: tuple[int, int, int] = (20, 30, 45)):
    from pptx.dml.color import RGBColor
    from pptx.util import Pt

    box = slide.shapes.add_textbox(left, top, width, height)
    frame = box.text_frame
    frame.word_wrap = True
    first = True
    for bullet in bullets:
        text = str(bullet)
        if not text.strip():
            continue
        para = frame.paragraphs[0] if first else frame.add_paragraph()
        first = False
        level = 0
        if text.startswith("- "):
            level = 1
            text = text[2:]
        para.level = level
        run = para.add_run()
        run.text = ("• " if level == 0 else "– ") + text
        run.font.size = Pt(size if level == 0 else max(12, size - 3))
        run.font.color.rgb = RGBColor(*heading)
    return box


def _render_chart_png(chart: dict[str, Any], accent: tuple[int, int, int], out_dir: Path) -> str | None:
    """Render a simple bar/line/pie/hbar chart to PNG for artifact decks."""
    try:
        import hashlib
        import matplotlib

        matplotlib.use("Agg")
        from matplotlib import font_manager as _fm
        from matplotlib import pyplot as plt

        for p in (
            "/System/Library/Fonts/PingFang.ttc",
            "/System/Library/Fonts/STHeiti Medium.ttc",
            "/System/Library/Fonts/Supplemental/Songti.ttc",
            "/Library/Fonts/Arial Unicode.ttf",
        ):
            if os.path.exists(p):
                try:
                    _fm.fontManager.addfont(p)
                except Exception:
                    pass
        plt.rcParams["font.sans-serif"] = ["PingFang SC", "STHeiti", "Arial Unicode MS", "sans-serif"]
        plt.rcParams["axes.unicode_minus"] = False

        def _nums(raw) -> list[float]:
            out: list[float] = []
            for v in raw or []:
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    out.append(float(v))
                    continue
                text = str(v).strip().replace(",", "")
                pct = text.endswith("%")
                if pct:
                    text = text[:-1].strip()
                try:
                    out.append(float(text))
                except Exception:
                    return []
            return out

        ctype = str(chart.get("type") or "bar").lower()
        values = _nums(chart.get("values"))
        if not values:
            return None
        n = len(values)
        labels = [str(x) for x in (chart.get("labels") or [])]
        if not labels:
            labels = [str(i + 1) for i in range(n)]
        if len(labels) < n:
            labels += [str(i + 1) for i in range(len(labels), n)]
        labels = labels[:n]
        values2 = _nums(chart.get("values2")) if chart.get("values2") else []
        if values2 and len(values2) != n:
            values2 = []
        series = chart.get("series_names") or chart.get("legend") or []
        if isinstance(series, str):
            series = [series]
        name_a = str(series[0]) if len(series) >= 1 else "A"
        name_b = str(series[1]) if len(series) >= 2 else "B"
        title = str(chart.get("title") or "")
        accent_hex = "#" + "".join(f"{c:02x}" for c in accent)
        muted_hex = "#8b94a3"
        if ctype == "pie":
            fig, ax = plt.subplots(figsize=(8.6, 4.6), dpi=160)
            palette = [accent_hex, "#7ea0e8", "#b9cdf5", "#dfe9fb", "#f0c869", "#e8a87c"]
            _w, _t, atexts = ax.pie(
                values, labels=labels, autopct="%1.1f%%",
                colors=[palette[i % len(palette)] for i in range(n)],
                startangle=90, textprops={"fontsize": 11},
            )
            for a in atexts:
                a.set_color("white")
            ax.set_title(title, fontsize=14, fontweight="bold", pad=12)
        else:
            fig, ax = plt.subplots(figsize=(8.6, 4.4), dpi=160)
            if ctype == "line":
                ax.plot(labels, values, marker="o", linewidth=2.5, color=accent_hex, markersize=6,
                        label=name_a if values2 else None)
                if values2:
                    ax.plot(labels, values2, marker="s", linewidth=2, color=muted_hex,
                            markersize=5, linestyle="--", label=name_b)
            elif ctype == "hbar":
                ax.barh(labels, values, color=accent_hex, height=0.62)
            else:
                ax.bar(labels, values, color=accent_hex, width=0.55, label=name_a if values2 else None)
                if values2:
                    ax.bar(labels, values2, color="#c3d6f5", width=0.55, alpha=0.85, label=name_b)
            ax.spines["top"].set_visible(False)
            ax.spines["right"].set_visible(False)
            ax.set_title(title, fontsize=14, fontweight="bold", pad=10)
            if values2:
                ax.legend([name_a, name_b], fontsize=9, frameon=False)
            fig.tight_layout()
        key = hashlib.md5(
            (ctype + title + "|".join(labels) + str(values) + str(values2)).encode("utf-8"),
            usedforsecurity=False,
        ).hexdigest()[:10]
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / f"_artifact_chart_{key}.png"
        fig.savefig(out, bbox_inches="tight", facecolor="white")
        plt.close(fig)
        return str(out)
    except Exception as exc:
        logger.debug("artifact chart render failed: %s", exc)
        return None


def create_pptx_artifact(
    spec: dict[str, Any],
    *,
    template: str | None = None,
    store: ArtifactStore | None = None,
    source_run_id: str | None = None,
    source_files: list[str] | None = None,
    filename: str | None = None,
) -> dict[str, Any]:
    """Generate a PPTX artifact using a built-in template and optional citations."""
    try:
        from pptx import Presentation
        from pptx.dml.color import RGBColor
        from pptx.enum.shapes import MSO_SHAPE
        from pptx.enum.text import PP_ALIGN
        from pptx.util import Inches, Pt
    except ImportError as exc:  # pragma: no cover
        raise ArtifactError("缺少文档生成依赖 python-pptx", status=500, code="missing_dependency") from exc

    store = store or ArtifactStore()
    tmpl = get_template("pptx", template)
    colors = template_colors(tmpl)
    accent, bg, heading_color, muted = colors["accent"], colors["bg"], colors["heading"], colors["muted"]
    title = str(spec.get("title") or "未命名演示").strip() or "未命名演示"
    subtitle = str(spec.get("subtitle") or "").strip()
    author = str(spec.get("author") or "Entelechy").strip()
    slides_spec = spec.get("slides") or []
    raw_citations: list[Any] = list(spec.get("citations") or [])
    for slide_def in slides_spec:
        if isinstance(slide_def, dict):
            raw_citations.extend(slide_def.get("citations") or [])
    citations = normalize_citations(raw_citations)

    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]

    # Cover slide
    cover = prs.slides.add_slide(blank)
    _set_bg(cover, bg)
    bar = cover.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.8), Inches(2.2), Inches(0.16), Inches(2.2))
    bar.fill.solid()
    bar.fill.fore_color.rgb = RGBColor(*accent)
    bar.line.fill.background()
    _add_textbox(cover, Inches(1.2), Inches(2.1), Inches(11), Inches(1.4), title, size=40, bold=True, color=heading_color)
    if subtitle:
        _add_textbox(cover, Inches(1.22), Inches(3.5), Inches(11), Inches(0.8), subtitle, size=20, color=muted)
    _add_textbox(cover, Inches(1.22), Inches(5.8), Inches(11), Inches(0.5), author, size=14, color=muted)

    def _add_image_slide(slide, slide_def: dict[str, Any]) -> None:
        spec_img = slide_def.get("image")
        caption = str(slide_def.get("caption") or "").strip()
        if isinstance(spec_img, dict):
            caption = str(spec_img.get("caption") or caption).strip()
            spec_img = spec_img.get("path") or spec_img.get("url") or spec_img.get("data") or ""
        src: Any = None
        stream = None
        if isinstance(spec_img, str):
            val = spec_img.strip()
            if val.startswith("data:image/") and "," in val:
                import base64
                import io

                stream = io.BytesIO(base64.b64decode(val.split(",", 1)[1]))
            elif os.path.isfile(val):
                src = val
            elif os.path.isfile(os.path.expanduser(val)):
                src = os.path.expanduser(val)
            elif val.startswith(("http://", "https://")):
                import io
                from urllib.request import Request, urlopen

                with urlopen(Request(val, headers={"User-Agent": "Mozilla/5.0"}), timeout=10) as resp:
                    stream = io.BytesIO(resp.read())
        if src is None and stream is None:
            raise ValueError("image path missing or unreadable")
        from PIL import Image as _PILImage

        if stream is not None:
            stream.seek(0)
            with _PILImage.open(stream) as im:
                ratio = im.width / max(1, im.height)
            stream.seek(0)
            pic_source: Any = stream
        else:
            with _PILImage.open(src) as im:
                ratio = im.width / max(1, im.height)
            pic_source = src
        max_w, max_h = Inches(11.4), Inches(4.65)
        w = max_w
        h = int(max_w / ratio)
        if h > max_h:
            h = max_h
            w = int(max_h * ratio)
        left = int((prs.slide_width - w) / 2)
        slide.shapes.add_picture(pic_source, left, Inches(1.75), width=w, height=h)
        if caption:
            _add_textbox(slide, Inches(0.85), Inches(6.55), Inches(11.6), Inches(0.5),
                         caption, size=12, color=muted)

    for slide_def in slides_spec:
        if not isinstance(slide_def, dict):
            slide_def = {"bullets": [str(slide_def)]}
        layout = str(slide_def.get("layout") or "bullets").lower()
        slide = prs.slides.add_slide(blank)
        _set_bg(slide, bg if layout != "section" else accent)
        heading = str(slide_def.get("title") or slide_def.get("heading") or "").strip()

        if layout == "section":
            _add_textbox(slide, Inches(0.9), Inches(2.6), Inches(11.5), Inches(1.4), heading or title,
                         size=34, bold=True, color=(255, 255, 255))
            sub = str(slide_def.get("subtitle") or "").strip()
            if sub:
                _add_textbox(slide, Inches(0.92), Inches(4.1), Inches(11.3), Inches(0.8), sub, size=18, color=(230, 238, 250))
            continue

        if heading:
            _add_textbox(slide, Inches(0.8), Inches(0.55), Inches(11.8), Inches(0.9), heading,
                         size=28, bold=True, color=heading_color)
            rule = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.82), Inches(1.42), Inches(1.4), Inches(0.06))
            rule.fill.solid()
            rule.fill.fore_color.rgb = RGBColor(*accent)
            rule.line.fill.background()

        if layout == "quote":
            quote = str(slide_def.get("quote") or slide_def.get("text") or "").strip()
            _add_textbox(slide, Inches(1.2), Inches(2.2), Inches(11), Inches(2.2), f"“{quote}”",
                         size=26, bold=True, color=heading_color)
            by = str(slide_def.get("quote_by") or "").strip()
            if by:
                _add_textbox(slide, Inches(1.22), Inches(4.6), Inches(10), Inches(0.6), f"— {by}", size=16, color=muted)
        elif layout == "chart":
            chart = slide_def.get("chart") if isinstance(slide_def.get("chart"), dict) else slide_def
            native_ok = False
            if chart.get("native", True) is not False:
                try:
                    from entelechy.tools.document_gen import add_native_chart_shape

                    light = tuple(min(255, c + int((255 - c) * 0.62)) for c in accent)
                    native_ok = add_native_chart_shape(
                        slide, chart, Inches(1.05), Inches(1.75), Inches(11.2), Inches(4.9),
                        accent_rgb=tuple(accent), light_rgb=light,
                    )
                except Exception as exc:
                    logger.debug("artifact native chart failed: %s", exc)
            png = None if native_ok else _render_chart_png(chart, accent, generated_root())
            if png and os.path.isfile(png):
                try:
                    from PIL import Image as _PILImage

                    with _PILImage.open(png) as im:
                        ratio = im.width / max(1, im.height)
                    max_w, max_h = Inches(11.2), Inches(4.55)
                    w = max_w
                    h = int(max_w / ratio)
                    if h > max_h:
                        h = max_h
                        w = int(max_h * ratio)
                    left = int((prs.slide_width - w) / 2)
                    slide.shapes.add_picture(png, left, Inches(1.75), width=w, height=h)
                except Exception as exc:
                    logger.warning("artifact chart insert failed: %s", exc)
                    png = None
            if not png:
                bullets = slide_def.get("bullets") or []
                if isinstance(bullets, str):
                    bullets = [line for line in bullets.split("\n") if line.strip()]
                _add_bullets_box(slide, Inches(0.9), Inches(1.85), Inches(11.5), Inches(4.8),
                                 [str(b) for b in bullets], heading=heading_color)
        elif layout in ("kpi", "metrics", "stats"):
            items = slide_def.get("kpis") or slide_def.get("items") or slide_def.get("cards") or []
            if isinstance(items, dict):
                items = [items]
            cards = []
            for it in items[:4]:
                if isinstance(it, dict):
                    cards.append((str(it.get("value") or it.get("metric") or ""),
                                  str(it.get("label") or it.get("title") or ""),
                                  str(it.get("delta") or it.get("note") or "")))
                else:
                    cards.append((str(it), "", ""))
            if cards:
                from pptx.enum.shapes import MSO_SHAPE as _MSO

                n = len(cards)
                gap = 0.25
                card_w = (12.0 - gap * (n - 1)) / n
                for i, (value, label, delta) in enumerate(cards):
                    left = Inches(0.65 + i * (card_w + gap))
                    box = slide.shapes.add_shape(_MSO.ROUNDED_RECTANGLE, left, Inches(2.0),
                                                 Inches(card_w), Inches(2.7))
                    box.fill.solid()
                    box.fill.fore_color.rgb = RGBColor(246, 249, 255)
                    box.line.color.rgb = RGBColor(*accent)
                    box.line.width = Pt(1)
                    _add_textbox(slide, left, Inches(2.3), Inches(card_w), Inches(1.1),
                                 value, size=34, bold=True, color=accent, align=PP_ALIGN.CENTER)
                    _add_textbox(slide, left, Inches(3.4), Inches(card_w), Inches(0.7),
                                 label, size=14, color=muted, align=PP_ALIGN.CENTER)
                    if delta:
                        _add_textbox(slide, left, Inches(4.0), Inches(card_w), Inches(0.5),
                                     delta, size=12, color=heading_color, align=PP_ALIGN.CENTER)
            else:
                bullets = slide_def.get("bullets") or []
                _add_bullets_box(slide, Inches(0.9), Inches(1.85), Inches(11.5), Inches(4.8),
                                 [str(b) for b in bullets], heading=heading_color)
        elif layout in ("agenda", "toc"):
            items = slide_def.get("agenda") or slide_def.get("items") or slide_def.get("bullets") or []
            if isinstance(items, str):
                items = [x.strip() for x in items.split("\n") if x.strip()]
            numbered = [f"{i + 1}.  {x}" for i, x in enumerate(items)]
            _add_bullets_box(slide, Inches(0.95), Inches(1.9), Inches(11.3), Inches(4.7),
                             numbered, size=20, heading=heading_color)
        elif layout == "steps":
            items = slide_def.get("steps") or slide_def.get("items") or []
            if isinstance(items, str):
                items = [x.strip() for x in items.split("\n") if x.strip()]
            steps = []
            for it in items[:5]:
                if isinstance(it, dict):
                    steps.append((str(it.get("title") or it.get("name") or ""), str(it.get("desc") or it.get("body") or "")))
                else:
                    steps.append((str(it), ""))
            if steps:
                from pptx.enum.shapes import MSO_SHAPE as _MSO

                n = len(steps)
                gap = 0.2
                card_w = (12.0 - gap * (n - 1)) / n
                for i, (stitle, sdesc) in enumerate(steps):
                    left = Inches(0.65 + i * (card_w + gap))
                    box = slide.shapes.add_shape(_MSO.ROUNDED_RECTANGLE, left, Inches(2.0),
                                                 Inches(card_w), Inches(3.6))
                    box.fill.solid()
                    box.fill.fore_color.rgb = RGBColor(246, 249, 255)
                    box.line.color.rgb = RGBColor(214, 224, 240)
                    _add_textbox(slide, left, Inches(2.2), Inches(card_w), Inches(0.6),
                                 f"0{i + 1}", size=22, bold=True, color=accent, align=PP_ALIGN.CENTER)
                    _add_textbox(slide, left, Inches(2.95), Inches(card_w), Inches(0.7),
                                 stitle[:40], size=15, bold=True, color=heading_color, align=PP_ALIGN.CENTER)
                    if sdesc:
                        _add_textbox(slide, left, Inches(3.7), Inches(card_w), Inches(1.7),
                                     sdesc[:160], size=11, color=muted)
            else:
                bullets = slide_def.get("bullets") or []
                _add_bullets_box(slide, Inches(0.9), Inches(1.85), Inches(11.5), Inches(4.8),
                                 [str(b) for b in bullets], heading=heading_color)
        elif layout == "cards":
            items = slide_def.get("cards") or slide_def.get("items") or []
            cards = []
            for it in items[:6]:
                if isinstance(it, dict):
                    cards.append((str(it.get("title") or it.get("heading") or ""), str(it.get("body") or it.get("text") or it.get("desc") or "")))
                else:
                    cards.append((str(it), ""))
            if cards:
                from pptx.enum.shapes import MSO_SHAPE as _MSO

                cols = 2 if len(cards) <= 4 else 3
                rows_n = (len(cards) + cols - 1) // cols
                gap_x, gap_y = 0.25, 0.2
                card_w = (12.0 - gap_x * (cols - 1)) / cols
                card_h = min(2.1, (4.7 - gap_y * (rows_n - 1)) / max(1, rows_n))
                for i, (ctitle, cbody) in enumerate(cards):
                    r, c = divmod(i, cols)
                    left = Inches(0.65 + c * (card_w + gap_x))
                    top = Inches(1.85 + r * (card_h + gap_y))
                    box = slide.shapes.add_shape(_MSO.ROUNDED_RECTANGLE, left, top,
                                                 Inches(card_w), Inches(card_h))
                    box.fill.solid()
                    box.fill.fore_color.rgb = RGBColor(246, 249, 255)
                    box.line.color.rgb = RGBColor(214, 224, 240)
                    _add_textbox(slide, left + Inches(0.15), top + Inches(0.12), Inches(card_w - 0.3), Inches(0.45),
                                 ctitle[:40], size=14, bold=True, color=accent)
                    if cbody:
                        _add_textbox(slide, left + Inches(0.15), top + Inches(0.55), Inches(card_w - 0.3), Inches(card_h - 0.65),
                                     cbody[:180], size=10.5, color=heading_color)
            else:
                bullets = slide_def.get("bullets") or []
                _add_bullets_box(slide, Inches(0.9), Inches(1.85), Inches(11.5), Inches(4.8),
                                 [str(b) for b in bullets], heading=heading_color)
        elif layout == "table" and isinstance(slide_def.get("table"), dict):
            table_spec = slide_def["table"]
            headers = [str(h) for h in (table_spec.get("headers") or [])]
            rows = table_spec.get("rows") or []
            cols = max(1, len(headers) or (len(rows[0]) if rows else 1))
            total_rows = 1 + len(rows)
            shape = slide.shapes.add_table(total_rows, cols, Inches(0.85), Inches(1.8), Inches(11.6), Inches(0.5 * total_rows))
            table = shape.table
            for c, text in enumerate(headers[:cols]):
                table.rows[0].cells[c].text = text
            for r, row in enumerate(rows, start=1):
                for c, value in enumerate(row[:cols]):
                    table.rows[r].cells[c].text = str(value)
        elif layout == "image" or slide_def.get("image"):
            try:
                _add_image_slide(slide, slide_def)
            except Exception as exc:
                logger.warning("PPTX image slide failed, falling back to bullets: %s", exc)
                bullets = slide_def.get("bullets") or []
                if isinstance(bullets, str):
                    bullets = [line for line in bullets.split("\n") if line.strip()]
                _add_bullets_box(slide, Inches(0.9), Inches(1.85), Inches(11.5), Inches(4.8),
                                 [str(b) for b in bullets], heading=heading_color)
        else:
            bullets = slide_def.get("bullets") or slide_def.get("body") or slide_def.get("paragraphs") or []
            if isinstance(bullets, str):
                bullets = [line for line in bullets.split("\n") if line.strip()]
            _add_bullets_box(slide, Inches(0.9), Inches(1.85), Inches(11.5), Inches(4.8), [str(b) for b in bullets],
                             heading=heading_color)

        citations_for_slide = normalize_citations(slide_def.get("citations"))
        if citations_for_slide:
            _add_textbox(slide, Inches(0.85), Inches(6.65), Inches(11.5), Inches(0.5),
                         "  ".join(citations_for_slide), size=11, color=muted)
        notes = str(slide_def.get("notes") or "").strip()
        if notes:
            try:
                slide.notes_slide.notes_text_frame.text = notes
            except Exception as exc:
                logger.warning("artifact pptx: failed to write speaker notes: %s", exc)

    if citations:
        ref_slide = prs.slides.add_slide(blank)
        _set_bg(ref_slide, bg)
        _add_textbox(ref_slide, Inches(0.8), Inches(0.55), Inches(11.8), Inches(0.9), "参考资料",
                     size=28, bold=True, color=heading_color)
        _add_bullets_box(ref_slide, Inches(0.9), Inches(1.85), Inches(11.5), Inches(4.8), citations,
                         size=16, heading=heading_color)

    try:
        prs.core_properties.title = title
        prs.core_properties.author = author
        prs.core_properties.comments = (
            f"template={tmpl['id']}; source_run_id={source_run_id or ''}; "
            f"source_files={','.join(source_files or [])}"
        )
    except Exception:
        pass

    generated_root().mkdir(parents=True, exist_ok=True)
    base = _base_name(title)
    explicit = _validate_explicit_name(filename, ".pptx")
    name = explicit or f"{base}_v1.pptx"
    path = generated_root() / name
    if path.exists() and explicit:
        name = f"{Path(name).stem}_{uuid.uuid4().hex[:4]}.pptx"
        path = generated_root() / name
    prs.save(str(path))

    return store.create_artifact(
        title=title,
        name=name,
        kind="pptx",
        source_run_id=source_run_id,
        lineage={
            "operation": "generate",
            "template": tmpl["id"],
            "base_name": base if not explicit else Path(name).stem.rsplit("_v", 1)[0],
            "source_files": list(source_files or []),
            "citations": citations,
        },
        metadata={
            "template": tmpl["id"],
            "template_name": tmpl["name"],
            "citations_count": len(citations),
            "source_files": list(source_files or []),
        },
    )


def generate_artifact(
    kind: str,
    spec: dict[str, Any],
    *,
    template: str | None = None,
    store: ArtifactStore | None = None,
    source_run_id: str | None = None,
    source_files: list[str] | None = None,
    filename: str | None = None,
) -> dict[str, Any]:
    kind_norm = (kind or "").lower().lstrip(".")
    if kind_norm == "docx":
        return create_docx_artifact(
            spec, template=template, store=store, source_run_id=source_run_id,
            source_files=source_files, filename=filename,
        )
    if kind_norm == "pptx":
        return create_pptx_artifact(
            spec, template=template, store=store, source_run_id=source_run_id,
            source_files=source_files, filename=filename,
        )
    raise ArtifactError(f"不支持的产物类型: {kind}", status=400, code="unsupported_kind")
