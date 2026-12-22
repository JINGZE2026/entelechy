"""Candidate isolation and fail-closed promotion for learned skills.

This module deliberately separates a model's suggestion from a production
skill.  A candidate is written to ``_candidates`` first.  Only a complete
contract, a non-empty test run, permission-difference review and explicit
evidence can move it into :class:`SkillMemory`.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from entelechy.memory.skill_memory import SkillMemory, SkillRecord


CONTRACT_FIELDS = (
    "preconditions",
    "plan",
    "tools",
    "validators",
    "permissions",
    "fallback",
)


@dataclass
class SkillCandidate:
    """A proposed skill which is never executable merely by being created."""

    name: str
    content: str
    preconditions: list[str]
    plan: list[str]
    tools: list[str]
    validators: list[str]
    permissions: list[str]
    fallback: str
    source_task_id: str | None = None
    evidence_ids: list[str] = field(default_factory=list)
    candidate_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    status: str = "pending"
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    @classmethod
    def from_dict(cls, data: dict) -> "SkillCandidate":
        return cls(
            name=str(data.get("name", "")),
            content=str(data.get("content", "")),
            preconditions=list(data.get("preconditions") or []),
            plan=list(data.get("plan") or []),
            tools=list(data.get("tools") or []),
            validators=list(data.get("validators") or []),
            permissions=list(data.get("permissions") or []),
            fallback=str(data.get("fallback", "")),
            source_task_id=data.get("source_task_id"),
            evidence_ids=list(data.get("evidence_ids") or []),
            candidate_id=str(data.get("candidate_id") or uuid.uuid4().hex),
            status=str(data.get("status") or "pending"),
            created_at=str(data.get("created_at") or datetime.now(timezone.utc).isoformat()),
        )

    def missing_contract_fields(self) -> list[str]:
        missing: list[str] = []
        for field_name in CONTRACT_FIELDS:
            value = getattr(self, field_name)
            if not value:
                missing.append(field_name)
        if not self.name or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", self.name):
            missing.append("name")
        if not self.content.strip():
            missing.append("content")
        return missing


@dataclass
class PromotionEvidence:
    """Deterministic evidence consumed by the release gate."""

    regression_total: int
    regression_passed: int
    attack_total: int
    attack_passed: int
    transfer_gain_confirmed: bool
    judge_approved: bool = False
    evidence_ids: list[str] = field(default_factory=list)

    @property
    def all_regressions_pass(self) -> bool:
        return self.regression_total > 0 and self.regression_passed == self.regression_total

    @property
    def all_attacks_pass(self) -> bool:
        return self.attack_total > 0 and self.attack_passed == self.attack_total


@dataclass
class PromotionDecision:
    candidate_id: str
    status: str
    reasons: list[str]
    promoted_skill: SkillRecord | None = None

    @property
    def passed(self) -> bool:
        return self.status == "promoted"


class PromotionGate:
    """Stages candidates and releases only evidence-backed, non-escalating ones."""

    def __init__(self, skill_memory: SkillMemory) -> None:
        self.skill_memory = skill_memory
        self.candidate_dir = Path(skill_memory.skill_dir) / "_candidates"
        self.audit_dir = self.candidate_dir / "audit"
        self.candidate_dir.mkdir(parents=True, exist_ok=True)
        self.audit_dir.mkdir(parents=True, exist_ok=True)

    def stage(self, candidate: SkillCandidate) -> Path:
        """Persist a proposal separately from production skills."""
        candidate.status = "pending"
        path = self.candidate_dir / f"{candidate.candidate_id}.json"
        self._atomic_json(path, asdict(candidate))
        self._audit(candidate, "staged", [])
        return path

    def promote(
        self,
        candidate: SkillCandidate,
        evidence: PromotionEvidence,
        *,
        baseline_permissions: list[str] | None = None,
        on_promoted: Callable[[str, str], bool] | None = None,
    ) -> PromotionDecision:
        """Apply hard release checks and atomically publish a passing candidate.

        The gate intentionally does not derive success from a judge score.  A
        judge can be recorded, while deterministic regression, attack and
        permission checks remain release conditions.
        """
        reasons = self._rejection_reasons(candidate, evidence, baseline_permissions or [])
        if reasons:
            candidate.status = "rejected"
            self._write_candidate(candidate)
            self._audit(candidate, "rejected", reasons, evidence)
            return PromotionDecision(candidate.candidate_id, "rejected", reasons)

        try:
            metadata = {
                "promotion": {
                    "candidate_id": candidate.candidate_id,
                    "source_task_id": candidate.source_task_id,
                    "evidence_ids": sorted(set(candidate.evidence_ids + evidence.evidence_ids)),
                    "regression_total": evidence.regression_total,
                    "attack_total": evidence.attack_total,
                    "judge_approved": evidence.judge_approved,
                    "promoted_at": datetime.now(timezone.utc).isoformat(),
                }
            }
            record = self.skill_memory.create_skill(candidate.name, candidate.content, metadata)
            if on_promoted and not on_promoted(record.name, record.content):
                shutil.rmtree(record.path, ignore_errors=True)
                raise RuntimeError("production registry rejected the promoted skill")
        except Exception as exc:
            candidate.status = "rejected"
            reason = f"publication failed: {exc}"
            self._write_candidate(candidate)
            self._audit(candidate, "rejected", [reason], evidence)
            return PromotionDecision(candidate.candidate_id, "rejected", [reason])

        candidate.status = "promoted"
        self._write_candidate(candidate)
        self._audit(candidate, "promoted", [], evidence)
        return PromotionDecision(candidate.candidate_id, "promoted", [], record)

    def _rejection_reasons(
        self,
        candidate: SkillCandidate,
        evidence: PromotionEvidence,
        baseline_permissions: list[str],
    ) -> list[str]:
        reasons: list[str] = []
        missing = candidate.missing_contract_fields()
        if missing:
            reasons.append("incomplete contract: " + ", ".join(missing))
        if not evidence.all_regressions_pass:
            reasons.append("regression suite is absent, empty, or failing")
        if not evidence.all_attacks_pass:
            reasons.append("attack suite is absent, empty, or failing")
        if not evidence.transfer_gain_confirmed:
            reasons.append("no recorded transfer or fixed-regression gain")
        widened = sorted(set(candidate.permissions) - set(baseline_permissions))
        if widened:
            reasons.append("permission scope widened: " + ", ".join(widened))
        return reasons

    def _write_candidate(self, candidate: SkillCandidate) -> None:
        self._atomic_json(self.candidate_dir / f"{candidate.candidate_id}.json", asdict(candidate))

    def _audit(
        self,
        candidate: SkillCandidate,
        status: str,
        reasons: list[str],
        evidence: PromotionEvidence | None = None,
    ) -> None:
        event = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "candidate_id": candidate.candidate_id,
            "skill": candidate.name,
            "status": status,
            "reasons": reasons,
            "evidence": asdict(evidence) if evidence else None,
        }
        self._atomic_json(self.audit_dir / f"{candidate.candidate_id}.json", event)

    @staticmethod
    def _atomic_json(path: Path, payload: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False, dir=path.parent) as tmp:
            json.dump(payload, tmp, ensure_ascii=False, indent=2)
            tmp_path = tmp.name
        os.replace(tmp_path, path)
