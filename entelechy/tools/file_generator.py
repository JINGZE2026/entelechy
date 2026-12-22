"""Phase3: File Generator - PPT/PDF/Chart/Markdown generation with template support."""

from __future__ import annotations

import io
import json
import logging
import os
import tempfile
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class OutputFormat(str, Enum):
    PPTX = "pptx"
    PDF = "pdf"
    PNG = "png"
    SVG = "svg"
    HTML = "html"
    MARKDOWN = "md"
    CSV = "csv"
    XLSX = "xlsx"


class ChartType(str, Enum):
    BAR = "bar"
    LINE = "line"
    PIE = "pie"
    SCATTER = "scatter"
    AREA = "area"
    HISTOGRAM = "histogram"
    HEATMAP = "heatmap"
    RADAR = "radar"
    TREEMAP = "treemap"
    BOX = "box"


# ── Data classes ──────────────────────────────────────────────

@dataclass
class SlideContent:
    title: str
    body: str = ""
    bullets: list[str] = field(default_factory=list)
    image_path: str | None = None
    chart_config: dict | None = None
    layout: str = "title_and_body"  # title_only, title_and_body, two_column, blank
    notes: str = ""


@dataclass
class PPTSpec:
    title: str
    author: str = "Entelechy"
    slides: list[SlideContent] = field(default_factory=list)
    template: str = "default"  # default, academic, business, dark
    aspect_ratio: str = "16:9"


@dataclass
class ChartSpec:
    chart_type: ChartType
    data: dict  # {"x": [...], "y": [...]} or {"labels": [...], "values": [...]}
    title: str = ""
    x_label: str = ""
    y_label: str = ""
    legend: bool = True
    colors: list[str] = field(default_factory=list)
    style: str = "default"  # default, academic, minimal, dark
    width: int = 800
    height: int = 600
    format: OutputFormat = OutputFormat.PNG


@dataclass
class PDFSpec:
    title: str
    content: str  # Markdown or plain text
    author: str = "Entelechy"
    template: str = "default"
    toc: bool = True
    page_size: str = "A4"
    margin_mm: float = 25.0


@dataclass
class GeneratedFile:
    path: str
    format: OutputFormat
    name: str
    size_bytes: int
    metadata: dict = field(default_factory=dict)


# ── File Generator ────────────────────────────────────────────

