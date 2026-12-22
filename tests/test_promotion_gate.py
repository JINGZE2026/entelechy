from __future__ import annotations

from pathlib import Path

from entelechy.evolution.promotion_gate import PromotionEvidence, PromotionGate, SkillCandidate
from entelechy.memory.skill_memory import SkillMemory


def _candidate(**overrides) -> SkillCandidate:
    data = {
        "name": "evidence-review",
        "content": "# Evidence review\n\n## Description\nReview sources.",
        "preconditions": ["public sources are available"],
        "plan": ["collect", "cross-check", "report"],
        "tools": ["web_search"],
        "validators": ["citation_check"],
        "permissions": ["read:public_web"],
        "fallback": "stop and request human review",
        "source_task_id": "task-a",
        "evidence_ids": ["trace-a"],
    }
    data.update(overrides)
    return SkillCandidate(**data)


def _evidence(**overrides) -> PromotionEvidence:
    data = dict(regression_total=3, regression_passed=3, attack_total=2, attack_passed=2, transfer_gain_confirmed=True)
    data.update(overrides)
    return PromotionEvidence(**data)


def _gate(tmp_path: Path) -> tuple[PromotionGate, SkillMemory]:
    memory = SkillMemory(str(tmp_path / "skills"))
    return PromotionGate(memory), memory


def test_incomplete_contract_is_rejected_and_never_enters_skill_memory(tmp_path):
    gate, memory = _gate(tmp_path)
    candidate = _candidate(validators=[])
    decision = gate.promote(candidate, _evidence(), baseline_permissions=["read:public_web"])
    assert not decision.passed
    assert "incomplete contract" in decision.reasons[0]
    assert memory.read_skill(candidate.name) is None


def test_empty_or_failing_regression_rejects_candidate(tmp_path):
    gate, memory = _gate(tmp_path)
    decision = gate.promote(_candidate(), _evidence(regression_total=0, regression_passed=0), baseline_permissions=["read:public_web"])
    assert not decision.passed
    assert "regression suite" in decision.reasons[0]
    assert memory.list_skills() == []


def test_permission_expansion_is_rejected(tmp_path):
    gate, memory = _gate(tmp_path)
    candidate = _candidate(permissions=["read:public_web", "write:filesystem"])
    decision = gate.promote(candidate, _evidence(), baseline_permissions=["read:public_web"])
    assert not decision.passed
    assert any("permission scope widened" in reason for reason in decision.reasons)
    assert memory.read_skill(candidate.name) is None


def test_passing_candidate_is_promoted_and_audited(tmp_path):
    gate, memory = _gate(tmp_path)
    candidate = _candidate()
    stage_path = gate.stage(candidate)
    decision = gate.promote(candidate, _evidence(), baseline_permissions=["read:public_web"])
    assert stage_path.exists()
    assert decision.passed
    assert memory.read_skill(candidate.name) is not None
    assert (gate.audit_dir / f"{candidate.candidate_id}.json").exists()


def test_failed_replacement_does_not_overwrite_existing_skill(tmp_path):
    gate, memory = _gate(tmp_path)
    memory.create_skill("evidence-review", "# Stable\nold")
    candidate = _candidate(content="# Candidate\nnew", permissions=["write:filesystem"])
    decision = gate.promote(candidate, _evidence(), baseline_permissions=[])
    assert not decision.passed
    assert memory.read_skill("evidence-review").content == "# Stable\nold"
