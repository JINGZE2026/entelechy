"""Document generation tools: PPTX / DOCX / XLSX / HTML + Data analysis.

These mirror the "one-sentence document" capability of top office agents: the
user asks in natural language, the agent composes structured content, and the
tool emits a real, downloadable file into the shared ``generated`` directory
(served by ``GET /generated/{name}`` and rendered inline in the client's markdown view).
"""
from __future__ import annotations

import logging
import re
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any

from entelechy.generated import get_generated_dir

logger = logging.getLogger(__name__)

_MISSING = (
    "缺少文档生成依赖。请安装：pip install python-pptx python-docx openpyxl，"
    "然后重启 Entelechy 后端。"
)

# 中文字体在现代无衬线体下呈现最干净；python-pptx 的 font.name 只写 latin，
# 这里同时写入 a:ea（东亚字体），避免中文回退成主题宋体显得老气。
_PPT_FONT = "PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei"


def _apply_east_asian_font(font_obj: Any, name: str) -> None:
    try:
        from pptx.oxml.ns import qn

        rPr = getattr(font_obj, "_rPr", None)
        if rPr is None:
            return
        ea = rPr.find(qn("a:ea"))
        if ea is None:
            ea = rPr.makeelement(qn("a:ea"), {})
            rPr.append(ea)
        ea.set("typeface", name)
    except Exception:  # noqa: BLE001
        pass


def _apply_font(font_obj: Any, name: str) -> None:
    try:
        font_obj.name = name
    except Exception:  # noqa: BLE001
        pass
    _apply_east_asian_font(font_obj, name)

def _parse_chart_numbers(raw) -> list[float]:
    out: list[float] = []
    for v in raw or []:
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            out.append(float(v))
            continue
        text = str(v).strip().replace(",", "")
        if text.endswith("%"):
            text = text[:-1].strip()
        try:
            out.append(float(text))
        except Exception:
            return []
    return out


def add_native_chart_shape(
    slide,
    chart: dict[str, Any],
    left,
    top,
    width,
    height,
    *,
    accent_rgb: tuple[int, int, int] = (38, 89, 189),
    light_rgb: tuple[int, int, int] = (195, 214, 245),
    font_name: str = _PPT_FONT,
) -> bool:
    """Insert a native, editable PowerPoint chart (bar/line/pie/hbar).

    Returns True on success.  Native charts keep their data workbook embedded
    in the PPTX, so users can edit numbers/categories directly in PowerPoint.
    Callers fall back to the matplotlib PNG renderer when this returns False.
    """
    try:
        from pptx.chart.data import CategoryChartData
        from pptx.dml.color import RGBColor
        from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
        from pptx.util import Pt

        ctype = str(chart.get("type") or "bar").lower()
        values = _parse_chart_numbers(chart.get("values"))
        if not values:
            return False
        n = len(values)
        labels = [str(x) for x in (chart.get("labels") or [])]
        if not labels:
            labels = [str(i + 1) for i in range(n)]
        if len(labels) < n:
            labels += [str(i + 1) for i in range(len(labels), n)]
        labels = labels[:n]
        values2 = _parse_chart_numbers(chart.get("values2")) if chart.get("values2") else []
        if values2 and len(values2) != n:
            values2 = []
        series_names = chart.get("series_names") or chart.get("legend") or []
        if isinstance(series_names, str):
            series_names = [series_names]
        name_a = str(series_names[0]) if len(series_names) >= 1 else ("数值" if not values2 else "A")
        name_b = str(series_names[1]) if len(series_names) >= 2 else "B"
        title = str(chart.get("title") or "")

        chart_data = CategoryChartData()
        chart_data.categories = labels
        chart_data.add_series(name_a, values)
        if values2:
            chart_data.add_series(name_b, values2)
        type_map = {
            "bar": XL_CHART_TYPE.COLUMN_CLUSTERED,
            "hbar": XL_CHART_TYPE.BAR_CLUSTERED,
            "line": XL_CHART_TYPE.LINE_MARKERS,
            "pie": XL_CHART_TYPE.PIE,
        }
        xl_type = type_map.get(ctype, XL_CHART_TYPE.COLUMN_CLUSTERED)
        graphic_frame = slide.shapes.add_chart(xl_type, left, top, width, height, chart_data)
        chart_obj = graphic_frame.chart
        if title:
            chart_obj.has_title = True
            chart_obj.chart_title.text_frame.text = title
            try:
                for p in chart_obj.chart_title.text_frame.paragraphs:
                    for r in p.runs:
                        r.font.size = Pt(15)
                        r.font.bold = True
                        _apply_font(r.font, font_name)
            except Exception:
                pass
        else:
            chart_obj.has_title = False
        try:
            chart_obj.font.size = Pt(11)
            _apply_font(chart_obj.font, font_name)
        except Exception:
            pass
        chart_obj.has_legend = bool(values2 or ctype == "pie")
        if chart_obj.has_legend:
            chart_obj.legend.position = XL_LEGEND_POSITION.BOTTOM
            chart_obj.legend.include_in_layout = False
        plot = chart_obj.plots[0]
        try:
            plot.has_data_labels = ctype != "pie" or True
            if ctype == "pie":
                plot.data_labels.show_percentage = True
                plot.data_labels.show_value = False
            elif ctype == "bar":
                plot.gap_width = 80
        except Exception:
            pass
        palette = [
            accent_rgb, light_rgb, (126, 160, 232), (223, 233, 251),
            (240, 200, 105), (232, 168, 124), (155, 183, 212), (200, 162, 200),
        ]
        for idx, series in enumerate(plot.series):
            try:
                if ctype == "line":
                    series.format.line.color.rgb = RGBColor(*(accent_rgb if idx == 0 else light_rgb))
                    series.format.line.width = Pt(2.25)
                else:
                    series.format.fill.solid()
                    series.format.fill.fore_color.rgb = RGBColor(*(accent_rgb if idx == 0 else light_rgb))
            except Exception:
                pass
        if ctype == "pie" and len(plot.series) > 0:
            try:
                for idx, point in enumerate(plot.series[0].points):
                    point.format.fill.solid()
                    point.format.fill.fore_color.rgb = RGBColor(*palette[idx % len(palette)])
            except Exception:
                pass
        return True
    except Exception as exc:
        logger.debug("Native chart creation failed: %s", exc)
        return False


# ---- PPT theme presets -----------------------------------------------------
# Each theme: accent / bg / heading / accent-light / deep (dark variant)
_PPT_THEMES: dict[str, dict[str, tuple[int, int, int]]] = {
    "blue":   {"accent": (38, 89, 189), "bg": (245, 248, 255), "heading": (20, 40, 80),  "deep": (18, 52, 120)},
    "green":  {"accent": (24, 121, 82), "bg": (244, 250, 247), "heading": (16, 60, 42),  "deep": (12, 82, 55)},
    "gold":   {"accent": (176, 126, 32), "bg": (253, 250, 242), "heading": (70, 50, 16), "deep": (122, 84, 18)},
    "purple": {"accent": (101, 63, 180), "bg": (248, 245, 255), "heading": (48, 28, 88), "deep": (72, 40, 140)},
    "slate":  {"accent": (45, 60, 78), "bg": (244, 246, 248), "heading": (26, 34, 44),   "deep": (30, 42, 58)},
    "red":    {"accent": (190, 50, 44), "bg": (253, 245, 244), "heading": (72, 22, 18),  "deep": (138, 32, 28)},
}

_PPT_LAYOUTS = (
    "bullets, two-col, table, quote, kpi, steps, cards, compare, timeline, "
    "chart, image, agenda, section"
)


def _url_for(name: str) -> str:
    return f"/generated/{name}"


def _slug(text: str) -> str:
    """Make a filesystem-safe filename fragment from arbitrary text."""
    keep = []
    for ch in (text or "file"):
        if ch.isalnum() or ch in ("-", "_", " "):
            keep.append(ch)
        else:
            keep.append("_")
    s = "_".join("".join(keep).split()).strip("_")[:60]
    return s or "file"


def _rgb(rgb: tuple[int, int, int]) -> str:
    return "%02X%02X%02X" % rgb


def _lighten(rgb: tuple[int, int, int], factor: float = 0.85) -> tuple[int, int, int]:
    return tuple(min(255, int(c + (255 - c) * factor)) for c in rgb)  # type: ignore[return-value]


