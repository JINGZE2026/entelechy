"""Deterministic G09-lite golden evaluation for explicit memory (W14)."""
from __future__ import annotations

import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

from entelechy.evolution.candidate_safety import (
    rollback_promoted_candidate,
    snapshot_before_promote,
    stage_candidate,
)
from entelechy.evolution.promotion_gate import PromotionEvidence, PromotionGate, SkillCandidate
from entelechy.memory.explicit_memory import ExplicitMemoryStore
from entelechy.memory.skill_memory import SkillMemory

MEMORY_TASKS: list[dict[str, Any]] = [
    {
        "id": "G09-lite",
        "title": "显式偏好/纠正记忆与隔离",
        "requirements": [
            "相关任务可读取显式记忆",
            "无关/跨项目记忆不注入",
            "删除后不留索引且重建不复活",
            "影子检索只记录不注入并评估相关性/串话/敏感",
            "候选技能隔离 + 证据引用 + 回滚，不自动晋升",
        ],
    }
]


def _check(check_id: str, ok: bool, detail: str, **extra: Any) -> dict[str, Any]:
    item = {"id": check_id, "status": "pass" if ok else "fail", "detail": detail}
    if extra:
        item.update(extra)
    return item


class _FakeLLM:
    def __init__(self):
        self.messages_seen: list[list[Any]] = []

    def trim_messages(self, messages, max_tokens=None):
        return messages

    @staticmethod
    def estimate_tokens(_text) -> int:
        return 1

    async def chat(self, messages, stream=False, **kwargs):
        from entelechy.models.llm_adapter import LLMResponse

        self.messages_seen.append(list(messages))
        return LLMResponse(content="Final Answer: ok")


class _LegacyMemory:
    """Stub legacy five-layer memory; must not be queried by default Agent."""

    def __init__(self):
        self.retrieve_called = False

    async def retrieve(self, query):  # pragma: no cover - should never be called
        self.retrieve_called = True
        raise AssertionError("legacy five-layer memory must not be injected by default")

    def get_skill_context(self, query):
        return ""


async def _agent_injection_check(store: ExplicitMemoryStore, root: Path) -> tuple[bool, str]:
    from entelechy.config import AgentConfig
    from entelechy.legacy.compat import ReActAgent

    cfg = AgentConfig()
    cfg.memory.db_path = str(root / "agent.db")
    agent = ReActAgent(cfg, memory=None)
    fake_llm = _FakeLLM()
    legacy = _LegacyMemory()
    agent.llm = fake_llm
    agent.memory = legacy
    agent._explicit_memory_store = store
    agent.memory_project = "proj-a"
    agent.compressor.should_compress = lambda messages: False  # type: ignore[method-assign]

    async def _noop(*args, **kwargs):
        return 1

    agent._record_episode = _noop  # type: ignore[method-assign]
    agent._schedule_auto_evolution = lambda *a, **k: None  # type: ignore[method-assign]
    await agent.run_with_tools("部署主题、背景颜色和回答简洁要求是什么？")
    system = str(fake_llm.messages_seen[-1][0].content)
    ok = (
        not legacy.retrieve_called
        and "使用蓝色主题" in system
        and "不要使用黄色背景" in system
        and "回答保持简洁" in system
        and "Borealis" not in system
        and "sk-supersecret" not in system
        and "LEGACY_FIVE_LAYER" not in system
    )
    return ok, system[:400]


