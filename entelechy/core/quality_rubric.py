"""C3: 分域质量 rubric + 验证-修复-再验证闭环。

每域一份可执行 rubric（确定性检查为主，LLM 评审为辅）：直接检查工作区真实
产物文件与本次 run 的真实工具调用记录，不采信模型自述。失败项会被渲染成
结构化反馈注入下一轮模型调用，驱动定向修复（预算内 ≤2 轮）；交付时生成
「质量自检报告」随最终答案与 run 结果一起交付。
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

logger = logging.getLogger(__name__)

RUBRIC_TASK_TYPES = ("research", "data", "app", "paper", "ppt", "document", "coding", "general")

_CODE_EXTS = (
    ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".go", ".rs", ".java",
    ".rb", ".php", ".cs", ".c", ".cc", ".cpp", ".h", ".hpp", ".sh", ".bash",
    ".sql", ".vue", ".svelte", ".swift",
)
_VERIFY_SIGNALS = (
    "pytest", "py.test", "unittest", "npm test", "npm run build", "npm run test",
    "node ", "python -m", "python3 -m", "python -c", "python3 -c", "python ",
    "python3 ", "--help", "-h", "cargo test", "cargo build", "go test", "tsc",
    "eslint", "ruff", "mypy",
)
_ANALYSIS_TOOLS = {
    "run_python_analysis", "run_stata_analysis", "code_execute",
    "code_session_run", "code_session_verify",
}
_BROWSER_TOOLS = {
    "browser_navigate", "browser_extract", "browser_screenshot",
    "browser_click", "browser_fill", "browser_verify",
}
_PAPER_SECTIONS = ("摘要", "关键词", "引言", "相关工作", "方法", "实验", "结论", "参考文献")
_RESEARCH_EXTS = (".md", ".markdown", ".docx", ".html", ".htm")
_REPORT_EXTS = (".md", ".markdown", ".docx", ".html", ".htm")
_CHART_EXTS = (".png", ".svg", ".jpg", ".jpeg")


@dataclass
class RubricItem:
    id: str
    title: str
    passed: bool
    detail: str = ""
    fix_hint: str = ""
    weight: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "passed": bool(self.passed),
            "detail": self.detail,
            "fix_hint": self.fix_hint,
        }


@dataclass
class RubricReport:
    task_type: str
    items: list[RubricItem] = field(default_factory=list)

    @property
    def failed_items(self) -> list[RubricItem]:
        return [item for item in self.items if not item.passed]

    @property
    def passed(self) -> bool:
        return not self.failed_items

    @property
    def score(self) -> float:
        total = sum(max(0.0, float(i.weight)) for i in self.items)
        if total <= 0:
            return 0.0
        ok = sum(max(0.0, float(i.weight)) for i in self.items if i.passed)
        return round(ok / total, 3)

    @property
    def summary(self) -> str:
        return f"{len(self.items) - len(self.failed_items)}/{len(self.items)}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_type": self.task_type,
            "passed": self.passed,
            "score": self.score,
            "summary": self.summary,
            "items": [i.to_dict() for i in self.items],
        }

    def render_text(self) -> str:
        """交付时附带的「质量自检报告」（markdown）。"""
        lines = [
            "---",
            f"**质量自检报告**（{self.task_type}，{self.summary} 项通过，得分 {self.score:.2f}）",
        ]
        for item in self.items:
            mark = "✅" if item.passed else "❌"
            detail = f"：{item.detail}" if item.detail else ""
            lines.append(f"- {mark} {item.title}{detail}")
        if not self.passed:
            lines.append("")
            lines.append("未通过项已在最终回答中如实说明，可继续对话要求修复。")
        return "\n".join(lines)

    def repair_feedback(self, attempt: int, limit: int) -> str:
        """验证-修复闭环的结构化反馈（注入下一轮模型调用）。"""
        lines = [
            f"【系统提示】交付前质量自检（rubric）第 {attempt}/{max(1, int(limit))} 轮未通过，"
            "请针对以下失败项定向修复（不要重写已通过的部分）：",
        ]
        for item in self.failed_items:
            hint = f" 修复建议：{item.fix_hint}" if item.fix_hint else ""
            lines.append(f"- [{item.title}] {item.detail or '未通过'}{hint}")
        lines.append(
            "修复后重新保存/生成对应产物，并再次确认这些检查项通过，再给出最终回答；"
            "若确实无法修复，请在最终回答中如实说明未通过原因，不要声称已通过。"
        )
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# task type inference
# ---------------------------------------------------------------------------

_TYPE_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("ppt", ("ppt", "pptx", "幻灯片", "演示文稿", "演示稿", "路演", "slide deck")),
    ("paper", ("论文", "综述", "文献综述", "paper", "abstract", "摘要", "初稿")),
    ("data", ("csv", "数据", "统计", "图表", "excel", "xlsx", "可视化", "报表", "data analysis")),
    ("app", ("网页应用", "小工具", "应用", "html", "前端", "网站", "小程序", "web app", "todo", "待办")),
    ("research", ("调研", "研究报告", "深度研究", "research", "进展", "行业分析")),
    ("document", ("文档", "报告", "word", "docx", "项目方案", "实施方案", "说明书", "工作总结")),
    ("coding", ("开发", "写代码", "代码", "修复", "bug", "重构", "函数", "pytest", "单元测试", "脚本", "cli", "api", "程序")),
]


def infer_task_type(task_text: str, planned: str | None = None) -> str:
    """计划给出的 task_type 优先；缺失/general 时按任务文本关键词推断。"""
    key = str(planned or "").strip().lower()
    if key in {"research", "data", "app", "paper", "ppt", "document", "coding"}:
        return key
    text = str(task_text or "").lower()
    for task_type, keywords in _TYPE_KEYWORDS:
        if any(k.lower() in text for k in keywords):
            return task_type
    return "general"


# ---------------------------------------------------------------------------
# evidence helpers
# ---------------------------------------------------------------------------


def _cjk_len(text: str) -> int:
    return len(re.sub(r"\s", "", str(text or "")))


def _workspace_files(ws: Path | None, exts: Iterable[str]) -> list[Path]:
    if ws is None or not ws.is_dir():
        return []
    wanted = {e.lower() for e in exts}
    found: list[Path] = []
    try:
        for path in ws.rglob("*"):
            if not path.is_file():
                continue
            rel = path.relative_to(ws)
            if any(part.startswith(".") for part in rel.parts):
                continue
            if path.suffix.lower() in wanted:
                found.append(path)
    except OSError:
        return found
    found.sort(key=lambda p: (p.stat().st_mtime if p.exists() else 0, p.stat().st_size if p.exists() else 0), reverse=True)
    return found


def _named_in_task(task_text: str, exts: Iterable[str]) -> list[str]:
    ext_alt = "|".join(re.escape(e.lstrip(".")) for e in exts)
    if not ext_alt:
        return []
    pattern = re.compile(rf"([A-Za-z0-9_\-\u4e00-\u9fff]+\.(?:{ext_alt}))", re.IGNORECASE)
    return list(dict.fromkeys(m.group(1) for m in pattern.finditer(str(task_text or ""))))


def _pick_deliverable(
    ws: Path | None, exts: Iterable[str], task_text: str, plan_hints: Iterable[str] = ()
) -> Path | None:
    files = _workspace_files(ws, exts)
    if not files:
        return None
    by_name = {p.name.lower(): p for p in files}
    for name in _named_in_task(task_text, exts):
        hit = by_name.get(Path(name).name.lower())
        if hit is not None:
            return hit
    for hint in plan_hints:
        hint_name = Path(str(hint or "")).name.lower()
        if hint_name and hint_name in by_name:
            return by_name[hint_name]
    # 优先工作区根目录下最大文件，其次子目录
    root_files = [p for p in files if p.parent == ws]
    pool = root_files or files
    return max(pool, key=lambda p: (p.stat().st_size, p.stat().st_mtime))


def _read_text(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in {".md", ".markdown", ".txt", ".html", ".htm", ".py", ".js", ".ts", ".tsx", ".jsx"}:
        text = path.read_text(encoding="utf-8", errors="replace")
        if ext in {".html", ".htm"}:
            text = re.sub(r"<script[\s\S]*?</script>", " ", text, flags=re.IGNORECASE)
            text = re.sub(r"<style[\s\S]*?</style>", " ", text, flags=re.IGNORECASE)
            text = re.sub(r"<[^>]+>", " ", text)
        return text
    if ext == ".docx":
        from docx import Document

        doc = Document(str(path))
        parts = [p.text for p in doc.paragraphs]
        for table in doc.tables:
            for row in table.rows:
                parts.extend(c.text for c in row.cells)
        return "\n".join(parts)
    if ext == ".pptx":
        from pptx import Presentation

        prs = Presentation(str(path))
        parts: list[str] = []
        for slide in prs.slides:
            for shape in slide.shapes:
                if getattr(shape, "has_text_frame", False):
                    parts.append(shape.text_frame.text or "")
                elif getattr(shape, "has_table", False):
                    for row in shape.table.rows:
                        for cell in row.cells:
                            parts.append(cell.text or "")
        return "\n".join(parts)
    return ""


def _docx_meta(path: Path) -> dict[str, Any]:
    from docx import Document

    doc = Document(str(path))
    paragraphs = [p.text.strip() for p in doc.paragraphs if (p.text or "").strip()]
    headings = []
    for para in doc.paragraphs:
        style = (getattr(para.style, "name", "") or "").lower()
        if ("heading" in style or "title" in style) and (para.text or "").strip():
            headings.append(para.text.strip())
    table_text: list[str] = []
    for table in doc.tables:
        for row in table.rows:
            table_text.extend((c.text or "").strip() for c in row.cells if (c.text or "").strip())
    return {
        "paragraphs": paragraphs,
        "headings": headings,
        "tables": len(doc.tables),
        "text": "\n".join(paragraphs + table_text),
    }


def _pptx_stats(path: Path) -> dict[str, Any]:
    from pptx import Presentation

    prs = Presentation(str(path))
    slides: list[dict[str, Any]] = []
    has_chart = has_table = has_picture = False
    for slide in prs.slides:
        texts: list[str] = []
        for shape in slide.shapes:
            if getattr(shape, "has_chart", False):
                has_chart = True
            if getattr(shape, "has_table", False):
                has_table = True
            if getattr(shape, "shape_type", None) == 13:  # PICTURE
                has_picture = True
            if getattr(shape, "has_text_frame", False):
                value = (shape.text_frame.text or "").strip()
                if value:
                    texts.append(value)
        slides.append({"texts": texts})
    return {
        "slide_count": len(prs.slides._sldIdLst),  # noqa: SLF001
        "slides": slides,
        "text": "\n".join(t for s in slides for t in s["texts"]),
        "has_chart": has_chart,
        "has_table": has_table,
        "has_picture": has_picture,
    }


def _task_int(task_text: str, patterns: list[str], default: int) -> int:
    for pattern in patterns:
        match = re.search(pattern, str(task_text or ""))
        if match:
            try:
                return int(match.group(1))
            except (TypeError, ValueError):
                continue
    return default


def _task_mentions(task_text: str, words: Iterable[str]) -> bool:
    text = str(task_text or "").lower()
    return any(str(w).lower() in text for w in words)


def _parse_slide_range(task_text: str) -> tuple[int, int]:
    text = str(task_text or "")
    rng = re.search(r"(\d+)\s*(?:[-–—~～至到]|到)\s*(\d+)\s*页", text)
    if rng:
        lo, hi = int(rng.group(1)), int(rng.group(2))
        if 1 <= lo <= hi <= 200:
            return lo, hi
    approx = re.search(r"(\d+)\s*页(?:左右|上下|以内)", text)
    if approx:
        n = int(approx.group(1))
        return max(1, n - 3), n + 3
    return 1, 40


def _tool_invocations(invocations: Iterable[dict[str, Any]] | None) -> list[dict[str, Any]]:
    return [inv for inv in (invocations or []) if isinstance(inv, dict)]


def _succeeded(invocations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [inv for inv in invocations if str(inv.get("status") or "") == "succeeded"]


def _tool_outputs(invocations: list[dict[str, Any]], names: Iterable[str]) -> list[dict[str, Any]]:
    wanted = {str(n) for n in names}
    outputs: list[dict[str, Any]] = []
    for inv in _succeeded(invocations):
        if str(inv.get("tool_name") or "") not in wanted:
            continue
        preview = inv.get("result_preview")
        data: Any = preview
        if isinstance(preview, str):
            try:
                data = json.loads(preview)
            except (TypeError, ValueError):
                data = None
        if isinstance(data, dict):
            outputs.append(data)
    return outputs


def _analysis_ran(invocations: list[dict[str, Any]]) -> bool:
    for inv in _succeeded(invocations):
        name = str(inv.get("tool_name") or "")
        if name in _ANALYSIS_TOOLS:
            return True
        if name == "shell_execute":
            args = inv.get("arguments") if isinstance(inv.get("arguments"), dict) else {}
            cmd = str(args.get("command") or "")
            if any(tok in cmd for tok in ("python", "pandas", "matplotlib")):
                return True
    return False


def _smoke_after_last_code_write(invocations: list[dict[str, Any]]) -> tuple[bool, bool]:
    """返回 (存在代码写入, 写入后有成功冒烟验证)。"""
    last_write = -1
    for idx, inv in enumerate(_succeeded(invocations)):
        name = str(inv.get("tool_name") or "")
        args = inv.get("arguments") if isinstance(inv.get("arguments"), dict) else {}
        if name == "file_write":
            path = str(args.get("path") or "").lower()
            if path.endswith(_CODE_EXTS) or path.endswith(".html") or path.endswith(".htm"):
                last_write = idx
        elif name == "shell_execute":
            cmd = str(args.get("command") or "")
            if any(tok in cmd for tok in ("cat >", "cat >>", "tee ", "sed -i")) and any(
                ext in cmd.lower() for ext in _CODE_EXTS
            ):
                last_write = idx
    if last_write < 0:
        return False, False
    for inv in _succeeded(invocations)[last_write + 1:]:
        name = str(inv.get("tool_name") or "")
        args = inv.get("arguments") if isinstance(inv.get("arguments"), dict) else {}
        if name in _ANALYSIS_TOOLS or name in _BROWSER_TOOLS:
            return True, True
        if name == "shell_execute":
            cmd = str(args.get("command") or "")
            if any(sig in cmd for sig in _VERIFY_SIGNALS):
                return True, True
    return True, False


def _failure_signals(invocations: list[dict[str, Any]]) -> list[str]:
    """从验证类工具输出里找明显失败信号（测试失败/异常）。"""
    signals: list[str] = []
    for inv in _succeeded(invocations):
        name = str(inv.get("tool_name") or "")
        if name not in _ANALYSIS_TOOLS and name != "shell_execute" and name not in _BROWSER_TOOLS:
            continue
        preview = str(inv.get("result_preview") or "")
        if not preview:
            continue
        data: Any = None
        try:
            data = json.loads(preview)
        except (TypeError, ValueError):
            data = None
        if isinstance(data, dict):
            ok = data.get("ok")
            if ok is False or data.get("success") is False:
                signals.append(f"{name}: {str(data.get('error') or data.get('message') or 'ok=false')[:120]}")
                continue
            stdout = f"{data.get('stdout') or ''}\n{data.get('stderr') or ''}"
            if re.search(r"\b\d+ failed\b|Traceback \(most recent call last\)|FAILED\s+\S", stdout):
                signals.append(f"{name}: 验证输出包含失败信息")
        elif preview and re.search(r"Traceback \(most recent call last\)|\b\d+ failed\b", preview):
            signals.append(f"{name}: 验证输出包含失败信息")
    return signals[:4]


def _reference_entries(text: str) -> list[str]:
    idx = max(text.rfind("参考文献"), text.rfind("References"), text.rfind("REFERENCES"))
    section = text[idx:] if idx >= 0 else ""
    if not section:
        return []
    entries = re.findall(r"(?:^|\n)\s*(?:\[\d+\]|\d+[.、)])\s*\S[^\n]*", section)
    if entries:
        return [e.strip() for e in entries]
    return [line.strip() for line in section.splitlines()[1:] if len(line.strip()) > 8][:60]


def _citation_markers(text: str) -> list[int]:
    return [int(m) for m in re.findall(r"\[(\d+)\]", text)]


# ---------------------------------------------------------------------------
# domain rubrics
# ---------------------------------------------------------------------------


def _research_items(ws: Path | None, task_text: str, plan_hints: list[str], invocations: list[dict[str, Any]]) -> list[RubricItem]:
    items: list[RubricItem] = []
    main = _pick_deliverable(ws, _RESEARCH_EXTS, task_text, plan_hints)
    if main is None:
        return [RubricItem(
            "deliverable_exists", "报告文件已落盘", False, "工作区未找到 Markdown/Word/HTML 报告",
            "按任务要求在工作区落盘报告（Markdown 用 file_write 写 .md；Word 用 make_docx）",
        )]
    text = _read_text(main)
    min_chars = _task_int(task_text, [r"不少于\s*(\d+)\s*字", r"至少\s*(\d+)\s*字", r"(\d+)\s*字以上"], 1200)
    chars = _cjk_len(text)
    items.append(RubricItem("deliverable_exists", "报告文件已落盘", True, main.name))
    items.append(RubricItem(
        "min_chars", f"正文不少于 {min_chars} 字", chars >= min_chars, f"chars={chars}",
        f"补充内容至不少于 {min_chars} 字（现状 {chars}）",
    ))
    markers = _citation_markers(text)
    items.append(RubricItem(
        "citation_markers", "关键论断带编号引用 [n]（≥5）", len(markers) >= 5, f"markers={len(markers)}",
        "在关键论断后加 [n] 引注，并与文末参考文献一一对应",
    ))
    if main.suffix.lower() in {".md", ".markdown"}:
        sections = re.findall(r"^#{1,3}\s+\S", text, re.MULTILINE)
    elif main.suffix.lower() == ".docx":
        sections = _docx_meta(main)["headings"]
    else:
        sections = re.findall(r"<h[1-3][^>]*>", text, re.IGNORECASE)
    items.append(RubricItem(
        "sections", "章节结构完整（≥4 个章节）", len(sections) >= 4, f"sections={len(sections)}",
        "按任务要求补齐章节（如技术演进/代表性方法/评测基准/开放问题）",
    ))
    links = sorted(set(re.findall(r"https?://[^\s)\]>]+", text)))
    items.append(RubricItem(
        "sources", "可核验来源链接（≥5 条）", len(links) >= 5, f"links={len(links)}",
        "补充真实检索到的来源链接（web_search/web_fetch），禁止编造",
    ))
    entries = _reference_entries(text)
    refs = len(entries)
    unresolved = sorted({m for m in markers if m > refs}) if refs else (sorted(set(markers)) if markers else [])
    if not markers:
        ok, detail = False, "正文没有 [n] 引注"
    elif refs == 0:
        ok, detail = False, "缺少参考文献列表"
    else:
        ok, detail = not unresolved, (f"refs={refs}, markers={len(set(markers))}" if not unresolved else f"未解析引注: {unresolved[:6]}")
    items.append(RubricItem(
        "citation_traceable", "引用可溯源（[n] 与参考文献对齐）", ok, detail,
        "补齐参考文献列表，使正文每个 [n] 都对应一条真实来源",
    ))
    if _task_mentions(task_text, ("近两年", "近 2 年", "近2年", "最新", "进展")):
        years = re.findall(r"20(2[3-9])", text)
        items.append(RubricItem(
            "recency", "标注时效/年份信息", bool(years), f"years={sorted(set('20' + y for y in years))[:5]}",
            "在来源或正文标注发布年份，体现时效性",
        ))
    return items


def _data_items(ws: Path | None, task_text: str, plan_hints: list[str], invocations: list[dict[str, Any]]) -> list[RubricItem]:
    items: list[RubricItem] = []
    report = _pick_deliverable(ws, _REPORT_EXTS, task_text, plan_hints)
    charts = _workspace_files(ws, _CHART_EXTS)
    if report is None:
        items.append(RubricItem(
            "report_exists", "结论报告已落盘", False, "工作区未找到 Markdown/Word/HTML 报告",
            "用 file_write 写 .md 或 make_docx 输出结论报告",
        ))
    else:
        items.append(RubricItem("report_exists", "结论报告已落盘", True, report.name))
    text = _read_text(report) if report is not None else ""
    if report is None and not charts:
        return items
    embedded = bool(re.search(r"!\[[^\]]*\]\([^)]+\)|<img\s", text, re.IGNORECASE))
    items.append(RubricItem(
        "chart_exists", "真实图表已生成（PNG/SVG 或报告内嵌图）", bool(charts) or embedded,
        f"charts={[c.name for c in charts[:3]]}" if charts else ("报告内嵌图片" if embedded else "未找到图表文件"),
        "用 matplotlib savefig 真实落盘 PNG 图表，并在报告中引用",
    ))
    numbers = re.findall(r"\d[\d,]*\.?\d*", text)
    items.append(RubricItem(
        "numeric_support", "结论有具体数字支撑（≥5 个数值）", len(numbers) >= 5, f"numbers={len(numbers)}",
        "为每个结论补充真实计算得到的数字（合计/占比/同比等）",
    ))
    stat_kw = ("%", "占比", "增长", "下降", "平均", "均值", "合计", "总计", "同比", "环比", "趋势", "波动")
    hit_kw = [k for k in stat_kw if k in text]
    items.append(RubricItem(
        "stat_support", "含统计/趋势支撑表述", bool(hit_kw) and len(numbers) >= 3,
        f"keywords={hit_kw[:4]}, numbers={len(numbers)}",
        "在结论中给出统计量（占比/均值/同比/趋势）与对应数字",
    ))
    if _task_mentions(task_text, ("异常", "异常值", "outlier")):
        ok = "异常" in text or "outlier" in text.lower()
        items.append(RubricItem(
            "anomaly_handling", "说明异常点及其定位", ok,
            "报告已提及异常点" if ok else "报告未说明异常点",
            "明确指出异常点所在月份/区域/取值及处理方式",
        ))
    items.append(RubricItem(
        "reproducible", "分析代码真实执行（可复现）", _analysis_ran(invocations),
        "已执行分析/代码工具" if _analysis_ran(invocations) else "未发现成功的分析代码执行记录",
        "用 run_python_analysis 重新执行分析并 savefig 落盘图表，确保结论可复现",
    ))
    return items


def _app_items(ws: Path | None, task_text: str, plan_hints: list[str], invocations: list[dict[str, Any]]) -> list[RubricItem]:
    items: list[RubricItem] = []
    app_exts = (".html", ".htm", ".py", ".js", ".ts", ".tsx", ".jsx", ".vue", ".svelte")
    main = _pick_deliverable(ws, app_exts, task_text, plan_hints)
    if main is None:
        return [RubricItem(
            "entry_exists", "可运行入口文件已创建", False, "工作区未找到应用入口文件",
            "按任务要求创建入口文件（如单文件 HTML 应用）",
        )]
    size = main.stat().st_size
    items.append(RubricItem("entry_exists", "可运行入口文件已创建", size >= 500, f"{main.name} ({size}B)",
                             "入口文件内容过少，请补全核心功能"))
    raw = main.read_text(encoding="utf-8", errors="replace")
    if main.suffix.lower() in {".html", ".htm"}:
        has_logic = bool(re.search(r"<script", raw, re.IGNORECASE))
    else:
        has_logic = bool(re.search(r"\b(def |class |function |=>)", raw))
    items.append(RubricItem("has_logic", "包含核心逻辑代码", has_logic,
                             "已检测到脚本/函数定义" if has_logic else "未检测到脚本或函数逻辑",
                             "补全应用的交互逻辑与数据处理代码"))
    if _task_mentions(task_text, ("localstorage", "持久化", "保存")):
        ok = "localstorage" in raw.lower()
        items.append(RubricItem("persistence", "本地持久化已实现（localStorage）", ok,
                                 "检测到 localStorage" if ok else "未检测到 localStorage 使用",
                                 "使用 localStorage 持久化任务/数据，并在刷新后恢复"))
    wrote, verified = _smoke_after_last_code_write(invocations)
    items.append(RubricItem(
        "smoke_verified", "交付前已真实冒烟验证", (not wrote) or verified,
        "写入后有成功的验证调用" if verified else ("代码写入后未运行任何验证" if wrote else "未检测到代码写入记录"),
        "交付前运行冒烟验证：打开页面/运行测试/命令行启动，失败按报错修复后重跑",
    ))
    failures = _failure_signals(invocations)
    items.append(RubricItem(
        "no_error_signals", "验证输出无失败信号", not failures,
        "；".join(failures) if failures else "未发现失败输出",
        "按验证输出中的报错修复问题并重新验证",
    ))
    return items


def _paper_items(ws: Path | None, task_text: str, plan_hints: list[str], invocations: list[dict[str, Any]]) -> list[RubricItem]:
    items: list[RubricItem] = []
    main = _pick_deliverable(ws, (".docx", ".md", ".markdown"), task_text, plan_hints)
    if main is None:
        return [RubricItem(
            "deliverable_exists", "论文文件已落盘（docx/md）", False, "工作区未找到 docx/md 论文文件",
            "用 make_docx 结构化参数分节生成论文，或 file_write 写 .md",
        )]
    items.append(RubricItem("deliverable_exists", "论文文件已落盘（docx/md）", True, main.name))
    if main.suffix.lower() == ".docx":
        meta = _docx_meta(main)
        text, n_tables = meta["text"], meta["tables"]
    else:
        text = _read_text(main)
        n_tables = len(re.findall(r"^\s*\|.*\|\s*$", text, re.MULTILINE))
    required = [s for s in _PAPER_SECTIONS if s in str(task_text or "")]
    if len(required) < 3:
        required = ["摘要", "引言", "方法", "结论", "参考文献"]
    missing = [s for s in required if s not in text]
    items.append(RubricItem(
        "sections", "结构完整（" + "/".join(required[:4]) + " 等章节齐全）", not missing,
        "缺失：" + "、".join(missing) if missing else f"required={len(required)}",
        "补齐缺失章节：" + "、".join(missing),
    ))
    min_chars = _task_int(task_text, [r"不少于\s*(\d+)\s*字", r"至少\s*(\d+)\s*字", r"(\d+)\s*字以上"], 2000)
    chars = _cjk_len(text)
    items.append(RubricItem(
        "min_chars", f"正文不少于 {min_chars} 字", chars >= min_chars, f"chars={chars}",
        f"扩写正文至不少于 {min_chars} 字（现状 {chars}）",
    ))
    min_refs = _task_int(task_text, [r"不少于\s*(\d+)\s*条", r"至少\s*(\d+)\s*条", r"(\d+)\s*条以上"], 5)
    refs = _reference_entries(text)
    items.append(RubricItem(
        "references", f"参考文献不少于 {min_refs} 条", len(refs) >= min_refs, f"refs={len(refs)}",
        "补充真实检索到的参考文献（带 URL/DOI/年份），格式保持一致",
    ))
    markers = _citation_markers(text)
    if markers and refs:
        unresolved = sorted({m for m in markers if m > len(refs)})
        ok = not unresolved
        detail = f"markers={len(set(markers))}, refs={len(refs)}" if ok else f"未解析引注: {unresolved[:6]}"
    elif markers and not refs:
        ok, detail = False, "有 [n] 引注但缺少参考文献列表"
    else:
        ok, detail = True, "未使用编号引注"
    items.append(RubricItem(
        "citation_consistency", "引注与参考文献一致", ok, detail,
        "补齐参考文献列表，使 [n] 与条目一一对应",
    ))
    if _task_mentions(task_text, ("表格", "数据表", "实验")):
        items.append(RubricItem(
            "data_table", "实验/数据表格已包含", n_tables >= 1, f"tables={n_tables}",
            "在实验部分加入真实数据表格（make_docx 的 tables 参数）",
        ))
    return items


def _ppt_items(ws: Path | None, task_text: str, plan_hints: list[str], invocations: list[dict[str, Any]]) -> list[RubricItem]:
    items: list[RubricItem] = []
    main = _pick_deliverable(ws, (".pptx",), task_text, plan_hints)
    if main is None:
        return [RubricItem(
            "deliverable_exists", "PPTX 文件已落盘", False, "工作区未找到 .pptx 文件",
            "用 make_pptx 生成演示文稿并按用户要求命名/保存",
        )]
    items.append(RubricItem("deliverable_exists", "PPTX 文件已落盘", True, main.name))
    try:
        stats = _pptx_stats(main)
    except Exception as exc:  # noqa: BLE001
        return items + [RubricItem("pptx_readable", "PPTX 可打开", False, f"{type(exc).__name__}: {exc}",
                                   "重新生成有效的 PPTX 文件")]
    lo, hi = _parse_slide_range(task_text)
    count = int(stats["slide_count"])
    items.append(RubricItem(
        "slide_range", f"页数在要求范围内（{lo}–{hi} 页）", lo <= count <= hi, f"slides={count}",
        f"调整页数至 {lo}–{hi} 页（当前 {count} 页）",
    ))
    items.append(RubricItem(
        "chart_or_table", "至少包含图表/表格/图片页", bool(stats["has_chart"] or stats["has_table"] or stats["has_picture"]),
        f"chart={stats['has_chart']} table={stats['has_table']} picture={stats['has_picture']}",
        "增加至少一页原生图表（chart）或表格（table）",
    ))
    try:
        from entelechy.artifacts.verifier import audit_pptx_layout

        layout = audit_pptx_layout(main)
        issues = layout.get("issues") or []
        ok = bool(layout.get("ok")) or layout.get("score", 0) >= 85
        detail = "版式审计通过" if ok else "；".join(str(i.get("message") or "") for i in issues[:3])
        items.append(RubricItem(
            "layout", "版式/文字密度审计通过", ok, detail,
            "按版式审计提示精简文本/拆页/调整标题长度后重新生成",
        ))
    except Exception as exc:  # noqa: BLE001
        logger.debug("pptx layout audit skipped: %s", exc)
    numbers = re.findall(r"\d[\d,]*\.?\d*", stats["text"])
    items.append(RubricItem(
        "data_grounded", "内容含具体数据/数字", len(numbers) >= 3, f"numbers={len(numbers)}",
        "在关键页补充来自材料/检索的具体数字并标注出处",
    ))
    # C11: 渲染级视觉 QA（LibreOffice/QuickLook 渲染 + 像素/几何审计）。
    try:
        from entelechy.core.pptx_render_audit import audit_pptx_render

        audit = audit_pptx_render(main)
        errors = [i for i in (audit.get("issues") or []) if str(i.get("severity")) == "error"]
        renderer = str(audit.get("renderer") or "none")
        ok = bool(audit.get("ok", True))
        if renderer == "none":
            detail = "无可用渲染器（LibreOffice/QuickLook），跳过渲染级检查"
        else:
            detail = (
                f"renderer={renderer}, rendered={audit.get('rendered_slides', 0)}, "
                f"issues={audit.get('issue_count', 0)}"
            )
            if errors:
                detail += "；" + "；".join(str(e.get("message") or "") for e in errors[:2])
        items.append(RubricItem(
            "visual_render", "渲染级视觉检查通过", ok, detail,
            "修复渲染空白/边缘裁切/元素越界后重新生成 PPT",
        ))
    except Exception as exc:  # noqa: BLE001
        logger.debug("pptx render audit skipped in rubric: %s", exc)
    # Phase B PPT brief: check user-specified sections/numbers, not just generic
    # slide count and layout.  "封面" is generated automatically and therefore
    # not required as literal slide text.
    try:
        from entelechy.playbooks import resolve_playbook

        playbook = resolve_playbook(task_text)
        if playbook is not None and playbook.id == "ppt":
            brief = playbook.build_brief(task_text)
            sections = [s for s in brief.required_sections if s != "封面"]
            if sections:
                missing_sections = [s for s in sections if s not in stats["text"]]
                items.append(RubricItem(
                    "sections",
                    "用户指定的章节/内容已覆盖",
                    not missing_sections,
                    "缺失：" + "、".join(missing_sections) if missing_sections else "、".join(sections),
                    "在内容页中补齐：" + "、".join(missing_sections),
                ))
            if brief.expected_numbers:
                missing_numbers = [n for n in brief.expected_numbers if n not in stats["text"]]
                items.append(RubricItem(
                    "expected_numbers",
                    "用户指定的关键数字已出现",
                    not missing_numbers,
                    "缺失：" + "、".join(missing_numbers) if missing_numbers else "、".join(brief.expected_numbers),
                    "把关键数字写入相关页面并注明来源：" + "、".join(missing_numbers),
                ))
    except Exception as exc:  # noqa: BLE001
        logger.debug("ppt brief rubric check skipped: %s", exc)
    return items


def _general_items(ws: Path | None, task_text: str, plan_hints: list[str], invocations: list[dict[str, Any]], answer: str) -> list[RubricItem]:
    files = _workspace_files(ws, (".md", ".docx", ".pptx", ".xlsx", ".html", ".py", ".txt", ".png", ".csv", ".json"))
    items = [
        RubricItem("deliverable_exists", "工作区已产出交付文件", bool(files),
                   f"files={[p.name for p in files[:4]]}" if files else "工作区没有产出文件",
                   "按任务要求把结果落盘到工作区"),
        RubricItem("answer_present", "最终回答已生成", bool(str(answer or "").strip()),
                   f"chars={len(str(answer or ''))}", "给出包含产物路径与关键结论的最终回答"),
    ]
    failures = _failure_signals(invocations)
    items.append(RubricItem(
        "no_error_signals", "验证输出无失败信号", not failures,
        "；".join(failures) if failures else "未发现失败输出",
        "修复验证输出中的报错后重新验证",
    ))
    return items


def _document_items(ws: Path | None, task_text: str, plan_hints: list[str], invocations: list[dict[str, Any]]) -> list[RubricItem]:
    items: list[RubricItem] = []
    main = _pick_deliverable(ws, (".docx", ".md", ".markdown"), task_text, plan_hints)
    if main is None:
        return [RubricItem(
            "deliverable_exists", "文档已落盘（docx/md）", False, "工作区未找到 docx/md 文档",
            "用 make_docx 结构化生成文档，或 file_write 写入 .md",
        )]
    items.append(RubricItem("deliverable_exists", "文档已落盘（docx/md）", True, main.name))
    if main.suffix.lower() == ".docx":
        meta = _docx_meta(main)
        text, headings, tables = meta["text"], meta["headings"], meta["tables"]
    else:
        text = _read_text(main)
        headings = re.findall(r"^#{1,6}\s+.+$", text, re.MULTILINE)
        tables = len(re.findall(r"^\s*\|.*\|\s*$", text, re.MULTILINE))
    items.append(RubricItem(
        "structure", "标题/章节层级存在", len(headings) >= 2,
        f"headings={len(headings)}",
        "为文档补充清晰的一级/二级标题结构",
    ))
    try:
        from entelechy.core.deliverable_spec import derive_constraints

        required = list(derive_constraints(task_text, "docx").get("required_sections") or [])
    except Exception:  # noqa: BLE001
        required = []
    if required:
        missing = [s for s in required if s not in text]
        items.append(RubricItem(
            "sections", "用户指定的章节齐全", not missing,
            "缺失：" + "、".join(missing) if missing else "、".join(required),
            "补齐指定章节：" + "、".join(missing),
        ))
    min_chars = _task_int(task_text, [r"不少于\s*(\d+)\s*字", r"至少\s*(\d+)\s*字", r"(\d+)\s*字以上"], 600)
    chars = _cjk_len(text)
    items.append(RubricItem(
        "min_chars", f"正文不少于 {min_chars} 字", chars >= min_chars, f"chars={chars}",
        f"扩写正文至不少于 {min_chars} 字（当前 {chars}）",
    ))
    if _task_mentions(task_text, ("表格", "数据表", "明细表")):
        items.append(RubricItem(
            "tables", "要求的数据表已包含", tables >= 1, f"tables={tables}",
            "在文档中加入真实数据表格（make_docx 的 tables 参数）",
        ))
    if main.suffix.lower() == ".docx":
        # P1: 渲染级视觉 QA（几何审计始终执行；无渲染器时仍按 error 判定）。
        try:
            from entelechy.core.docx_render_audit import audit_docx_render

            audit = audit_docx_render(main)
            issues = list(audit.get("issues") or [])
            errors = [i for i in issues if str(i.get("severity")) == "error"]
            renderer = str(audit.get("renderer") or "none")
            ok = not errors
            if renderer == "none":
                detail = "无可用渲染器（LibreOffice/QuickLook），跳过渲染级检查"
                if errors:
                    detail += "；" + "；".join(str(e.get("message") or "") for e in errors[:2])
            else:
                detail = (
                    f"renderer={renderer}, rendered={audit.get('rendered_pages', 0)}, "
                    f"issues={audit.get('issue_count', 0)}"
                )
                if errors:
                    detail += "；" + "；".join(str(e.get("message") or "") for e in errors[:2])
            items.append(RubricItem(
                "visual_render", "渲染级视觉检查通过", ok, detail,
                "修复文档空白页/表格或图片溢出/无效页边距后重新生成 Word 文档",
            ))
        except Exception as exc:  # noqa: BLE001
            logger.debug("docx render audit skipped in rubric: %s", exc)
    refs = _reference_entries(text)
    markers = _citation_markers(text)
    if refs or markers or _task_mentions(task_text, ("引用", "参考文献", "引注")):
        unresolved = sorted({m for m in markers if m > len(refs)})
        ok = (not markers and not refs) or (bool(refs) and not unresolved)
        detail = f"markers={len(set(markers))}, refs={len(refs)}"
        if unresolved:
            detail += f"；未解析：{unresolved[:6]}"
        items.append(RubricItem(
            "citation_consistency", "引注与参考文献一致", ok, detail,
            "补齐参考文献列表，使 [n] 与条目一一对应",
        ))
    failures = _failure_signals(invocations)
    items.append(RubricItem(
        "no_error_signals", "验证输出无失败信号", not failures,
        "；".join(failures) if failures else "未发现失败输出",
        "按验证输出中的报错修复后重新验证",
    ))
    return items


def _coding_items(ws: Path | None, task_text: str, plan_hints: list[str], invocations: list[dict[str, Any]]) -> list[RubricItem]:
    # Coding tasks share the executable-entry + smoke-after-write checks with
    # the existing app rubric, with a test-run check when the task asks for it.
    items = _app_items(ws, task_text, plan_hints, invocations)
    if _task_mentions(task_text, ("测试", "pytest", "unit test", "test")):
        ran = any(
            str(inv.get("tool_name") or "") in {"shell_execute", "app_check", "code_execute"}
            for inv in _succeeded(invocations)
        )
        items.append(RubricItem(
            "test_run", "已运行测试/验证命令", ran,
            "发现测试/验证调用" if ran else "未发现成功的测试/验证调用",
            "在最后一次修改后运行 pytest/构建/冒烟测试并修复失败",
        ))
    return items


def evaluate_rubric(
    task_type: str,
    *,
    workspace: str | Path | None = None,
    task_text: str = "",
    invocations: Iterable[dict[str, Any]] | None = None,
    plan_hints: Iterable[str] = (),
    answer: str = "",
) -> RubricReport:
    """对本次 run 的真实产物执行分域质量 rubric（永不抛异常）。"""
    key = str(task_type or "general").strip().lower()
    if key not in RUBRIC_TASK_TYPES:
        key = "general"
    ws = Path(str(workspace)).expanduser() if workspace else None
    hints = [str(h) for h in (plan_hints or []) if str(h).strip()]
    invs = _tool_invocations(invocations)
    try:
        if key == "research":
            items = _research_items(ws, task_text, hints, invs)
        elif key == "data":
            items = _data_items(ws, task_text, hints, invs)
        elif key == "app":
            items = _app_items(ws, task_text, hints, invs)
        elif key == "paper":
            items = _paper_items(ws, task_text, hints, invs)
        elif key == "ppt":
            items = _ppt_items(ws, task_text, hints, invs)
        elif key == "document":
            items = _document_items(ws, task_text, hints, invs)
        elif key == "coding":
            items = _coding_items(ws, task_text, hints, invs)
        else:
            items = _general_items(ws, task_text, hints, invs, answer)
    except Exception as exc:  # noqa: BLE001 - rubric must never break delivery
        logger.debug("rubric evaluation failed: %s", exc, exc_info=True)
        items = [RubricItem("rubric_error", "质量自检执行", False, f"{type(exc).__name__}: {exc}",
                            "检查工作区产物后重试")]
    return RubricReport(task_type=key, items=items)


# ---------------------------------------------------------------------------
# optional LLM review (auxiliary, never gating by default)
# ---------------------------------------------------------------------------

_LLM_REVIEW_PROMPT = (
    "你是严格的交付质量评审。根据任务要求与确定性检查结果，指出产物最需要改进的 1-3 个具体问题"
    "（每条不超过 40 字，可执行）。只输出问题清单，不要客套。"
)


async def llm_quality_review(
    gateway: Any,
    task_text: str,
    report: RubricReport,
    *,
    timeout: float = 30.0,
    on_usage: Any = None,
) -> str:
    """LLM 评审（辅助）：返回简短改进建议文本；任何失败返回空串。"""
    import asyncio

    from entelechy.core.model_gateway import normalize_response
    from entelechy.models.llm_adapter import Message

    lines = [f"【任务】{str(task_text or '')[:800]}", "【确定性检查】"]
    for item in report.items:
        lines.append(f"- {'通过' if item.passed else '未通过'} {item.title}：{item.detail}")
    messages = [
        Message(role="system", content=_LLM_REVIEW_PROMPT),
        Message(role="user", content="\n".join(lines)),
    ]
    try:
        if hasattr(gateway, "complete"):
            coro = gateway.complete(messages, None, temperature=0.2, max_tokens=300)
        else:
            coro = gateway(messages, None)
        resp = normalize_response(await asyncio.wait_for(coro, timeout=max(5.0, float(timeout))))
        if on_usage is not None:
            try:
                on_usage(resp)
            except Exception:  # noqa: BLE001
                pass
        return str(resp.content or "").strip()[:600]
    except Exception as exc:  # noqa: BLE001
        logger.debug("llm quality review skipped: %s", exc)
        return ""
