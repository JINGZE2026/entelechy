"""Isolated skill candidate staging, snapshot and rollback helpers (W14).

Candidates live only under ``<skill_dir>/_candidates`` and never enter the
production registry until PromotionGate promotes them with explicit evidence.
Rollback removes (or restores the pre-promotion snapshot of) the active skill.
"""
from __future__ import annotations

import json
import shutil
import time
import uuid
from pathlib import Path
from typing import Any

from entelechy.evolution.promotion_gate import PromotionGate, SkillCandidate
from entelechy.memory.skill_memory import SkillMemory


def _safe_name(name: str) -> str:
    raw = (name or "").strip()
    if not raw or "/" in raw or "\\" in raw or raw in {".", ".."}:
        raise ValueError("非法技能名称")
    return raw


def stage_candidate(
    skill_dir: str,
    *,
    name: str,
    content: str,
    evidence_ids: list[str] | None = None,
    source_task_id: str | None = None,
    plan: str = "",
    preconditions: list[str] | None = None,
    tools: list[str] | None = None,
    validators: list[str] | None = None,
    permissions: list[str] | None = None,
    fallback: str = "",
) -> dict[str, Any]:
    safe = _safe_name(name)
    if not (content or "").strip():
        raise ValueError("候选技能 content 不能为空")
    skm = SkillMemory(skill_dir=skill_dir)
    gate = PromotionGate(skm)
    candidate = SkillCandidate(
        candidate_id=f"cand-{uuid.uuid4().hex[:10]}",
        name=safe,
        content=content,
        preconditions=list(preconditions or []),
        plan=plan,
        tools=list(tools or []),
        validators=list(validators or []),
        permissions=list(permissions or []),
        fallback=fallback,
        source_task_id=source_task_id,
        evidence_ids=[str(e) for e in (evidence_ids or []) if str(e).strip()],
    )
    path = gate.stage(candidate)
    # Isolation guarantee: staging only writes under _candidates and never
    # creates or overwrites the active skill directory.
    active = Path(skill_dir) / safe
    data = json.loads(path.read_text(encoding="utf-8"))
    return {**data, "isolated": True, "active_exists": active.exists(), "candidate_path": str(path)}


def snapshot_before_promote(skill_dir: str, skill_name: str, candidate_id: str) -> str | None:
    """Snapshot an existing active skill before promotion so rollback can restore it."""
    active = Path(skill_dir) / _safe_name(skill_name)
    if not active.is_dir():
        return None
    snap_dir = Path(skill_dir) / "_candidates" / "rollback" / candidate_id
    snap_dir.mkdir(parents=True, exist_ok=True)
    target = snap_dir / "skill"
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(active, target)
    meta = {"candidate_id": candidate_id, "skill": skill_name, "created_at": time.time()}
    (snap_dir / "snapshot.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return str(target)


def read_candidate(skill_dir: str, candidate_id: str) -> tuple[Path, dict[str, Any]]:
    if not candidate_id or Path(candidate_id).name != candidate_id:
        raise ValueError("非法 candidate_id")
    path = Path(skill_dir) / "_candidates" / f"{candidate_id}.json"
    if not path.is_file():
        raise FileNotFoundError(candidate_id)
    return path, json.loads(path.read_text(encoding="utf-8"))


def rollback_promoted_candidate(skill_dir: str, candidate_id: str) -> dict[str, Any]:
    """Rollback a promoted candidate: restore snapshot if present, else remove skill."""
    path, data = read_candidate(skill_dir, candidate_id)
    name = _safe_name(str(data.get("name") or ""))
    if data.get("status") != "promoted":
        return {
            "ok": False,
            "candidate_id": candidate_id,
            "status": data.get("status"),
            "message": "只有已晋升（promoted）的候选技能可以回滚",
        }
    active = Path(skill_dir) / name
    snapshot = Path(skill_dir) / "_candidates" / "rollback" / candidate_id / "skill"
    restored = False
    if snapshot.is_dir():
        if active.exists():
            shutil.rmtree(active, ignore_errors=True)
        shutil.copytree(snapshot, active)
        restored = True
    else:
        if active.exists():
            shutil.rmtree(active, ignore_errors=True)
    data["status"] = "rolled_back"
    data["rolled_back_at"] = time.time()
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    audit_dir = Path(skill_dir) / "_candidates" / "audit"
    audit_dir.mkdir(parents=True, exist_ok=True)
    (audit_dir / f"{candidate_id}.json").write_text(
        json.dumps(
            {
                "timestamp": time.time(),
                "candidate_id": candidate_id,
                "skill": name,
                "status": "rolled_back",
                "restored_snapshot": restored,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return {
        "ok": True,
        "candidate_id": candidate_id,
        "skill": name,
        "status": "rolled_back",
        "restored_snapshot": restored,
        "removed_active": not restored,
    }
