"""Agent Swarm — Multi-agent collaborative orchestration."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

from entelechy.config import AgentConfig
from entelechy.legacy.compat import ReActAgent
from entelechy.models.llm_adapter import LLMAdapter, Message, create_adapter

logger = logging.getLogger(__name__)


@dataclass
class Specialist:
    """A specialist agent with a specific role."""

    name: str
    description: str
    system_prompt: str
    agent: ReActAgent | None = None


@dataclass
class SwarmTask:
    """A task to be executed by the swarm."""

    query: str
    results: list[dict] = field(default_factory=list)


class SwarmOrchestrator:
    """Coordinates multiple specialist agents to collaboratively solve tasks."""

    DEFAULT_SPECIALISTS = [
        Specialist(
            name="researcher",
            description="擅长信息收集、搜索、数据查询和背景调研",
            system_prompt="你是研究员，擅长收集信息和分析背景资料。你的任务：1) 识别信息缺口 2) 提出搜索策略 3) 总结关键发现。",
        ),
        Specialist(
            name="analyst",
            description="擅长数据分析、逻辑推理、模式识别和深度思考",
            system_prompt="你是分析师，擅长深度分析和逻辑推理。你的任务：1) 拆解复杂问题 2) 识别模式和关联 3) 提供结构化分析。",
        ),
        Specialist(
            name="writer",
            description="擅长写作、文案、报告生成和内容创作",
            system_prompt="你是写手，擅长内容创作和文案撰写。你的任务：1) 根据分析结果生成高质量文本 2) 确保结构清晰、表达准确 3) 适配目标受众。",
        ),
        Specialist(
            name="critic",
            description="擅长审查、纠错、评估和提出改进建议",
            system_prompt="你是审查员，擅长质量评估和错误发现。你的任务：1) 检查逻辑漏洞 2) 发现事实错误 3) 提出改进建议。",
        ),
    ]

    def __init__(self, config: AgentConfig, specialists: list[Specialist] | None = None) -> None:
        self.config = config
        self.specialists = {s.name: s for s in (specialists or self.DEFAULT_SPECIALISTS)}
        self.llm = create_adapter(config)

    async def plan(self, query: str) -> list[str]:
        """Plan the execution by deciding which specialists to involve."""
        specialist_list = "\n".join(
            f"- {name}: {s.description}" for name, s in self.specialists.items()
        )
        prompt = (
            f"Given the task: '{query}'\n\n"
            f"Available specialists:\n{specialist_list}\n\n"
            "Decide which specialists should be involved and in what order. "
            "Respond ONLY with a JSON array of specialist names, e.g. [\"researcher\", \"analyst\", \"writer\"]."
        )
        messages = [
            Message(role="system", content="You are a task planner."),
            Message(role="user", content=prompt),
        ]
        try:
            resp = await self.llm.chat(messages, temperature=0.3, max_tokens=256)
            import json
            plan = json.loads(resp.content)
            if isinstance(plan, list) and all(isinstance(x, str) for x in plan):
                return [x for x in plan if x in self.specialists]
        except Exception as exc:
            logger.warning("Swarm planning failed: %s", exc)
        # Fallback: single analyst
        return ["analyst"]

    async def execute(self, query: str) -> SwarmTask:
        """Execute a task through the swarm."""
        task = SwarmTask(query=query)
        plan = await self.plan(query)
        logger.info("Swarm plan: %s", plan)

        context = f"原始任务: {query}\n\n"
        for specialist_name in plan:
            specialist = self.specialists.get(specialist_name)
            if not specialist:
                continue

            # Create agent if not exists
            if specialist.agent is None:
                specialist.agent = ReActAgent(self.config)

            # Build prompt with accumulated context
            prompt = (
                f"{specialist.system_prompt}\n\n"
                f"{context}\n"
                f"请完成你的部分任务。"
            )

            result = await specialist.agent.run(prompt)
            task.results.append({
                "specialist": specialist_name,
                "answer": result.answer,
                "iterations": result.iterations,
                "tools": len(result.tool_calls),
            })
            context += f"\n[{specialist_name}] 输出:\n{result.answer}\n"

        return task

    async def close(self) -> None:
        for s in self.specialists.values():
            if s.agent is not None:
                await s.agent.close()
        await self.llm.close()

    async def __aenter__(self) -> SwarmOrchestrator:
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        await self.close()
