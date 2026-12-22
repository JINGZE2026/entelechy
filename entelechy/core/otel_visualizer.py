"""P3-E4: OTel Visualization — HTML dashboards, CLI terminal charts, trace flame graphs."""

from __future__ import annotations

import html
import json
import math
import time
from dataclasses import dataclass, field
from typing import Any


# ---------------------------------------------------------------------------
# Trace flame-graph / waterfall
# ---------------------------------------------------------------------------

@dataclass
class SpanNode:
    """A single span in a trace tree for visualisation."""
    span_id: str
    name: str
    start_us: int  # microseconds since trace start
    duration_us: int
    attributes: dict[str, str] = field(default_factory=dict)
    children: list[SpanNode] = field(default_factory=list)

    @property
    def end_us(self) -> int:
        return self.start_us + self.duration_us


class TraceFlameGraph:
    """Render a trace as an ASCII flame-graph or HTML waterfall."""

    def __init__(self, trace_id: str, root: SpanNode):
        self.trace_id = trace_id
        self.root = root

    # -- ASCII rendering -----------------------------------------------------

    def to_ascii(self, width: int = 80) -> str:
        """Render trace as a text-based flame graph."""
        lines = [f"Trace: {self.trace_id}"]
        total_us = self.root.duration_us or 1
        self._render_ascii_node(self.root, total_us, width, 0, lines)
        return "\n".join(lines)

    def _render_ascii_node(
        self, node: SpanNode, total_us: int, width: int,
        depth: int, lines: list[str],
    ) -> None:
        indent = "  " * depth
        if total_us > 0:
            bar_len = max(1, int(node.duration_us / total_us * (width - depth * 2)))
        else:
            bar_len = 1
        bar = "█" * bar_len
        ms = node.duration_us / 1000
        lines.append(f"{indent}{node.name} [{ms:.1f}ms] {bar}")
        for child in sorted(node.children, key=lambda c: c.start_us):
            self._render_ascii_node(child, total_us, width, depth + 1, lines)

    # -- HTML rendering ------------------------------------------------------

    def to_html(self) -> str:
        """Render trace as an HTML waterfall chart."""
        rows: list[str] = []
        total_us = self.root.duration_us or 1
        self._collect_html_rows(self.root, total_us, 0, rows)
        return (
            '<div class="trace-waterfall">'
            f'<h3>Trace: {html.escape(self.trace_id)}</h3>'
            '<div class="span-rows">'
            + "\n".join(rows)
            + "</div></div>"
        )

    def _collect_html_rows(
        self, node: SpanNode, total_us: int, depth: int,
        rows: list[str],
    ) -> None:
        left_pct = (node.start_us / total_us) * 100 if total_us else 0
        width_pct = max(0.5, (node.duration_us / total_us) * 100) if total_us else 0.5
        ms = node.duration_us / 1000
        label = html.escape(f"{node.name} ({ms:.1f}ms)")
        rows.append(
            f'<div class="span-row" style="margin-left:{depth*20}px">'
            f'<div class="span-bar" style="margin-left:{left_pct:.1f}%;width:{width_pct:.1f}%">{label}</div>'
            f"</div>"
        )
        for child in sorted(node.children, key=lambda c: c.start_us):
            self._collect_html_rows(child, total_us, depth + 1, rows)


# ---------------------------------------------------------------------------
# Metric sparklines & ASCII charts
# ---------------------------------------------------------------------------

class MetricSparkline:
    """Render a metric time-series as an ASCII sparkline."""

    _CHARS = "▁▂▃▄▅▆▇█"

    def __init__(self, name: str, points: list[float]):
        self.name = name
        self.points = points

    def render(self, width: int = 40) -> str:
        """Render sparkline string."""
        if not self.points:
            return f"{self.name}: (no data)"
        sampled = self._sample(self.points, width)
        mn, mx = min(sampled), max(sampled)
        rng = mx - mn if mx != mn else 1.0
        chars = []
        for v in sampled:
            idx = min(len(self._CHARS) - 1, int((v - mn) / rng * (len(self._CHARS) - 1)))
            chars.append(self._CHARS[idx])
        return f"{self.name}: {''.join(chars)}  [{mn:.1f}–{mx:.1f}]"

    @staticmethod
    def _sample(points: list[float], width: int) -> list[float]:
        n = len(points)
        if n <= width:
            return points
        step = n / width
        return [points[int(i * step)] for i in range(width)]


class MetricBarChart:
    """Render a metric comparison as an ASCII horizontal bar chart."""

    def __init__(self, title: str, labels: list[str], values: list[float]):
        self.title = title
        self.labels = labels
        self.values = values

    def render(self, width: int = 50) -> str:
        if not self.values:
            return f"{self.title}: (no data)"
        mx = max(abs(v) for v in self.values) or 1.0
        lines = [f"{self.title}:"]
        label_w = max(len(l) for l in self.labels) if self.labels else 0
        for label, val in zip(self.labels, self.values):
            bar_len = int(abs(val) / mx * (width - label_w - 4))
            bar = "█" * bar_len
            lines.append(f"  {label:>{label_w}} {bar} {val:.1f}")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Full HTML Dashboard Renderer
# ---------------------------------------------------------------------------

