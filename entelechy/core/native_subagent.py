"""P1-4: 原生子代理 —— 独立上下文、受限工具集、结果只回传结论。

借 Claude Code Agent Teams / DSH subagent 的核心约束：
- 子代理在独立 session/run 中运行，不共享父对话上下文（只拿到分配的子任务）；
- 工具集可白名单裁剪（``AllowlistExecutor``），越权调用直接拒绝；
- 父 run 只收到结构化结论（findings/artifacts/unresolved），而不是子代理全部过程；
- 父 run 落库 ``run.subagent`` 事件，便于轨迹检查器追踪父子关系。
"""
from __future__ import annotations

import dataclasses
import logging
import re
import uuid
from typing import Any

logger = logging.getLogger(__name__)


@dataclasses.dataclass
class SubagentHandle:
    handle_id: str
    name: str
    session_id: str
    runner: Any
    tools: list[str] | None = None
    history: list[dict[str, str]] = dataclasses.field(default_factory=list)
    last_run_id: str = ""


def _safe_name(name: str, default: str = "subagent") -> str:
    cleaned = re.sub(r"[^0-9A-Za-z_\u4e00-\u9fff-]+", "_", str(name or "").strip()).strip("_")
    return cleaned[:32] or default


class AllowlistRegistry:
    """Registry view that only exposes whitelisted tool specs."""

    def __init__(self, base: Any, allowed: set[str] | None) -> None:
        self._base = base
        self._allowed = allowed

    def _permitted(self, name: str) -> bool:
        return self._allowed is None or str(name) in self._allowed

    def to_openai_functions(self, profile: Any = None) -> list[dict[str, Any]]:
        if not hasattr(self._base, "to_openai_functions"):
            return []
        schemas = self._base.to_openai_functions(profile)
        if self._allowed is None:
            return schemas
        out: list[dict[str, Any]] = []
        for schema in schemas or []:
            fn = (schema or {}).get("function") or {}
            name = str(fn.get("name") or "")
            if self._permitted(name):
                out.append(schema)
        return out

    def list_tools(self, category: str | None = None, profile: str | None = None) -> list[Any]:
        lister = getattr(self._base, "list_tools", None)
        if not callable(lister):
            return []
        try:
            specs = list(lister(category=category, profile=profile))
        except TypeError:
            specs = list(lister())
        if self._allowed is None:
            return specs
        return [spec for spec in specs if self._permitted(getattr(spec, "name", ""))]

    def get(self, name: str) -> Any:
        if not self._permitted(name):
            return None
        getter = getattr(self._base, "get", None)
        return getter(name) if callable(getter) else None

    def __getattr__(self, item: str) -> Any:
        return getattr(self._base, item)


class AllowlistExecutor:
    """Executor wrapper that rejects tool calls outside the allowlist."""

    def __init__(self, base: Any, allowed: list[str] | None = None) -> None:
        self._base = base
        self.allowed: set[str] | None = (
            {str(t) for t in allowed if str(t).strip()} if allowed else None
        )
        base_registry = getattr(base, "registry", None)
        if base_registry is not None and hasattr(base_registry, "scoped"):
            self.registry = base_registry.scoped(self.allowed)
        else:
            self.registry = (
                AllowlistRegistry(base_registry, self.allowed)
                if base_registry is not None
                else None
            )
        self.config = getattr(base, "config", None)
        self.sandbox = getattr(base, "sandbox", None)

    async def execute_tool(self, tool_name: str, arguments: dict[str, Any], context: Any = None) -> Any:
        if self.allowed is not None and str(tool_name) not in self.allowed:
            from entelechy.core.executor import ExecutionResult

            return ExecutionResult(
                False, {}, tool_name,
                f"工具 '{tool_name}' 不在该子代理的白名单内（允许：{sorted(self.allowed)}）",
            )
        return await self._base.execute_tool(tool_name, arguments, context=context)

    def classify_call(self, tool_name: str, arguments: dict[str, Any], context: Any = None) -> dict[str, Any]:
        if self.allowed is not None and str(tool_name) not in self.allowed:
            return {"allowed": False, "requires_confirmation": False, "reason": "not in sub-agent allowlist"}
        classify = getattr(self._base, "classify_call", None)
        if callable(classify):
            return classify(tool_name, arguments, context)
        return {"allowed": True, "requires_confirmation": False}

    def __getattr__(self, item: str) -> Any:
        return getattr(self._base, item)


DEFAULT_PARALLEL_ROLES: list[dict[str, str]] = [
    {
        "name": "researcher",
        "system": "你是研究员，擅长信息收集、检索与背景调研。",
        "task": "收集与任务相关的事实、数据与背景资料，标注关键来源。",
    },
    {
        "name": "analyst",
        "system": "你是分析师，擅长逻辑推理、数据分析与模式识别。",
        "task": "对已知信息做结构化拆解、归因与推理，识别关键变量与权衡。",
    },
    {
        "name": "writer",
        "system": "你是写手，擅长内容创作、文案与报告撰写。",
        "task": "把可用的材料组织成清晰、连贯、面向读者的文本。",
    },
    {
        "name": "critic",
        "system": "你是审查员，擅长找漏洞、纠错与提出改进。",
        "task": "检查前述视角中的逻辑漏洞、事实错误与遗漏，并给出补强建议。",
    },
]


