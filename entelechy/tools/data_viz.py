"""C8: 声明式图表构建器 —— 用参数即可生成/修改图表（可编辑图表）。

模型无需手写 matplotlib：给定数据文件 + 维度(x)/度量(y)/聚合/类型/标题即可
生成真实 PNG 图表；要「编辑图表」只需再次调用并修改参数（类型、指标、标题、
Top N、分组、配色），产物文件确定性落盘到工作区。
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

CHART_TYPES = ("bar", "barh", "line", "pie", "scatter", "hist", "area")
AGGS = ("sum", "mean", "count", "median", "min", "max")

_CJK_FONTS = [
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/Supplemental/Songti.ttc",
    "/Library/Fonts/Arial Unicode.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "C:/Windows/Fonts/msyh.ttc",
]
_FONT_FAMILIES = [
    "PingFang SC", "STHeiti", "Heiti TC", "Songti SC", "Arial Unicode MS",
    "SimHei", "Microsoft YaHei", "Noto Sans CJK SC", "WenQuanYi Zen Hei", "DejaVu Sans",
]


def _configure_matplotlib():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager as fm

    for font_path in _CJK_FONTS:
        try:
            if Path(font_path).exists():
                fm.fontManager.addfont(font_path)
        except Exception:  # noqa: BLE001
            continue
    plt.rcParams["font.sans-serif"] = _FONT_FAMILIES
    plt.rcParams["axes.unicode_minus"] = False
    return plt


def _slug(text: str, fallback: str = "chart") -> str:
    cleaned = re.sub(r"[^0-9A-Za-z_\u4e00-\u9fff-]+", "_", str(text or "")).strip("_")
    return cleaned[:40] or fallback


def _load_frame(path: Path):
    import pandas as pd

    ext = path.suffix.lower()
    if ext in (".csv", ".tsv"):
        sep = "\t" if ext == ".tsv" else ","
        return pd.read_csv(path, sep=sep)
    if ext in (".xlsx", ".xls"):
        return pd.read_excel(path)
    if ext == ".json":
        return pd.read_json(path)
    raise ValueError(f"不支持的图表数据格式: {ext}")


def _normalize_columns(frame, x: str, y_list: list[str], group_by: str | None):
    x = str(x or "").strip()
    cols = list(frame.columns)
    if x not in cols:
        raise ValueError(f"x 列不存在：{x}（可用列：{cols}）")
    y_clean = [str(c).strip() for c in y_list if str(c).strip()]
    if not y_clean:
        numeric = [c for c in cols if c != x and str(frame[c].dtype).startswith(("int", "float"))]
        y_clean = numeric[:1]
    if not y_clean:
        raise ValueError(f"未指定 y 指标且没有数值列（可用列：{cols}）")
    missing = [c for c in y_clean if c not in cols]
    if missing:
        raise ValueError(f"y 列不存在：{missing}（可用列：{cols}）")
    if group_by and group_by not in cols:
        raise ValueError(f"group_by 列不存在：{group_by}（可用列：{cols}）")
    return x, y_clean


_HTML_PALETTE = ["#4f7cff", "#22c55e", "#f59e0b", "#ef4444", "#a855f7", "#06b6d4", "#ec4899", "#84cc16"]


def _esc(value: Any) -> str:
    import html as _html

    return _html.escape(str(value), quote=True)


def _render_html_chart(
    table: Any,
    x_col: str,
    y_cols: list[str],
    kind: str,
    title: str = "",
    xlabel: str = "",
    ylabel: str = "",
    group_by: str | None = None,
) -> str:
    """自包含交互式图表 HTML：内联 SVG + hover 提示/高亮，不依赖网络或外部脚本。"""
    import math

    import pandas as pd

    if group_by and group_by in getattr(table, "columns", []):
        wide = table.pivot_table(index=x_col, columns=group_by, values=y_cols[0], aggfunc="sum")
        cats = [str(i) for i in wide.index]
        series = [
            {"name": str(c), "values": [float(v) if pd.notna(v) else 0.0 for v in wide[c].tolist()]}
            for c in wide.columns
        ]
    else:
        cats = [str(v) for v in table[x_col].tolist()]
        series = [
            {"name": str(c), "values": [float(v) if pd.notna(v) else 0.0 for v in table[c].tolist()]}
            for c in y_cols
        ]

    width, height = 920, 540
    left, right, top, bottom = 76, 32, 72, 96
    plot_w = width - left - right
    plot_h = height - top - bottom
    baseline = top + plot_h
    all_vals = [v for s in series for v in s["values"]] or [0.0]
    vmin = min(0.0, min(all_vals))
    vmax = max(0.0, max(all_vals))
    if vmax == vmin:
        vmax = vmin + 1.0

    def sy(v: float) -> float:
        return baseline - (v - vmin) / (vmax - vmin) * plot_h

    def color(i: int) -> str:
        return _HTML_PALETTE[i % len(_HTML_PALETTE)]

    def fmt(v: float) -> str:
        return f"{v:,.2f}".rstrip("0").rstrip(".") if abs(v) < 1e6 else f"{v:,.0f}"

    parts: list[str] = []
    # 标题
    if title:
        parts.append(f'<text x="{left}" y="34" class="title">{_esc(title)}</text>')
    # 图例
    lx = left
    for j, s in enumerate(series if kind != "pie" else []):
        parts.append(f'<rect x="{lx}" y="48" width="12" height="12" rx="3" fill="{color(j)}"/>')
        parts.append(f'<text x="{lx + 18}" y="59" class="legend">{_esc(s["name"])}</text>')
        lx += 30 + 9 * len(s["name"])

    if kind == "pie":
        values = [max(0.0, v) for v in series[0]["values"]] if series else []
        total = sum(values) or 1.0
        cx, cy, radius = left + plot_w / 2, top + plot_h / 2, min(plot_w, plot_h) / 2 - 12
        angle = -math.pi / 2
        for i, (cat, val) in enumerate(zip(cats, values)):
            sweep = 2 * math.pi * (val / total)
            x1, y1 = cx + radius * math.cos(angle), cy + radius * math.sin(angle)
            x2, y2 = cx + radius * math.cos(angle + sweep), cy + radius * math.sin(angle + sweep)
            large = 1 if sweep > math.pi else 0
            pct = val / total * 100
            tip = f"{cat}: {fmt(val)} ({pct:.1f}%)"
            parts.append(
                f'<path class="mark" d="M {cx} {cy} L {x1:.1f} {y1:.1f} '
                f'A {radius:.1f} {radius:.1f} 0 {large} 1 {x2:.1f} {y2:.1f} Z" '
                f'fill="{color(i)}" stroke="#fff" stroke-width="1.5"><title>{_esc(tip)}</title></path>'
            )
            mid = angle + sweep / 2
            if pct >= 6:
                tx, ty = cx + radius * 0.68 * math.cos(mid), cy + radius * 0.68 * math.sin(mid)
                parts.append(f'<text x="{tx:.1f}" y="{ty:.1f}" class="slice">{pct:.0f}%</text>')
            angle += sweep
        # 饼图图例（右侧）
        ly = top + 8
        for i, cat in enumerate(cats):
            parts.append(f'<rect x="{left + plot_w - 150}" y="{ly}" width="10" height="10" rx="2" fill="{color(i)}"/>')
            parts.append(f'<text x="{left + plot_w - 134}" y="{ly + 9}" class="legend">{_esc(cat)}</text>')
            ly += 18
    elif kind == "barh":
        slot = plot_h / max(1, len(cats))
        n_ser = max(1, len(series))
        bar_h = slot * 0.72 / n_ser
        max_abs = max(abs(v) for v in all_vals) or 1.0
        zero_x = left + plot_w * (0 - vmin) / (vmax - vmin)
        for i, cat in enumerate(cats):
            y0 = top + i * slot + slot * 0.14
            for j, s in enumerate(series):
                v = s["values"][i] if i < len(s["values"]) else 0.0
                x_end = left + (v - vmin) / (vmax - vmin) * plot_w
                x = min(zero_x, x_end)
                w = abs(x_end - zero_x)
                tip = f"{cat} · {s['name']}: {fmt(v)}"
                parts.append(
                    f'<rect class="mark" x="{x:.1f}" y="{y0 + j * bar_h:.1f}" width="{max(w, 0.5):.1f}" '
                    f'height="{max(bar_h * 0.9, 1):.1f}" rx="3" fill="{color(j)}"><title>{_esc(tip)}</title></rect>'
                )
            if len(cats) <= 24:
                parts.append(f'<text x="{left - 8}" y="{y0 + slot * 0.5:.1f}" class="axis" text-anchor="end">{_esc(cat[:10])}</text>')
        _ = max_abs
    else:
        # 网格 + Y 轴刻度
        for t in range(6):
            val = vmin + (vmax - vmin) * t / 5
            y = sy(val)
            parts.append(f'<line x1="{left}" y1="{y:.1f}" x2="{left + plot_w}" y2="{y:.1f}" class="grid"/>')
            parts.append(f'<text x="{left - 8}" y="{y + 4:.1f}" class="axis" text-anchor="end">{_esc(fmt(val))}</text>')
        n_cats = max(1, len(cats))
        slot = plot_w / n_cats
        if kind in ("bar", "hist"):
            n_ser = max(1, len(series))
            group_w = slot * 0.74
            bar_w = group_w / n_ser
            for i, cat in enumerate(cats):
                gx = left + i * slot + (slot - group_w) / 2
                for j, s in enumerate(series):
                    v = s["values"][i] if i < len(s["values"]) else 0.0
                    y = sy(v)
                    tip = f"{cat} · {s['name']}: {fmt(v)}"
                    parts.append(
                        f'<rect class="mark" x="{gx + j * bar_w:.1f}" y="{min(y, baseline):.1f}" '
                        f'width="{max(bar_w * 0.9, 1):.1f}" height="{max(abs(baseline - y), 0.5):.1f}" '
                        f'rx="3" fill="{color(j)}"><title>{_esc(tip)}</title></rect>'
                    )
        elif kind in ("line", "area"):
            for j, s in enumerate(series):
                pts = [(left + i * slot + slot / 2, sy(v)) for i, v in enumerate(s["values"])]
                if not pts:
                    continue
                line = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
                if kind == "area":
                    poly = f"{pts[0][0]:.1f},{baseline:.1f} " + line + f" {pts[-1][0]:.1f},{baseline:.1f}"
                    parts.append(f'<polygon points="{poly}" fill="{color(j)}" opacity="0.18"/>')
                parts.append(f'<polyline points="{line}" fill="none" stroke="{color(j)}" stroke-width="2.5" stroke-linejoin="round"/>')
                for i, (x, y) in enumerate(pts):
                    cat = cats[i] if i < len(cats) else ""
                    tip = f"{cat} · {s['name']}: {fmt(s['values'][i])}"
                    parts.append(f'<circle class="mark" cx="{x:.1f}" cy="{y:.1f}" r="4" fill="{color(j)}"><title>{_esc(tip)}</title></circle>')
        else:  # scatter
            for j, s in enumerate(series):
                for i, v in enumerate(s["values"]):
                    x = left + i * slot + slot / 2
                    cat = cats[i] if i < len(cats) else ""
                    tip = f"{cat} · {s['name']}: {fmt(v)}"
                    parts.append(
                        f'<circle class="mark" cx="{x:.1f}" cy="{sy(v):.1f}" r="5.5" fill="{color(j)}" '
                        f'opacity="0.85"><title>{_esc(tip)}</title></circle>'
                    )
        # X 轴标签（过多时抽稀）
        step = max(1, math.ceil(n_cats / 14))
        for i, cat in enumerate(cats):
            if i % step != 0:
                continue
            x = left + i * slot + slot / 2
            parts.append(f'<text x="{x:.1f}" y="{baseline + 22}" class="axis" text-anchor="middle">{_esc(cat[:10])}</text>')
        if xlabel:
            parts.append(f'<text x="{left + plot_w / 2:.1f}" y="{height - 18}" class="axis" text-anchor="middle">{_esc(xlabel)}</text>')
        if ylabel:
            parts.append(f'<text x="20" y="{top + plot_h / 2:.1f}" class="axis" transform="rotate(-90 20 {top + plot_h / 2:.1f})" text-anchor="middle">{_esc(ylabel)}</text>')

    svg = "\n".join(parts)
    heading = _esc(title or "数据图表")
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>{heading}</title>
<style>
  body {{ margin: 0; padding: 24px; background: #f5f6fa; font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; color: #1f2430; }}
  .card {{ max-width: 968px; margin: 0 auto; background: #fff; border-radius: 16px; padding: 20px; box-shadow: 0 6px 24px rgba(20, 30, 60, .08); }}
  svg {{ width: 100%; height: auto; display: block; }}
  .title {{ font-size: 18px; font-weight: 600; fill: #1f2430; }}
  .legend {{ font-size: 12px; fill: #4b5565; }}
  .axis {{ font-size: 12px; fill: #6b7280; }}
  .grid {{ stroke: #e5e7eb; stroke-width: 1; }}
  .slice {{ font-size: 12px; fill: #fff; font-weight: 600; text-anchor: middle; dominant-baseline: middle; }}
  .mark {{ transition: opacity .15s ease, filter .15s ease; cursor: pointer; }}
  .mark:hover {{ opacity: .82; filter: brightness(1.05); }}
  .foot {{ margin-top: 10px; font-size: 12px; color: #9aa3b2; text-align: right; }}
</style>
</head>
<body>
<div class="card">
<svg viewBox="0 0 {width} {height}" role="img" aria-label="{heading}" xmlns="http://www.w3.org/2000/svg">
{svg}
</svg>
<div class="foot">悬停查看数值 · 由 Entelechy make_chart 生成</div>
</div>
</body>
</html>
"""


