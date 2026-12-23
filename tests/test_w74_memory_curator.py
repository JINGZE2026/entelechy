"""W74 / P1-6 MEMORY.md/USER.md、自进化闭环（episode/skill usage/lesson）、技能策展。"""
from __future__ import annotations

import json
import time

import pytest

from entelechy.core.memory_bootstrap import build_layered_memory
from entelechy.core.model_gateway import ModelResponse
from entelechy.core.run_store import RunStore
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
from entelechy.core.skill_curator import curate_skills, restore_skill
from entelechy.memory.skill_memory import SkillMemory
from entelechy.memory.user_files import UserMemoryFiles


class _Registry:
    def to_openai_functions(self, profile=None):
        return []

    def get(self, name):
        return None


class _Executor:
    registry = _Registry()
    sandbox = None

    async def execute_tool(self, tool_name, arguments, context=None):
        return {"success": True}


class _Gateway:
    def __init__(self, content="任务已完成"):
        self.content = content

    async def complete(self, messages, tools=None, **kwargs):
        return ModelResponse(content=self.content)


class TestUserMemoryFiles:
    def test_append_dedupe_cap_curate_and_render(self, tmp_path):
        files = UserMemoryFiles(tmp_path / "mem")
        files.append_memory("第一条经验")
        files.append_memory("第一条经验")  # duplicate ignored
        files.append_memory("第二条经验")
        memory = files.read_memory()
        assert memory.splitlines() == ["- 第一条经验", "- 第二条经验"]
        files.append_user("称呼：老师")
        files.append_user("偏好：结论先行")
        rendered = files.render()
        assert "MEMORY.md" in rendered and "USER.md" in rendered
        assert "第一条经验" in rendered and "称呼：老师" in rendered

        # cap: oldest lines are dropped first
        small = UserMemoryFiles(tmp_path / "mem2")
        for i in range(12):
            small.append_memory(f"经验编号 {i} 的内容比较长一些", max_chars=80)
        kept = small.read_memory(max_chars=80)
        assert "经验编号 0" not in kept and "经验编号 11" in kept

        # curate dedupes blank/duplicate and trims to max_lines
        files.memory_path.write_text("\n".join(["- a", "- a", "", "- b", "- c"]), encoding="utf-8")
        report = files.curate(max_lines=2)
        assert report["removed"] >= 1
        assert files.read_memory().splitlines() == ["- b", "- c"]


@pytest.mark.asyncio
async def test_build_layered_memory_includes_memory_and_user_files(tmp_path):
    files = UserMemoryFiles(tmp_path / "mem")
    files.append_memory("上次数据任务：先核对总额口径")
    files.append_user("输出偏好：中文、带表格")
    layered = await build_layered_memory(
        "分析销售数据", explicit_text="我的显式偏好", memory_dir=str(tmp_path / "mem"),
        db_path=str(tmp_path / "runs.db"),
    )
    assert layered["user_memory_chars"] > 0
    text = layered["text"]
    assert "长期记忆 MEMORY.md" in text and "用户画像 USER.md" in text
    assert "先核对总额口径" in text and "输出偏好" in text


@pytest.mark.asyncio
async def test_runner_records_episode_skill_usage_and_event(tmp_path):
    skills_dir = tmp_path / "skills"
    skill_mem = SkillMemory(skill_dir=str(skills_dir))
    skill_mem.create_skill("data_check", "核对数据口径的步骤")
    store = RunStore(tmp_path / "runs.db")
    runner = NativeAgentRunner(
        store=store, gateway=_Gateway("报告已完成"), executor=_Executor(),
        policy=AgentRuntimePolicy(
            enable_planning=False, enable_rubric_gate=False, max_iterations=4, max_tool_calls=10,
        ),
        context={
            "workspace": str(tmp_path), "session_id": "s-learn",
            "memory_dir": str(tmp_path / "mem"),
            "skill_dir": str(skills_dir),
            "auto_capabilities": ["data_check", "not_a_skill"],
        },
    )
    result = await runner.run("请分析这份 CSV", session_id="s-learn")
    assert result.status == "succeeded" and result.answer == "报告已完成"
    learning = [e for e in store.get_events(result.run_id, limit=100) if e["type"] == "run.learning"]
    assert len(learning) == 1
    payload = learning[0]["payload"]
    assert payload["episode_id"] is not None
    assert payload["skills"] == ["data_check"]
    assert payload["memory_note"] == ""
    rec = skill_mem.read_skill("data_check")
    assert rec.metadata["use_count"] == 1

    # failure/gaps path writes a lesson into MEMORY.md
    await runner._post_run_learning(
        run_id=result.run_id, task_text="制作 PPT", answer="部分完成",
        session_id="s-learn", quality_dict={"passed": False}, gaps=["缺少图表", "页数超标"],
    )
    memory_text = UserMemoryFiles(tmp_path / "mem").read_memory()
    assert "制作 PPT" in memory_text and "缺少图表" in memory_text


def test_curate_archives_stale_skills_and_restore(tmp_path):
    skills_dir = tmp_path / "skills"
    mem = SkillMemory(skill_dir=str(skills_dir))
    mem.create_skill("old_skill", "old", metadata={"created_at": "2020-01-01T00:00:00+00:00"})
    mem.create_skill("pinned_skill", "pinned", metadata={"created_at": "2020-01-01T00:00:00+00:00", "pinned": True})
    mem.create_skill("fresh_skill", "fresh")
    report = curate_skills(skills_dir, archive_unused_days=30, now=time.time())
    assert report["archived"] == ["old_skill"]
    assert "pinned_skill" in report["skipped"]
    assert report["kept"] == 2
    assert not (skills_dir / "old_skill").exists()
    archived = skills_dir / "_archive" / "old_skill"
    assert archived.is_dir()
    provenance = json.loads((archived / ".archive_provenance.json").read_text(encoding="utf-8"))
    assert provenance["name"] == "old_skill" and "unused" in provenance["reason"]
    assert restore_skill(skills_dir, "old_skill") is True
    assert (skills_dir / "old_skill").is_dir()

    # dry_run reports without moving
    mem.create_skill("stale2", "x", metadata={"created_at": "2020-01-01T00:00:00+00:00"})
    dry = curate_skills(skills_dir, archive_unused_days=30, dry_run=True, now=time.time())
    assert "stale2" in dry["archived"] and dry["dry_run"] is True
    assert (skills_dir / "stale2").is_dir()

    # low success rate rule (used enough but failing)
    mem.create_skill("flaky", "f", metadata={"use_count": 5, "success_rate": 0.1})
    low = curate_skills(skills_dir, min_success_rate=0.3, min_use=2, archive_unused_days=9999, now=time.time())
    assert "flaky" in low["archived"]
