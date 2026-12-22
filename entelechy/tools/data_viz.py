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
) -> dict[str, Any]:
    """Build a chart PNG from a data file with declarative parameters."""
    kind = str(chart_type or "bar").strip().lower()
    if kind not in CHART_TYPES:
        return {"success": False, "error": f"不支持的图表类型：{kind}（可用：{', '.join(CHART_TYPES)}）"}
    aggregation = str(agg or "sum").strip().lower()
    if aggregation not in AGGS:
        aggregation = "sum"
    ws = Path(str(workspace or ".")).expanduser()
    path = Path(str(data_path or "")).expanduser()
    if not path.is_absolute():
        path = ws / path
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
        plt = _configure_matplotlib()
        fig, ax = plt.subplots(figsize=(max(4.0, float(width or 10.0)), max(3.0, float(height or 6.0))))
        if group_by:
            table = frame.groupby([x_col, group_by], dropna=False)[y_cols].agg(aggregation).reset_index()
        elif kind in ("bar", "barh", "line", "area") and frame[x_col].duplicated().any():
            table = frame.groupby([x_col], dropna=False)[y_cols].agg(aggregation).reset_index()
        else:
            table = frame[[c for c in dict.fromkeys([x_col, *y_cols, *([group_by] if group_by else [])])]].copy()
        if top_n and int(top_n) > 0 and kind in ("bar", "barh", "pie"):
            table = table.sort_values(by=y_cols[0], ascending=False).head(int(top_n))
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
        "x": x_col,
        "y": y_cols,
        "agg": aggregation,
        "group_by": group_by or "",
        "rows": int(len(table)),
        "data_file": str(path),
        "note": "修改 chart_type/y/agg/title/top_n 等参数再次调用即可得到编辑后的新图表。",
    }