def make_chart(
    *,
    data_path: str,
    chart_type: str = "bar",
    x: str = "",
    y: Any = "",
    agg: str = "sum",
    group_by: str | None = None,
    title: str = "",
    xlabel: str = "",
    ylabel: str = "",
    filename: str = "",
    top_n: int = 0,
    workspace: str = "",
    width: float = 10.0,
    height: float = 6.0,
    output: str = "png",
) -> dict[str, Any]:
    """Build a chart (PNG or interactive HTML) from a data file with declarative parameters."""
    kind = str(chart_type or "bar").strip().lower()
    if kind not in CHART_TYPES:
        return {"success": False, "error": f"不支持的图表类型：{kind}（可用：{', '.join(CHART_TYPES)}）"}
    fmt_out = str(output or "png").strip().lower()
    if fmt_out not in ("png", "html"):
        return {"success": False, "error": f"不支持的输出格式：{output}（可用：png / html）"}
    aggregation = str(agg or "sum").strip().lower()
    if aggregation not in AGGS:
        aggregation = "sum"
    ws = Path(str(workspace or ".")).expanduser().resolve()
    path = Path(str(data_path or "")).expanduser()
    if not path.is_absolute():
        path = ws / path
    try:
        path = path.resolve()
        path.relative_to(ws)
    except ValueError:
        return {"success": False, "error": "数据文件必须位于当前工作区内"}
    except OSError as exc:
        return {"success": False, "error": f"数据文件路径无效：{exc}"}
    if not path.is_file():
        return {"success": False, "error": f"数据文件不存在：{data_path}"}
    try:
        import pandas as pd

        frame = _load_frame(path)
        y_arg = y if isinstance(y, list) else ([y] if str(y or "").strip() else [])
        x_col, y_cols = _normalize_columns(frame, x, y_arg, group_by)
        for col in y_cols:
            frame[col] = pd.to_numeric(frame[col], errors="coerce")
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "error": f"数据读取/参数校验失败：{exc}"}

    try:
        if group_by:
            table = frame.groupby([x_col, group_by], dropna=False)[y_cols].agg(aggregation).reset_index()
        elif kind in ("bar", "barh", "line", "area") and frame[x_col].duplicated().any():
            table = frame.groupby([x_col], dropna=False)[y_cols].agg(aggregation).reset_index()
        else:
            table = frame[[c for c in dict.fromkeys([x_col, *y_cols, *([group_by] if group_by else [])])]].copy()
        if top_n and int(top_n) > 0 and kind in ("bar", "barh", "pie"):
            table = table.sort_values(by=y_cols[0], ascending=False).head(int(top_n))
        if fmt_out == "html":
            # 交互式 HTML：内联 SVG + hover 提示，独立文件可直接在浏览器/产物标签页打开
            out_name = str(filename or "").strip() or f"chart_{_slug(x_col)}_{_slug(y_cols[0])}_{kind}.html"
            if not out_name.lower().endswith((".html", ".htm")):
                out_name += ".html"
            out_path = Path(out_name)
            if not out_path.is_absolute():
                out_path = ws / out_path
            try:
                out_path = out_path.resolve()
                out_path.relative_to(ws)
            except ValueError:
                return {"success": False, "error": "输出路径必须位于当前工作区内"}
            except OSError as exc:
                return {"success": False, "error": f"输出路径无效：{exc}"}
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(
                _render_html_chart(
                    table, x_col, y_cols, kind,
                    title=str(title or f"{x_col} · {y_cols[0]}"),
                    xlabel=str(xlabel or ""), ylabel=str(ylabel or ""),
                    group_by=group_by,
                ),
                encoding="utf-8",
            )
            return {
                "success": True,
                "path": str(out_path),
                "filename": out_path.name,
                "chart_type": kind,
                "output": "html",
                "x": x_col,
                "y": y_cols,
                "agg": aggregation,
                "group_by": group_by or "",
                "rows": int(len(table)),
                "data_file": str(path),
                "note": "交互式 HTML 图表（悬停查看数值）；改 chart_type/y/agg/title/top_n 再次调用即可得到编辑后的新图表。",
            }
        plt = _configure_matplotlib()
        fig, ax = plt.subplots(figsize=(max(4.0, float(width or 10.0)), max(3.0, float(height or 6.0))))
        if kind == "bar":
            if group_by:
                table.pivot(index=x_col, columns=group_by, values=y_cols[0]).plot(kind="bar", ax=ax)
            else:
                table.plot(kind="bar", x=x_col, y=y_cols, ax=ax)
        elif kind == "barh":
            table.plot(kind="barh", x=x_col, y=y_cols, ax=ax)
        elif kind == "line":
            table = table.sort_values(by=x_col, kind="mergesort")
            if group_by:
                table.pivot(index=x_col, columns=group_by, values=y_cols[0]).plot(kind="line", ax=ax)
            else:
                table.plot(kind="line", x=x_col, y=y_cols, ax=ax)
        elif kind == "area":
            table = table.sort_values(by=x_col, kind="mergesort")
            if group_by:
                table.pivot(index=x_col, columns=group_by, values=y_cols[0]).plot(kind="area", ax=ax)
            else:
                table.plot(kind="area", x=x_col, y=y_cols, ax=ax)
        elif kind == "pie":
            values = table[y_cols[0]]
            labels = table[x_col].astype(str)
            ax.pie(values, labels=labels, autopct="%1.1f%%", startangle=90)
            ax.axis("equal")
        elif kind == "scatter":
            for col in y_cols:
                ax.scatter(table[x_col], table[col], label=col, alpha=0.75)
            if len(y_cols) > 1:
                ax.legend()
        elif kind == "hist":
            series = pd.to_numeric(table[y_cols[0]], errors="coerce").dropna()
            ax.hist(series, bins=min(30, max(5, len(series) // 3 or 5)), color="#4f7cff", edgecolor="#ffffff")
        if title:
            ax.set_title(str(title))
        if xlabel:
            ax.set_xlabel(str(xlabel))
        if ylabel:
            ax.set_ylabel(str(ylabel))
        if kind not in ("pie", "hist"):
            try:
                ax.grid(axis="y", alpha=0.25)
            except Exception:  # noqa: BLE001
                pass
        try:
            fig.tight_layout()
        except Exception:  # noqa: BLE001
            pass
        out_name = str(filename or "").strip() or f"chart_{_slug(x_col)}_{_slug(y_cols[0])}_{kind}.png"
        if not out_name.lower().endswith((".png", ".svg")):
            out_name += ".png"
        out_path = Path(out_name)
        if not out_path.is_absolute():
            out_path = ws / out_path
        try:
            out_path = out_path.resolve()
            out_path.relative_to(ws)
        except ValueError:
            return {"success": False, "error": "输出路径必须位于当前工作区内"}
        except OSError as exc:
            return {"success": False, "error": f"输出路径无效：{exc}"}
        out_path.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(str(out_path), dpi=150, bbox_inches="tight")
        plt.close(fig)
    except Exception as exc:  # noqa: BLE001
        logger.debug("make_chart failed", exc_info=True)
        return {"success": False, "error": f"图表生成失败：{type(exc).__name__}: {exc}"}

    return {
        "success": True,
        "path": str(out_path),
        "filename": out_path.name,
        "chart_type": kind,
        "output": "png",
        "x": x_col,
        "y": y_cols,
        "agg": aggregation,
        "group_by": group_by or "",
        "rows": int(len(table)),
        "data_file": str(path),
        "note": "修改 chart_type/y/agg/title/top_n 等参数再次调用即可得到编辑后的新图表。",
    }