def _mix(rgb: tuple[int, int, int], target: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    """Blend *rgb* toward *target* by *t* (0..1)."""
    return tuple(int(a + (b - a) * t) for a, b in zip(rgb, target))  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# PPTX — full layout system
# ---------------------------------------------------------------------------

async def make_pptx(
    title: str,
    slides: list[dict[str, Any]],
    author: str = "Entelechy",
    theme: str = "blue",
    subtitle: str = "",
    date_text: str = "",
    style: str = "classic",
    filename: str = "",
    render_check: bool = False,
) -> dict[str, Any]:
    """Generate a polished PowerPoint (.pptx) deck with a full layout system.

    Args:
        title: Deck title (used on the title slide and page footers).
        slides: List of slide dicts. Each supports keys:
            ``title``/``heading`` (str), ``layout`` (str), ``notes`` (str).
            Layouts and their extra keys:
              - bullets:   ``bullets`` (list[str] | str). ``**bold**`` renders
                bold; lines starting with ``- `` become indented sub-bullets.
              - two-col:   ``bullets`` (left) + ``right`` (right list).
              - table:     ``table`` {headers: [str], rows: [[...]]}.
              - quote:     ``quote`` (str) + ``quote_by`` (str).
              - kpi:       ``kpis`` [{value, label, delta?}] (2-4 big numbers).
              - steps:     ``steps`` [{title, desc}] (3-6 numbered steps).
              - cards:     ``cards`` [{icon, title, desc}] (2-4 cards).
              - compare:   ``compare`` [{feature, a, b}] (A/B comparison rows).
              - timeline:  ``timeline`` [{year, title, desc}] (vertical line).
              - chart:     ``chart`` {type: bar|line|pie|hbar, labels, values,
                           values2?, title?} — rendered via matplotlib.
              - image:     ``image`` {url, caption?} — remote image.
              - agenda:    ``agenda`` [str] — numbered table of contents.
              - section:   ``section`` — big-number chapter divider.
        author: Author text on the title slide / footer.
        theme: Color theme: blue/green/gold/purple/slate/red.
        subtitle: Optional subtitle on the cover slide.
        date_text: Optional date on the cover slide.
        style: Cover style: "classic" (left) or "center".
        filename: Optional output base filename (saved under the generated
            directory; directory components and unsafe characters are
            stripped; ``.pptx`` is appended when missing).

    The cover slide is generated automatically from ``title``/``subtitle``;
    do NOT include a "封面"/"cover" entry in ``slides`` (entries that are
    cover-like are skipped and reported in ``skipped_cover_slides``). Empty
    "谢谢/Thank you/Q&A" closing slides are also skipped (``skipped_filler_slides``).
    Dense bullet-only slides (>=6 bullets, or >=4 with >=230 chars) are
    auto-rendered as two rounded columns; ``design_audit`` reports the layout
    mix and ``warnings`` flags text-wall decks that should be diversified.

    Returns a dict with ``path``, ``url``, ``slide_count``, ``skipped_cover_slides``,
    ``skipped_filler_slides``, ``design_audit`` and optional ``warnings``.
    """
    try:
        from pptx import Presentation
        from pptx.dml.color import RGBColor
        from pptx.enum.shapes import MSO_SHAPE
        from pptx.enum.text import PP_ALIGN
        from pptx.util import Inches, Pt
    except ImportError:
        return {"success": False, "error": _MISSING}

    if not slides:
        return {"success": False, "error": "slides 不能为空"}

    def _is_cover_like(item: Any) -> bool:
        if not isinstance(item, dict):
            return False
        if item.get("cover") is True:
            return True
        layout_name = str(item.get("layout") or "").strip().lower().replace("_", "-")
        if layout_name in {"cover", "title", "title-slide"}:
            return True
        heading_text = str(item.get("title") or item.get("heading") or "").strip().lower()
        return heading_text in {"封面", "封面页", "扉页", "cover", "title slide", "标题页"}

    # The cover slide is always generated automatically from title/subtitle.
    # Agents often also put a "封面" entry into slides; drop those duplicates so
    # the deck page count matches the requested content pages.
    skipped_cover_slides = sum(1 for item in slides if _is_cover_like(item))
    if skipped_cover_slides:
        filtered = [item for item in slides if not _is_cover_like(item)]
        if filtered:
            slides = filtered

    def _is_filler_closing(item: Any) -> bool:
        if not isinstance(item, dict):
            return False
        text = str(item.get("title") or item.get("heading") or "").strip().lower()
        text = text.strip("!！.。 ")
        return text in {
            "谢谢", "谢谢观看", "谢谢聆听", "感谢聆听", "感谢观看", "感谢垂听",
            "thank you", "thanks", "q&a", "谢谢大家",
        }

    # Drop empty "谢谢/Thank you/Q&A" closing slides that only pad page count;
    # the deck should end on the last substantive content page unless the user
    # explicitly asked for a closing slide.
    skipped_filler_slides = 0
    if len(slides) >= 3:
        substantive = [item for item in slides if not _is_filler_closing(item)]
        if substantive:
            skipped_filler_slides = len(slides) - len(substantive)
            slides = substantive

    pal = _PPT_THEMES.get(theme, _PPT_THEMES["blue"])
    ACCENT = RGBColor(*pal["accent"])
    DEEP = RGBColor(*pal["deep"])
    HEADING = RGBColor(*pal["heading"])
    LIGHT = RGBColor(*_lighten(pal["accent"], 0.90))
    LIGHTER = RGBColor(*_lighten(pal["accent"], 0.95))
    BG = RGBColor(*pal["bg"])
    MUTED = RGBColor(125, 132, 145)
    DARK_TEXT = RGBColor(45, 50, 60)

    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    BLANK = prs.slide_layouts[6]
    SW, SH = prs.slide_width, prs.slide_height

    # ---- shared helpers ----------------------------------------------------
    def _bg(slide, color: RGBColor):
        slide.background.fill.solid()
        slide.background.fill.fore_color.rgb = color

    def _box(slide, x, y, w, h, fill=None, line=None, radius: float = 0.12, shadow: bool = False):
        """Rounded-rectangle container (card / accent block)."""
        shape = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, x, y, w, h)
        try:
            shape.adjustments[0] = radius
        except Exception:
            pass
        if fill is not None:
            shape.fill.solid()
            shape.fill.fore_color.rgb = fill
        else:
            shape.fill.background()
        if line is not None:
            shape.line.color.rgb = line
            shape.line.width = Pt(1.0)
        else:
            shape.line.fill.background()
        shape.shadow.inherit = False
        return shape

    def _textbox(slide, x, y, w, h, text, size, bold=False, color=DARK_TEXT,
                 align=PP_ALIGN.LEFT, font=_PPT_FONT, italic=False,
                 wrap=True, anchor=None, line_spacing: float | None = None):
        tb = slide.shapes.add_textbox(x, y, w, h)
        tf = tb.text_frame
        tf.word_wrap = wrap
        if anchor is not None:
            try:
                tf.vertical_anchor = anchor
            except Exception:
                pass
        p = tf.paragraphs[0]
        p.text = str(text)
        p.alignment = align
        p.font.size = Pt(size)
        p.font.bold = bold
        p.font.italic = italic
        p.font.color.rgb = color
        _apply_font(p.font, font)
        for run in p.runs:
            run.font.size = Pt(size)
            run.font.bold = bold
            run.font.italic = italic
            run.font.color.rgb = color
            _apply_font(run.font, font)
        if line_spacing is not None:
            p.line_spacing = line_spacing
        return tb

    def _rich_textbox(slide, x, y, w, h, text, size, color=DARK_TEXT, bold=False,
                      font=_PPT_FONT):
        """Text box supporting ``**bold**`` inline emphasis (bullets etc.)."""
        tb = slide.shapes.add_textbox(x, y, w, h)
        tf = tb.text_frame
        tf.word_wrap = True
        parts = str(text).split("**")
        p = tf.paragraphs[0]
        for i, seg in enumerate(parts):
            if not seg:
                continue
            run = p.add_run()
            run.text = seg
            run.font.size = Pt(size)
            _apply_font(run.font, font)
            run.font.color.rgb = color
            run.font.bold = bold or (i % 2 == 1)
        return tb

    def _page_footer(slide, idx: int, total: int, section_label: str = ""):
        """Brand footer + page number on every content slide."""
        _textbox(slide, Inches(0.55), Inches(7.05), Inches(6.0), Inches(0.35),
                 f"{author} · {title[:24]}", 9, color=MUTED)
        _textbox(slide, Inches(11.6), Inches(7.05), Inches(1.2), Inches(0.35),
                 f"{idx} / {total}", 10, color=MUTED, align=PP_ALIGN.RIGHT)

    def _heading_block(slide, text: str, kicker: str = ""):
        """Standard content-page header: kicker + title + accent rule."""
        if kicker:
            _textbox(slide, Inches(0.55), Inches(0.28), Inches(12.2), Inches(0.35),
                     kicker.upper(), 11, bold=True, color=ACCENT)
        _textbox(slide, Inches(0.55), Inches(0.62), Inches(12.2), Inches(0.75),
                 text, 30, bold=True, color=HEADING)
        rule = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE,
                                      Inches(0.55), Inches(1.42), Inches(1.7), Inches(0.06))
        rule.fill.solid()
        rule.fill.fore_color.rgb = ACCENT
        rule.line.fill.background()

    def _bullets_frame(slide, x, y, w, h, items, size=18, gap=10):
        """Bullet list with **bold** support and ``- `` sub-bullet indent."""
        if isinstance(items, str):
            items = [items]
        items = [str(it) for it in (items or []) if str(it).strip()]
        if not items:
            return
        # Auto-shrink dense slides so long bullet lists stay inside the body box.
        total_chars = sum(len(it) for it in items)
        max_len = max((len(it) for it in items), default=0)
        if len(items) > 7 or total_chars > 420 or max_len > 38:
            size = 15 if (total_chars <= 700 and len(items) <= 10 and max_len <= 90) else 13
        elif len(items) > 5 or total_chars > 280 or max_len > 30:
            size = min(size, 16)
        tb = slide.shapes.add_textbox(x, y, w, h)
        tf = tb.text_frame
        tf.word_wrap = True
        first = True
        for it in items:
            p = tf.paragraphs[0] if first else tf.add_paragraph()
            first = False
            sub = it.startswith("- ") or it.startswith("– ")
            txt = it
            if sub:
                txt = txt[2:]
            txt = txt.replace("**", "\u0001")
            segs = txt.split("\u0001")
            run0 = p.add_run()
            if sub:
                run0.text = "      –  "
            else:
                run0.text = "▪  "
            run0.font.size = Pt(size)
            _apply_font(run0.font, _PPT_FONT)
            run0.font.color.rgb = ACCENT if not sub else MUTED
            for i, seg in enumerate(segs):
                if not seg:
                    continue
                r = p.add_run()
                r.text = seg
                r.font.size = Pt(size if not sub else max(11, size - 2))
                _apply_font(r.font, _PPT_FONT)
                r.font.color.rgb = DARK_TEXT if not sub else MUTED
                r.font.bold = i % 2 == 1
            p.space_after = Pt(gap if not sub else 4)

    # ---- matplotlib chart rendering ----------------------------------------
    def _make_chart_image(chart: dict) -> str | None:
        """Render a bar/line/pie/hbar chart to PNG via matplotlib; returns path."""
        try:
            import hashlib
            import matplotlib
            matplotlib.use("Agg")
            from matplotlib import font_manager as _fm
            from matplotlib import pyplot as plt

            for f in _fm.fontManager.ttflist:
                if f.name == "PingFang SC":
                    break
            else:
                # Register PingFang/STHeiti explicitly so Chinese labels render.
                for p in ("/System/Library/Fonts/PingFang.ttc",
                          "/System/Library/Fonts/STHeiti Medium.ttc",
                          "/System/Library/Fonts/Supplemental/Songti.ttc",
                          "/Library/Fonts/Arial Unicode.ttf",
                          "/System/Library/AssetsV2/com_apple_MobileAsset_Font8/53fe5be564086fefc7523ccd0a31200acf92e0e5.asset/AssetData/STHEITI.ttf"):
                    if Path(p).exists():
                        try:
                            _fm.fontManager.addfont(p)
                        except Exception:
                            pass
            plt.rcParams["font.sans-serif"] = ["PingFang SC", "STHeiti", "Arial Unicode MS", "sans-serif"]
            plt.rcParams["axes.unicode_minus"] = False

            def _to_numbers(raw) -> list[float]:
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
                        num = float(text)
                    except Exception:
                        return []
                    out.append(num)
                return out

            def _fmt_num(v: float) -> str:
                return str(int(v)) if float(v).is_integer() else f"{v:.2f}".rstrip("0").rstrip(".")

            ctype = str(chart.get("type", "bar") or "bar").lower()
            raw_labels = chart.get("labels") or []
            labels = [str(x) for x in raw_labels]
            values = _to_numbers(chart.get("values"))
            values2 = _to_numbers(chart.get("values2")) if chart.get("values2") else []
            n = len(values)
            if n == 0:
                return None
            if not labels:
                labels = [str(i + 1) for i in range(n)]
            if len(labels) < n:
                labels += [str(i + 1) for i in range(len(labels), n)]
            labels = labels[:n]
            if values2 and len(values2) != n:
                values2 = []
            series_names = chart.get("series_names") or chart.get("legend") or []
            if isinstance(series_names, str):
                series_names = [series_names]
            name_a = str(series_names[0]) if len(series_names) >= 1 else "A"
            name_b = str(series_names[1]) if len(series_names) >= 2 else "B"
            ctitle = str(chart.get("title", "") or "")
            accent_hex = "#" + _rgb(pal["accent"])
            muted_hex = "#8b94a3"
            if ctype == "pie":
                fig, ax = plt.subplots(figsize=(8.6, 4.6), dpi=160)
                palette = [accent_hex, "#7ea0e8", "#b9cdf5", "#dfe9fb", "#f0c869", "#e8a87c", "#9bb7d4", "#c8a2c8"]
                _wedges, _txt, atexts = ax.pie(
                    values, labels=labels, autopct="%1.1f%%",
                    colors=[palette[i % len(palette)] for i in range(n)],
                    startangle=90, textprops={"fontsize": 11},
                )
                for a in atexts:
                    a.set_color("white")
                ax.set_title(ctitle, fontsize=14, fontweight="bold", pad=12)
            else:
                fig, ax = plt.subplots(figsize=(8.6, 4.4), dpi=160)
                if ctype == "line":
                    ax.plot(labels, values, marker="o", linewidth=2.5,
                            color=accent_hex, markersize=6, label=name_a if values2 else None)
                    ax.fill_between(range(len(values)), values, alpha=0.08, color=accent_hex)
                    if values2:
                        ax.plot(labels, values2, marker="s", linewidth=2,
                                color=muted_hex, markersize=5, linestyle="--", label=name_b)
                elif ctype == "hbar":
                    ax.barh(labels, values, color=accent_hex, height=0.62)
                    for i, v in enumerate(values):
                        ax.text(v, i, f"  {_fmt_num(v)}", va="center", fontsize=10, color="#3a4350")
                else:  # bar
                    ax.bar(labels, values, color=accent_hex, width=0.55,
                           label=name_a if values2 else None)
                    if values2:
                        ax.bar(labels, values2, color="#c3d6f5", width=0.55, alpha=0.85, label=name_b)
                    for i, v in enumerate(values):
                        ax.text(i, v, _fmt_num(v), ha="center", va="bottom", fontsize=10, color="#3a4350")
                ax.spines["top"].set_visible(False)
                ax.spines["right"].set_visible(False)
                ax.spines["left"].set_color("#d5dae2")
                ax.spines["bottom"].set_color("#d5dae2")
                ax.tick_params(colors="#4a5463", labelsize=11)
                ax.set_title(ctitle, fontsize=14, fontweight="bold", pad=10)
                if values2:
                    ax.legend([name_a, name_b], fontsize=9, frameon=False)
                fig.tight_layout()
            key = hashlib.md5((ctitle + "|" + "|".join(labels) + "|" + str(values) + "|" + str(values2)).encode("utf-8"), usedforsecurity=False).hexdigest()[:10]
            out_png = get_generated_dir() / f"_chart_{key}.png"
            fig.savefig(out_png, bbox_inches="tight", facecolor="white")
            plt.close(fig)
            return str(out_png)
        except Exception as exc:
            logger.debug("Chart render failed: %s", exc)
            return None

    # ---- layout renderers ---------------------------------------------------
    def _layout_bullets(slide, s):
        _bullets_frame(slide, Inches(0.55), Inches(1.75), Inches(12.2), Inches(5.0),
                       s.get("bullets") or [])

    def _layout_two_col(slide, s):
        left = s.get("bullets") or []
        right = s.get("right") or []
        col_w = Inches(5.9)
        _box(slide, Inches(0.55), Inches(1.7), col_w, Inches(5.0),
             fill=LIGHTER, line=None)
        _bullets_frame(slide, Inches(0.85), Inches(1.95), Inches(5.3), Inches(4.5), left)
        _box(slide, Inches(6.85), Inches(1.7), col_w, Inches(5.0),
             fill=LIGHTER, line=None)
        _bullets_frame(slide, Inches(7.15), Inches(1.95), Inches(5.3), Inches(4.5), right)

    def _layout_table(slide, s):
        tbl = s.get("table") or {}
        headers = [str(h) for h in (tbl.get("headers") or [])]
        raw_rows = [list(row) if isinstance(row, (list, tuple)) else [row] for row in (tbl.get("rows") or [])]
        if not headers and raw_rows:
            headers = [f"列{i + 1}" for i in range(max(len(r) for r in raw_rows))]
        if not headers:
            _layout_bullets(slide, s)
            return
        n_cols = len(headers)
        # Keep tables inside the body area: cap rows and slice ragged rows.
        truncated = len(raw_rows) > 12
        rows = [row[:n_cols] + [""] * max(0, n_cols - len(row)) for row in raw_rows[:12]]
        if truncated:
            rows.append(["…"] + [""] * (n_cols - 1))
        n_rows = len(rows) + 1
        row_h = min(Inches(0.52), Inches(5.1 / max(n_rows, 1)))
        table_shape = slide.shapes.add_table(n_rows, n_cols, Inches(0.55), Inches(1.7),
                                             Inches(12.2), row_h * n_rows)
        t = table_shape.table
        # Weight column widths by content length (bounded) so wide columns get space.
        weights: list[int] = []
        for c in range(n_cols):
            lengths = [len(headers[c])] + [len(str(row[c])) for row in rows]
            weights.append(max(6, min(42, max(lengths) if lengths else 8)))
        total_weight = sum(weights) or 1
        for c in range(n_cols):
            t.columns[c].width = int(Inches(12.2) * weights[c] / total_weight)
        header_pt = 14 if n_cols <= 5 else 12
        body_pt = 13 if n_rows <= 8 else 11
        for c, h in enumerate(headers):
            cell = t.cell(0, c)
            cell.text = h
            para = cell.text_frame.paragraphs[0]
            para.font.bold = True
            para.font.size = Pt(header_pt)
            para.font.color.rgb = RGBColor(255, 255, 255)
            _apply_font(para.font, _PPT_FONT)
            for run in para.runs:
                run.font.bold = True
                run.font.size = Pt(header_pt)
                run.font.color.rgb = RGBColor(255, 255, 255)
                _apply_font(run.font, _PPT_FONT)
            cell.fill.solid()
            cell.fill.fore_color.rgb = ACCENT
        for r, row in enumerate(rows, start=1):
            for c, val in enumerate(row):
                cell = t.cell(r, c)
                cell.text = str(val)
                para = cell.text_frame.paragraphs[0]
                para.font.size = Pt(body_pt)
                _apply_font(para.font, _PPT_FONT)
                para.font.color.rgb = DARK_TEXT
                for run in para.runs:
                    run.font.size = Pt(body_pt)
                    run.font.color.rgb = DARK_TEXT
                    _apply_font(run.font, _PPT_FONT)
                cell.fill.solid()
                cell.fill.fore_color.rgb = (RGBColor(*_lighten(pal["accent"], 0.93))
                                            if r % 2 == 0 else RGBColor(255, 255, 255))

    def _layout_quote(slide, s):
        quote = s.get("quote") or s.get("bullets") or ""
        if isinstance(quote, list):
            quote = "\n".join(str(q) for q in quote)
        # 模型常自带引号/破折号，统一去重后再套版式，避免出现 ““…”” 与 — ——作者。
        quote = str(quote).strip().strip("“”\"'‘’").strip()
        _box(slide, Inches(1.0), Inches(2.1), Inches(11.3), Inches(2.9),
             fill=LIGHTER, line=None, radius=0.06)
        big = slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(1.35), Inches(2.45),
                                     Inches(0.7), Inches(0.7))
        big.fill.solid()
        big.fill.fore_color.rgb = ACCENT
        big.line.fill.background()
        _textbox(slide, Inches(1.35), Inches(2.5), Inches(0.7), Inches(0.6),
                 "”", 34, bold=True, color=RGBColor(255, 255, 255), align=PP_ALIGN.CENTER)
        _textbox(slide, Inches(1.7), Inches(2.75), Inches(10.2), Inches(1.9),
                 f"“{quote}”", 24, color=HEADING, line_spacing=1.3)
        q_by = re.sub(r"^[\s—–\-·]+", "", str(s.get("quote_by") or "").strip())
        if q_by:
            _textbox(slide, Inches(1.7), Inches(4.8), Inches(10.0), Inches(0.6),
                     f"— {q_by}", 15, color=MUTED)

    def _layout_kpi(slide, s):
        kpis = s.get("kpis") or []
        if not kpis:
            _layout_bullets(slide, s)
            return
        n = min(len(kpis), 4)
        gap = Inches(0.3)
        total_w = Inches(12.2)
        cw = (total_w - gap * (n - 1)) / n
        x0 = Inches(0.55)
        y = Inches(1.9)
        ch = Inches(3.6)
        for i, k in enumerate(kpis[:n]):
            x = x0 + (cw + gap) * i
            _box(slide, x, y, cw, ch, fill=RGBColor(255, 255, 255), line=RGBColor(*_lighten(pal["accent"], 0.82)), radius=0.07)
            top = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, x, y, cw, Inches(0.12))
            top.fill.solid()
            top.fill.fore_color.rgb = ACCENT if i % 2 == 0 else DEEP
            top.line.fill.background()
            _textbox(slide, x + Inches(0.25), y + Inches(0.7), cw - Inches(0.5), Inches(1.3),
                     str(k.get("value", "")), 40, bold=True, color=ACCENT, align=PP_ALIGN.CENTER)
            _textbox(slide, x + Inches(0.25), y + Inches(2.1), cw - Inches(0.5), Inches(0.7),
                     str(k.get("label", "")), 16, bold=True, color=HEADING, align=PP_ALIGN.CENTER)
            delta = k.get("delta")
            if delta:
                _textbox(slide, x + Inches(0.25), y + Inches(2.8), cw - Inches(0.5), Inches(0.5),
                         str(delta), 13, color=ACCENT, align=PP_ALIGN.CENTER)
        note = s.get("bullets")
        if note:
            note_str = note[0] if isinstance(note, list) else note
            _textbox(slide, Inches(0.55), Inches(5.9), Inches(12.2), Inches(0.8),
                     note_str, 13, color=MUTED)

    def _layout_steps(slide, s):
        steps = s.get("steps") or []
        if not steps:
            _layout_bullets(slide, s)
            return
        n = min(len(steps), 6)
        gap = Inches(0.35)
        total_w = Inches(12.2)
        cw = (total_w - gap * (n - 1)) / n
        x0 = Inches(0.55)
        y = Inches(1.85)
        ch = Inches(4.1)
        for i, st in enumerate(steps[:n], start=1):
            x = x0 + (cw + gap) * (i - 1)
            _box(slide, x, y, cw, ch, fill=RGBColor(255, 255, 255), line=RGBColor(*_lighten(pal["accent"], 0.82)), radius=0.06)
            badge = slide.shapes.add_shape(MSO_SHAPE.OVAL, x + cw / 2 - Inches(0.35),
                                           y + Inches(0.35), Inches(0.7), Inches(0.7))
            badge.fill.solid()
            badge.fill.fore_color.rgb = ACCENT
            badge.line.fill.background()
            _textbox(slide, x + cw / 2 - Inches(0.35), y + Inches(0.48), Inches(0.7), Inches(0.5),
                     str(i), 22, bold=True, color=RGBColor(255, 255, 255), align=PP_ALIGN.CENTER)
            _textbox(slide, x + Inches(0.2), y + Inches(1.3), cw - Inches(0.4), Inches(0.8),
                     str(st.get("title", "")), 16, bold=True, color=HEADING, align=PP_ALIGN.CENTER)
            desc = st.get("desc", "")
            _textbox(slide, x + Inches(0.25), y + Inches(2.1), cw - Inches(0.5), Inches(1.8),
                     str(desc), 12.5, color=DARK_TEXT, align=PP_ALIGN.CENTER)

    def _layout_cards(slide, s):
        cards = s.get("cards") or []
        if not cards:
            _layout_bullets(slide, s)
            return
        n = min(len(cards), 4)
        gap = Inches(0.3)
        total_w = Inches(12.2)
        cw = (total_w - gap * (n - 1)) / n
        x0 = Inches(0.55)
        y = Inches(1.85)
        ch = Inches(4.1)
        for i, c in enumerate(cards[:n]):
            x = x0 + (cw + gap) * i
            _box(slide, x, y, cw, ch, fill=RGBColor(255, 255, 255), line=RGBColor(*_lighten(pal["accent"], 0.82)), radius=0.07)
            # 统一用两位序号徽标替代 emoji 图标，避免不同端渲染成彩色表情/豆腐块。
            _box(slide, x + cw / 2 - Inches(0.4), y + Inches(0.4), Inches(0.8), Inches(0.8),
                 fill=LIGHTER, radius=0.28)
            _textbox(slide, x + cw / 2 - Inches(0.4), y + Inches(0.52), Inches(0.8), Inches(0.6),
                     f"{i + 1:02d}", 18, bold=True, color=ACCENT, align=PP_ALIGN.CENTER)
            _textbox(slide, x + Inches(0.2), y + Inches(1.5), cw - Inches(0.4), Inches(0.7),
                     str(c.get("title", "")), 16, bold=True, color=HEADING, align=PP_ALIGN.CENTER)
            desc = c.get("desc", "")
            _textbox(slide, x + Inches(0.25), y + Inches(2.25), cw - Inches(0.5), Inches(1.6),
                     str(desc), 12.5, color=DARK_TEXT, align=PP_ALIGN.CENTER)

    def _layout_compare(slide, s):
        from entelechy.tools.ppt_layouts import normalize_compare_rows

        col_a, col_b, rows = normalize_compare_rows(s)
        if not rows:
            _layout_bullets(slide, s)
            return
        headers = ["", col_a, col_b]
        y = Inches(1.8)
        row_h = Inches(0.78)
        _textbox(slide, Inches(0.8), y, Inches(4.5), Inches(0.5),
                 headers[0], 14, bold=True, color=MUTED)
        _textbox(slide, Inches(5.4), y, Inches(3.2), Inches(0.5),
                 headers[1], 14, bold=True, color=ACCENT)
        _textbox(slide, Inches(9.0), y, Inches(3.2), Inches(0.5),
                 headers[2], 14, bold=True, color=DEEP)
        y = y + Inches(0.55)
        for i, row in enumerate(rows[:7]):
            yy = y + row_h * i
            if i % 2 == 0:
                _box(slide, Inches(0.55), yy, Inches(12.2), row_h - Inches(0.08),
                     fill=LIGHTER, radius=0.10)
            _textbox(slide, Inches(0.8), yy + Inches(0.1), Inches(4.4), Inches(0.5),
                     str(row.get("feature", "")), 14, bold=True, color=HEADING)
            _textbox(slide, Inches(5.4), yy + Inches(0.1), Inches(3.4), Inches(0.5),
                     str(row.get("a", "")), 13.5, color=DARK_TEXT)
            _textbox(slide, Inches(9.0), yy + Inches(0.1), Inches(3.4), Inches(0.5),
                     str(row.get("b", "")), 13.5, color=DARK_TEXT)

    def _layout_timeline(slide, s):
        tl = s.get("timeline") or []
        if not tl:
            _layout_bullets(slide, s)
            return
        x_line = Inches(1.6)
        line = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, x_line, Inches(1.9),
                                      Inches(0.05), Inches(4.6))
        line.fill.solid()
        line.fill.fore_color.rgb = ACCENT
        line.line.fill.background()
        y = Inches(2.0)
        for i, m in enumerate(tl[:6]):
            yy = y + Inches(0.72) * i
            dot = slide.shapes.add_shape(MSO_SHAPE.OVAL, x_line - Inches(0.16), yy,
                                         Inches(0.38), Inches(0.38))
            dot.fill.solid()
            dot.fill.fore_color.rgb = ACCENT if i % 2 == 0 else DEEP
            dot.line.fill.background()
            year = str(m.get("year", ""))
            _textbox(slide, Inches(0.4), yy + Inches(0.02), Inches(1.0), Inches(0.4),
                     year, 15, bold=True, color=ACCENT, align=PP_ALIGN.RIGHT)
            _textbox(slide, Inches(2.2), yy - Inches(0.05), Inches(10.4), Inches(0.5),
                     str(m.get("title", "")), 15.5, bold=True, color=HEADING)
            desc = m.get("desc", "")
            if desc:
                _textbox(slide, Inches(2.2), yy + Inches(0.32), Inches(10.4), Inches(0.5),
                         str(desc), 12, color=MUTED)

    def _layout_chart(slide, s):
        chart = s.get("chart") or {}
        # Prefer native editable PowerPoint charts (embedded workbook data);
        # fall back to a matplotlib PNG only when native rendering fails or
        # the caller explicitly requests chart.native == false.
        if chart.get("native", True) is not False:
            if add_native_chart_shape(
                slide, chart, Inches(0.9), Inches(1.85), Inches(11.5), Inches(5.05),
                accent_rgb=pal["accent"],
                light_rgb=tuple(min(255, c + int((255 - c) * 0.62)) for c in pal["accent"]),
            ):
                return
        img = _make_chart_image(chart)
        if not img:
            _layout_bullets(slide, s)
            return
        try:
            from PIL import Image as _PILImage
            with _PILImage.open(img) as im:
                ratio = im.width / im.height
            # Fit within the content area (1.85..7.0 in), preserving aspect.
            max_w, max_h = Inches(11.5), Inches(5.15)
            w, h = max_w, int(max_w / ratio)
            if h > max_h:
                h = max_h
                w = int(max_h * ratio)
            slide.shapes.add_picture(img, Inches(0.9), Inches(1.85), width=w, height=h)
        except Exception as exc:
            logger.debug("Chart picture embed failed: %s", exc)
            _layout_bullets(slide, s)

    def _layout_image(slide, s):
        img_url = s.get("image") or {}
        if isinstance(img_url, dict):
            url = img_url.get("url") or img_url.get("path") or img_url.get("data") or ""
            caption = img_url.get("caption", "")
        else:
            url = str(img_url)
            caption = s.get("caption", "")
        if not url:
            _layout_bullets(slide, s)
            return
        try:
            import base64
            import io
            from urllib.request import urlopen, Request

            pic_source = None
            if url.startswith("data:image/") and "," in url:
                raw = base64.b64decode(url.split(",", 1)[1])
                pic_source = io.BytesIO(raw)
            elif Path(url).expanduser().is_file():
                pic_source = str(Path(url).expanduser())
            else:
                req = Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urlopen(req, timeout=10) as resp:
                    data = resp.read()
                pic_source = io.BytesIO(data)
            from PIL import Image as _PILImage
            try:
                probe = pic_source
                if isinstance(probe, str):
                    with _PILImage.open(probe) as im:
                        ratio = im.width / im.height
                else:
                    probe.seek(0)
                    with _PILImage.open(probe) as im:
                        ratio = im.width / im.height
                    probe.seek(0)
            except Exception:
                ratio = 16 / 9
            max_w, max_h = Inches(10.7), Inches(4.6)
            w, h = max_w, int(max_w / ratio)
            if h > max_h:
                h = max_h
                w = int(max_h * ratio)
            slide.shapes.add_picture(pic_source, Inches(1.3), Inches(1.85), width=w, height=h)
            if caption:
                _textbox(slide, Inches(1.3), Inches(6.6), Inches(10.7), Inches(0.4),
                         str(caption), 12, color=MUTED, align=PP_ALIGN.CENTER)
        except Exception as exc:
            logger.debug("Image embed failed: %s", exc)
            _layout_bullets(slide, s)

    def _layout_agenda(slide, s):
        items = s.get("agenda") or s.get("bullets") or []
        if isinstance(items, str):
            items = [items]
        y = Inches(2.0)
        for i, item in enumerate(items[:8], start=1):
            yy = y + Inches(0.6) * (i - 1)
            badge = slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(1.0), yy,
                                           Inches(0.5), Inches(0.5))
            badge.fill.solid()
            badge.fill.fore_color.rgb = ACCENT
            badge.line.fill.background()
            _textbox(slide, Inches(1.0), yy + Inches(0.05), Inches(0.5), Inches(0.4),
                     str(i), 15, bold=True, color=RGBColor(255, 255, 255), align=PP_ALIGN.CENTER)
            _textbox(slide, Inches(1.8), yy + Inches(0.02), Inches(10.5), Inches(0.5),
                     str(item), 18, color=HEADING)

    def _layout_section(slide, s):
        _bg(slide, RGBColor(*_mix(pal["accent"], pal["heading"], 0.25)))
        sec_no = s.get("number", "")
        if sec_no:
            _textbox(slide, Inches(0.9), Inches(1.4), Inches(4.0), Inches(1.6),
                     str(sec_no), 66, bold=True, color=RGBColor(255, 255, 255))
        _textbox(slide, Inches(0.9), Inches(3.4), Inches(11.5), Inches(1.2),
                 s.get("title", ""), 40, bold=True, color=RGBColor(255, 255, 255))
        sub = s.get("subtitle", "")
        if sub:
            _textbox(slide, Inches(0.9), Inches(4.8), Inches(11.0), Inches(0.8),
                     sub, 18, color=RGBColor(220, 228, 240))
        band2 = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.9), Inches(4.5),
                                       Inches(1.8), Inches(0.07))
        band2.fill.solid()
        band2.fill.fore_color.rgb = RGBColor(255, 255, 255)
        band2.line.fill.background()

    _LAYOUT_RENDERERS = {
        "two-col": _layout_two_col,
        "table": _layout_table,
        "quote": _layout_quote,
        "kpi": _layout_kpi,
        "steps": _layout_steps,
        "cards": _layout_cards,
        "compare": _layout_compare,
        "timeline": _layout_timeline,
        "chart": _layout_chart,
        "image": _layout_image,
        "agenda": _layout_agenda,
        "section": _layout_section,
    }

    # ---- Cover slide -------------------------------------------------------
    cover = prs.slides.add_slide(BLANK)
    if style == "center":
        _bg(cover, RGBColor(*pal["bg"]))
        top_band = cover.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0), Inches(0),
                                          SW, Inches(0.16))
        top_band.fill.solid()
        top_band.fill.fore_color.rgb = ACCENT
        top_band.line.fill.background()
        _textbox(cover, Inches(1.0), Inches(2.3), Inches(11.3), Inches(1.8),
                 title, 46, bold=True, color=HEADING, align=PP_ALIGN.CENTER)
        if subtitle:
            _textbox(cover, Inches(1.5), Inches(3.9), Inches(10.3), Inches(0.8),
                     subtitle, 22, color=MUTED, align=PP_ALIGN.CENTER)
        footer_parts = [p for p in (author, date_text) if p]
        if footer_parts:
            _textbox(cover, Inches(1.0), Inches(6.4), Inches(11.3), Inches(0.6),
                     "  ·  ".join(footer_parts), 14, color=MUTED, align=PP_ALIGN.CENTER)
    else:
        _bg(cover, RGBColor(*pal["bg"]))
        side = cover.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0), Inches(0),
                                      Inches(0.18), SH)
        side.fill.solid()
        side.fill.fore_color.rgb = ACCENT
        side.line.fill.background()
        band = cover.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0), Inches(6.9),
                                      SW, Inches(0.6))
        band.fill.solid()
        band.fill.fore_color.rgb = ACCENT
        band.line.fill.background()
        deco = cover.shapes.add_shape(MSO_SHAPE.OVAL, Inches(11.2), Inches(0.7),
                                      Inches(1.6), Inches(1.6))
        deco.fill.solid()
        deco.fill.fore_color.rgb = RGBColor(*_lighten(pal["accent"], 0.88))
        deco.line.fill.background()
        _textbox(cover, Inches(0.9), Inches(2.2), Inches(11.5), Inches(1.6),
                 title, 44, bold=True, color=HEADING)
        if subtitle:
            _textbox(cover, Inches(0.9), Inches(3.7), Inches(11.5), Inches(0.8),
                     subtitle, 22, color=MUTED)
        footer_parts = [p for p in (author, date_text) if p]
        if footer_parts:
            _textbox(cover, Inches(0.9), Inches(6.3), Inches(11.5), Inches(0.6),
                     "  ·  ".join(footer_parts), 14, color=MUTED)

    # ---- Content slides ----------------------------------------------------
    total = len(slides)

    def _should_split_bullets(raw: Any) -> bool:
        items = [raw] if isinstance(raw, str) else list(raw or [])
        texts = [str(x) for x in items if str(x).strip()]
        if len(texts) >= 6:
            return True
        return len(texts) >= 4 and sum(len(t) for t in texts) >= 230

    effective_layouts: list[str] = []
    for idx, s in enumerate(slides, start=1):
        slide = prs.slides.add_slide(BLANK)
        _bg(slide, RGBColor(255, 255, 255))
        layout = s.get("layout", "bullets")
        kicker = s.get("kicker", "")
        if layout == "section":
            _layout_section(slide, s)
            effective_layouts.append("section")
        else:
            heading = s.get("title") or s.get("heading") or ""
            _heading_block(slide, heading, kicker)
            renderer = _LAYOUT_RENDERERS.get(layout)
            if layout == "bullets" and _should_split_bullets(s.get("bullets")):
                raw_bullets = s.get("bullets")
                items = [raw_bullets] if isinstance(raw_bullets, str) else list(raw_bullets or [])
                items = [str(x) for x in items if str(x).strip()]
                mid = (len(items) + 1) // 2
                _layout_two_col(slide, {"bullets": items[:mid], "right": items[mid:]})
                effective_layouts.append("two-col-split")
            elif renderer is not None:
                renderer(slide, s)
                effective_layouts.append(str(layout))
            else:
                _layout_bullets(slide, s)
                effective_layouts.append("bullets")
            _page_footer(slide, idx, total)

        if s.get("notes"):
            try:
                slide.notes_slide.notes_text_frame.text = str(s["notes"])
            except Exception as exc:
                logger.warning("make_pptx: failed to write speaker notes: %s", exc)

    stem = title
    if filename and str(filename).strip():
        raw_name = Path(str(filename).strip()).name
        if raw_name.lower().endswith(".pptx"):
            raw_name = raw_name[:-5]
        stem = raw_name or title
    out = get_generated_dir() / f"{_slug(stem)}.pptx"
    try:
        prs.core_properties.title = title
        prs.core_properties.author = author
        if subtitle:
            prs.core_properties.subject = subtitle
    except Exception:
        pass
    prs.save(out)

    # Design audit: surface text-wall decks so the agent can diversify before
    # delivering (e.g. swap bullets for kpi/timeline/steps/cards/compare/chart).
    original_bullets = sum(1 for item in slides if str(item.get("layout") or "bullets") == "bullets")
    data_visual = sum(
        1 for item in slides
        if str(item.get("layout") or "bullets") in {"chart", "table", "kpi", "timeline", "steps", "cards", "compare", "image", "quote"}
    )
    layout_counts: dict[str, int] = {}
    for name in effective_layouts:
        layout_counts[name] = layout_counts.get(name, 0) + 1
    design_audit = {
        "content_slides": total,
        "total_slides": total + 1,
        "layouts": layout_counts,
        "bullet_slides": original_bullets,
        "data_visual_slides": data_visual,
    }
    warnings: list[str] = []
    if total >= 6 and original_bullets > total * 0.6:
        warnings.append(
            f"版式偏单一：{original_bullets}/{total} 个内容页使用 bullets（长项目符号页已自动改为双栏）。"
            "建议改用 kpi / timeline / steps / cards / compare / chart / table / section 等版式后重新生成。"
        )
    if total >= 6 and data_visual < 2:
        warnings.append(
            f"缺少数据/视觉版式：仅 {data_visual}/{total} 页使用 kpi/timeline/steps/cards/compare/chart/table 等。"
            "演示文稿建议至少 2 页采用这些版式。"
        )
    # B8: rendered visual self-check (LibreOffice/QuickLook pixels + geometry).
    render_audit: dict[str, Any] | None = None
    if render_check:
        try:
            import asyncio as _asyncio

            from entelechy.core.pptx_render_audit import audit_pptx_render

            render_audit = await _asyncio.to_thread(audit_pptx_render, out)
            if render_audit.get("issues"):
                first = "；".join(
                    str(i.get("message") or "") for i in render_audit["issues"][:2]
                )
                warnings.append(
                    f"渲染视觉自检发现 {render_audit.get('issue_count')} 个问题（{first}），"
                    "请调整版式/元素位置后重新生成。"
                )
        except Exception as exc:  # noqa: BLE001
            logger.debug("pptx render audit skipped: %s", exc)
    result = {
        "success": True,
        "path": str(out),
        "url": _url_for(out.name),
        "markdown": f"[📊 {out.name}]({_url_for(out.name)})",
        "slide_count": len(prs.slides._sldIdLst),
        "filename": out.name,
        "layouts": _PPT_LAYOUTS,
        "skipped_cover_slides": skipped_cover_slides,
        "skipped_filler_slides": skipped_filler_slides,
        "design_audit": design_audit,
    }
    if render_audit is not None:
        result["render_audit"] = render_audit
    if warnings:
        result["warnings"] = warnings
    return result


