"""Independent QualityGate / RepairLoop contracts."""
from __future__ import annotations

from entelechy.core.quality_gate import QualityGate, RepairLoop
from entelechy.core.quality_rubric import RubricItem, RubricReport


def test_quality_gate_returns_domain_report(tmp_path):
    report = QualityGate().evaluate(
        "ppt", workspace=str(tmp_path), task_text="做一份 PPT", invocations=[],
    )

    assert report.task_type == "ppt"
    assert report.passed is False


def test_repair_loop_uses_budget_and_failed_items():
    report = RubricReport(
        task_type="ppt",
        items=[RubricItem("sections", "章节", False, "缺风险", "补风险页")],
    )
    loop = RepairLoop(max_attempts=2)

    assert loop.can_repair(0) is True
    assert loop.can_repair(2) is False
    feedback = loop.feedback(report, 1)
    assert "补风险页" in feedback
    assert "1/2" in feedback
