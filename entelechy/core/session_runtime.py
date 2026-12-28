"""P0-1: Native session runtime —— 原生会话运行时（不再以 ReActAgent 作为载体）。

桌面主链路（``/task/stream``、``/chat``、``/task`` 的原生回退路径）只需要
配置、模型适配器、工具执行器、模型路由与会话工作区。过去这些由 legacy
``ReActAgent`` 顺带持有，导致 legacy 无法收敛。本模块用轻量运行时替代，
让主链路彻底摆脱 ``core/agent.py`` 依赖。
"""
from __future__ import annotations

import asyncio
import json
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
        main_provider = str(getattr(config.llm, "provider", "") or "")
        main_base_url = str(getattr(config.llm, "base_url", "") or "").strip()
        main_api_key = str(getattr(config.llm, "api_key", "") or "")
        for prof in getattr(routing_cfg, "profiles", []) or []:
            base_url = main_base_url if (prof.provider == main_provider and main_base_url) else None
            api_key = main_api_key if (prof.provider == main_provider and main_api_key) else None
            llm_cfg = LLMConfig(provider=prof.provider, model=prof.model, base_url=base_url, api_key=api_key)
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
        if "default" not in registered:
            router.add_profile(ModelProfile(
                name="default",
                provider=getattr(config.llm, "provider", "default"),
                adapter=default_adapter,
                context_window=getattr(default_adapter, "context_window", 128000),
                priority=0,
            ))
        router.set_default("default")
        if getattr(routing_cfg, "routing", None):
            for task_name, profile_name in routing_cfg.routing.items():
                try:
                    task_enum = TaskType(task_name)
                except ValueError:
                    logger.warning("ModelRouter: unknown task type '%s'", task_name)
                    continue
                router.set_task_routing(task_enum, [profile_name])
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
        # "Always allow for this project" is persisted per workspace; reload
        # it for new runtimes instead of applying one session's choice to every
        # project in the process.
        try:
            from entelechy.core.workspace_trust import WorkspaceTrustStore

            for tool_name in WorkspaceTrustStore().allowed_tools(workspace):
                permissions.allow_tool(tool_name)
        except Exception:
            pass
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
        from entelechy.core.runner_prompt import DEFAULT_RUNNER_SYSTEM_PROMPT
        from entelechy.tools.task_packs import apply_runner_v2

        context, system_prompt = apply_runner_v2(
            prompt,
            {
                "workspace": self.session_workspace or "",
                "session_id": self.session_id,
            },
            DEFAULT_RUNNER_SYSTEM_PROMPT,
        )
        runner = create_runner(
            services,
            policy=AgentRuntimePolicy.from_config(self.config),
            system_prompt=system_prompt,
            context=context,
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


async def run_native_task_once(
    config: Any,
    *,
    task: str,
    session_id: str = "default",
    folder: str = "",
    auto_confirm: bool = False,
) -> Any:
    """P2-8: run one task through the native kernel (no legacy ReActAgent)."""
    from entelechy.core.kernel import build_kernel_services, create_runner
    from entelechy.core.run_store import RunStore
    from entelechy.core.runner import AgentRuntimePolicy

    runtime = build_native_runtime(
        config,
        session_id=session_id,
        folder=folder,
        permission_mode="full_auto" if auto_confirm else "suggest",
    )
    db_path = getattr(getattr(config, "memory", None), "db_path", None)
    if not db_path:
        raise RuntimeError("config.memory.db_path is required for native runs")
    store = RunStore(db_path)
    services = build_kernel_services(
        store=store,
        gateway=runtime.llm,
        executor=runtime.executor,
        sandbox=getattr(runtime, "sandbox", None),
    )
    from entelechy.core.runner_prompt import DEFAULT_RUNNER_SYSTEM_PROMPT
    from entelechy.tools.task_packs import apply_runner_v2

    context, system_prompt = apply_runner_v2(
        task,
        {
            "workspace": getattr(runtime, "session_workspace", "") or "",
            "session_id": session_id,
        },
        DEFAULT_RUNNER_SYSTEM_PROMPT,
    )
    runner = create_runner(
        services,
        policy=AgentRuntimePolicy.from_config(config),
        worker_id=f"task-{session_id}",
        system_prompt=system_prompt,
        context=context,
    )
    try:
        return await runner.run(task, session_id=session_id)
    finally:
        llm = getattr(runtime, "llm", None)
        close = getattr(llm, "close", None)
        if callable(close):
            try:
                await close()
            except Exception:  # noqa: BLE001
                pass


class NativeBackgroundAgent:
    """P2-8: native streaming adapter for ``BackgroundTaskManager``.

    Emits the legacy JSON-line stream shape (``phase``/``action``/
    ``observation``/``answer``/``error``) while executing on ``NativeAgentRunner``
    with RunStore event sourcing.  Exposes the legacy state attributes that
    ``CheckpointManager`` snapshots so pause/resume checkpoints keep working.
    """

    def __init__(
        self,
        config: Any,
        *,
        runtime: Any | None = None,
        session_id: str = "",
        folder: str = "",
        scope: str = "background",
    ) -> None:
        import uuid

        self.config = config
        self.scope = scope
        self.session_id = session_id or f"{scope}-{uuid.uuid4().hex[:8]}"
        self.folder = folder
        self.runtime = runtime
        self.session_workspace = getattr(runtime, "session_workspace", None) if runtime is not None else None
        self.depth = 0
        # CheckpointManager compatibility state.
        self._conversation_history: list[Any] = []
        self._active_stream_task = None
        self._active_stream_messages: list[Any] = []
        self._active_stream_checkpoint_messages: list[Any] = []
        self._last_history_mode = "native"
        self.use_native_tools = True
        self._tool_result_cache: dict[str, Any] = {}

    def _ensure_runtime(self) -> Any:
        if self.runtime is None:
            self.runtime = build_native_runtime(
                self.config,
                session_id=self.session_id,
                folder=self.folder,
                permission_mode="suggest",
            )
            self.session_workspace = getattr(self.runtime, "session_workspace", None)
        return self.runtime

    @staticmethod
    def _messages_from_store(store: Any, run_id: str) -> list[Any]:
        if not run_id:
            return []
        try:
            from entelechy.models.llm_adapter import Message, ToolCall

            out: list[Any] = []
            for row in store.get_transcript(run_id):
                calls = None
                if row.get("tool_calls"):
                    calls = [
                        ToolCall(
                            id=str(tc.get("id") or ""),
                            name=str(tc.get("name") or ""),
                            arguments=str(tc.get("arguments") or ""),
                        )
                        for tc in row["tool_calls"]
                        if isinstance(tc, dict)
                    ]
                out.append(Message(
                    role=row.get("role") or "user",
                    content=str(row.get("content") or ""),
                    name=row.get("name"),
                    tool_calls=calls,
                    tool_call_id=row.get("tool_call_id"),
                ))
            return out
        except Exception:  # noqa: BLE001
            return []

    @staticmethod
    def _translate_event(event: dict[str, Any]) -> dict[str, Any] | None:
        etype = str(event.get("type") or "")
        if etype == "run.phase":
            phase = str(event.get("phase") or "")
            if not phase:
                return None
            return {"type": "phase", "phase": phase, "detail": event.get("detail") or phase}
        if etype == "tool.started":
            return {"type": "action", "tool": event.get("tool") or "", "arguments": {}}
        if etype == "tool.completed":
            ok = bool(event.get("success"))
            return {
                "type": "observation",
                "content": f"工具 {event.get('tool')} {'完成' if ok else '失败'}",
                "tool": event.get("tool"),
                "success": ok,
            }
        if etype == "run.plan_created":
            return {"type": "plan", "event": "plan_created", "plan": event.get("plan")}
        if etype == "run.plan_progress":
            return {
                "type": "plan",
                "event": "plan_progress",
                "milestone_id": event.get("milestone_id"),
                "status": event.get("status"),
                "evidence": event.get("evidence"),
            }
        if etype == "run.quality_report":
            return {"type": "quality", "event": "quality_report", "report": event.get("report")}
        return None

    async def run_stream(self, prompt: str):
        """Yield legacy-style JSON event lines while running natively."""
        from entelechy.core.kernel import build_kernel_services, create_runner
        from entelechy.core.run_store import RunStore, TERMINAL_RUN_STATES
        from entelechy.core.runner import AgentRuntimePolicy

        runtime = self._ensure_runtime()
        db_path = getattr(getattr(self.config, "memory", None), "db_path", None)
        if not db_path:
            raise RuntimeError("config.memory.db_path is required for native runs")
        store = RunStore(db_path)
        queue: asyncio.Queue = asyncio.Queue()

        async def _on_event(event: dict[str, Any]) -> None:
            await queue.put(("event", event))

        services = build_kernel_services(
            store=store,
            gateway=runtime.llm,
            executor=runtime.executor,
            sandbox=getattr(runtime, "sandbox", None),
        )
        from entelechy.core.runner_prompt import DEFAULT_RUNNER_SYSTEM_PROMPT
        from entelechy.tools.task_packs import apply_runner_v2

        context, system_prompt = apply_runner_v2(
            prompt,
            {
                "workspace": self.session_workspace or "",
                "session_id": self.session_id,
            },
            DEFAULT_RUNNER_SYSTEM_PROMPT,
        )
        runner = create_runner(
            services,
            policy=AgentRuntimePolicy.from_config(self.config),
            worker_id=f"bg-{self.session_id}",
            system_prompt=system_prompt,
            context=context,
            on_event=_on_event,
        )
        run_id_holder = {"run_id": ""}

        async def _consume() -> None:
            try:
                result = await runner.run(prompt, session_id=self.session_id)
                await queue.put(("done", result))
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                await queue.put(("error", exc))

        consumer = asyncio.create_task(_consume())
        try:
            while True:
                kind, payload = await queue.get()
                if kind == "event":
                    event = payload if isinstance(payload, dict) else {}
                    rid = str(event.get("run_id") or "")
                    if rid:
                        run_id_holder["run_id"] = rid
                    translated = self._translate_event(event)
                    if translated:
                        yield json.dumps(translated, ensure_ascii=False)
                    if event.get("type") == "tool.completed" and run_id_holder["run_id"]:
                        history = self._messages_from_store(store, run_id_holder["run_id"])
                        self._conversation_history = history
                        self._active_stream_messages = list(history)
                        self._active_stream_checkpoint_messages = list(history)
                elif kind == "done":
                    result = payload
                    history = self._messages_from_store(store, getattr(result, "run_id", ""))
                    self._conversation_history = history
                    self._active_stream_messages = list(history)
                    self._active_stream_checkpoint_messages = list(history)
                    yield json.dumps(
                        {"type": "answer", "content": getattr(result, "answer", "")},
                        ensure_ascii=False,
                    )
                    return
                elif kind == "error":
                    yield json.dumps(
                        {"type": "error", "content": f"{type(payload).__name__}: {payload}"},
                        ensure_ascii=False,
                    )
                    return
        finally:
            if not consumer.done():
                consumer.cancel()
                try:
                    await consumer
                except (asyncio.CancelledError, Exception):  # noqa: BLE001
                    pass
            rid = run_id_holder["run_id"]
            if rid:
                try:
                    current = store.get_run(rid)
                    if current is not None and current.get("status") not in TERMINAL_RUN_STATES:
                        store.transition_run(rid, "cancelled", fields={"error": "background_cancelled"})
                except Exception:  # noqa: BLE001
                    pass

    async def run(self, prompt: str, **_kwargs: Any) -> Any:
        answer = ""
        async for line in self.run_stream(prompt):
            try:
                event = json.loads(line)
            except Exception:  # noqa: BLE001
                continue
            if event.get("type") == "answer":
                answer = str(event.get("content") or "")
        return SimpleNamespace(answer=answer, iterations=0, tool_calls=[], status="succeeded")

    async def close(self) -> None:
        llm = getattr(self.runtime, "llm", None) if self.runtime is not None else None
        close = getattr(llm, "close", None)
        if callable(close):
            try:
                await close()
            except Exception:  # noqa: BLE001
                pass
