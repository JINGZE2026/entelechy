"""W65 / C9 论文流水线：大纲、引用审计、docx 组装与 rubric 联动测试。"""
from __future__ import annotations

from pathlib import Path

import pytest

from entelechy.core.paper_pipeline import (
    audit_citations,
    build_outline,
    build_paper_docx,
    parse_sections_from_task,
)
from entelechy.core.quality_rubric import evaluate_rubric

TASK = (
    "围绕《检索增强生成对企业知识问答可靠性的影响》写一篇结构完整的中文论文初稿，输出 docx："
    "包含摘要、关键词、引言、相关工作、方法、实验与分析、结论、参考文献八个部分；"
    "参考文献不少于 8 条且格式一致；正文不少于 4000 字；实验部分要有具体数据表格。"
)


def _paper_spec() -> dict:
    sections = [
        {"heading": "摘要", "paragraphs": ["本文研究检索增强生成对企业知识问答可靠性的影响，提出混合检索与证据校验框架。" + "摘要内容。" * 60]},
        {"heading": "关键词", "paragraphs": ["检索增强生成；知识问答；可靠性；证据校验"]},
        {"heading": "引言", "paragraphs": ["企业知识问答面临幻觉与时效问题[1]。" + "背景阐述。" * 200]},
        {"heading": "相关工作", "paragraphs": ["已有研究从检索、重排与校验三方面展开[2][3]。" + "文献梳理。" * 200]},
        {"heading": "方法", "paragraphs": ["本文提出检索-重排-校验三段式框架[4][5]。" + "方法描述。" * 200]},
        {"heading": "实验与分析", "paragraphs": ["在三个企业数据集上验证[6][7]。" + "实验分析。" * 200],
         "table": {"headers": ["方法", "准确率", "无支撑率"], "rows": [["基线", "72.1%", "18.4%"], ["本文", "86.5%", "6.2%"]], "caption": "表 1 实验结果对比"}},
        {"heading": "结论", "paragraphs": ["混合检索与证据校验显著提升可靠性[8][9]。" + "结论总结。" * 120]},
    ]
    references = [
        {"text": "Lewis et al. Retrieval-Augmented Generation. 2020", "url": "https://arxiv.org/abs/2005.11401", "year": "2020"},
        {"text": "Gao et al. RAG Survey. 2024", "url": "https://arxiv.org/abs/2312.10997", "year": "2024"},
        {"text": "Izacard et al. FiD. 2021", "url": "https://arxiv.org/abs/2007.01282", "year": "2021"},
        {"text": "Karpukhin et al. DPR. 2020", "url": "https://arxiv.org/abs/2004.04906", "year": "2020"},
        {"text": "Shi et al. Trustworthy RAG. 2024", "url": "https://doi.org/10.1145/0000001", "year": "2024"},
        {"text": "Chen et al. Self-RAG. 2024", "url": "https://arxiv.org/abs/2310.11511", "year": "2024"},
        {"text": "Asai et al. Self-RAG. 2023", "url": "https://arxiv.org/abs/2310.11511", "year": "2023"},
        {"text": "Liu et al. Lost in the Middle. 2024", "url": "https://arxiv.org/abs/2307.03172", "year": "2024"},
        {"text": "Wang et al. Evaluation of RAG. 2025", "url": "https://arxiv.org/abs/2402.00001", "year": "2025"},
    ]
    return {
        "title": "检索增强生成对企业知识问答可靠性的影响",
        "authors": ["张三", "李四"],
        "institution": "示例大学计算机学院",
        "keywords": ["检索增强生成", "知识问答", "可靠性"],
        "sections": sections,
        "references": references,
    }


def test_parse_sections_from_task_ordered():
    sections = parse_sections_from_task(TASK)
    assert sections == ["摘要", "关键词", "引言", "相关工作", "方法", "实验与分析", "结论", "参考文献"]


