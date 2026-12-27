"""P0-1: Kernel seams —— 可替换内核边界与依赖倒置（借鉴 DeepSeek Harness / Hermes）。

设计目标不是照搬微内核/插件树，而是把 Entelechy 的单体循环拆成六个清晰、
可替换的契约，并让组装点只有一个（``KernelServices`` + ``create_runner``）：

- ``ModelGatewayPort``  ：模型调用（普通 / 轻任务 / 降级链由实现决定）
- ``ToolExecutorPort``  ：工具注册表 + 执行（审批/沙箱策略在其实现内）
- ``SessionStorePort``  ：事件溯源会话存储（derive/checkpoint/rewind/fork）
- ``SandboxPort``       ：OS 级沙箱与隔离完整性报告（full/partial/none）
- ``ApprovalPort``      ：持久审批服务（request/decide）
- ``AgentLoopPort``     ：任务循环（run/resume）

现有实现（RunStore / Executor / FallbackModelGateway / Sandbox / ApprovalService /
NativeAgentRunner）无需修改即可满足协议；新增实现只需满足同一组方法即可替换。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

# ---------------------------------------------------------------------------
# Ports
# ---------------------------------------------------------------------------


@runtime_checkable
class ModelGatewayPort(Protocol):
    """Model call boundary (complete + optional light_complete)."""

    async def complete(self, messages: Any, tools: Any = None, **kwargs: Any) -> Any: ...


@runtime_checkable
class ToolExecutorPort(Protocol):
    """Tool execution boundary."""

    registry: Any

    async def execute_tool(
        self, tool_name: str, arguments: dict[str, Any], context: Any = None
    ) -> Any: ...


@runtime_checkable
class PolicyPort(Protocol):
    """Single authoritative tool-call policy resolver."""

    def resolve(
        self, tool_name: str, arguments: dict[str, Any], context: Any = None,
        permission_manager: Any = None,
    ) -> Any: ...


@runtime_checkable
class SessionStorePort(Protocol):
    """Event-sourced session store boundary."""

    def create_run(self, **kwargs: Any) -> Any: ...
    def get_run(self, run_id: str) -> Any: ...
    def append_event(self, run_id: str, event_type: str, payload: dict[str, Any] | None = None) -> Any: ...
    def get_events(self, run_id: str, *, after_seq: int = 0, limit: int = 500) -> Any: ...
    def derive_messages(self, run_id: str, *, upto_seq: int | None = None) -> Any: ...
    def get_transcript(self, run_id: str, *, limit: int | None = None) -> Any: ...
    def list_tool_invocations(self, run_id: str) -> Any: ...
    def checkpoint_run(self, run_id: str, label: str = "") -> Any: ...
    def rewind_run(self, run_id: str, to_seq: int, *, reason: str = "") -> Any: ...
    def fork_run(self, run_id: str, *, at_seq: int | None = None, session_id: str | None = None) -> Any: ...


@runtime_checkable
class SandboxPort(Protocol):
    """OS sandbox boundary with isolation integrity reporting."""

    def isolation_report(self, workspace: str | None = None) -> dict[str, Any]: ...
    def probe(self, workspace: str | None = None) -> dict[str, Any]: ...
    def confine(
        self, argv: list[str] | tuple[str, ...], workspace: str | None = None,
        *, allow_network: bool = False,
    ) -> tuple[list[str] | None, dict[str, Any]]: ...


@runtime_checkable
class ApprovalPort(Protocol):
    """Persistent approval boundary."""

    def request(self, run_id: str, invocation_id: str, **kwargs: Any) -> Any: ...
    def decide(self, request_id: str, decision: str, **kwargs: Any) -> Any: ...


@runtime_checkable
class AgentLoopPort(Protocol):
    """Agent loop boundary (run + resume)."""

    async def run(self, task_text: str, *, session_id: str, run_id: str | None = None) -> Any: ...

    async def resume(self, run_id: str) -> Any: ...


# ---------------------------------------------------------------------------
# Service bundle + assembly
# ---------------------------------------------------------------------------


@dataclass
class KernelServices:
    """Single assembly point for the native agent kernel."""

    gateway: Any
    executor: Any
    store: Any
    approval: Any | None = None
    sandbox: Any | None = None
    name: str = "native"
    policy_resolver: Any | None = None

    def validate(self) -> list[str]:
        issues: list[str] = []
        if not (hasattr(self.gateway, "complete") or callable(self.gateway)):
            issues.append("gateway must provide complete() or be callable")
        if not hasattr(self.executor, "execute_tool"):
            issues.append("executor must provide execute_tool()")
        if not hasattr(self.executor, "registry"):
            issues.append("executor must expose registry")
        for method in (
            "create_run", "get_run", "append_event", "get_events", "derive_messages",
            "get_transcript", "list_tool_invocations", "checkpoint_run", "rewind_run",
            "fork_run",
        ):
            if not hasattr(self.store, method):
                issues.append(f"store missing {method}()")
        if self.sandbox is not None:
            for method in ("isolation_report", "probe", "confine"):
                if not hasattr(self.sandbox, method):
                    issues.append(f"sandbox must provide {method}()")
        if self.approval is not None and not (
            hasattr(self.approval, "request") and hasattr(self.approval, "decide")
        ):
            issues.append("approval must provide request()/decide()")
        if self.policy_resolver is not None and not hasattr(self.policy_resolver, "resolve"):
            issues.append("policy_resolver must provide resolve()")
        return issues

    def require_valid(self) -> "KernelServices":
        issues = self.validate()
        if issues:
            raise TypeError("invalid KernelServices: " + "; ".join(issues))
        return self

    def isolation_report(self) -> dict[str, Any]:
        if self.sandbox is None:
            return {"backend": "none", "integrity": "unknown", "reason": "no sandbox service attached"}
        try:
            return dict(self.sandbox.isolation_report())
        except Exception:  # noqa: BLE001
            return {"backend": "unknown", "integrity": "unknown", "reason": "isolation_report failed"}


def build_kernel_services(
    *,
    store: Any,
    gateway: Any,
    executor: Any,
    approval: Any | None = None,
    sandbox: Any | None = None,
    name: str = "native",
    policy_resolver: Any | None = None,
) -> KernelServices:
    """Build + validate the native kernel service bundle."""
    if policy_resolver is None:
        policy_resolver = getattr(executor, "policy_resolver", None)
    services = KernelServices(
        gateway=gateway, executor=executor, store=store,
        approval=approval, sandbox=sandbox, name=name,
        policy_resolver=policy_resolver,
    )
    return services.require_valid()


def create_runner(
    services: KernelServices,
    *,
    policy: Any | None = None,
    worker_id: str | None = None,
    system_prompt: str | None = None,
    tool_profile: str | None = None,
    context: dict[str, Any] | None = None,
    on_event: Any | None = None,
):
    """Create a NativeAgentRunner wired to the given kernel services."""
    from entelechy.core.runner import NativeAgentRunner

    services.require_valid()
    approval = services.approval if services.approval is not None else None
    runner = NativeAgentRunner(
        store=services.store,
        gateway=services.gateway,
        executor=services.executor,
        policy=policy,
        worker_id=worker_id,
        system_prompt=system_prompt,
        tool_profile=tool_profile,
        on_event=on_event,
        context=context,
        approval_service=approval,
    )
    runner.kernel = services
    runner.policy_resolver = services.policy_resolver
    return runner


class NativeAgentLoop:
    """``AgentLoopPort`` implementation over ``NativeAgentRunner``."""

    def __init__(
        self,
        services: KernelServices,
        *,
        policy: Any | None = None,
        worker_id: str | None = None,
        system_prompt: str | None = None,
        tool_profile: str | None = None,
        context: dict[str, Any] | None = None,
        on_event: Any | None = None,
    ) -> None:
        self.services = services.require_valid()
        self.policy = policy
        self.worker_id = worker_id
        self.system_prompt = system_prompt
        self.tool_profile = tool_profile
        self.context = context
        self.on_event = on_event

    def _runner(self):
        return create_runner(
            self.services,
            policy=self.policy,
            worker_id=self.worker_id,
            system_prompt=self.system_prompt,
            tool_profile=self.tool_profile,
            context=self.context,
            on_event=self.on_event,
        )

    async def run(
        self, task_text: str, *, session_id: str = "default", run_id: str | None = None
    ) -> Any:
        runner = self._runner()
        if run_id:
            return await runner.run(task_text, session_id=session_id, run_id=run_id)
        return await runner.run(task_text, session_id=session_id)

    async def resume(self, run_id: str, *, session_id: str = "default", prompt: str = "") -> Any:
        runner = self._runner()
        return await runner.resume(run_id, session_id=session_id, prompt=prompt)
