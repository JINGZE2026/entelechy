"""P0-1: Native session runtime —— 原生会话运行时（不再以 ReActAgent 作为载体）。

桌面主链路（``/task/stream``、``/chat``、``/task`` 的原生回退路径）只需要
配置、模型适配器、工具执行器、模型路由与会话工作区。过去这些由 legacy
``ReActAgent`` 顺带持有，导致 legacy 无法收敛。本模块用轻量运行时替代，
让主链路彻底摆脱 ``core/agent.py`` 依赖。
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class NativeSessionRuntime:
    """Minimal runtime carrier for native runs (duck-types what the API layer needs)."""

    session_id: str
    config: Any
    llm: Any
    executor: Any
    registry: Any
    model_router: Any = None
    session_workspace: str | None = None
    depth: int = 0
    kind: str = "native_runtime"
    permissions: Any = None

    @property
    def sandbox(self) -> Any:
        return getattr(self.executor, "sandbox", None)

    @property
    def tool_registry(self) -> Any:
        return self.registry


def build_model_router(config: Any, default_adapter: Any) -> Any:
    """Register configured routing profiles (same semantics as legacy init)."""
    try:
        from entelechy.config import LLMConfig
        from entelechy.models.llm_adapter import create_adapter
        from entelechy.models.model_router import ModelProfile, ModelRouter, TaskType

        router = ModelRouter()
        routing_cfg = getattr(config, "routing", None)
        if routing_cfg is None:
            return None
        registered: set[str] = set()
        for prof in getattr(routing_cfg, "profiles", []) or []:
            llm_cfg = LLMConfig(provider=prof.provider, model=prof.model)
            if not llm_cfg.api_key and prof.provider not in ("local",):
                logger.info("Router profile %s skipped: no API key for '%s'", prof.name, prof.provider)
                continue
            try:
                adapter = create_adapter(SimpleNamespace(llm=llm_cfg))
            except Exception as exc:  # noqa: BLE001
                logger.warning("Router profile %s init failed: %s", prof.name, exc)
                continue
            router.add_profile(ModelProfile(
                name=prof.name,
                provider=prof.provider,
                adapter=adapter,
                context_window=prof.context_window or adapter.context_window,
                cost_per_1k_input=prof.cost_per_1k_input,
                cost_per_1k_output=prof.cost_per_1k_output,
                supports_vision=prof.supports_vision,
                reasoning_model=prof.reasoning_model,
                priority=prof.priority,
                tags=list(getattr(prof, "task_types", []) or []),
            ))
            registered.add(prof.name)
        if getattr(routing_cfg, "routing", None):
            for task_name, profile_name in routing_cfg.routing.items():
                try:
                    task_enum = TaskType(task_name)
                except ValueError:
                    logger.warning("ModelRouter: unknown task type '%s'", task_name)
                    continue
                router.set_task_routing(task_enum, [profile_name])
        if "default" not in registered:
            router.add_profile(ModelProfile(
                name="default",
                provider=getattr(config.llm, "provider", "default"),
                adapter=default_adapter,
                context_window=getattr(default_adapter, "context_window", 128000),
                priority=0,
            ))
        router.set_default("default")
        return router
    except Exception as exc:  # noqa: BLE001
        logger.warning("Native runtime model router init failed: %s", exc)
        return None


def build_native_runtime(
    config: Any,
    *,
    session_id: str,
    folder: str = "",
    permission_mode: str | None = None,
) -> NativeSessionRuntime:
    """Assemble a native session runtime from AgentConfig (no ReActAgent)."""
    from entelechy.core.executor import Executor
    from entelechy.core.permissions import PermissionManager, PermissionMode
    from entelechy.models.llm_adapter import create_adapter
    from entelechy.tools import register_builtin_tools
    from entelechy.tools.registry import ToolRegistry

    llm = create_adapter(config)
    registry = ToolRegistry(config.tools)
    register_builtin_tools(registry)
    executor = Executor(registry, config)
    workspace = str(Path(folder or getattr(config, "workspace", None) or os.getcwd()).expanduser().resolve())
    permissions = None
    try:
        mode = PermissionMode(permission_mode or "suggest")
        permissions = PermissionManager(mode=mode, workspace=workspace)
        executor.set_permission_manager(permissions)
    except Exception as exc:  # noqa: BLE001
        logger.debug("native runtime permission manager init skipped: %s", exc)
    router = build_model_router(config, llm)
    return NativeSessionRuntime(
        session_id=session_id,
        config=config,
        llm=llm,
        executor=executor,
        registry=registry,
        model_router=router,
        session_workspace=workspace,
        permissions=permissions,
    )


async def native_chat_reply(
    runtime: Any,
    message: str,
    *,
    history: list[dict[str, Any]] | None = None,
    attachment_context: str | None = None,
    system_prompt: str | None = None,
) -> str:
    """One-shot conversational reply through the native gateway (no tools)."""
    from entelechy.core.model_gateway import AdapterModelGateway
    from entelechy.models.llm_adapter import Message

    messages: list[Message] = [Message(
        role="system",
        content=system_prompt or (
            "You are Entelechy, a helpful assistant. Reply directly and concisely; "
            "use the conversation history for continuity."
        ),
    )]
    for item in history or []:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = str(item.get("content") or "").strip()
        if role in {"user", "assistant"} and content:
            messages.append(Message(role=role, content=content))
    user_text = str(message or "")
    if attachment_context:
        user_text = f"{user_text}\n\n{attachment_context}"
    messages.append(Message(role="user", content=user_text))
    llm = getattr(runtime, "llm", None)
    if llm is None:
        raise RuntimeError("native runtime has no llm adapter")
    gateway = AdapterModelGateway(llm) if hasattr(llm, "chat") else llm
    response = await gateway.complete(messages)
    return str(getattr(response, "content", "") or "")


class NativeAgentAdapter:
    """Legacy-compatible one-shot surface (``run``/``close``) over the native kernel.

    Used by automations (and any caller that only needs ``await agent.run(prompt)``
    -> ``.answer``) so they no longer instantiate a legacy ``ReActAgent``.
    """

    def __init__(
        self,
        config: Any,
        *,
        runtime: Any | None = None,
        session_id: str = "",
        folder: str = "",
        scope: str = "automation",
    ) -> None:
        import uuid

        self.config = config
        self.scope = scope
        self.session_id = session_id or f"{scope}-{uuid.uuid4().hex[:8]}"
        self.runtime = runtime or build_native_runtime(
            config, session_id=self.session_id, folder=folder,
            permission_mode="suggest",
        )
        self.session_workspace = getattr(self.runtime, "session_workspace", None)
        self.depth = 0

    async def run(self, prompt: str, **_kwargs: Any) -> Any:
        from types import SimpleNamespace

        from entelechy.core.kernel import build_kernel_services, create_runner
        from entelechy.core.run_store import RunStore
        from entelechy.core.runner import AgentRuntimePolicy

        db_path = getattr(getattr(self.config, "memory", None), "db_path", None)
        if not db_path:
            raise RuntimeError("config.memory.db_path is required for native runs")
        store = RunStore(db_path)
        services = build_kernel_services(
            store=store,
            gateway=self.runtime.llm,
            executor=self.runtime.executor,
            sandbox=getattr(self.runtime, "sandbox", None),
        )
        runner = create_runner(
            services,
            policy=AgentRuntimePolicy.from_config(self.config),
            context={
                "workspace": self.session_workspace or "",
                "session_id": self.session_id,
            },
        )
        result = await runner.run(prompt, session_id=self.session_id)
        return SimpleNamespace(
            answer=result.answer,
            iterations=result.iterations,
            tool_calls=result.tool_calls,
            status=result.status,
        )

    async def close(self) -> None:
        return None
