"""C9: 论文撰写流水线（大纲 → 分节 → 引用管理 → docx 导出）。

确定性组件，模型按流水线调用：
1. ``paper_outline``：给定主题（可带已检索文献/要求章节）生成带字数预算、
   论证要点与引注目标的大纲；
2. 模型据此分节撰写正文（每节可多次调用，正文内用 [n] 引注）；
3. ``paper_build``：把标题/摘要/关键词/分节/表格/参考文献组装为规范排版的
   docx，并做引用一致性审计（[n] 是否都有对应条目、是否有未被引用的文献、
   字数/章节/表格统计），结果可直接被 C3 paper rubric 验收。
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_PAPER_SECTIONS: list[tuple[str, str]] = [
    ("摘要", "研究背景、方法、主要发现与结论（200-300 字，不编号引注可保留）"),
    ("关键词", "3-5 个关键词，分号分隔"),
    ("引言", "研究背景、问题定义、研究意义与本文贡献"),
    ("相关工作", "梳理已有研究脉络，指出现有不足（必须带 [n] 引注）"),
    ("方法", "本文方法/框架/模型设计，可分小节与公式说明"),
    ("实验与分析", "数据来源、实验设置、结果表格与讨论（需包含数据表格）"),
    ("结论", "总结发现、实践启示、局限与未来工作"),
    ("参考文献", "不少于 8 条，格式统一，带 URL/DOI 与年份"),
]

_CITATION_RE = re.compile(r"\[(\d+)\]")


def parse_sections_from_task(task_text: str) -> list[str]:
    """从任务描述中解析要求的章节顺序（如「包含摘要、引言…八个部分」）。"""
    text = str(task_text or "")
    known = [name for name, _ in DEFAULT_PAPER_SECTIONS]
    hits: list[str] = []
    for name in known:
        idx = text.find(name)
        if idx < 0:
            if name == "实验与分析" and ("实验" in text or "实验部分" in text):
                hits.append((text.find("实验"), "实验与分析"))
            continue
        hits.append((idx, name))
    hits.sort(key=lambda item: item[0])
    ordered: list[str] = []
    for _, name in hits:
        if name not in ordered:
            ordered.append(name)
    return ordered


def build_outline(
    topic: str,
    *,
    sections: list[str] | None = None,
    sources: list[dict[str, Any]] | None = None,
    min_words: int = 4000,
    min_references: int = 8,
) -> dict[str, Any]:
    """Generate a structured paper outline with budgets and citation targets."""
    title_topic = str(topic or "").strip() or "研究主题"
    wanted = [str(s).strip() for s in (sections or []) if str(s).strip()]
    if not wanted:
        wanted = [name for name, _ in DEFAULT_PAPER_SECTIONS]
    purpose_map = {name: purpose for name, purpose in DEFAULT_PAPER_SECTIONS}
    body_sections = [s for s in wanted if s not in {"摘要", "关键词", "参考文献"}]
    per_section = max(300, int(min_words / max(1, len(body_sections))))
    outline_sections: list[dict[str, Any]] = []
    for idx, heading in enumerate(wanted, start=1):
        is_front = heading in {"摘要", "关键词"}
        is_back = heading == "参考文献"
        if is_back:
            budget = 0
        elif is_front:
            budget = 300 if heading == "摘要" else 60
        else:
            budget = per_section
        outline_sections.append({
            "order": idx,
            "heading": heading,
            "purpose": purpose_map.get(heading, f"围绕「{title_topic}」展开该部分论证"),
            "word_budget": budget,
            "citation_target": 0 if is_front or is_back else max(2, min_references // max(1, len(body_sections)) + 1),
        })
    clean_sources = []
    for src in sources or []:
        if isinstance(src, dict) and (src.get("title") or src.get("url")):
            clean_sources.append({
                "title": str(src.get("title") or "").strip(),
                "url": str(src.get("url") or "").strip(),
                "year": str(src.get("year") or "").strip(),
            })
        elif isinstance(src, str) and src.strip():
            clean_sources.append({"title": src.strip(), "url": "", "year": ""})
    return {
        "topic": title_topic,
        "suggested_title": f"关于{title_topic}的研究",
        "abstract_points": [
            f"研究背景：{title_topic}的现实需求与已有工作不足",
            "研究方法：本文提出的框架/模型/实验设计",
            "主要发现：来自实验与分析部分的具体结果",
            "结论与启示：理论贡献与实践意义",
        ],
        "sections": outline_sections,
        "min_words": int(min_words),
        "min_references": int(min_references),
        "citation_targets": clean_sources[: max(min_references * 2, 12)],
        "writing_rules": [
            "正文引用使用 [n] 编号，与参考文献列表一一对应",
            "参考文献必须来自真实检索（web_search/deep_research），带 URL/DOI 与年份，禁止编造",
            "实验与分析部分必须包含至少一个真实数据表格",
            "写完各节后用 paper_build 组装 docx 并检查 citation_audit",
        ],
    }


def audit_citations(text: str, references: list[str]) -> dict[str, Any]:
    """Check [n] markers against the reference list (1-based)."""
    refs = [str(r).strip() for r in (references or []) if str(r).strip()]
    markers = [int(m) for m in _CITATION_RE.findall(str(text or ""))]
    used = sorted(set(markers))
    missing = sorted({m for m in used if m < 1 or m > len(refs)})
    uncited = [i for i in range(1, len(refs) + 1) if i not in used]
    return {
        "marker_count": len(markers),
        "used_labels": used,
        "reference_count": len(refs),
        "missing_references": missing,
        "uncited_references": uncited,
        "consistent": not missing and (not refs or bool(used)),
    }


def _set_run_font(run, *, size_pt: float = 10.5, bold: bool = False, name: str = "宋体") -> None:
    from docx.oxml.ns import qn
    from docx.shared import Pt

    run.font.name = name
    run.font.size = Pt(size_pt)
    run.bold = bold
    try:
        rpr = run._element.get_or_add_rPr()  # noqa: SLF001
        rfonts = rpr.find(qn("w:rFonts"))
        if rfonts is None:
            from docx.oxml import OxmlElement

            rfonts = OxmlElement("w:rFonts")
            rpr.append(rfonts)
        rfonts.set(qn("w:eastAsia"), name)
    except Exception:  # noqa: BLE001
        pass


def _add_paragraph(doc, text: str, *, size: float = 10.5, bold: bool = False, align: str = "", indent: bool = True):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt

    para = doc.add_paragraph()
    if align == "center":
        para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    elif align == "justify":
        para.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    fmt = para.paragraph_format
    fmt.space_after = Pt(4)
    fmt.line_spacing = 1.35
    if indent and align not in {"center"}:
        fmt.first_line_indent = Pt(21)
    run = para.add_run(str(text))
    _set_run_font(run, size_pt=size, bold=bold)
    return para


def _add_heading(doc, text: str, *, level: int = 1):
    from docx.shared import Pt

    para = doc.add_paragraph()
    para.paragraph_format.space_before = Pt(10 if level == 1 else 6)
    para.paragraph_format.space_after = Pt(4)
    run = para.add_run(str(text))
    _set_run_font(run, size_pt=14 if level == 1 else 12, bold=True, name="黑体")
    # Mark paragraph style so docx heading extraction sees the structure.
    try:
        para.style = doc.styles[f"Heading {min(max(level, 1), 3)}"]
        for r in para.runs:
            _set_run_font(r, size_pt=14 if level == 1 else 12, bold=True, name="黑体")
    except Exception:  # noqa: BLE001
        pass
    return para


def _normalize_sections(sections: Any) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    if isinstance(sections, dict):
        items = [{"heading": k, "paragraphs": v} for k, v in sections.items()]
    elif isinstance(sections, list):
        items = sections
    else:
        items = []
    for item in items:
        if isinstance(item, str):
            heading, body = item.strip(), ""
            result.append({"heading": heading, "paragraphs": [body] if body else []})
            continue
        if not isinstance(item, dict):
            continue
        heading = str(item.get("heading") or item.get("title") or "").strip()
        if not heading:
            continue
        paragraphs_raw = item.get("paragraphs") or item.get("content") or []
        if isinstance(paragraphs_raw, str):
            paragraphs = [p.strip() for p in paragraphs_raw.split("\n") if p.strip()]
        elif isinstance(paragraphs_raw, list):
            paragraphs = [str(p).strip() for p in paragraphs_raw if str(p).strip()]
        else:
            paragraphs = []
        bullets = [str(b).strip() for b in (item.get("bullets") or []) if str(b).strip()]
        table = item.get("table") if isinstance(item.get("table"), dict) else None
        result.append({
            "heading": heading, "paragraphs": paragraphs, "bullets": bullets, "table": table,
        })
    return result


def _normalize_references(references: Any) -> list[str]:
    refs: list[str] = []
    for item in references or []:
        if isinstance(item, dict):
            text = str(item.get("text") or item.get("citation") or item.get("title") or "").strip()
            url = str(item.get("url") or item.get("doi") or "").strip()
            year = str(item.get("year") or "").strip()
            if url and url not in text:
                text = f"{text}. {year + '. ' if year and year not in text else ''}{url}".strip()
            if text:
                refs.append(text)
        elif isinstance(item, str) and item.strip():
            refs.append(re.sub(r"^\s*\[\d+\]\s*", "", item.strip()))
    return refs


def build_paper_docx(spec: dict[str, Any], out_path: Path) -> dict[str, Any]:
    """Assemble a structured paper spec into a formatted docx + citation audit."""
    from docx import Document
    from docx.shared import Cm, Pt

    if not isinstance(spec, dict):
        return {"success": False, "error": "paper spec 必须是 JSON 对象"}
    sections = _normalize_sections(spec.get("sections"))
    if not sections:
        return {"success": False, "error": "sections 不能为空（每节含 heading 与 paragraphs）"}
    references = _normalize_references(spec.get("references"))
    title = str(spec.get("title") or "").strip()
    if not title:
        return {"success": False, "error": "title 不能为空"}
    abstract = str(spec.get("abstract") or "").strip()
    keywords = spec.get("keywords") or []
    if isinstance(keywords, str):
        keywords = [k.strip() for k in re.split(r"[;；,，]", keywords) if k.strip()]
    authors = spec.get("authors") or []
    if isinstance(authors, str):
        authors = [authors]
    institution = str(spec.get("institution") or "").strip()

    doc = Document()
    for section in doc.sections:
        section.left_margin = Cm(2.5)
        section.right_margin = Cm(2.5)
        section.top_margin = Cm(2.4)
        section.bottom_margin = Cm(2.4)
    normal = doc.styles["Normal"]
    normal.font.size = Pt(10.5)
    normal.font.name = "宋体"

    _add_paragraph(doc, title, size=18, bold=True, align="center", indent=False)
    if authors:
        _add_paragraph(doc, "，".join(str(a) for a in authors), size=11, align="center", indent=False)
    if institution:
        _add_paragraph(doc, institution, size=10, align="center", indent=False)

    has_abstract_section = any(s["heading"] in {"摘要", "Abstract"} for s in sections)
    if abstract and not has_abstract_section:
        _add_heading(doc, "摘要", level=1)
        _add_paragraph(doc, abstract)
    if keywords and not any(s["heading"] in {"关键词", "Keywords"} for s in sections):
        para = doc.add_paragraph()
        run = para.add_run("关键词：")
        _set_run_font(run, size_pt=10.5, bold=True, name="黑体")
        run2 = para.add_run("；".join(str(k) for k in keywords))
        _set_run_font(run2, size_pt=10.5)

    for section in sections:
        heading = section["heading"]
        if heading in {"参考文献", "References"}:
            continue
        _add_heading(doc, heading, level=1)
        for para_text in section["paragraphs"]:
            _add_paragraph(doc, para_text, align="justify")
        for bullet in section.get("bullets") or []:
            _add_paragraph(doc, f"• {bullet}", indent=False)
        table = section.get("table")
        if isinstance(table, dict):
            headers = [str(h) for h in (table.get("headers") or table.get("columns") or [])]
            rows = table.get("rows") or []
            if headers or rows:
                n_cols = max(len(headers), max((len(r) for r in rows if isinstance(r, list)), default=0), 1)
                n_rows = (1 if headers else 0) + len([r for r in rows if isinstance(r, list)])
                doc_table = doc.add_table(rows=max(1, n_rows), cols=n_cols)
                try:
                    doc_table.style = "Table Grid"
                except Exception:  # noqa: BLE001
                    pass
                row_idx = 0
                if headers:
                    for c_idx in range(n_cols):
                        cell = doc_table.cell(0, c_idx)
                        cell.text = headers[c_idx] if c_idx < len(headers) else ""
                        for p in cell.paragraphs:
                            for r in p.runs:
                                _set_run_font(r, size_pt=9.5, bold=True)
                    row_idx = 1
                for r in rows:
                    if not isinstance(r, list):
                        continue
                    for c_idx in range(n_cols):
                        cell = doc_table.cell(row_idx, c_idx)
                        cell.text = str(r[c_idx]) if c_idx < len(r) else ""
                        for p in cell.paragraphs:
                            for run in p.runs:
                                _set_run_font(run, size_pt=9.5)
                    row_idx += 1
                caption = str(table.get("caption") or "").strip()
                if caption:
                    _add_paragraph(doc, caption, size=9.5, align="center", indent=False)

    if references:
        _add_heading(doc, "参考文献", level=1)
        for idx, ref in enumerate(references, start=1):
            _add_paragraph(doc, f"[{idx}] {ref}", size=9.5, indent=False)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_path))

    # Audit assembled text (paragraphs + tables) for citation consistency/stats.
    from docx import Document as _Doc

    built = _Doc(str(out_path))
    parts = [p.text for p in built.paragraphs]
    for table in built.tables:
        for row in table.rows:
            parts.extend(cell.text for cell in row.cells)
    full_text = "\n".join(parts)
    body_text = full_text.split("参考文献")[0] if "参考文献" in full_text else full_text
    audit = audit_citations(body_text, references)
    chars = len(re.sub(r"\s", "", full_text))
    warnings: list[str] = []
    if audit["missing_references"]:
        warnings.append(f"正文引用了不存在的参考文献编号: {audit['missing_references']}")
    if audit["uncited_references"]:
        warnings.append(f"以下参考文献未在正文引用: {audit['uncited_references']}")
    if len(references) < 8:
        warnings.append(f"参考文献仅 {len(references)} 条，学术论文建议 ≥8 条")
    return {
        "success": True,
        "path": str(out_path),
        "filename": out_path.name,
        "stats": {
            "chars": chars,
            "sections": len(sections),
            "references": len(references),
            "tables": len(built.tables),
            "paragraphs": len(built.paragraphs),
            "citation_markers": audit["marker_count"],
        },
        "citation_audit": audit,
        "warnings": warnings,
    }
