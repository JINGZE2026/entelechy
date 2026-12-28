"""Canonical NativeAgentRunner adapter for non-conversational callers.

Used by swarm specialists, the agent pool, container agents and golden evals
that only need a single prompt -> AgentResult execution. Replaces direct
``ReActAgent`` construction while keeping the same result shape.
"""
from __future__ import annotations

import uuid
from typing import Any

from entelechy.config import AgentConfig
from entelechy.core.executor import Executor
from entelechy.core.permissions import PermissionManager, PermissionMode
from entelechy.core.result import AgentResult
from entelechy.core.run_store import RunStore
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
from entelechy.tools import register_builtin_tools
from entelechy.tools.registry import ToolRegistry


async def run_native_task(
    config: AgentConfig,
    prompt: str,
    *,
    system_prompt: str | None = None,
    gateway: Any | None = None,
    max_iterations: int | None = None,
    max_tool_calls: int | None = None,
    session_id: str | None = None,
    context: dict[str, Any] | None = None,
    tool_profile: str = "core",
    mode: PermissionMode = PermissionMode.SUGGEST,
    labels: dict[str, Any] | None = None,
) -> AgentResult:
    """Run one task through the native kernel and return an AgentResult."""
    cfg = config.model_copy(deep=True) if hasattr(config, "model_copy") else config
    workspace = str(getattr(cfg, "workspace", "") or ".")
    registry = ToolRegistry(cfg.tools)
    register_builtin_tools(registry)
    executor = Executor(registry, cfg)
    executor.set_permission_manager(
        PermissionManager(mode=mode, workspace=workspace)
    )

    llm = gateway
    if llm is None:
        from entelechy.models.llm_adapter import create_adapter

        llm = create_adapter(cfg)

    store_path = str(getattr(getattr(cfg, "memory", None), "db_path", "") or "")
    if not store_path:
        import tempfile

        store_path = tempfile.mkstemp(prefix="entelechy-native-task-", suffix=".db")[1]
    store = RunStore(store_path)
    sid = session_id or f"native-task-{uuid.uuid4().hex[:10]}"
    policy = AgentRuntimePolicy(
        max_iterations=int(max_iterations or getattr(cfg, "max_react_iterations", 15) or 15),
        max_tool_calls=int(max_tool_calls or getattr(cfg, "max_tool_calls", 50) or 50),
        tool_profile=tool_profile,
    )
    run_context: dict[str, Any] = {
        "workspace": workspace,
        "workspace_trusted": True,
        "session_id": sid,
    }
    if context:
        run_context.update(context)
    from entelechy.core.runner_prompt import DEFAULT_RUNNER_SYSTEM_PROMPT
    from entelechy.tools.task_packs import apply_runner_v2

    run_context, system_prompt = apply_runner_v2(
        prompt, run_context, system_prompt or DEFAULT_RUNNER_SYSTEM_PROMPT
    )
    runner = NativeAgentRunner(
        store=store,
        gateway=llm,
        executor=executor,
        policy=policy,
        worker_id=f"native-{uuid.uuid4().hex[:8]}",
        system_prompt=system_prompt,
        tool_profile=tool_profile,
        context=run_context,
    )
    result = await runner.run(prompt, session_id=sid, spec=labels)
    try:
        if gateway is None and hasattr(llm, "close"):
            await llm.close()
    except Exception:  # noqa: BLE001
        pass
    return AgentResult(
        answer=result.answer or result.error or "",
        iterations=result.iterations,
        tool_calls=result.tool_calls,
        trace=[],
        skill_name=None,
    )