# ---------------------------------------------------------------------------
# DOCX
# ---------------------------------------------------------------------------

async def make_docx(
    title: str,
    sections: list[dict[str, Any]] | None = None,
    body: str | None = None,
    filename: str = "",
    workspace: str | None = None,
    render_check: bool = False,
) -> dict[str, Any]:
    """Generate a Word (.docx) document.

    Args:
        title: Document title (level-0 heading).
        sections: Optional list of ``{heading, body, images?}`` dicts. Each body
            can be a str or a list of items; items that are dicts with
            ``{type: "table", headers, rows}`` become tables,
            ``{type: "bullets", items}`` become bullet lists, and
            ``{type: "image", path, caption?, width_cm?}`` embeds a picture.
            A section may also carry ``images`` (str path or list of
            path / ``{path, caption?, width_cm?}`` dicts) so chart PNGs appear
            inside the Word file.
        body: Optional free-form text used when ``sections`` is omitted.
        workspace: Current workspace root (relative image paths are resolved
            against the generated dir and workspace).

    Returns a dict with ``path``, ``url``, ``paragraph_count``, ``image_count``
    and optional ``reference_audit`` / ``warnings``.
    """
    try:
        from docx import Document
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Cm, Pt, RGBColor
    except ImportError:
        return {"success": False, "error": _MISSING}

    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "PingFang SC"
    style.font.size = Pt(11)

    h = doc.add_heading(title or "未命名文档", level=0)
    count = 1
    embedded_images = 0
    missing_images: list[str] = []
    search_roots = [get_generated_dir()]
    if workspace:
        try:
            search_roots.append(Path(str(workspace)).expanduser().resolve())
        except OSError:
            pass

    def _resolve_image(src: str) -> Path | None:
        raw = Path(str(src)).expanduser()
        candidates: list[Path] = []
        if raw.is_absolute():
            candidates.append(raw)
        else:
            candidates.extend(root / raw for root in search_roots)
            candidates.append(get_generated_dir() / raw.name)
        for cand in candidates:
            try:
                if cand.is_file():
                    return cand
            except OSError:
                continue
        return None

    def _emit_image(spec: Any) -> None:
        nonlocal count, embedded_images
        if isinstance(spec, str):
            spec = {"path": spec}
        if not isinstance(spec, dict):
            missing_images.append(str(spec))
            return
        src = spec.get("path") or spec.get("src") or spec.get("file") or ""
        if not src:
            return
        resolved = _resolve_image(str(src))
        if resolved is None:
            missing_images.append(str(src))
            return
        try:
            width_cm = float(spec.get("width_cm") or 14.5)
            width_cm = min(16.0, max(5.0, width_cm))
            doc.add_picture(str(resolved), width=Cm(width_cm))
            doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
            count += 1
            embedded_images += 1
            caption = spec.get("caption")
            if caption:
                cp = doc.add_paragraph()
                cp.alignment = WD_ALIGN_PARAGRAPH.CENTER
                run = cp.add_run(str(caption))
                run.italic = True
                run.font.size = Pt(9)
                run.font.color.rgb = RGBColor(0x6B, 0x72, 0x80)
                count += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("make_docx: failed to embed image %s: %s", resolved, exc)
            missing_images.append(str(src))

    def _shade_cell(cell, fill_hex: str) -> None:
        try:
            from docx.oxml import OxmlElement
            from docx.oxml.ns import qn

            tc_pr = cell._tc.get_or_add_tcPr()
            shd = OxmlElement("w:shd")
            shd.set(qn("w:val"), "clear")
            shd.set(qn("w:color"), "auto")
            shd.set(qn("w:fill"), fill_hex)
            tc_pr.append(shd)
        except Exception:  # noqa: BLE001
            pass

    table_counter = 0

    def _emit_table(spec: dict[str, Any], caption: str | None = None) -> None:
        """Render a real Word table from {headers, rows, caption?} (B2)."""
        nonlocal count, table_counter
        headers = spec.get("headers") or spec.get("columns") or []
        if headers and isinstance(headers[0], dict):
            headers = [
                h.get("label") or h.get("header") or h.get("name") or "" for h in headers
            ]
        headers = [str(h) for h in headers]
        raw_rows = spec.get("rows") or spec.get("data") or []
        rows: list[list[str]] = []
        for row in raw_rows:
            vals = list(row) if isinstance(row, (list, tuple)) else [row]
            rows.append(["" if v is None else str(v) for v in vals])
        n_cols = max([len(headers)] + [len(r) for r in rows] + [1])
        table_counter += 1
        cap_text = caption if caption is not None else spec.get("caption")
        if cap_text:
            text = str(cap_text)
            if not re.match(r"^(表|Table)\s*\d", text):
                text = f"表 {table_counter}  {text}"
            cp = doc.add_paragraph()
            cp.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run = cp.add_run(text)
            run.bold = True
            run.font.size = Pt(9)
            run.font.color.rgb = RGBColor(0x4B, 0x55, 0x63)
            count += 1
        table = doc.add_table(rows=1 + len(rows), cols=n_cols)
        table.style = "Light Grid Accent 1"
        for c in range(n_cols):
            cell = table.rows[0].cells[c]
            cell.text = ""
            run = cell.paragraphs[0].add_run(headers[c] if c < len(headers) else "")
            run.bold = True
            run.font.size = Pt(9.5)
            _shade_cell(cell, "DCE6F1")
        for r, row in enumerate(rows, start=1):
            for c in range(n_cols):
                cell = table.rows[r].cells[c]
                cell.text = ""
                run = cell.paragraphs[0].add_run(row[c] if c < len(row) else "")
                run.font.size = Pt(9.5)
        count += 1 + len(rows)

    def _emit_item(item: Any) -> None:
        nonlocal count
        if isinstance(item, dict):
            if item.get("type") in {"image", "images"}:
                paths = item.get("paths") or item.get("images")
                if paths is None and item.get("path"):
                    paths = [{"path": item.get("path"), "caption": item.get("caption"), "width_cm": item.get("width_cm")}]
                if isinstance(paths, (str, dict)):
                    paths = [paths]
                for entry in paths or []:
                    _emit_image(entry)
                return
            if item.get("type") == "table":
                items = item.get("tables") if item.get("tables") is not None else [item]
                for tspec in items:
                    if isinstance(tspec, dict):
                        _emit_table(tspec)
                return
            elif item.get("type") == "bullets":
                for b in item.get("items") or []:
                    p = doc.add_paragraph(style="List Bullet")
                    _add_inline(p, str(b))
                    count += 1
            else:
                p = doc.add_paragraph()
                _add_inline(p, str(item.get("text", "")))
                count += 1
        else:
            text = str(item)
            if text.startswith("## "):
                doc.add_heading(text[3:], level=2)
                count += 1
            elif text.startswith("# "):
                doc.add_heading(text[2:], level=1)
                count += 1
            else:
                p = doc.add_paragraph()
                _add_inline(p, text)
                count += 1

    def _add_inline(paragraph, text: str) -> None:
        """Render **bold** and [text](url) markdown into real Word runs/links."""
        if not text:
            return
        pattern = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)|\*\*(.+?)\*\*")
        pos = 0
        for m in pattern.finditer(text):
            if m.start() > pos:
                paragraph.add_run(text[pos:m.start()])
            if m.group(2):  # markdown link
                _add_hyperlink(paragraph, m.group(1), m.group(2))
            else:  # bold
                run = paragraph.add_run(m.group(3))
                run.bold = True
            pos = m.end()
        if pos < len(text):
            paragraph.add_run(text[pos:])

    def _plain_md(text: str) -> str:
        text = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"\1", str(text))
        text = text.replace("**", "")
        return text.strip()

    def _add_hyperlink(paragraph, text: str, url: str) -> None:
        from docx.opc.constants import RELATIONSHIP_TYPE as RT
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn

        try:
            r_id = paragraph.part.relate_to(url, RT.HYPERLINK, is_external=True)
            hyperlink = OxmlElement("w:hyperlink")
            hyperlink.set(qn("r:id"), r_id)
            new_run = OxmlElement("w:r")
            rPr = OxmlElement("w:rPr")
            color = OxmlElement("w:color")
            color.set(qn("w:val"), "2659BD")
            rPr.append(color)
            underline = OxmlElement("w:u")
            underline.set(qn("w:val"), "single")
            rPr.append(underline)
            new_run.append(rPr)
            t = OxmlElement("w:t")
            t.set(qn("xml:space"), "preserve")
            t.text = text
            new_run.append(t)
            hyperlink.append(new_run)
            paragraph._p.append(hyperlink)
        except Exception:
            paragraph.add_run(text)

    def _emit_markdown_table(block: list[str]) -> None:
        nonlocal count
        rows: list[list[str]] = []
        for raw in block:
            cells = [c.strip() for c in raw.strip().strip("|").split("|")]
            if cells and all(re.match(r"^:?-{2,}:?$", c) for c in cells if c):
                continue
            rows.append(cells)
        if not rows:
            return
        headers = [_plain_md(c) for c in rows[0]]
        body_rows = [[_plain_md(c) for c in r] for r in rows[1:]]
        n_cols = max(1, len(headers))
        table = doc.add_table(rows=len(body_rows) + 1, cols=n_cols)
        table.style = "Light Grid Accent 1"
        for c, htxt in enumerate(headers[:n_cols]):
            table.rows[0].cells[c].text = htxt
        for r, row in enumerate(body_rows, start=1):
            for c in range(n_cols):
                table.rows[r].cells[c].text = row[c] if c < len(row) else ""
        count += 1

    def _emit_lines(lines: list[Any]) -> None:
        """Emit markdown-ish lines: bullets, numbered lists, tables, links."""
        nonlocal count
        i = 0
        while i < len(lines):
            item = lines[i]
            if isinstance(item, dict):
                _emit_item(item)
                i += 1
                continue
            line = str(item).strip()
            if not line:
                i += 1
                continue
            if re.match(r"^[-*_]{3,}$", line):
                i += 1
                continue
            if line.startswith("|") and line.endswith("|"):
                block: list[str] = []
                while i < len(lines) and not isinstance(lines[i], dict):
                    cand = str(lines[i]).strip()
                    if not (cand.startswith("|") and cand.endswith("|")):
                        break
                    block.append(cand)
                    i += 1
                _emit_markdown_table(block)
                continue
            if line.startswith("### "):
                doc.add_heading(_plain_md(line[4:]), level=2)
                count += 1
                i += 1
                continue
            if line.startswith("## "):
                doc.add_heading(_plain_md(line[3:]), level=2)
                count += 1
                i += 1
                continue
            if line.startswith("# "):
                doc.add_heading(_plain_md(line[2:]), level=1)
                count += 1
                i += 1
                continue
            m_bullet = re.match(r"^([-*•])\s+(.*)$", line)
            if m_bullet:
                p = doc.add_paragraph(style="List Bullet")
                _add_inline(p, m_bullet.group(2))
                count += 1
                i += 1
                continue
            m_num = re.match(r"^\d+[.)、]\s+(.*)$", line)
            if m_num:
                p = doc.add_paragraph(style="List Number")
                _add_inline(p, m_num.group(1))
                count += 1
                i += 1
                continue
            p = doc.add_paragraph()
            _add_inline(p, line)
            count += 1
            i += 1

    if sections:
        for sec in sections:
            doc.add_heading(_plain_md(sec.get("heading", "")), level=1)
            count += 1
            content = sec.get("body") or sec.get("content") or []
            if isinstance(content, str):
                _emit_lines(content.split("\n"))
            else:
                _emit_lines(list(content))
            # B2: explicit tables on the section (previously the schema had no
            # table slot, so models passed tables nowhere and docs shipped
            # with zero tables under a "表 1" caption).
            sec_tables = sec.get("tables")
            if sec_tables:
                if isinstance(sec_tables, dict):
                    sec_tables = [sec_tables]
                for tspec in sec_tables:
                    if isinstance(tspec, dict) and (tspec.get("rows") or tspec.get("headers")):
                        _emit_table(tspec)
                    elif (
                        isinstance(tspec, (list, tuple))
                        and tspec
                        and isinstance(tspec[0], (list, tuple))
                    ):
                        _emit_table({"rows": [list(r) for r in tspec]})
            sec_images = sec.get("images", sec.get("image"))
            if sec_images:
                if isinstance(sec_images, (str, dict)):
                    sec_images = [sec_images]
                for entry in sec_images:
                    _emit_image(entry)
    if body:
        _emit_lines(str(body).split("\n"))

    # Reference audit: when the document has a 参考文献/References section,
    # count numbered entries and how many carry a URL/DOI for traceability.
    reference_audit: dict[str, Any] | None = None
    reference_check: dict[str, Any] | None = None
    paragraphs = doc.paragraphs
    ref_start = None
    for idx, para in enumerate(paragraphs):
        plain = (para.text or "").strip()
        is_heading = para.style.name.startswith(("Heading", "Title")) if para.style is not None else False
        if plain.lower() in {"参考文献", "references", "参考资料"} and (is_heading or len(plain) <= 12):
            ref_start = idx + 1
    if ref_start is not None:
        ref_lines = [p.text.strip() for p in paragraphs[ref_start:] if (p.text or "").strip()]
        numbered = [ln for ln in ref_lines if re.match(r"^(\[\d+\]|\d+[.、)])", ln)]
        entries = numbered or ref_lines
        if entries:
            with_url = sum(
                1 for ln in entries
                if re.search(r"https?://|doi\.org|\bdoi\s*[:：]\s*10\.", ln, re.IGNORECASE)
            )
            reference_audit = {
                "total": len(entries),
                "with_url": with_url,
                "missing_url": len(entries) - with_url,
            }
            # B10: dedupe + Crossref/Semantic Scholar metadata verification for
            # DOI-bearing entries (bounded timeout; offline degrades cleanly).
            try:
                from entelechy.research.reference_verify import audit_references

                reference_check = await audit_references(entries, verify=True)
            except Exception:  # noqa: BLE001
                logger.debug("reference verification failed", exc_info=True)

    stem = title
    if filename and str(filename).strip():
        raw_name = Path(str(filename).strip()).name
        if raw_name.lower().endswith(".docx"):
            raw_name = raw_name[:-5]
        stem = raw_name or title
    out = get_generated_dir() / f"{_slug(stem)}.docx"
    doc.save(out)
    result: dict[str, Any] = {
        "success": True,
        "path": str(out),
        "url": _url_for(out.name),
        "markdown": f"[📄 {out.name}]({_url_for(out.name)})",
        "paragraph_count": count,
        "filename": out.name,
        "image_count": embedded_images,
        "table_count": table_counter,
    }
    warnings: list[str] = []
    if missing_images:
        result["missing_images"] = missing_images[:8]
        warnings.append(f"有 {len(missing_images)} 张图片路径未找到，未嵌入文档：{', '.join(missing_images[:4])}")
    if reference_audit is not None:
        result["reference_audit"] = reference_audit
        if reference_audit["missing_url"] > 0:
            warnings.append(
                f"参考文献共 {reference_audit['total']} 条，其中 {reference_audit['missing_url']} 条缺少 URL/DOI："
                "请只用实际检索到的来源，并为每条补上可核验链接或移除。"
            )
    if reference_check is not None:
        result["reference_check"] = reference_check
        if reference_check.get("duplicate_count"):
            warnings.append(
                f"参考文献存在 {reference_check['duplicate_count']} 条重复（已按 DOI/URL/标题识别），"
                "请合并重复条目后重新生成。"
            )
        mismatches = reference_check.get("mismatches") or []
        if mismatches:
            warnings.append(
                f"参考文献元数据核验发现 {len(mismatches)} 处不一致：{mismatches[0].get('mismatch')}；"
                "请按 Crossref/Semantic Scholar 返回的真实题录更正，不要编造作者/年份/卷期页。"
            )
    if warnings:
        result["warnings"] = warnings
    from entelechy.core.docx_render_audit import attach_docx_visual_warnings, audit_docx_visual_async

    return attach_docx_visual_warnings(result, await audit_docx_visual_async(out, render_check))