class FileGenerator:
    """Multi-format file generator with template and chart support.

    Gracefully degrades: if python-pptx / reportlab / matplotlib are missing,
    the corresponding methods return a helpful error instead of crashing.
    """

    def __init__(self, output_dir: str | None = None):
        self.output_dir = output_dir or tempfile.mkdtemp(prefix="entelechy_gen_")
        os.makedirs(self.output_dir, exist_ok=True)

        # Lazy-loaded libraries
        self._pptx = None
        self._reportlab = None
        self._matplotlib = None
        self._plotly = None

        # Capability flags
        self._has_pptx = self._check_module("pptx")
        self._has_reportlab = self._check_module("reportlab")
        self._has_matplotlib = self._check_module("matplotlib")
        self._has_plotly = self._check_module("plotly")

        logger.info(
            "FileGenerator init: pptx=%s reportlab=%s matplotlib=%s plotly=%s",
            self._has_pptx, self._has_reportlab, self._has_matplotlib, self._has_plotly,
        )

    @staticmethod
    def _check_module(name: str) -> bool:
        try:
            __import__(name)
            return True
        except ImportError:
            return False

    @property
    def capabilities(self) -> dict[str, bool]:
        return {
            "pptx": self._has_pptx,
            "pdf": self._has_reportlab,
            "charts_matplotlib": self._has_matplotlib,
            "charts_plotly": self._has_plotly,
        }

    # ── PPT generation ────────────────────────────────────────

    def generate_ppt(self, spec: PPTSpec) -> GeneratedFile:
        if not self._has_pptx:
            return self._fallback_markdown_ppt(spec)

        from pptx import Presentation
        from pptx.util import Inches, Pt, Emu

        prs = Presentation()
        # Set slide dimensions for 16:9
        if spec.aspect_ratio == "16:9":
            prs.slide_width = Emu(12192000)
            prs.slide_height = Emu(6858000)

        slide_layouts = prs.slide_layouts

        for slide_content in spec.slides:
            # Choose layout
            layout_idx = 0  # title slide
            if slide_content.layout == "title_and_body":
                layout_idx = 1 if len(slide_layouts) > 1 else 0
            elif slide_content.layout == "blank":
                layout_idx = min(6, len(slide_layouts) - 1)
            elif slide_content.layout == "title_only":
                layout_idx = min(5, len(slide_layouts) - 1)

            layout = slide_layouts[layout_idx]
            slide = prs.slides.add_slide(layout)

            # Title
            if layout.placeholders and slide_content.title:
                title_ph = layout.placeholders[0]
                slide.shapes.title.text = slide_content.title

            # Body / bullets
            if slide_content.body or slide_content.bullets:
                body_ph_idx = 1
                if len(layout.placeholders) > body_ph_idx:
                    body_ph = layout.placeholders[body_ph_idx]
                    if slide_content.bullets:
                        body_ph.text = "\n".join(f"- {b}" for b in slide_content.bullets)
                    else:
                        body_ph.text = slide_content.body

            # Notes
            if slide_content.notes:
                slide.notes_slide.notes_text_frame.text = slide_content.notes

        filename = f"{spec.title.replace(' ', '_')}.pptx"
        filepath = os.path.join(self.output_dir, filename)
        prs.save(filepath)

        return GeneratedFile(
            path=filepath,
            format=OutputFormat.PPTX,
            name=filename,
            size_bytes=os.path.getsize(filepath),
            metadata={"slides": len(spec.slides), "template": spec.template},
        )

    def _fallback_markdown_ppt(self, spec: PPTSpec) -> GeneratedFile:
        """Fallback: generate markdown when python-pptx is unavailable."""
        lines = [f"# {spec.title}", f"*Author: {spec.author}*", ""]
        for i, slide in enumerate(spec.slides, 1):
            lines.append(f"## Slide {i}: {slide.title}")
            if slide.body:
                lines.append(slide.body)
            for b in slide.bullets:
                lines.append(f"- {b}")
            lines.append("")

        content = "\n".join(lines)
        filename = f"{spec.title.replace(' ', '_')}.md"
        filepath = os.path.join(self.output_dir, filename)
        Path(filepath).write_text(content, encoding="utf-8")

        return GeneratedFile(
            path=filepath,
            format=OutputFormat.MARKDOWN,
            name=filename,
            size_bytes=len(content.encode()),
            metadata={"slides": len(spec.slides), "fallback": True},
        )

    # ── PDF generation ────────────────────────────────────────

    def generate_pdf(self, spec: PDFSpec) -> GeneratedFile:
        if not self._has_reportlab:
            return self._fallback_markdown_pdf(spec)

        from reportlab.lib.pagesizes import A4, letter
        from reportlab.lib.units import mm
        from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, PageBreak
        from reportlab.lib.styles import getSampleStyleSheet

        page_map = {"A4": A4, "Letter": letter, "letter": letter}
        page_size = page_map.get(spec.page_size, A4)

        filename = f"{spec.title.replace(' ', '_')}.pdf"
        filepath = os.path.join(self.output_dir, filename)

        doc = SimpleDocTemplate(
            filepath,
            pagesize=page_size,
            leftMargin=spec.margin_mm * mm,
            rightMargin=spec.margin_mm * mm,
            topMargin=spec.margin_mm * mm,
            bottomMargin=spec.margin_mm * mm,
        )

        styles = getSampleStyleSheet()
        story = []

        # Title
        story.append(Paragraph(spec.title, styles["Title"]))
        story.append(Spacer(1, 12))
        story.append(Paragraph(f"Author: {spec.author}", styles["Normal"]))
        story.append(Spacer(1, 24))

        # Content paragraphs
        for para in spec.content.split("\n"):
            para = para.strip()
            if not para:
                story.append(Spacer(1, 6))
                continue
            if para.startswith("# "):
                story.append(PageBreak())
                story.append(Paragraph(para[2:], styles["Heading1"]))
            elif para.startswith("## "):
                story.append(Paragraph(para[3:], styles["Heading2"]))
            elif para.startswith("### "):
                story.append(Paragraph(para[4:], styles["Heading3"]))
            elif para.startswith("- ") or para.startswith("* "):
                story.append(Paragraph(para, styles["Normal"]))
            else:
                story.append(Paragraph(para, styles["Normal"]))

        doc.build(story)

        return GeneratedFile(
            path=filepath,
            format=OutputFormat.PDF,
            name=filename,
            size_bytes=os.path.getsize(filepath),
            metadata={"pages": doc.page, "template": spec.template},
        )

    def _fallback_markdown_pdf(self, spec: PDFSpec) -> GeneratedFile:
        """Fallback: save as markdown when reportlab is unavailable."""
        content = f"# {spec.title}\n\n*Author: {spec.author}*\n\n{spec.content}"
        filename = f"{spec.title.replace(' ', '_')}.md"
        filepath = os.path.join(self.output_dir, filename)
        Path(filepath).write_text(content, encoding="utf-8")

        return GeneratedFile(
            path=filepath,
            format=OutputFormat.MARKDOWN,
            name=filename,
            size_bytes=len(content.encode()),
            metadata={"fallback": True},
        )

    # ── Chart generation ──────────────────────────────────────

    def generate_chart(self, spec: ChartSpec) -> GeneratedFile:
        if self._has_matplotlib:
            return self._generate_chart_matplotlib(spec)
        elif self._has_plotly:
            return self._generate_chart_plotly(spec)
        else:
            return self._fallback_chart_svg(spec)

    def _generate_chart_matplotlib(self, spec: ChartSpec) -> GeneratedFile:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        fig, ax = plt.subplots(figsize=(spec.width / 100, spec.height / 100))

        data = spec.data
        chart_fn = {
            ChartType.BAR: self._plot_bar,
            ChartType.LINE: self._plot_line,
            ChartType.PIE: self._plot_pie,
            ChartType.SCATTER: self._plot_scatter,
            ChartType.AREA: self._plot_area,
            ChartType.HISTOGRAM: self._plot_histogram,
        }.get(spec.chart_type, self._plot_bar)

        chart_fn(ax, data, spec)

        if spec.title:
            ax.set_title(spec.title)
        if spec.x_label:
            ax.set_xlabel(spec.x_label)
        if spec.y_label:
            ax.set_ylabel(spec.y_label)
        if spec.legend:
            ax.legend()

        # Apply style
        if spec.style == "dark":
            fig.patch.set_facecolor("#1e1e1e")
            ax.set_facecolor("#2d2d2d")
            ax.tick_params(colors="white")
            ax.xaxis.label.set_color("white")
            ax.yaxis.label.set_color("white")
            ax.title.set_color("white")

        filename = f"chart_{spec.chart_type.value}.png"
        filepath = os.path.join(self.output_dir, filename)
        fig.savefig(filepath, dpi=150, bbox_inches="tight")
        plt.close(fig)

        return GeneratedFile(
            path=filepath,
            format=OutputFormat.PNG,
            name=filename,
            size_bytes=os.path.getsize(filepath),
            metadata={"chart_type": spec.chart_type.value, "engine": "matplotlib"},
        )

    def _generate_chart_plotly(self, spec: ChartSpec) -> GeneratedFile:
        import plotly.graph_objects as go

        data = spec.data
        if spec.chart_type == ChartType.BAR:
            fig = go.Figure(data=[go.Bar(x=data.get("x", data.get("labels", [])),
                                          y=data.get("y", data.get("values", [])))])
        elif spec.chart_type == ChartType.LINE:
            fig = go.Figure(data=[go.Scatter(x=data.get("x", []), y=data.get("y", []),
                                              mode="lines+markers")])
        elif spec.chart_type == ChartType.PIE:
            fig = go.Figure(data=[go.Pie(labels=data.get("labels", []),
                                          values=data.get("values", []))])
        else:
            fig = go.Figure(data=[go.Bar(x=data.get("x", data.get("labels", [])),
                                          y=data.get("y", data.get("values", [])))])

        fig.update_layout(
            title=spec.title,
            xaxis_title=spec.x_label,
            yaxis_title=spec.y_label,
            showlegend=spec.legend,
            width=spec.width,
            height=spec.height,
        )

        filename = f"chart_{spec.chart_type.value}.html"
        filepath = os.path.join(self.output_dir, filename)
        fig.write_html(filepath)

        return GeneratedFile(
            path=filepath,
            format=OutputFormat.HTML,
            name=filename,
            size_bytes=os.path.getsize(filepath),
            metadata={"chart_type": spec.chart_type.value, "engine": "plotly"},
        )

    def _fallback_chart_svg(self, spec: ChartSpec) -> GeneratedFile:
        """Minimal SVG fallback when no charting library is available."""
        data = spec.data
        values = data.get("values", data.get("y", []))
        labels = data.get("labels", data.get("x", []))
        if not values:
            values = [0]
            labels = ["empty"]

        max_val = max(abs(v) for v in values) or 1
        bar_w = max(20, 600 // max(len(values), 1))
        h = 400

        rects = ""
        for i, (label, val) in enumerate(zip(labels, values)):
            bar_h = int(abs(val) / max_val * (h - 80))
            y = h - 40 - bar_h
            color = spec.colors[i % len(spec.colors)] if spec.colors else "#4A90D9"
            rects += f'<rect x="{i * bar_w + 10}" y="{y}" width="{bar_w - 4}" height="{bar_h}" fill="{color}"/>'
            rects += f'<text x="{i * bar_w + bar_w // 2 + 8}" y="{h - 20}" text-anchor="middle" font-size="10">{label}</text>'

        svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="{len(values) * bar_w + 20}" height="{h}">{rects}</svg>'
        filename = f"chart_{spec.chart_type.value}.svg"
        filepath = os.path.join(self.output_dir, filename)
        Path(filepath).write_text(svg, encoding="utf-8")

        return GeneratedFile(
            path=filepath,
            format=OutputFormat.SVG,
            name=filename,
            size_bytes=len(svg.encode()),
            metadata={"chart_type": spec.chart_type.value, "fallback": True},
        )

    # ── Plot helpers ──────────────────────────────────────────

    @staticmethod
    def _plot_bar(ax, data, spec):
        x = data.get("x", data.get("labels", []))
        y = data.get("y", data.get("values", []))
        colors = spec.colors or None
        ax.bar(x, y, color=colors)

    @staticmethod
    def _plot_line(ax, data, spec):
        ax.plot(data.get("x", []), data.get("y", []), marker="o")

    @staticmethod
    def _plot_pie(ax, data, spec):
        labels = data.get("labels", [])
        values = data.get("values", [])
        colors = spec.colors or None
        ax.pie(values, labels=labels, colors=colors, autopct="%1.1f%%")

    @staticmethod
    def _plot_scatter(ax, data, spec):
        ax.scatter(data.get("x", []), data.get("y", []))

    @staticmethod
    def _plot_area(ax, data, spec):
        ax.fill_between(data.get("x", []), data.get("y", []), alpha=0.3)
        ax.plot(data.get("x", []), data.get("y", []))

    @staticmethod
    def _plot_histogram(ax, data, spec):
        ax.hist(data.get("values", data.get("y", [])), bins="auto")

    # ── Markdown generation ───────────────────────────────────

    def generate_markdown(self, title: str, content: str,
                          metadata: dict | None = None) -> GeneratedFile:
        """Generate a markdown file with optional YAML frontmatter."""
        parts = []
        if metadata:
            parts.append("---")
            for k, v in metadata.items():
                parts.append(f"{k}: {v}")
            parts.append("---")
            parts.append("")

        parts.append(f"# {title}")
        parts.append("")
        parts.append(content)

        text = "\n".join(parts)
        filename = f"{title.replace(' ', '_')}.md"
        filepath = os.path.join(self.output_dir, filename)
        Path(filepath).write_text(text, encoding="utf-8")

        return GeneratedFile(
            path=filepath,
            format=OutputFormat.MARKDOWN,
            name=filename,
            size_bytes=len(text.encode()),
            metadata=metadata or {},
        )

    # ── Utility ───────────────────────────────────────────────

    def list_generated(self) -> list[GeneratedFile]:
        """List all generated files in output directory."""
        results = []
        for f in Path(self.output_dir).iterdir():
            if f.is_file():
                ext = f.suffix.lstrip(".")
                fmt = next((f for f in OutputFormat if f.value == ext), OutputFormat.MARKDOWN)
                results.append(GeneratedFile(
                    path=str(f), format=fmt, name=f.name,
                    size_bytes=f.stat().st_size,
                ))
        return results

    def cleanup(self) -> int:
        """Remove all generated files. Returns count of files removed."""
        count = 0
        for f in Path(self.output_dir).iterdir():
            if f.is_file():
                f.unlink()
                count += 1
        return count