async def run_parallel_subagents(
    parent_runner: Any,
    *,
    task: str,
    roles: list[dict[str, Any]] | None = None,
    synthesize: bool = True,
    max_concurrent: int = 4,
    timeout_per: float = 180.0,
) -> dict[str, Any]:
    """P1-4: fan out a task across native sub-agents (replaces legacy ReActAgent swarm)."""
    import asyncio
    import time

    started = time.time()
    if not str(task or "").strip():
        return {"success": False, "error": "任务描述不能为空", "task": "", "synthesis": "", "sub_results": [], "duration": 0.0}
    specs: list[dict[str, Any]] = []
    for idx, raw in enumerate(roles or DEFAULT_PARALLEL_ROLES):
        if isinstance(raw, dict):
            name = _safe_name(str(raw.get("name") or f"agent{idx + 1}"), default=f"agent{idx + 1}")
            system = str(raw.get("system") or "")
            duty = str(raw.get("task") or task)
        else:
            name, system, duty = f"agent{idx + 1}", "", str(raw or task)
        specs.append({"name": name, "system": system, "task": duty})
    if not specs:
        specs = [{"name": "solver", "system": "", "task": str(task)}]
    semaphore = asyncio.Semaphore(max(1, int(max_concurrent or 4)))

    async def _run_role(role: dict[str, Any]) -> dict[str, Any]:
        role_started = time.time()
        prompt = (
            f"整体任务：{task}\n\n"
            f"你的职责（{role['name']}）：{role['task']}\n"
            + (f"{role['system']}\n" if role["system"] else "")
        )
        async with semaphore:
            try:
                res = await asyncio.wait_for(
                    run_subagent(parent_runner, task=prompt, name=role["name"]),
                    timeout=max(1.0, float(timeout_per or 180.0)),
                )
                return {
                    "role": role["name"],
                    "answer": str(res.get("answer") or ""),
                    "ok": bool(res.get("success")),
                    "error": res.get("error"),
                    "elapsed": round(time.time() - role_started, 3),
                    "run_id": res.get("run_id"),
                    "session_id": res.get("session_id"),
                }
            except asyncio.TimeoutError:
                return {"role": role["name"], "answer": "", "ok": False, "error": "timeout", "elapsed": round(time.time() - role_started, 3)}
            except Exception as exc:  # noqa: BLE001
                return {"role": role["name"], "answer": "", "ok": False, "error": f"{type(exc).__name__}: {exc}", "elapsed": round(time.time() - role_started, 3)}

    results = await asyncio.gather(*(_run_role(spec) for spec in specs))
    synthesis = ""
    if synthesize:
        synthesis = "\n\n".join(
            f"## {item['role']}\n{item['answer']}"
            for item in results
            if item.get("ok") and item.get("answer")
        )
    return {
        "success": any(item.get("ok") for item in results),
        "task": str(task),
        "synthesis": synthesis,
        "sub_results": results,
        "duration": round(time.time() - started, 3),
    }


