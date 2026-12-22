"""Proactive suggestion engine.

Derives "next-best action" cards for the user from the five-layer memory:
  - L2 episodic  → resume recent sessions
  - L4 skills    → suggest trying a learned skill
  - automations  → nudge toward scheduling recurring work
  - recent topic → offer a deep-research pass
  - metacognition→ a rotating daily tip

The engine is fully local/deterministic (no LLM call at runtime), so it works
even offline and is cheap to call on every empty-state render.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Any

_TIPS = [
    "复杂问题试试「深度研究」：并行检索多源 + 带引用的综合报告。",
    "重复性的活儿可以交给「定时自动化」，每天/每周自动跑并通知你。",
    "长文档、表格、PPT 都能一句话生成，直接下载到本地。",
    "多视角难题用「并行智能体」：研究员 / 分析师 / 写手 / 审查员同时开工。",
    "把高频操作沉淀成技能，下次我就能复用你的方法论。",
    "开启「任务模式」后，我会以 ReAct 循环自主调用工具完成复杂目标。",
]


@dataclass
class Suggestion:
    id: str
    kind: str  # resume | skill | automate | research | tip
    title: str
    detail: str
    action: str  # resume:<id> | skill:<name> | automation:create | automation:open | research:<topic> | "" (informational)
    score: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "title": self.title,
            "detail": self.detail,
            "action": self.action,
        }


class SuggestionEngine:
    """Gather proactive suggestions from local memory sources."""

    def __init__(
        self,
        session_mgr=None,
        skill_memory=None,
        automation_engine=None,
    ) -> None:
        self.session_mgr = session_mgr
        self.skill_memory = skill_memory
        self.automation_engine = automation_engine

    async def gather(self, limit: int = 6) -> list[Suggestion]:
        out: list[Suggestion] = []

        # 1) Resume recent sessions (L2 episodic memory)
        if self.session_mgr is not None:
            try:
                sessions = self.session_mgr.list_sessions(limit=8)
                for idx, s in enumerate(sessions[:3]):
                    if s.message_count and s.message_count > 0:
                        snippet = (s.title or "未命名会话")[:28]
                        out.append(
                            Suggestion(
                                id=f"resume-{s.id}",
                                kind="resume",
                                title=f"继续：{snippet}",
                                detail=f"上次更新 {s.updated_at[:10]}，共 {s.message_count} 条消息",
                                action=f"resume:{s.id}",
                                score=9.0 - idx * 0.4,
                            )
                        )
            except Exception:
                pass

        # 2) Learned skills (L4 skill memory)
        if self.skill_memory is not None:
            try:
                skills = self.skill_memory.list_skills()[:2]
                for sk in skills:
                    out.append(
                        Suggestion(
                            id=f"skill-{sk.name}",
                            kind="skill",
                            title=f"试用技能：{sk.name}",
                            detail="基于你沉淀的方法论，让我直接套用",
                            action=f"skill:{sk.name}",
                            score=7.0,
                        )
                    )
            except Exception:
                pass

        # 3) Automations nudge
        auto_count = 0
        if self.automation_engine is not None:
            try:
                auto_count = len(await self.automation_engine.list_all())
            except Exception:
                auto_count = 0
        if auto_count == 0:
            out.append(
                Suggestion(
                    id="automate-create",
                    kind="automate",
                    title="把重复任务自动化",
                    detail="设定时任务，每天/每周自动执行并通知你",
                    action="automation:create",
                    score=8.0,
                )
            )
        else:
            out.append(
                Suggestion(
                    id="automate-info",
                    kind="automate",
                    title=f"你已设 {auto_count} 个定时任务",
                    detail="在「自动化任务」里查看与管理",
                    action="automation:open",
                    score=5.0,
                )
            )

        # 4) Deep-research on the latest session's topic
        if self.session_mgr is not None:
            try:
                latest = self.session_mgr.list_sessions(limit=1)
                if latest:
                    msgs = self.session_mgr.get_messages(latest[0].id, limit=3)
                    user_msg = next((m for m in msgs if m.role == "user"), None)
                    if user_msg and 0 < len(user_msg.content) <= 60:
                        topic = user_msg.content.strip()
                        out.append(
                            Suggestion(
                                id="research-latest",
                                kind="research",
                                title=f"对「{topic[:20]}」做深度研究",
                                detail="并行检索多源，生成带引用的综合报告",
                                action=f"research:{topic}",
                                score=7.5,
                            )
                        )
            except Exception:
                pass

        # 5) Rotating daily tip (L5 metacognition flavored)
        day = dt.date.today().timetuple().tm_yday
        out.append(
            Suggestion(
                id="tip-daily",
                kind="tip",
                title="今日建议",
                detail=_TIPS[day % len(_TIPS)],
                action="",
                score=4.0,
            )
        )

        out.sort(key=lambda x: x.score, reverse=True)
        return out[:limit]