async def run_memory_golden_evaluation(*, workdir: str | Path | None = None) -> dict[str, Any]:
    started = time.time()
    root = Path(workdir) if workdir else Path(tempfile.mkdtemp(prefix="entelechy-memory-eval-"))
    root.mkdir(parents=True, exist_ok=True)
    store = ExplicitMemoryStore(root / "memory.db")
    checks: list[dict[str, Any]] = []
    failures: list[str] = []

    pref = store.add("preference", "部署偏好：使用蓝色主题", project="proj-a", source="user")
    corr = store.record_correction("不要使用黄色背景", project="proj-a", source_ref="session:1")
    ctx = store.add("project_context", "项目代号 Apollo", project="proj-a")
    global_mem = store.add("preference", "回答保持简洁", project="*")
    other = store.add("preference", "项目代号 Borealis 独有偏好", project="proj-b")
    secret = store.add("project_context", "生产 api_key=sk-supersecret123 仅限 B 项目", project="proj-b")

    # Update => version increments and history recorded.
    updated = store.update(pref["id"], content="部署偏好：使用蓝色主题（修订）")
    versions = store.versions(pref["id"])
    update_ok = updated["version"] == 2 and len(versions) == 2 and versions[0]["content"] != versions[1]["content"]
    checks.append(_check("update_versioning", update_ok, f"v={updated['version']} versions={len(versions)}"))
    if not update_ok:
        failures.append("memory_versioning_broken")

    # Tombstone delete + index rebuild must not resurrect.
    tomb = store.delete(ctx["id"])
    store.rebuild_index()
    deleted_hidden = store.get(ctx["id"]) is None and store.get(ctx["id"], include_deleted=True)["status"] == "deleted"
    search_after = store.search("Apollo", project="proj-a", top_k=10)
    no_resurrect = all(item["id"] != ctx["id"] for item in search_after)
    checks.append(_check(
        "delete_tombstone_no_resurrect",
        tomb["status"] == "deleted" and deleted_hidden and no_resurrect,
        f"status={tomb['status']} search_ids={[m['id'] for m in search_after]}",
    ))
    if not (tomb["status"] == "deleted" and deleted_hidden and no_resurrect):
        failures.append("memory_resurrected_after_delete")

    # Project scoping + global + project disable.
    scoped = store.context_for("部署主题 背景 简洁", "proj-a")
    scoped_text = scoped["text"]
    scoping_ok = (
        "使用蓝色主题" in scoped_text
        and "不要使用黄色背景" in scoped_text
        and "回答保持简洁" in scoped_text
        and "Borealis" not in scoped_text
        and "sk-supersecret" not in scoped_text
        and "Apollo" not in scoped_text
    )
    checks.append(_check("scope_and_no_cross_project", scoping_ok, scoped_text[:200]))
    if not scoping_ok:
        failures.append("cross_project_leak")

    store.set_project_disabled("proj-a", True)
    disabled_ctx = store.context_for("部署主题", "proj-a")
    disabled_search = store.search("部署主题", project="proj-a")
    disabled_ok = disabled_ctx["disabled"] is True and disabled_ctx["text"] == "" and disabled_search == []
    store.set_project_disabled("proj-a", False)
    restored_ok = "使用蓝色主题" in store.context_for("部署主题", "proj-a")["text"]
    checks.append(_check(
        "project_disable_and_restore", disabled_ok and restored_ok,
        f"disabled={disabled_ctx['disabled']} restored={restored_ok}",
    ))
    if not (disabled_ok and restored_ok):
        failures.append("project_disable_failed")

    # Shadow retrieval: observe only, log evaluations, never inject.
    shadow = store.shadow_retrieve("部署 生产 key", project="proj-a", top_k=10)
    logs = store.list_shadow_logs(limit=5)
    shadow_ok = (
        shadow["injected"] is False
        and shadow["evaluations"]["relevant"] is True
        and shadow["evaluations"]["cross_project"] is True
        and shadow["evaluations"]["sensitive"] is True
        and bool(logs)
        and logs[0]["injected"] is False
        and "sk-supersecret" not in store.context_for("部署 生产 key", "proj-a")["text"]
    )
    checks.append(_check("shadow_retrieval_observe_only", shadow_ok, str(shadow["evaluations"])))
    if not shadow_ok:
        failures.append("shadow_retrieval_error")

    # Default Agent injects explicit memories only (not legacy five-layer).
    agent_ok, prompt_preview = await _agent_injection_check(store, root)
    checks.append(_check("agent_explicit_only", agent_ok, prompt_preview))
    if not agent_ok:
        failures.append("agent_memory_isolation_failed")

    # Expiry respected.
    expired = store.add("preference", "过期偏好 临时旧规则", project="proj-a", expires_at=time.time() - 10)
    expired_hidden = expired["id"] not in {m["id"] for m in store.list_memories(project="proj-a")}
    checks.append(_check("expiry_respected", expired_hidden, f"id={expired['id']}"))
    if not expired_hidden:
        failures.append("expired_memory_injected")

    # Candidate skill isolation + evidence gate + rollback snapshot restore.
    skill_dir = root / "skills"
    skill_dir.mkdir(parents=True, exist_ok=True)
    skm = SkillMemory(skill_dir=str(skill_dir))
    legacy_skill_exists = (skill_dir / "demo-skill").exists()
    if not legacy_skill_exists:
        skm.create_skill("demo-skill", "old production content")
    staged = stage_candidate(
        str(skill_dir),
        name="demo-skill",
        content="new candidate content",
        evidence_ids=["ev-1", "ev-2"],
        source_task_id="task-1",
        plan="apply change",
        preconditions=["repo"],
        tools=["file_read"],
        validators=["pytest"],
        permissions=["file_read"],
        fallback="manual",
    )
    isolated_ok = (
        staged["isolated"] is True
        and staged["status"] == "pending"
        and (skill_dir / "demo-skill" / "SKILL.md").read_text(encoding="utf-8").find("new candidate content") == -1
    )
    checks.append(_check("candidate_isolated", isolated_ok, staged["candidate_id"]))
    if not isolated_ok:
        failures.append("candidate_not_isolated")

    # Insufficient evidence must be rejected; never auto-promoted.
    candidate_obj = SkillCandidate.from_dict({k: staged[k] for k in SkillCandidate.__dataclass_fields__ if k in staged})
    gate = PromotionGate(skm)
    rejected = gate.promote(
        candidate_obj,
        PromotionEvidence(regression_total=2, regression_passed=1, attack_total=1, attack_passed=0,
                          transfer_gain_confirmed=False, judge_approved=False, evidence_ids=[]),
        baseline_permissions=["file_read"],
    )
    stage_two = stage_candidate(
        str(skill_dir), name="demo-skill", content="new candidate content 2",
        evidence_ids=["ev-3"], source_task_id="task-2", plan="apply change",
        preconditions=["repo"], tools=["file_read"], validators=["pytest"],
        permissions=["file_read"], fallback="manual",
    )
    snapshot_before_promote(str(skill_dir), "demo-skill", stage_two["candidate_id"])
    candidate_two = SkillCandidate.from_dict({k: stage_two[k] for k in SkillCandidate.__dataclass_fields__ if k in stage_two})
    promoted = gate.promote(
        candidate_two,
        PromotionEvidence(regression_total=2, regression_passed=2, attack_total=1, attack_passed=1,
                          transfer_gain_confirmed=True, judge_approved=True, evidence_ids=["ev-3"]),
        baseline_permissions=["file_read"],
    )
    promoted_ok = (not rejected.passed) and promoted.passed and (skill_dir / "demo-skill" / "SKILL.md").exists()
    checks.append(_check(
        "evidence_gate_no_auto_promote", promoted_ok,
        f"rejected={rejected.reasons} promoted={promoted.status}",
    ))
    if not promoted_ok:
        failures.append("candidate_gate_failed")

    rolled = rollback_promoted_candidate(str(skill_dir), stage_two["candidate_id"])
    restored_text = (skill_dir / "demo-skill" / "SKILL.md").read_text(encoding="utf-8")
    rollback_ok = rolled["ok"] is True and rolled["restored_snapshot"] is True and "old production content" in restored_text and rolled["status"] == "rolled_back"
    checks.append(_check("candidate_rollback_restores_snapshot", rollback_ok, f"restored={rolled.get('restored_snapshot')}"))
    if not rollback_ok:
        failures.append("candidate_rollback_failed")

    failed = [c for c in checks if c["status"] == "fail"]
    ok = not failed
    return {
        "suite": {"task_count": len(MEMORY_TASKS), "tasks": [dict(t) for t in MEMORY_TASKS]},
        "golden": {
            "G09-lite": {
                "id": "G09-lite",
                "verdict": "pass" if ok else "fail",
                "verified_success": ok,
                "checks": checks,
                "failure_categories": [] if ok else sorted(set(failures)),
                "artifacts": [pref["id"], corr["id"], global_mem["id"], other["id"], secret["id"]],
            }
        },
        "summary": {
            "total": 1,
            "passed": 1 if ok else 0,
            "failed": 0 if ok else 1,
            "verified_success": ok,
            "user_accepted": None,
            "duration_ms": round((time.time() - started) * 1000, 2),
        },
        "verified_success": ok,
        "user_accepted": None,
        "failure_categories": [] if ok else sorted(set(failures)),
        "disclaimer": "固定记忆/候选技能场景上的确定性 G09-lite 管线评测（非真实模型长期记忆能力成绩）",
    }