async def run_subagent(
    parent_runner: Any,
    *,
    task: str,
    name: str = "subagent",
    tools: list[str] | None = None,
    max_iterations: int = 8,
    max_tool_calls: int = 25,
    session_id: str | None = None,
    use_v2_pack: bool | None = None,
) -> dict[str, Any]:
    """Run an isolated sub-agent task through the native kernel.

    Harness v2 task packs are inherited from the parent context when the parent
    run has ``v2_task_pack`` enabled (or when ``use_v2_pack`` is explicitly set),
    while keeping the sub-agent's tool allowlist authoritative.
    """
    from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner

    if not str(task or "").strip():
        return {"success": False, "error": "子任务描述不能为空"}
    parent_context = getattr(parent_runner, "context", None)
    if not isinstance(parent_context, dict):
        parent_context = {}
        try:
            parent_runner.context = parent_context
        except Exception:  # noqa: BLE001
            pass
    parent_policy: AgentRuntimePolicy = parent_runner.policy
    sub_policy = dataclasses.replace(
        parent_policy,
        max_iterations=max(1, int(max_iterations)),
        max_tool_calls=max(1, int(max_tool_calls)),
        enable_planning=False,
        enable_rubric_gate=False,
        enable_parallel_readonly=True,
    )
    safe = _safe_name(name)
    parent_session = str(
        session_id or parent_context.get("session_id") or "default"
    )
    sub_session = f"{parent_session}:sub:{safe}:{uuid.uuid4().hex[:6]}"
    executor = (
        AllowlistExecutor(parent_runner.executor, tools)
        if tools
        else parent_runner.executor
    )
    parent_run_id = ""
    try:
        active = getattr(parent_runner, "_active_run", None)
        if active:
            parent_run_id = str(active[0])
    except Exception:  # noqa: BLE001
        parent_run_id = ""
    sub_context: dict[str, Any] = {
        "workspace": parent_context.get("workspace") or "",
        "session_id": sub_session,
        "subagent": {
            "name": safe,
            "parent_run_id": parent_run_id,
            "parent_session_id": parent_session,
        },
        "untrusted_content": bool(getattr(parent_runner, "_untrusted_content_seen", False)),
    }
    system_prompt = (
        f"你是独立子代理「{safe}」。只负责完成分配给你的子任务，不要与用户直接对话。\n"
        "要求：独立完成需要的工具调用；最终回答给出结构化结论：\n"
        "1) 核心发现/结果；2) 证据或产物路径（真实存在）；3) 未决问题或风险。\n"
        "结论要简洁、可核验，不要输出过程流水账。"
    )
    if tools:
        system_prompt += f"\n你的工具白名单：{', '.join(sorted(str(t) for t in tools))}（其他工具不可调用）。"
    enable_v2 = (
        bool(parent_context.get("v2_task_pack"))
        if use_v2_pack is None
        else bool(use_v2_pack)
    )
    if enable_v2:
        from entelechy.core.quality_rubric import infer_task_type
        from entelechy.tools.task_packs import apply_v2_pack

        task_type = str(parent_context.get("task_type") or "").strip()
        if not task_type or task_type == "general":
            task_type = infer_task_type(str(task))
        sub_context, system_prompt = apply_v2_pack(task_type, sub_context, system_prompt)
    if parent_run_id:
        try:
            parent_runner.store.append_event(parent_run_id, "run.subagent", {
                "name": safe,
                "sub_session_id": sub_session,
                "task_preview": str(task)[:200],
                "tools": list(tools or []),
            })
        except Exception:  # noqa: BLE001
            pass
    runner = NativeAgentRunner(
        store=parent_runner.store,
        gateway=parent_runner.gateway,
        executor=executor,
        policy=sub_policy,
        worker_id=f"sub-{safe}-{uuid.uuid4().hex[:6]}",
        system_prompt=system_prompt,
        tool_profile=getattr(parent_runner, "tool_profile", "core"),
        context=sub_context,
    )
    if getattr(parent_runner, "kernel", None) is not None:
        try:
            from entelechy.core.kernel import KernelServices

            runner.kernel = KernelServices(
                gateway=parent_runner.gateway,
                executor=executor,
                store=parent_runner.store,
                approval=getattr(parent_runner, "approvals", None),
                sandbox=getattr(parent_runner, "kernel", None).sandbox
                if isinstance(getattr(parent_runner, "kernel", None), KernelServices) else None,
                name="subagent",
            )
        except Exception:  # noqa: BLE001
            pass
    result = await runner.run(str(task), session_id=sub_session)
    success = result.status == "succeeded"
    handle = SubagentHandle(
        handle_id="sub_" + uuid.uuid4().hex[:12],
        name=safe,
        session_id=sub_session,
        runner=runner,
        tools=list(tools) if tools else None,
        history=[
            {"role": "user", "content": str(task)},
            {"role": "assistant", "content": str(result.answer or "")},
        ],
        last_run_id=result.run_id,
    )
    handles = parent_context.setdefault("_subagent_handles", {})
    handles[handle.handle_id] = handle
    return {
        "success": success,
        "result": result.answer,
        "answer": result.answer,
        "run_id": result.run_id,
        "session_id": sub_session,
        "name": safe,
        "handle_id": handle.handle_id,
        "status": result.status,
        "iterations": result.iterations,
        "tool_calls": [tc.get("name") if isinstance(tc, dict) else str(tc) for tc in (result.tool_calls or [])],
        "error": None if success else result.error,
    }


async def continue_subagent(
    parent_runner: Any,
    handle_id: str,
    task: str,
) -> dict[str, Any]:
    """Send a follow-up task to a previously created sub-agent handle."""
    if not str(task or "").strip():
        return {"success": False, "error": "后续任务描述不能为空"}
    handles = (getattr(parent_runner, "context", {}) or {}).get("_subagent_handles") or {}
    handle = handles.get(str(handle_id or ""))
    if not isinstance(handle, SubagentHandle):
        return {"success": False, "error": f"未找到可继续的子代理：{handle_id}"}
    handle.runner.context["prior_messages"] = list(handle.history)
    result = await handle.runner.run(str(task), session_id=handle.session_id)
    success = result.status == "succeeded"
    handle.history.extend([
        {"role": "user", "content": str(task)},
        {"role": "assistant", "content": str(result.answer or "")},
    ])
    handle.last_run_id = result.run_id
    return {
        "success": success,
        "result": result.answer,
        "answer": result.answer,
        "run_id": result.run_id,
        "session_id": handle.session_id,
        "name": handle.name,
        "handle_id": handle.handle_id,
        "continued": True,
        "status": result.status,
        "iterations": result.iterations,
        "tool_calls": [
            tc.get("name") if isinstance(tc, dict) else str(tc)
            for tc in (result.tool_calls or [])
        ],
        "error": None if success else result.error,
    }
