"""W85: PPTX 数字一致性校验忽略页码与图表/表格数据（修复误报导致的重复授权循环）。"""
from __future__ import annotations

import uuid

from pptx import Presentation
from pptx.util import Inches

from entelechy.artifacts import verify_artifact_file
from entelechy.generated import get_generated_dir


def _make_pptx(*, extra_bullet: str | None = None) -> str:
    gen = get_generated_dir()
    gen.mkdir(parents=True, exist_ok=True)
    name = f"w85_numbers_{uuid.uuid4().hex[:6]}.pptx"
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "季度经营复盘"
    box = slide.shapes.add_textbox(Inches(0.8), Inches(1.8), Inches(8), Inches(1.2))
    lines = ["营收 1280 万元，利润 230 万元"]
    if extra_bullet:
        lines.append(extra_bullet)
    box.text_frame.text = "\n".join(lines)
    # 页码/页脚：属于版式元素，不应被当作正文事实
    footer = slide.shapes.add_textbox(Inches(10.5), Inches(6.8), Inches(2), Inches(0.4))
    footer.text_frame.text = "2 / 11"
    footer2 = slide.shapes.add_textbox(Inches(0.6), Inches(6.8), Inches(2), Inches(0.4))
    footer2.text_frame.text = "Page 3 of 11"
    # 表格数据（图表类数据）：数值不一定出现在检索来源中
    table = slide.shapes.add_table(2, 2, Inches(0.8), Inches(3.2), Inches(6), Inches(1.2)).table
    table.cell(0, 0).text = "区域"
    table.cell(0, 1).text = "分数线"
    table.cell(1, 0).text = "华东"
    table.cell(1, 1).text = "388"
    prs.save(str(gen / name))
    return name


class TestPptxNumberVerificationScope:
    def test_page_numbers_and_table_values_do_not_trigger_mismatch(self):
        name = _make_pptx()
        result = verify_artifact_file(
            name,
            source_text="营收 1280 万元，利润 230 万元。",
            strict_numbers=True,
        )
        assert result["verified_success"] is True, result
        numbers = next(c for c in result["checks"] if c["id"] == "numbers")
        assert numbers["status"] == "pass"
        assert numbers["unmatched"] == []
        # 页码与表格数字不进入 unmatched；表格数字仍记录为被忽略的可视化数据
        assert "11" not in numbers["doc_numbers"]
        assert "388" in numbers["ignored_visual_numbers"]
        assert "11" not in numbers.get("ignored_visual_numbers", [])

    def test_expected_numbers_can_still_match_table_values(self):
        name = _make_pptx()
        result = verify_artifact_file(
            name,
            expected_numbers=["388"],
            source_text="营收 1280 万元，利润 230 万元。",
            strict_numbers=True,
        )
        assert result["verified_success"] is True, result
        numbers = next(c for c in result["checks"] if c["id"] == "numbers")
        assert numbers["missing"] == []
        assert numbers["unmatched"] == []

    def test_toc_ordinal_numbers_are_ignored_but_body_numbers_stay_checked(self):
        gen = get_generated_dir()
        gen.mkdir(parents=True, exist_ok=True)
        name = f"w85_toc_{uuid.uuid4().hex[:6]}.pptx"
        prs = Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[1])
        slide.shapes.title.text = "目录"
        for i, (ordinal, label_text) in enumerate((("1", "学校概况"), ("2", "办学历史"), ("3", "特色专业")), start=1):
            box = slide.shapes.add_textbox(Inches(1.0), Inches(1.6 + i * 0.5), Inches(0.6), Inches(0.4))
            box.text_frame.text = ordinal
            label = slide.shapes.add_textbox(Inches(1.8), Inches(1.6 + i * 0.5), Inches(6.0), Inches(0.4))
            label.text_frame.text = label_text
        prs.save(str(gen / name))
        result = verify_artifact_file(
            name,
            source_text="营收 1280 万元，利润 230 万元。",
            strict_numbers=True,
        )
        # TOC 序号不参与数字比对，因此不会被误报为 number_mismatch。
        assert result["verified_success"] is True, result
        numbers = next(c for c in result["checks"] if c["id"] == "numbers")
        assert numbers["unmatched"] == []

    def test_narrative_number_mismatch_is_still_detected(self):
        name = _make_pptx(extra_bullet="利润 9999 万元")
        result = verify_artifact_file(
            name,
            source_text="营收 1280 万元，利润 230 万元。",
            strict_numbers=True,
        )
        assert result["verdict"] == "fail"
        assert "number_mismatch" in result["failure_categories"]
        numbers = next(c for c in result["checks"] if c["id"] == "numbers")
        assert "9999" in numbers["unmatched"]