# ---------------------------------------------------------------------------
# XLSX
# ---------------------------------------------------------------------------

async def make_xlsx(
    sheets: list[dict[str, Any]] | None = None,
    headers: list[str] | None = None,
    rows: list[list[Any]] | None = None,
    filename: str = "table",
    charts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Generate a formatted Excel (.xlsx) workbook.

    Provide either ``sheets`` (list of ``{name, headers?, rows?}``) or a single
    table via ``headers`` + ``rows`` (saved to a sheet named ``Sheet1``).
    Header rows are styled with a colored fill and bold font; column widths are
    auto-sized to content.

    Each sheet (or the top-level call) may also carry:
      - ``rows`` cells starting with ``=`` (e.g. ``"=SUM(B2:B10)"`` or
        ``{"formula": "SUM(B2:B10)"}``) written as real Excel formulas;
      - ``charts``: ``[{type, title?, values, categories?, anchor?, width?, height?}]``
        where ``type`` is bar|hbar|line|pie|doughnut|area and ``values`` /
        ``categories`` accept header names, column letters or A1 ranges;
      - ``col_formats``: ``{header_or_col: number_format}`` (e.g. ``"#,##0.00"``);
      - ``cond_formats``: ``[{col|range, type: color_scale|data_bar}]``;
      - ``freeze`` (bool or cell like ``"B2"``, default on when headers exist)
        and ``filter`` (bool, default on when headers exist).

    Returns a dict with ``path``, ``url``, ``sheet_count``, ``chart_count`` and
    ``formula_count``.
    """
    try:
        import openpyxl
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError:
        return {"success": False, "error": _MISSING}

    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    chart_total = 0
    formula_total = 0
    warnings: list[str] = []

    def _cell_value(value: Any) -> Any:
        nonlocal formula_total
        if isinstance(value, dict):
            if "formula" in value:
                formula = str(value.get("formula") or "").strip().lstrip("=")
                if formula:
                    formula_total += 1
                    return "=" + formula
                return ""
            if "value" in value:
                return value.get("value")
            return str(value.get("text") or "")
        if isinstance(value, str) and len(value) > 1 and value.lstrip().startswith("="):
            formula_total += 1
            return value.strip()
        return value

    def _col_index(headers_list: list[str], ref: Any) -> int | None:
        if isinstance(ref, int):
            return ref if ref >= 1 else None
        text = str(ref or "").strip()
        if not text:
            return None
        from openpyxl.utils import column_index_from_string

        if re.fullmatch(r"[A-Za-z]{1,3}", text):
            return column_index_from_string(text.upper())
        for idx, h in enumerate(headers_list, start=1):
            if str(h).strip() == text:
                return idx
        return None

    def _range_for_token(ws, headers_list: list[str], token: Any, max_row: int, *, header_row: int):
        """Resolve a header name / column letter / A1 range to an A1 range string."""
        from openpyxl.utils.cell import range_boundaries

        text = str(token or "").strip()
        if not text:
            return None
        cleaned = text.replace("$", "")
        if re.fullmatch(r"[A-Za-z]{1,3}\d+(?::[A-Za-z]{1,3}\d+)?", cleaned):
            if ":" not in cleaned:
                cleaned = f"{cleaned}:{cleaned}"
            try:
                min_col, min_row, max_col, max_row_r = range_boundaries(cleaned)
            except Exception:  # noqa: BLE001
                return None
            return cleaned, (min_col, min_row, max_col, max_row_r)
        col = _col_index(headers_list, text)
        if col is None:
            return None
        letter = get_column_letter(col)
        top = header_row if header_row >= 1 else 2
        return f"{letter}{top}:{letter}{max_row}", (col, top, col, max_row)

    def _build_ref(ws, bounds):
        from openpyxl.chart import Reference

        min_col, min_row, max_col, max_row_r = bounds
        return Reference(ws, min_col=min_col, min_row=min_row, max_col=max_col, max_row=max_row_r)

    def _add_chart(ws, spec: dict[str, Any], headers_list: list[str], max_row: int, index: int) -> None:
        nonlocal chart_total
        from openpyxl.chart import AreaChart, BarChart, DoughnutChart, LineChart, PieChart
        from openpyxl.chart.series import SeriesLabel

        ctype = str(spec.get("type") or "bar").strip().lower()
        try:
            if ctype in {"bar", "column", "col"}:
                chart = BarChart()
                chart.type = "col"
                chart.grouping = "clustered"
            elif ctype in {"hbar", "horizontal_bar", "barh"}:
                chart = BarChart()
                chart.type = "bar"
                chart.grouping = "clustered"
            elif ctype == "line":
                chart = LineChart()
            elif ctype == "pie":
                chart = PieChart()
            elif ctype in {"doughnut", "donut"}:
                chart = DoughnutChart()
            elif ctype == "area":
                chart = AreaChart()
            else:
                chart = BarChart()
                chart.type = "col"
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"图表类型 {ctype} 创建失败：{exc}")
            return
        if spec.get("title"):
            chart.title = str(spec.get("title"))
        chart.height = float(spec.get("height") or 8.5)
        chart.width = float(spec.get("width") or 16.0)
        chart.style = 10

        header_row = 1 if headers_list else 0
        has_header = bool(headers_list)
        values_raw = spec.get("values")
        if values_raw is None:
            values_raw = spec.get("series")
        if isinstance(values_raw, (str, int)):
            values_raw = [values_raw]
        values = list(values_raw or [])
        series_added = 0
        for token in values:
            if ctype in {"pie", "doughnut", "donut"} and chart.series:
                break
            resolved = _range_for_token(ws, headers_list, token, max_row, header_row=1 if has_header else 2)
            if resolved is None:
                warnings.append(f"图表 {spec.get('title') or ctype} 无法解析数据列：{token}")
                continue
            rng_text, bounds = resolved
            # If the caller named a header, include the header row as the title.
            title = None
            col = _col_index(headers_list, token)
            if col is not None and has_header and col - 1 < len(headers_list):
                title = str(headers_list[col - 1])
            data_bounds = bounds
            titles_from_data = False
            if col is not None:
                # Header named a column: the range starts at the header row
                # (or row 2 when there is no header) — openpyxl consumes the
                # first row as the series title when titles_from_data=True.
                titles_from_data = has_header
            elif has_header and bounds[1] == 1:
                titles_from_data = True
            try:
                data_ref = _build_ref(ws, data_bounds)
                before = len(chart.series)
                chart.add_data(data_ref, from_rows=False, titles_from_data=titles_from_data)
                if title and len(chart.series) > before:
                    chart.series[-1].tx = SeriesLabel(v=title)
                series_added = len(chart.series)
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"图表数据引用失败（{rng_text}）：{exc}")
                continue
        if series_added == 0:
            return
        cats = spec.get("categories")
        if cats:
            resolved = _range_for_token(ws, headers_list, cats, max_row, header_row=1 if has_header else 2)
            if resolved is not None:
                _text, bounds = resolved
                col = _col_index(headers_list, cats)
                if col is not None and has_header:
                    bounds = (bounds[0], 2, bounds[2], bounds[3])
                try:
                    chart.set_categories(_build_ref(ws, bounds))
                except Exception as exc:  # noqa: BLE001
                    warnings.append(f"图表分类轴引用失败（{cats}）：{exc}")
        if ctype in {"pie", "doughnut", "donut"}:
            chart.dataLabels = openpyxl.chart.label.DataLabelList()
            chart.dataLabels.showPercent = True
        anchor = spec.get("anchor")
        if not anchor:
            anchor_col = get_column_letter(max(ws.max_column + 2, 2))
            anchor = f"{anchor_col}{2 + index * 18}"
        try:
            ws.add_chart(chart, str(anchor))
            chart_total += 1
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"图表插入失败：{exc}")

    def _apply_cond(ws, spec: dict[str, Any], headers_list: list[str], max_row: int) -> None:
        from openpyxl.formatting.rule import ColorScaleRule, DataBarRule

        rng = spec.get("range")
        if not rng:
            col = _col_index(headers_list, spec.get("col") or spec.get("column") or spec.get("header"))
            if col is not None:
                letter = get_column_letter(col)
                top = 2 if headers_list else 1
                rng = f"{letter}{top}:{letter}{max_row}"
        if not rng:
            return
        kind = str(spec.get("type") or "color_scale").strip().lower()
        if kind in {"color_scale", "colorscale"}:
            ws.conditional_formatting.add(
                str(rng),
                ColorScaleRule(
                    start_type="min",
                    start_color=str(spec.get("min_color") or "F8696B"),
                    mid_type="percentile",
                    mid_value=50,
                    mid_color=str(spec.get("mid_color") or "FFEB84"),
                    end_type="max",
                    end_color=str(spec.get("max_color") or "63BE7B"),
                ),
            )
        elif kind in {"data_bar", "databar"}:
            ws.conditional_formatting.add(
                str(rng),
                DataBarRule(
                    start_type="num",
                    start_value=0,
                    end_type="max",
                    color=str(spec.get("color") or "638EC6"),
                ),
            )

    def _add(name: str, hdrs: list[str] | None, data: list[list[Any]], options: dict[str, Any] | None = None) -> None:
        options = options or {}
        ws = wb.create_sheet(title=(name or "Sheet")[:31])
        headers_list = [str(h) for h in (hdrs or [])]
        if headers_list:
            ws.append(headers_list)
            fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
            for cell in ws[1]:
                cell.font = Font(bold=True, color="FFFFFF", size=11)
                cell.fill = fill
                cell.alignment = Alignment(horizontal="center", vertical="center")
        for row in data or []:
            vals = list(row) if isinstance(row, (list, tuple)) else [row]
            ws.append([_cell_value(v) for v in vals])
        max_row = max(ws.max_row, 1)
        header_row = 1 if headers_list else 0
        # Number formats per column (key: header name or column letter).
        col_formats = options.get("col_formats") or options.get("number_formats")
        if isinstance(col_formats, dict):
            for key, fmt in col_formats.items():
                col = _col_index(headers_list, key)
                if col is None:
                    continue
                for r in range(header_row + 1, max_row + 1):
                    ws.cell(row=r, column=col).number_format = str(fmt)
        # Auto width (skip formula cells: width from result would be misleading).
        for col in ws.iter_cols(min_row=1, max_row=max_row):
            max_len = 4
            for cell in col:
                value = cell.value
                if value is None:
                    continue
                text = str(value)
                if text.startswith("="):
                    text = "0000000"
                max_len = max(max_len, len(text))
            if col:
                ws.column_dimensions[col[0].column_letter].width = min(max(max_len * 1.6, 8), 46)
        freeze = options.get("freeze", True if headers_list else False)
        if freeze is True and headers_list:
            ws.freeze_panes = "A2"
        elif isinstance(freeze, str) and freeze.strip():
            ws.freeze_panes = freeze.strip()
        filt = options.get("filter", True if headers_list else False)
        if filt and headers_list:
            last_col = get_column_letter(max(ws.max_column, 1))
            ws.auto_filter.ref = f"A{header_row}:{last_col}{max_row}"
        for cspec in options.get("cond_formats") or options.get("conditional_formats") or []:
            if isinstance(cspec, dict):
                try:
                    _apply_cond(ws, cspec, headers_list, max_row)
                except Exception as exc:  # noqa: BLE001
                    warnings.append(f"条件格式应用失败：{exc}")
        for idx, cspec in enumerate(options.get("charts") or []):
            if isinstance(cspec, dict):
                _add_chart(ws, cspec, headers_list, max_row, idx)

    if sheets:
        for sh in sheets:
            if not isinstance(sh, dict):
                continue
            _add(sh.get("name", "Sheet"), sh.get("headers"), sh.get("rows"), sh)
    elif headers is not None or rows is not None:
        _add("Sheet1", headers, rows, {"charts": charts} if charts else None)
    else:
        return {"success": False, "error": "需要 sheets 或 headers+rows"}

    if not wb.sheetnames:
        return {"success": False, "error": "未写入任何工作表"}

    out = get_generated_dir() / f"{_slug(filename)}.xlsx"
    wb.save(out)
    result: dict[str, Any] = {
        "success": True,
        "path": str(out),
        "url": _url_for(out.name),
        "markdown": f"[📈 {out.name}]({_url_for(out.name)})",
        "sheet_count": len(wb.sheetnames),
        "chart_count": chart_total,
        "formula_count": formula_total,
        "filename": out.name,
    }
    if warnings:
        result["warnings"] = warnings
    return result


# ---------------------------------------------------------------------------
# HTML
# ---------------------------------------------------------------------------

async def make_html(
    title: str,
    body: str,
    css: str | None = None,
    filename: str | None = None,
) -> dict[str, Any]:
    """Generate a standalone HTML webpage with embedded CSS.

    Args:
        title: Page title.
        body: HTML body content (can include tags like <h1>, <p>, <table>).
        css: Optional CSS string. If omitted, a clean professional theme is used.
        filename: Optional output filename.

    Returns a dict with ``path``, ``url``, ``filename``.
    """
    default_css = """
    :root { --accent: #2563eb; --accent-soft: #eff6ff; --text: #1f2937; --muted: #6b7280; --border: #e5e7eb; }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body { font-family: -apple-system, BlinkMacSystemFont, 'PingFang SC', 'Segoe UI', Roboto, sans-serif;
           line-height: 1.75; color: var(--text); max-width: 920px; margin: 0 auto; padding: 48px 24px 80px; background: #fff; }
    h1 { font-size: 2.4rem; font-weight: 700; margin-bottom: 0.6rem; color: #111827; letter-spacing: -0.01em; }
    h2 { font-size: 1.6rem; font-weight: 650; margin: 2.2rem 0 0.9rem; color: #111827; padding-left: 12px;
         border-left: 4px solid var(--accent); }
    h3 { font-size: 1.2rem; font-weight: 600; margin: 1.6rem 0 0.6rem; color: #1f2937; }
    p { margin-bottom: 1rem; font-size: 1.05rem; color: #374151; }
    a { color: var(--accent); text-decoration: none; }
    a:hover { text-decoration: underline; }
    table { width: 100%; border-collapse: collapse; margin: 1.4rem 0; font-size: 0.95rem; }
    th, td { padding: 11px 14px; text-align: left; border-bottom: 1px solid var(--border); }
    th { background: var(--accent-soft); font-weight: 600; color: #111827; }
    tr:hover td { background: #f9fafb; }
    img { max-width: 100%; height: auto; border-radius: 10px; margin: 1rem 0; }
    blockquote { border-left: 4px solid var(--accent); margin: 1.4rem 0; padding: 0.8rem 1.2rem;
                 background: var(--accent-soft); border-radius: 0 10px 10px 0; color: #374151; }
    code { background: #f3f4f6; padding: 2px 6px; border-radius: 5px; font-size: 0.9em; }
    pre { background: #111827; color: #f3f4f6; padding: 16px 20px; border-radius: 10px; overflow-x: auto; margin: 1.2rem 0; }
    pre code { background: none; padding: 0; color: inherit; }
    ul, ol { margin: 0.8rem 0 1rem 1.5rem; }
    li { margin-bottom: 0.4rem; }
    .meta { color: var(--muted); font-size: 0.9rem; margin-bottom: 2rem; border-bottom: 1px solid var(--border); padding-bottom: 1.2rem; }
    """
    full_css = css or default_css
    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{title}</title>
    <style>{full_css}</style>
</head>
<body>
{body}
</body>
</html>"""

    out_name = f"{_slug(filename or title)}.html"
    out = get_generated_dir() / out_name
    out.write_text(html, encoding="utf-8")
    from entelechy.core.web_verify import verify_html_text

    web_check = verify_html_text(html, filename=out_name)
    result = {
        "success": True,
        "path": str(out),
        "url": _url_for(out_name),
        "markdown": f"[🌐 {out_name}]({_url_for(out_name)})",
        "filename": out_name,
        "web_verification": web_check,
    }
    if web_check.get("ok") is False:
        result["warning"] = web_check.get("hint") or "页面内联 JavaScript 语法校验未通过，请修复后重新生成。"
    return result


# ---------------------------------------------------------------------------
# Python data analysis
# ---------------------------------------------------------------------------

_ANALYSIS_FILE_ICONS = {
    ".png": "📊",
    ".jpg": "🖼️",
    ".jpeg": "🖼️",
    ".csv": "📈",
    ".json": "🧾",
    ".xlsx": "📗",
    ".md": "📝",
    ".html": "🌐",
}

# Bootstrap injected before user analysis code:
#  - Agg backend + Chinese font fallbacks so labels render instead of tofu
#  - track savefig() calls; auto-save any open figure (at plt.show() or exit)
#    so charts produced without an explicit savefig() still become deliverables
_ANALYSIS_BOOTSTRAP = r'''
import atexit, os, sys
os.chdir(__GEN_DIR__)
WORKSPACE = __WORKSPACE__
os.environ["ENTELECHY_WORKSPACE"] = WORKSPACE
os.environ.setdefault("MPLBACKEND", "Agg")
try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager as _fm
    for _p in (
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/System/Library/Fonts/Supplemental/Songti.ttc",
        "/Library/Fonts/Arial Unicode.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "C:/Windows/Fonts/msyh.ttc",
    ):
        try:
            if os.path.exists(_p):
                _fm.fontManager.addfont(_p)
        except Exception:
            pass
    plt.rcParams["font.sans-serif"] = [
        "PingFang SC", "STHeiti", "Heiti TC", "Songti SC", "Arial Unicode MS",
        "SimHei", "Microsoft YaHei", "Noto Sans CJK SC", "WenQuanYi Zen Hei", "DejaVu Sans",
    ]
    plt.rcParams["axes.unicode_minus"] = False
    _saved_figs = set()
    _orig_savefig = matplotlib.figure.Figure.savefig
    def _tracked_savefig(self, *a, **k):
        try:
            _saved_figs.add(id(self))
        except Exception:
            pass
        return _orig_savefig(self, *a, **k)
    matplotlib.figure.Figure.savefig = _tracked_savefig
    _fig_counter = [0]
    def _autosave_open_figs():
        try:
            for _num in list(plt.get_fignums()):
                _fig = plt.figure(_num)
                if id(_fig) in _saved_figs:
                    continue
                _fig_counter[0] += 1
                try:
                    _fig.savefig(f"__BASE___fig{_fig_counter[0]}.png", bbox_inches="tight")
                    _saved_figs.add(id(_fig))
                except Exception:
                    pass
        except Exception:
            pass
    atexit.register(_autosave_open_figs)
    def _show(*a, **k):
        _autosave_open_figs()
        for _num in list(plt.get_fignums()):
            try:
                plt.close(plt.figure(_num))
            except Exception:
                pass
        _saved_figs.clear()
    plt.show = _show
except Exception:
    pass
try:
    import pandas as pd
    import numpy as np
except Exception:
    pass
'''


def _analysis_env(gen_dir: Path, workspace: str | None = None) -> dict[str, str]:
    """Build a small, secret-free env for the sandboxed analysis process."""
    import os

    env: dict[str, str] = {
        "PATH": os.environ.get(
            "PATH", "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        ),
        "HOME": str(gen_dir),
        "LANG": os.environ.get("LANG", "en_US.UTF-8"),
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUNBUFFERED": "1",
        "MPLBACKEND": "Agg",
        "MPLCONFIGDIR": str(Path(gen_dir) / ".mplconfig"),
    }
    try:
        Path(env["MPLCONFIGDIR"]).mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    if workspace:
        env["ENTELECHY_WORKSPACE"] = str(workspace)
    return env


# ---------------------------------------------------------------------------
# B4: persistent analysis kernel (state across turns) + pre-execution checks
# ---------------------------------------------------------------------------

_KERNEL_NAME_RE = re.compile(r"[^A-Za-z0-9_.-]+")

_KERNEL_PRELUDE = r'''
# ---- B4 kernel state restore ----
import os as _ec_os, pickle as _ec_pickle
_EC_STATE_FILE = __STATE_FILE__
_EC_RESTORED = 0
try:
    if _ec_os.path.exists(_EC_STATE_FILE):
        with open(_EC_STATE_FILE, "rb") as _ec_f:
            _ec_loaded = _ec_pickle.load(_ec_f)
        if isinstance(_ec_loaded, dict):
            for _ec_k, _ec_v in _ec_loaded.items():
                if not _ec_k.startswith("_") and _ec_k not in ("WORKSPACE",):
                    globals()[_ec_k] = _ec_v
                    _EC_RESTORED += 1
except Exception as _ec_exc:
    print("[kernel] restore failed:", _ec_exc)
# ---- user analysis code ----
'''

_KERNEL_EPILOGUE = r'''
# ---- B4 kernel state save ----
try:
    _EC_SKIP_MODULE_TYPES = {"module", "function", "builtin_function_or_method", "type"}
    _EC_STATE = {
        _ec_k: _ec_v for _ec_k, _ec_v in list(globals().items())
        if not _ec_k.startswith("_")
        and _ec_k not in ("WORKSPACE", "atexit", "os", "sys")
        and type(_ec_v).__name__ not in _EC_SKIP_MODULE_TYPES
    }
    _ec_keep = {}
    for _ec_k, _ec_v in _EC_STATE.items():
        try:
            _ec_pickle.dumps(_ec_v)
            _ec_keep[_ec_k] = _ec_v
        except Exception:
            continue
    with open(_EC_STATE_FILE + ".tmp", "wb") as _ec_f:
        _ec_pickle.dump(_ec_keep, _ec_f)
    _ec_os.replace(_EC_STATE_FILE + ".tmp", _EC_STATE_FILE)
except Exception as _ec_exc:
    print("[kernel] save failed:", _ec_exc)
'''


def _kernel_state_path(session_key: str | None) -> Path | None:
    if not session_key:
        return None
    key = str(session_key).strip()
    if not key:
        return None
    safe = _KERNEL_NAME_RE.sub("_", key)[:80]
    if not safe:
        return None
    kernel_dir = get_generated_dir() / ".kernels"
    try:
        kernel_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    return kernel_dir / f"{safe}.pkl"


def reset_kernel_state(session_key: str | None) -> dict[str, Any]:
    """C8: clear the persisted analysis kernel state for one session."""
    state_file = _kernel_state_path(session_key)
    if state_file is None:
        return {"success": False, "error": "缺少有效的 session 标识", "cleared": False}
    existed = state_file.exists()
    for path in (state_file, Path(str(state_file) + ".tmp")):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
    return {
        "success": True,
        "session": str(session_key),
        "cleared": existed,
        "state_file": str(state_file),
    }


def prepare_analysis_code(code: str) -> tuple[str, list[str], dict[str, Any] | None]:
    """Clean and syntax-check analysis code BEFORE spawning a Python process.

    Applies safe auto-fixes (markdown code fences, REPL prompts, smart quotes)
    and returns ``(clean_code, fixes_applied, syntax_error)``.  ``syntax_error``
    is None when the code compiles.
    """
    original = str(code or "")
    candidates: list[tuple[str, str]] = [("", original)]

    stripped = original.strip()
    fence = re.match(r"^```(?:python|py|python3)?\s*\n(.*?)\n?```\s*$", stripped, re.S | re.I)
    if fence:
        candidates.append(("removed_code_fence", fence.group(1)))
    elif stripped.startswith("```"):
        lines = stripped.splitlines()
        if len(lines) > 1:
            end = len(lines) - 1 if lines[-1].strip() == "```" else len(lines)
            candidates.append(("removed_code_fence", "\n".join(lines[1:end])))

    repl_fixed = "\n".join(
        re.sub(r"^\s*(?:>>>|\.\.\.)\s?", "", line) for line in stripped.splitlines()
    )
    if repl_fixed != stripped:
        candidates.append(("removed_repl_prompts", repl_fixed))
    if "“" in stripped or "”" in stripped or "‘" in stripped or "’" in stripped:
        candidates.append((
            "normalized_smart_quotes",
            stripped.replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'"),
        ))

    first_error: dict[str, Any] | None = None
    for label, candidate in candidates:
        try:
            compile(candidate, "<analysis>", "exec")
        except SyntaxError as exc:
            if first_error is None:
                first_error = {
                    "line": exc.lineno,
                    "offset": exc.offset,
                    "msg": str(exc.msg or exc),
                }
            continue
        fixes = [label] if label else []
        return candidate, fixes, None
    return original, [], first_error


async def run_python_analysis(
    code: str,
    filename: str = "analysis",
    description: str = "",
    input_data: str | None = None,
    timeout: float = 120.0,
    context: dict[str, Any] | None = None,
    session: str | None = None,
) -> dict[str, Any]:
    """Run Python data analysis code and return results + any generated plots/files.

    Uses the resolved scientific Python interpreter (never the frozen sidecar
    binary), with pandas/numpy/scipy/statsmodels/sklearn/matplotlib available.
    Matplotlib is pre-configured for Chinese labels and any open figure is
    auto-saved at exit or ``plt.show()`` (already-saved figures are not
    duplicated). Only files created/updated by this run are returned, so
    stale outputs from previous analyses never leak into the result. If
    ``input_data`` is provided (CSV text or a file path), it is written to
    ``input_data.csv`` in the generated directory before the code runs.

    B4 (stateful science kernel): ``df``/variables assigned in one call are
    pickled into a per-session kernel file and restored in later calls of the
    same session, so multi-turn analyses keep their DataFrames. Code is
    syntax-checked (with safe auto-fixes for code fences / REPL prompts /
    smart quotes) before any interpreter is spawned; ``WORKSPACE`` is exposed
    as a variable and in ``ENTELECHY_WORKSPACE``.

    Args:
        code: Python code to execute.
        filename: Base name for auto-saved figures/outputs.
        description: Optional description of the analysis.
        input_data: Optional CSV text or file path made available as
            ``input_data.csv``.
        timeout: Execution timeout in seconds (default 120, clamped 5..600).
        context: Execution context (workspace / session_id / run_id).
        session: Explicit kernel session key (defaults to context session_id
            or run_id).

    Returns a dict with ``stdout``, ``files``, ``file_markdown``, ``success``.
    """
    import asyncio
    import os
    import shutil
    import signal
    import time

    gen_dir = get_generated_dir()
    gen_dir.mkdir(parents=True, exist_ok=True)
    (gen_dir / ".mplconfig").mkdir(parents=True, exist_ok=True)

    # B4 pre-flight: syntax check + safe auto-fix before spawning anything.
    code, code_fixes, syntax_error = prepare_analysis_code(code)
    if syntax_error is not None:
        detail = (
            f"语法错误（未执行）: line {syntax_error.get('line')}: "
            f"{syntax_error.get('msg')}"
        )
        return {
            "success": False,
            "error": detail,
            "stdout": "",
            "stderr": detail,
            "syntax_error": syntax_error,
            "code_fixes": code_fixes,
            "files": [],
            "file_markdown": "",
        }

    session_key = session or str(
        (context or {}).get("session_id") or (context or {}).get("run_id") or ""
    )
    state_file = _kernel_state_path(session_key)
    workspace_raw = str((context or {}).get("workspace") or "").strip()
    workspace_path = str(gen_dir)
    if workspace_raw:
        try:
            workspace_path = str(Path(workspace_raw).expanduser().resolve())
        except OSError:
            workspace_path = workspace_raw

    # Resolve a real interpreter (frozen sys.executable is the backend binary).
    python_cmd = None
    try:
        from entelechy.tools.code_execute import _resolve_python_cmd

        python_cmd = _resolve_python_cmd()
    except Exception:
        python_cmd = None
    if not python_cmd:
        try:
            from entelechy.core.python_env import detect_science_python

            python_cmd = detect_science_python()
        except Exception:
            python_cmd = None
    if not python_cmd:
        return {
            "success": False,
            "error": "未找到可用的 Python 解释器：请安装 python3 或在 /python/install-science 安装托管科学环境。",
            "stdout": "",
            "stderr": "No Python interpreter available",
            "files": [],
            "file_markdown": "",
        }

    # Materialize input data if provided. Existing .xlsx/.xls paths keep their
    # extension so the analysis code can use pd.read_excel("input_data.xlsx").
    input_file = ""
    if input_data:
        # B6: path semantics — a relative path is resolved against the
        # workspace (like file_read/file_write) and then the generated dir,
        # not against the sidecar process cwd.
        allowed_roots = [
            Path(workspace_path).expanduser().resolve(),
            Path(gen_dir).expanduser().resolve(),
        ]
        cand = Path(str(input_data)).expanduser()
        if not cand.is_file() and not cand.is_absolute():
            for root in allowed_roots:
                try:
                    probe = root / cand
                    if probe.is_file():
                        cand = probe
                        break
                except OSError:
                    continue
        if cand.is_file():
            try:
                cand = cand.resolve()
            except OSError as exc:
                return {
                    "success": False,
                    "error": f"input_data 路径无效：{exc}",
                    "stdout": "",
                    "stderr": "",
                    "files": [],
                    "file_markdown": "",
                }
            if not any(
                cand == root or root in cand.parents for root in allowed_roots
            ):
                return {
                    "success": False,
                    "error": "input_data 文件必须位于当前工作区或生成目录内",
                    "stdout": "",
                    "stderr": "",
                    "files": [],
                    "file_markdown": "",
                }
            src_ext = cand.suffix.lower()
            if src_ext in (".xlsx", ".xls"):
                target_name = f"input_data{src_ext}"
            else:
                target_name = "input_data.csv"
            data_path = gen_dir / target_name
            shutil.copy(str(cand), data_path)
            input_file = target_name
        else:
            data_path = gen_dir / "input_data.csv"
            data_path.write_text(input_data, encoding="utf-8")
            input_file = "input_data.csv"

    base = _slug(filename or "analysis")
    bootstrap = (
        _ANALYSIS_BOOTSTRAP
        .replace("__GEN_DIR__", repr(str(gen_dir)))
        .replace("__BASE__", base)
        .replace("__WORKSPACE__", repr(workspace_path))
    )
    wrapper = bootstrap
    if state_file is not None:
        state_repr = repr(str(state_file))
        wrapper += _KERNEL_PRELUDE.replace("__STATE_FILE__", state_repr)
        # C8: 用户代码放在 try/finally 中执行——即使中途报错也保存内核状态，
        # 下一次调用仍能复用已创建的变量/DataFrame（断点式分析）。
        epilogue_indented = "\n".join(
            ("    " + line) if line.strip() else line
            for line in _KERNEL_EPILOGUE.splitlines()
        )
        wrapper += (
            "\n# ---- user analysis code (state persisted even on error) ----\n"
            f"_EC_USER_CODE = {code!r}\n"
            "try:\n"
            "    exec(compile(_EC_USER_CODE, '<analysis>', 'exec'), globals())\n"
            "finally:\n"
            f"{epilogue_indented}\n"
        )
    else:
        wrapper += "\n# ---- user analysis code ----\n" + code + "\n"
    code_file = gen_dir / f"._{base}_{os.getpid()}.py"
    code_file.write_text(wrapper, encoding="utf-8")

    # Snapshot generated files before the run so stale artifacts are excluded.
    before: dict[str, int] = {}
    for p in gen_dir.iterdir():
        try:
            if p.is_file():
                before[p.name] = p.stat().st_mtime_ns
        except OSError:
            continue

    timeout_sec = max(5.0, min(float(timeout or 120.0), 600.0))
    started = time.monotonic()
    timed_out = False
    exit_code = -1
    stdout_bytes, stderr_bytes = b"", b""
    sandbox_info: dict[str, Any] = {}
    try:
        from entelechy.core.sandbox import (
            NetworkPolicy, Sandbox, SandboxConfig, SandboxLevel,
        )

        # Data analysis is a process tool: it must run inside the same OS
        # sandbox as shell/code_execute.  Use the confining backend directly
        # (no Docker fallback / no silent restricted-subprocess fallback) and
        # fail closed unless the backend promises full file-effect isolation.
        sandbox = Sandbox(SandboxConfig(
            level=SandboxLevel.SUBPROCESS,
            auto_detect=False,
            network=NetworkPolicy.DENY_ALL,
            timeout=int(timeout_sec),
            # Generated outputs live under ~/.config/entelechy/generated;
            # Seatbelt denies ~/.config by default, so explicitly allow this
            # app-owned workspace for reads (writes are covered by workspace).
            extra_read_paths=[str(gen_dir)],
        ))
        isolation = sandbox.isolation_report(workspace=str(gen_dir))
        if isolation.get("integrity") != "full":
            return {
                "success": False,
                "error": "沙箱不可用：run_python_analysis 需要完整 OS 隔离（Seatbelt/bwrap）",
                "stdout": "",
                "stderr": "sandbox unavailable",
                "files": [],
                "file_markdown": "",
                "sandbox": isolation,
                "isolation_integrity": isolation.get("integrity", "none"),
            }
        sandbox_result = await sandbox.execute(
            f"{shlex.quote(python_cmd)} {shlex.quote(str(code_file))}",
            cwd=str(gen_dir),
            env=_analysis_env(gen_dir, workspace_path),
            timeout=timeout_sec,
        )
        stdout_bytes = (sandbox_result.stdout or "").encode("utf-8")
        stderr_bytes = (sandbox_result.stderr or "").encode("utf-8")
        exit_code = sandbox_result.exit_code
        timed_out = sandbox_result.timed_out
        sandbox_info = dict(sandbox_result.isolation or {})
    except Exception as exc:
        logger.exception("run_python_analysis failed to launch")
        try:
            code_file.unlink(missing_ok=True)
        except Exception:
            pass
        return {
            "success": False,
            "error": str(exc),
            "stdout": "",
            "stderr": str(exc),
            "files": [],
            "file_markdown": "",
        }
    finally:
        try:
            code_file.unlink(missing_ok=True)
        except Exception:
            pass

    # Collect only files created or updated during this run.
    generated_files: list[dict[str, str]] = []
    try:
        for p in sorted(gen_dir.iterdir(), key=lambda x: x.name):
            if not p.is_file() or p.name.startswith(".") or p.name.startswith("input_data."):
                continue
            icon = _ANALYSIS_FILE_ICONS.get(p.suffix.lower())
            if not icon:
                continue
            try:
                mtime = p.stat().st_mtime_ns
            except OSError:
                continue
            if before.get(p.name) == mtime:
                continue
            generated_files.append({
                "name": p.name,
                "url": _url_for(p.name),
                "markdown": f"[{icon} {p.name}]({_url_for(p.name)})",
            })
    except Exception as exc:
        logger.debug("output collection failed: %s", exc)

    stdout_text = (stdout_bytes or b"").decode("utf-8", errors="replace")
    stderr_text = (stderr_bytes or b"").decode("utf-8", errors="replace")
    if timed_out:
        stderr_text = (stderr_text + f"\n分析超时（{timeout_sec:.0f}s），已终止进程。").strip()
    from entelechy.tools.context_compress import compress_for_llm

    result: dict[str, Any] = {
        "success": (not timed_out) and exit_code == 0,
        "stdout": compress_for_llm(stdout_text, kind="code", max_chars=6000),
        "stderr": compress_for_llm(stderr_text, kind="code", max_chars=2000) if (timed_out or exit_code != 0) else "",
        "files": generated_files,
        "file_markdown": "\n".join(f["markdown"] for f in generated_files),
        "description": description,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "duration": round(time.monotonic() - started, 2),
        "input_file": input_file,
        "kernel": {
            "enabled": state_file is not None,
            "session": (session_key or None),
            "state_saved": bool(state_file and state_file.is_file()),
        },
        "sandbox": sandbox_info,
        "isolation_integrity": sandbox_info.get("integrity", "unknown"),
    }
    if code_fixes:
        result["code_fixes"] = code_fixes
    if timed_out:
        result["error"] = f"分析超时（{timeout_sec:.0f}s）"
    return result


async def run_stata_analysis(
    do_file: str,
    data_file: str = "",
    filename: str = "stata_analysis",
) -> dict[str, Any]:
    """Run Stata .do file for data analysis.

    Requires Stata to be installed and accessible via command line.

    Args:
        do_file: Stata .do file content.
        data_file: Optional path to Stata data file (.dta).
        filename: Base name for output files.

    Returns a dict with ``stdout``, ``files``, ``success``.
    """
    import asyncio

    gen_dir = get_generated_dir()
    gen_dir.mkdir(parents=True, exist_ok=True)

    do_path = gen_dir / f"{_slug(filename)}.do"
    do_path.write_text(do_file, encoding="utf-8")

    # Try to find Stata executable
    stata_candidates = ["stata-mp", "stata-se", "stata", "/usr/local/stata/stata"]
    stata_exe = None
    for candidate in stata_candidates:
        try:
            proc = await asyncio.create_subprocess_exec(
                "which", candidate,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await proc.communicate()
            if proc.returncode == 0 and stdout.strip():
                stata_exe = stdout.decode().strip()
                break
        except Exception:
            continue

    if not stata_exe:
        return {
            "success": False,
            "error": "未找到 Stata 可执行文件。请确保 Stata 已安装并在 PATH 中。",
            "stdout": "",
            "files": [],
        }

    try:
        proc = await asyncio.create_subprocess_exec(
            stata_exe, "-b", "do", str(do_path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(gen_dir),
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=120)

        generated_files = []
        for f in gen_dir.glob("*.png"):
            generated_files.append({
                "name": f.name,
                "url": _url_for(f.name),
                "markdown": f"[📊 {f.name}]({_url_for(f.name)})",
            })
        for f in gen_dir.glob("*.csv"):
            if f.name == "input_data.csv":
                continue
            generated_files.append({
                "name": f.name,
                "url": _url_for(f.name),
                "markdown": f"[📈 {f.name}]({_url_for(f.name)})",
            })

        return {
            "success": proc.returncode == 0,
            "stdout": stdout.decode("utf-8", errors="replace")[:6000],
            "stderr": stderr.decode("utf-8", errors="replace")[:2000] if proc.returncode != 0 else "",
            "files": generated_files,
            "file_markdown": "\n".join(f["markdown"] for f in generated_files),
        }
    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "stdout": "",
            "files": [],
        }