class DashboardRenderer:
    """Combine traces + metrics into a self-contained HTML dashboard."""

    def __init__(self, title: str = "Entelechy OTel Dashboard"):
        self.title = title
        self._sections: list[str] = []

    def add_metric_card(
        self, name: str, value: float, unit: str = "",
        trend: str | None = None, color: str = "#4CAF50",
    ) -> DashboardRenderer:
        trend_html = ""
        if trend == "up":
            trend_html = '<span class="trend up">▲</span>'
        elif trend == "down":
            trend_html = '<span class="trend down">▼</span>'
        self._sections.append(
            f'<div class="metric-card" style="border-left:4px solid {color}">'
            f'<div class="metric-name">{html.escape(name)}</div>'
            f'<div class="metric-value">{html.escape(f"{value:.2f}")} {html.escape(unit)}</div>'
            f'{trend_html}</div>'
        )
        return self

    def add_table(
        self, caption: str, headers: list[str],
        rows: list[list[Any]],
    ) -> DashboardRenderer:
        th = "".join(f"<th>{html.escape(h)}</th>" for h in headers)
        trs = []
        for row in rows:
            cells = "".join(f"<td>{html.escape(str(c))}</td>" for c in row)
            trs.append(f"<tr>{cells}</tr>")
        self._sections.append(
            f'<div class="table-section"><h3>{html.escape(caption)}</h3>'
            f'<table><thead><tr>{th}</tr></thead>'
            f'<tbody>{"".join(trs)}</tbody></table></div>'
        )
        return self

    def add_trace_waterfall(self, flame: TraceFlameGraph) -> DashboardRenderer:
        self._sections.append(flame.to_html())
        return self

    def add_raw_html(self, html_str: str) -> DashboardRenderer:
        self._sections.append(html_str)
        return self

    def render(self) -> str:
        """Return a complete HTML document."""
        body = "\n".join(self._sections)
        return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>{html.escape(self.title)}</title>
<style>
body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
       margin: 2rem; background: #1a1a2e; color: #e0e0e0; }}
h1 {{ color: #00d4ff; }} h3 {{ color: #00d4ff; margin-top:1.5rem; }}
.metric-card {{ background:#16213e; padding:1rem; margin:0.5rem 0;
  border-radius:8px; display:inline-block; min-width:180px; margin-right:1rem; }}
.metric-name {{ font-size:0.85rem; color:#888; }}
.metric-value {{ font-size:1.6rem; font-weight:700; }}
.trend.up {{ color:#4CAF50; }} .trend.down {{ color:#f44336; }}
table {{ border-collapse:collapse; width:100%; margin:0.5rem 0; }}
th {{ background:#16213e; padding:0.5rem 1rem; text-align:left; }}
td {{ padding:0.5rem 1rem; border-bottom:1px solid #2a2a4a; }}
tr:hover {{ background:#1a1a3e; }}
.span-row {{ margin:2px 0; }}
.span-bar {{ background:linear-gradient(90deg,#00d4ff,#7b2ff7);
  border-radius:3px; padding:2px 6px; font-size:0.8rem; white-space:nowrap; }}
</style></head><body>
<h1>{html.escape(self.title)}</h1>
<p>Generated at {html.escape(time.strftime('%Y-%m-%d %H:%M:%S'))}</p>
{body}
</body></html>"""


# ---------------------------------------------------------------------------
# CLI Live Dashboard
# ---------------------------------------------------------------------------

class LiveDashboard:
    """Terminal-based live-updating dashboard for key metrics."""

    def __init__(self, refresh_interval: float = 2.0):
        self.refresh_interval = refresh_interval
        self._metrics: dict[str, list[float]] = {}
        self._counters: dict[str, float] = {}
        self._status: str = "idle"

    def set_status(self, status: str) -> None:
        self._status = status

    def record(self, name: str, value: float) -> None:
        self._metrics.setdefault(name, []).append(value)
        if len(self._metrics[name]) > 100:
            self._metrics[name] = self._metrics[name][-100:]

    def increment(self, name: str, delta: float = 1.0) -> None:
        self._counters[name] = self._counters.get(name, 0) + delta

    def render_frame(self) -> str:
        """Render a single frame (for snapshot / non-TTY usage)."""
        lines = [
            "╔══════════════════════════════════════════╗",
            f"║  Entelechy Live Dashboard  [{self._status:>8}]  ║",
            "╠══════════════════════════════════════════╣",
        ]
        if self._counters:
            lines.append("║  Counters:                               ║")
            for name, val in self._counters.items():
                lines.append(f"║    {name}: {val:<28} ║")
            lines.append("╟──────────────────────────────────────────╢")
        for name, pts in self._metrics.items():
            sp = MetricSparkline(name, pts)
            lines.append(f"║  {sp.render(30):<40} ║")
        lines.append("╚══════════════════════════════════════════╝")
        return "\n".join(lines)

    def snapshot(self) -> dict[str, Any]:
        """Return dashboard state as a dict (for API / export)."""
        return {
            "status": self._status,
            "counters": dict(self._counters),
            "metrics": {k: v[-20:] for k, v in self._metrics.items()},
            "timestamp": time.time(),
        }

    def reset(self) -> None:
        self._metrics.clear()
        self._counters.clear()
        self._status = "idle"


# ---------------------------------------------------------------------------
# Convenience
# ---------------------------------------------------------------------------

def render_ascii_dashboard(
    traces: list[dict[str, Any]] | None = None,
    metrics: dict[str, list[float]] | None = None,
    counters: dict[str, float] | None = None,
) -> str:
    """One-shot convenience: render an ASCII dashboard from raw data."""
    parts: list[str] = []
    if traces:
        for t in traces:
            root = t.get("root")
            if root and isinstance(root, SpanNode):
                fg = TraceFlameGraph(t.get("trace_id", "?"), root)
                parts.append(fg.to_ascii())
    if metrics:
        for name, pts in metrics.items():
            sp = MetricSparkline(name, pts)
            parts.append(sp.render())
    if counters:
        labels = list(counters.keys())
        values = list(counters.values())
        bc = MetricBarChart("Counters", labels, values)
        parts.append(bc.render())
    return "\n\n".join(parts) if parts else "(no data)"
