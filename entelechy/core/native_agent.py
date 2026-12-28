"""NativeAgent: ReActAgent-compatible surface backed by the native kernel.

Production entry points that still need the historical agent shape (CLI chat
loop, slash commands, Gradio UI, gateway dispatch, sub-agents, benchmark
factory) use this class instead of ``entelechy.legacy.agent.ReActAgent``.
Every model/tool turn runs through ``NativeAgentRunner`` + RunStore.
"""
from __future__ import annotations

import json
import logging
import os
import re
import uuid
from typing import Any, AsyncIterator

from entelechy.config import AgentConfig
from entelechy.core.executor import Executor
from entelechy.core.native_task import run_native_task
from entelechy.core.permissions import PermissionManager, PermissionMode
from entelechy.core.planner import Planner
from entelechy.core.result import AgentResult
from entelechy.core.run_store import RunStore
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
from entelechy.core.sandbox import Sandbox, SandboxConfig
from entelechy.core.tracing import TraceCollector
from entelechy.models.llm_adapter import Message, create_adapter
from entelechy.tools import register_builtin_tools
from entelechy.tools.registry import ToolRegistry

logger = logging.getLogger(__name__)

_TASK_KEYWORDS = (
    "分析", "运行", "执行", "创建", "生成", "查询", "搜索", "计算", "查看",
    "列出", "读取", "写入", "删除", "调用", "使用", "触发", "进化", "搜",
    "找", "查", "上网", "联网", "浏览", "打开", "下载", "安装",
    r"\breview\b", r"\bdebug\b", r"\bcode\b", r"\bgit\b", r"\bfile\b",
    r"\bskill\b", r"\breflect\b", r"\bevolve\b", r"\bconfig\b",
)