def test_build_outline_budgets_and_targets():
    outline = build_outline(
        "检索增强生成对企业知识问答可靠性的影响",
        sections=["摘要", "引言", "方法", "实验与分析", "结论", "参考文献"],
        sources=[{"title": "RAG", "url": "https://arxiv.org/abs/2005.11401", "year": "2020"}],
        min_words=4000,
        min_references=8,
    )
    assert outline["suggested_title"]
    headings = [s["heading"] for s in outline["sections"]]
    assert headings == ["摘要", "引言", "方法", "实验与分析", "结论", "参考文献"]
    by_heading = {s["heading"]: s for s in outline["sections"]}
    assert by_heading["方法"]["word_budget"] > by_heading["摘要"]["word_budget"]
    assert by_heading["方法"]["citation_target"] >= 2
    assert by_heading["参考文献"]["word_budget"] == 0
    assert outline["citation_targets"][0]["url"] == "https://arxiv.org/abs/2005.11401"
    assert outline["abstract_points"] and outline["writing_rules"]


def test_audit_citations_detects_inconsistency():
    refs = ["a", "b", "c"]
    ok = audit_citations("x[1] y[2] z[1]", refs)
    assert ok["consistent"] is True
    assert ok["uncited_references"] == [3]
    bad = audit_citations("x[1] y[4]", refs)
    assert bad["missing_references"] == [4]
    assert bad["consistent"] is False
    assert bad["used_labels"] == [1, 4]


def test_build_paper_docx_structure_and_rubric(tmp_path):
    out = tmp_path / "paper.docx"
    res = build_paper_docx(_paper_spec(), out)
    assert res["success"] is True, res
    assert out.is_file() and out.stat().st_size > 5000
    stats = res["stats"]
    assert stats["sections"] == 7
    assert stats["references"] == 9
    assert stats["tables"] == 1
    assert stats["chars"] >= 4000
    assert res["citation_audit"]["consistent"] is True
    assert res["citation_audit"]["missing_references"] == []
    assert not res["warnings"]

    rep = evaluate_rubric("paper", workspace=tmp_path, task_text=TASK)
    assert rep.passed, [i.to_dict() for i in rep.failed_items]
    ids = {i.id for i in rep.items}
    assert {"sections", "min_chars", "references", "data_table", "citation_consistency"} <= ids


def test_build_paper_docx_warns_on_missing_reference(tmp_path):
    spec = _paper_spec()
    spec["sections"][2]["paragraphs"] = ["引用了不存在的文献[12]。"]
    spec["references"] = spec["references"][:2]
    res = build_paper_docx(spec, tmp_path / "bad.docx")
    assert res["success"] is True
    assert 12 in res["citation_audit"]["missing_references"]
    assert any("不存在的参考文献编号" in w for w in res["warnings"])
    assert any("参考文献仅 2 条" in w for w in res["warnings"])


def test_build_paper_docx_validation_errors(tmp_path):
    assert build_paper_docx({"title": "", "sections": [{"heading": "引言", "paragraphs": ["x"]}]}, tmp_path / "a.docx")["success"] is False
    assert build_paper_docx({"title": "T", "sections": []}, tmp_path / "b.docx")["success"] is False


def test_paper_tools_registered():
    from entelechy.config import ToolConfig
    from entelechy.tools import register_builtin_tools
    from entelechy.tools.registry import ToolRegistry

    registry = ToolRegistry(ToolConfig())
    register_builtin_tools(registry)
    for name in ("paper_outline", "paper_build"):
        spec = registry.get(name)
        assert spec is not None and spec.metadata_complete is True
    assert registry.get("paper_outline").read_only is True
    assert "core" in registry.get("paper_build").profiles
    from entelechy.core.planner_contracts import contract_for

    assert "paper_build" in contract_for("paper")


@pytest.mark.asyncio
async def test_paper_build_tool_handler_end_to_end(tmp_path):
    """Invoke the registered paper_build handler through the registry."""
    from entelechy.config import ToolConfig
    from entelechy.tools import register_builtin_tools
    from entelechy.tools.registry import ToolRegistry

    registry = ToolRegistry(ToolConfig())
    register_builtin_tools(registry)
    spec = registry.get("paper_build")
    result = await spec.handler(
        title="测试论文", sections=[{"heading": "引言", "paragraphs": ["正文[1]。"]}],
        references=["Ref A"], filename="out_paper.docx",
        context={"workspace": str(tmp_path)},
    )
    assert result["success"] is True, result
    assert (tmp_path / "out_paper.docx").is_file()
    assert result["citation_audit"]["consistent"] is True