class NativeAgent:
    """ReActAgent-compatible facade over NativeAgentRunner."""

    def __init__(
        self,
        config: AgentConfig,
        registry: ToolRegistry | None = None,
        *,
        register_agent_tools: bool = True,
        depth: int = 0,
    ) -> None:
        self.config = config
        self.depth = depth
        self.use_native_tools = True
        self.registry = registry or ToolRegistry(config.tools)
        if registry is None and register_agent_tools:
            register_builtin_tools(self.registry)
        self.executor = Executor(self.registry, config)
        self.permissions = PermissionManager(
            mode=PermissionMode.SUGGEST,
            workspace=str(getattr(config, "workspace", "") or os.getcwd()),
        )
        self.executor.set_permission_manager(self.permissions)
        self.llm = create_adapter(config)
        self.planner = Planner(self.llm, config)
        self.sandbox = Sandbox(SandboxConfig())
        self.tracer = TraceCollector()
        self.gateway_registry: Any = None
        if register_agent_tools:
            try:
                from entelechy.gateway import GatewayRegistry

                self.gateway_registry = GatewayRegistry()
                self.gateway_registry.set_agent(self)
            except Exception as exc:  # noqa: BLE001
                logger.warning("GatewayRegistry init failed: %s", exc)
        self._conversation_history: list[Message] = []
        self._last_history_mode: str | None = None
        self._tool_result_cache: dict[str, Any] = {}
        self._active_stream_task: Any = None
        self._active_stream_messages: list[Message] = []
        self._active_stream_checkpoint_messages: list[Message] = []
        self._code_indexer: Any = None

    # ------------------------------------------------------------------
    # Native kernel helpers
    # ------------------------------------------------------------------

    def _prior_messages(self) -> list[dict[str, str]]:
        return [
            {"role": m.role, "content": m.content}
            for m in self._conversation_history[-20:]
            if m.role in {"user", "assistant"} and m.content
        ]

    def _record_turn(self, user_input: str, answer: str) -> None:
        if user_input:
            self._conversation_history.append(Message(role="user", content=user_input))
        if answer:
            self._conversation_history.append(Message(role="assistant", content=answer))
        if len(self._conversation_history) > 60:
            self._conversation_history = self._conversation_history[-60:]

    def _workspace(self) -> str:
        return str(getattr(self.config, "workspace", "") or os.getcwd())

    def _session_prefix(self) -> str:
        return f"native-agent-{uuid.uuid4().hex[:10]}"

    @staticmethod
    def _to_trace(tool_calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
        trace: list[dict[str, Any]] = []
        for item in tool_calls or []:
            if not isinstance(item, dict):
                continue
            name = item.get("tool_name") or item.get("name") or item.get("tool") or "?"
            observation = item.get("result", item.get("output", ""))
            trace.append({
                "tool_name": name,
                "arguments": item.get("arguments") or {},
                "observation": json.dumps(observation, ensure_ascii=False, default=str)
                if isinstance(observation, (dict, list)) else str(observation),
            })
        return trace

    async def _run_native(self, prompt: str, session_id: str | None = None) -> AgentResult:
        store_path = str(getattr(getattr(self.config, "memory", None), "db_path", "") or "")
        store = RunStore(store_path or ":memory:")
        policy = AgentRuntimePolicy(
            max_iterations=int(getattr(self.config, "max_react_iterations", 15) or 15),
            max_tool_calls=int(getattr(self.config, "max_tool_calls", 50) or 50),
        )
        from entelechy.core.runner_prompt import DEFAULT_RUNNER_SYSTEM_PROMPT
        from entelechy.tools.task_packs import apply_runner_v2

        context, system_prompt = apply_runner_v2(
            prompt,
            {
                "workspace": self._workspace(),
                "workspace_trusted": True,
                "prior_messages": self._prior_messages(),
            },
            DEFAULT_RUNNER_SYSTEM_PROMPT,
        )
        runner = NativeAgentRunner(
            store=store,
            gateway=self.llm,
            executor=self.executor,
            policy=policy,
            worker_id=f"native-agent-{uuid.uuid4().hex[:8]}",
            system_prompt=system_prompt,
            context=context,
        )
        result = await runner.run(prompt, session_id=session_id or self._session_prefix())
        answer = result.answer or result.error or ""
        self._record_turn(prompt, answer)
        return AgentResult(
            answer=answer,
            iterations=result.iterations,
            tool_calls=result.tool_calls,
            trace=self._to_trace(result.tool_calls),
            skill_name=None,
        )

    # ------------------------------------------------------------------
    # ReActAgent-compatible public API
    # ------------------------------------------------------------------

    async def run(
        self,
        prompt: str = "",
        *,
        session_id: str | None = None,
        guard_input: str | None = None,
        **_kwargs: Any,
    ) -> AgentResult:
        return await self._run_native(prompt, session_id=session_id)

    async def run_with_tools(self, prompt: str = "", **kwargs: Any) -> AgentResult:
        return await self._run_native(prompt, session_id=kwargs.get("session_id"))

    def _needs_tools(self, user_input: str) -> bool:
        lowered = (user_input or "").lower()
        return any(re.search(kw, lowered, re.IGNORECASE) for kw in _TASK_KEYWORDS)

    async def chat_stream(self, user_input: str) -> AsyncIterator[str]:
        """Plain conversational streaming (chunked after completion)."""
        messages = [
            Message(role="system", content="You are Entelechy, a helpful and concise assistant."),
            *self._conversation_history[-20:],
            Message(role="user", content=user_input),
        ]
        try:
            resp = await self.llm.chat(messages)
            answer = str(getattr(resp, "content", "") or "").strip()
        except Exception as exc:
            logger.warning("chat_stream failed: %s", exc)
            answer = f"Error: {exc}"
        self._record_turn(user_input, answer)
        for idx in range(0, len(answer), 32):
            yield answer[idx : idx + 32]

    async def run_stream(self, user_input: str) -> AsyncIterator[str]:
        """Event stream compatible with the web UI (action + answer events)."""
        result = await self.run_with_tools(user_input)
        for entry in result.trace:
            yield json.dumps(
                {"type": "action", "tool": entry.get("tool_name", "?"), "content": ""},
                ensure_ascii=False,
            )
            yield json.dumps(
                {"type": "observation", "content": str(entry.get("observation", ""))[:500]},
                ensure_ascii=False,
            )
        yield json.dumps({"type": "answer", "content": result.answer}, ensure_ascii=False)

    async def get_skill_recommendations(
        self, query: str, max_results: int = 3, style: str = "cli"
    ) -> str:
        try:
            from entelechy.market.skill_recommender import recommend_for_query

            installed = [spec.name for spec in self.registry.list_tools()]
            api_key = getattr(self.config, "skillhub_api_key", None)
            return await recommend_for_query(
                query, api_key=api_key, installed=installed, style=style
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("Skill recommendation failed: %s", exc)
            return ""

    async def create_subagent(self, name: str, task: str, tools: list[str]):
        from entelechy.core.background_tasks import MAX_SPAWN_DEPTH as MAX_SUBAGENT_DEPTH
        from entelechy.core.subagent import SubAgent

        if self.depth >= MAX_SUBAGENT_DEPTH:
            raise ValueError(
                f"已达子代理嵌套深度上限（{MAX_SUBAGENT_DEPTH} 层），无法再创建子代理"
            )
        subagent = SubAgent(name, task, tools, self, self.config)
        subagent.agent.depth = self.depth + 1
        self._register_subagent_tool(subagent)
        return subagent

    async def delegate(self, subagent: Any, sub_task: str):
        return await subagent.run(sub_task)

    def _register_subagent_tool(self, subagent: Any) -> None:
        from entelechy.core.background_tasks import MAX_SPAWN_DEPTH as MAX_SUBAGENT_DEPTH
        from entelechy.tools.registry import ToolSpec

        async def _handler(sub_task: str, context=None):
            if self.depth + 1 > MAX_SUBAGENT_DEPTH:
                return {
                    "success": False,
                    "result": None,
                    "error": f"已达子代理嵌套深度上限（{MAX_SUBAGENT_DEPTH} 层），任务被拒绝",
                }
            return await subagent.run(sub_task)

        spec = ToolSpec(
            name=f"subagent_{subagent.name}",
            description=f"Delegate sub-tasks to sub-agent '{subagent.name}': {subagent.task_description}",
            parameters={
                "type": "object",
                "properties": {
                    "sub_task": {"type": "string", "description": "The sub-task to delegate to this sub-agent"},
                },
                "required": ["sub_task"],
            },
            handler=_handler,
            category="subagent",
            source="subagent",
        )
        self.registry.register_spec(spec)

    async def close(self) -> None:
        try:
            if self.gateway_registry is not None and hasattr(self.gateway_registry, "stop_all"):
                await self.gateway_registry.stop_all()
        except Exception:  # noqa: BLE001
            pass
        try:
            if hasattr(self.llm, "close"):
                await self.llm.close()
        except Exception:  # noqa: BLE001
            pass

    async def __aenter__(self) -> "NativeAgent":
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        await self.close()
