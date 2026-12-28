"""Canonical native-tool Agent Runner (W04).

Single native loop backed by ``RunStore`` (verified prerequisites already live
in ``entelechy/core/run_store.py``: ``list_tool_invocations``, ``list_runs``,
``commit_assistant_batch``, ``complete_tool_invocation``, ``finish_run``).

Flow: model response -> atomic assistant batch + invocations -> tool
executing -> atomic tool result + tool message -> next model call -> atomic
terminal status. Legacy ``ReActAgent`` methods are not rewired here.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
import uuid
from pathlib import Path
from dataclasses import asdict, dataclass, field
from typing import Any, Awaitable, Callable, Optional

from entelechy.core.approval_service import ApprovalService
from entelechy.core.attachments import compose_user_content
from entelechy.core.executor import ExecutionResult
from entelechy.core.model_gateway import (
    AdapterModelGateway,
    ModelCallError,
    ModelResponse,
    normalize_response,
    normalize_tool_call,
)
from entelechy.core.run_store import (
    RunConflictError,
    RunNotFoundError,
    RunStore,
    TERMINAL_RUN_STATES,
)
from entelechy.core.token_meter import TokenMeter
from entelechy.core.quality_gate import QualityGate, RepairLoop
from entelechy.core.quality_rubric import (
    RubricReport,
    infer_task_type,
    llm_quality_review,
)
from entelechy.core.result_budget import budget_tool_result
from entelechy.core.task_planner import (
    PLAN_UPDATE_TOOL_SCHEMA,
    Plan,
    generate_plan,
    plan_from_dict,
    plan_gaps,
    plan_static_context,
    render_plan_markdown,
    render_plan_status,
)
from entelechy.models.llm_adapter import LLMAdapter, Message

logger = logging.getLogger(__name__)
EventCallback = Callable[[dict[str, Any]], Optional[Awaitable[None]]]

# C1: 检索/取证类工具（预算提示按此统计，避免模型无限检索耗尽工具预算）。
_RETRIEVAL_TOOLS = frozenset({
    "web_search", "web_fetch", "deep_research", "browser_extract",
})
# ---- Recovery nudges (A1/A2/A3) -------------------------------------------
# They are appended as trailing user turns for a single model call and are
# never persisted into the run transcript.

_TRUNCATION_NUDGE = (
    "【系统提示】你上一次的输出被长度上限截断，单次内容过大。请改用分块方式继续，不要重写已完成的文件：\n"
    "1) 用 file_write 先写入文件的前半部分（骨架/结构），再用 file_write(mode=\"append\") 追加后续部分；\n"
    "2) 单次 content 控制在约 6000 字符以内；\n"
    "3) 文档类交付物优先用 make_docx / make_pptx / make_xlsx / make_html 的结构化参数，而不是把整份内容塞进一次 file_write。\n"
    "现在请继续完成任务。"
)

_FINALIZE_NUDGE = (
    "【系统提示】你上一轮没有输出任何内容，但工具调用已经执行过。请不要再调用工具，"
    "直接用中文给出最终回答：已完成的工作、每个交付物的真实绝对路径、关键数字与口径、"
    "以及仍未完成的部分（如有）。如果确实没有产出任何文件，也请明确说明原因。"
)

_PLAN_CHECKPOINT_NUDGE = (
    "【系统提示】执行计划检查点：请先用 3-6 行简要列出剩余步骤与验收标准，"
    "然后继续调用工具完成任务。不要停止，不要只输出计划。"
)

# B8: PPT deliverables must be grounded in real retrieved data first.
_PPT_TASK_RE = re.compile(
    r"(?i)(pptx?|幻灯片|演示文稿|演示稿|路演|slide\s*deck|slides?)"
)
_PPT_RESEARCH_SKIP_RE = re.compile(
    r"(?:无需|不用|不需要|不必|禁止).{0,8}(?:检索|搜索|联网|上网)"
    r"|(?:根据|基于|使用)(?:以上|以下|附件|给定|提供|上传).{0,6}(?:材料|数据|内容|文档|表格)"
    r"|不要使用网络|offline|no\s+search",
    re.IGNORECASE,
)
_PPT_RESEARCH_NUDGE = (
    "【系统提示】这是 PPT/演示稿任务。若主题涉及具体数据、最新事实或外部案例，先用 web_search / "
    "web_fetch 检索 1–2 次并记录来源（名称/链接/年份），禁止凭记忆编造数字；通用概念或用户已提供"
    "材料时可直接编写，不要反复检索。随后用 make_pptx 一次性提交完整演示稿（避免多轮重写），"
    "并根据返回的 design_audit / render_audit 只修正空白、溢出、缺页等明显问题后交付。"
)

# B9: coding deliverables must pass a real smoke run before being delivered.
_CODING_SMOKE_NUDGE = (
    "【系统提示】你修改/创建了代码文件但之后还没有运行任何验证。交付前请实际执行冒烟验证："
    "1) 运行项目测试（如 pytest / unittest / npm test）；"
    "2) 用真实命令行/导入路径跑一遍默认参数（例如不带可选参数运行 CLI、import 包并调用入口），"
    "确认不会崩溃；3) 若失败，按报错修复后重新运行，直到通过（或如实说明未通过项）。"
    "验证通过后再给出最终回答。"
)

_CODE_EXTENSIONS = (
    ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".go", ".rs", ".java",
    ".kt", ".rb", ".php", ".cs", ".c", ".cc", ".cpp", ".h", ".hpp", ".sh",
    ".bash", ".zsh", ".sql", ".vue", ".svelte", ".swift",
)
_CODE_VERIFY_SIGNALS = (
    "pytest", "py.test", "unittest", "npm test", "npm run build", "npm run test",
    "yarn test", "pnpm test", "node ", "deno ", "python -m", "python3 -m",
    "python -c", "python3 -c", "python ", "python3 ", "--help", "-h",
    "cargo test", "cargo build", "go test", "go build", "mvn ", "gradle",
    "make ", "dotnet ", "tsc", "eslint", "ruff", "mypy", "flake8",
)

# C5: read-only tools safe to run concurrently within one model batch.
# Write/stateful tools (file_write, shell_execute, browser_navigate/click,
# code_execute, generation tools...) stay strictly serial.
_PARALLEL_READONLY_TOOLS = frozenset({
    "web_search", "web_fetch",
    "file_read", "read_file", "file_list", "get_file_info", "get_directory_tree",
    "analyze_spreadsheet", "process_document",
    "git_status", "git_diff", "git_log", "git_show",
    "memory_search", "skill_search", "skill_list", "duckdb_query",
})

# C5: generation tools whose identical repeat call is suppressed within a run.
_GENERATION_TOOLS = frozenset({
    "make_docx", "make_pptx", "make_xlsx", "make_html", "artifact_generate",
})


@dataclass
class AgentRuntimePolicy:
    """Runtime limits for one canonical run."""

    max_iterations: int = 15
    max_tool_calls: int = 50
    max_consecutive_failures: int = 3
    lease_seconds: float = 60.0
    tool_profile: str = "core"
    auto_plan: bool = False
    max_total_tokens: int | None = None
    max_cost_usd: float | None = None
    # A4: a single model call must never block the worker forever.
    model_call_timeout: float = 600.0
    model_call_retries: int = 1
    # A1: iteration at which a one-shot plan checkpoint is injected (0=off).
    plan_checkpoint_at: int = 0
    # B7: compress the replayed transcript once it exceeds this token estimate.
    compress_at_tokens: int = 64000
    compress_keep_turns: int = 4
    cost_per_1k_input: float = 0.0
    cost_per_1k_output: float = 0.0
    # C2: token budget for one tool result replayed to the model (0=off).
    result_token_budget: int = 8000
    # C1: intent planning + acceptance gate.
    enable_planning: bool = True
    plan_repair_limit: int = 2
    plan_model_timeout: float = 60.0
    plan_max_milestones: int = 7
    # C3: per-domain quality rubric gate + verify→repair→re-verify loop.
    enable_rubric_gate: bool = True
    rubric_repair_limit: int = 2
    rubric_llm_review: bool = False
    # C5: parallel execution of read-only tools (write tools remain serial).
    enable_parallel_readonly: bool = True
    parallel_readonly_limit: int = 4
    # 1.3.0: hard retrieval quota + closing headroom guard (fixes 1.2.0 benchmark
    # where runs burned the whole tool budget on retrieval without producing files).
    hard_retrieval_quota: bool = True
    retrieval_tool_cap: int = 0  # 0 = auto (max(4, max_tool_calls // 3))
    # P1-6: self-evolution loop (episode + skill usage + MEMORY.md lessons).
    enable_learning_loop: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_config(cls, config: Any) -> "AgentRuntimePolicy":
        long_running = bool(getattr(config, "long_running", False))
        max_iterations = (
            int(getattr(config, "long_task_max_iterations", 60))
            if long_running
            else int(getattr(config, "max_react_iterations", 25))
        )
        tools_cfg = getattr(config, "tools", None)
        llm_cfg = getattr(config, "llm", None)
        # C2: 未显式配置压缩阈值时按已知模型窗口 ×0.55 动态推导；
        # 未知模型回退 64000。显式配置（含 0=关闭）原样保留。
        if "context_compress_at_tokens" in getattr(config, "model_fields_set", set()):
            compress_at = int(getattr(config, "context_compress_at_tokens", 64000) or 0)
        else:
            window = LLMAdapter.window_for_model(getattr(llm_cfg, "model", None))
            compress_at = int(window * 0.55) if window else 64000
        return cls(
            max_iterations=max(1, max_iterations),
            max_tool_calls=max(1, int(getattr(config, "max_tool_calls", 50))),
            max_consecutive_failures=int(getattr(config, "failure_budget", 3) or 3),
            tool_profile=getattr(tools_cfg, "default_profile", "core") or "core",
            auto_plan=long_running,
            model_call_timeout=float(getattr(config, "model_call_timeout", 600.0) or 600.0),
            model_call_retries=int(getattr(config, "model_call_retries", 1) or 0),
            plan_checkpoint_at=int(getattr(config, "planner_auto_threshold", 0) or 0),
            max_total_tokens=getattr(config, "max_total_tokens", None),
            max_cost_usd=getattr(config, "max_cost_usd", None),
            compress_at_tokens=compress_at,
            compress_keep_turns=int(getattr(config, "context_compress_keep_turns", 4) or 4),
            cost_per_1k_input=float(getattr(llm_cfg, "cost_per_1k_input", 0.0) or 0.0),
            cost_per_1k_output=float(getattr(llm_cfg, "cost_per_1k_output", 0.0) or 0.0),
            result_token_budget=int(getattr(config, "tool_result_token_budget", 8000) or 0),
            enable_planning=bool(getattr(config, "enable_task_planning", True)),
            plan_repair_limit=int(getattr(config, "plan_repair_limit", 2) or 0),
            plan_model_timeout=float(getattr(config, "plan_model_timeout", 60.0) or 60.0),
            plan_max_milestones=int(getattr(config, "plan_max_milestones", 7) or 7),
            enable_rubric_gate=bool(getattr(config, "enable_quality_rubric", True)),
            rubric_repair_limit=int(getattr(config, "rubric_repair_limit", 2) or 0),
            rubric_llm_review=bool(getattr(config, "rubric_llm_review", False)),
            enable_parallel_readonly=bool(getattr(config, "enable_parallel_readonly", True)),
            parallel_readonly_limit=max(
                1, int(getattr(config, "parallel_readonly_limit", 4) or 4)
            ),
            hard_retrieval_quota=bool(getattr(config, "hard_retrieval_quota", True)),
            retrieval_tool_cap=max(0, int(getattr(config, "retrieval_tool_cap", 0) or 0)),
        )


@dataclass
class RunResult:
    run_id: str
    status: str
    answer: str = ""
    iterations: int = 0
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None


class _RunnerSummarizer:
    """Minimal LLMAdapter-shaped facade over the runner gateway (B7).

    ``ContextCompressor`` expects ``llm.chat_async(messages)`` returning an
    object with ``.content`` and ``llm.max_input_tokens``.  The runner only has
    a gateway, so this adapter bridges the two without creating a second LLM
    client/config.
    """

    def __init__(self, runner: "NativeAgentRunner", max_input_tokens: int) -> None:
        self.runner = runner
        self.max_input_tokens = max_input_tokens

    async def chat_async(self, messages: list[Message]) -> ModelResponse:
        return await self.runner._summarize_complete(messages)


class NativeAgentRunner:
    """Single canonical native-tool execution loop backed by RunStore."""

    def __init__(
        self,
        *,
        store: RunStore,
        gateway: Any,
        executor: Any,
        policy: AgentRuntimePolicy | None = None,
        worker_id: str | None = None,
        system_prompt: str | None = None,
        tool_profile: str | None = None,
        on_event: EventCallback | None = None,
        context: dict[str, Any] | None = None,
        approval_service: ApprovalService | None = None,
    ) -> None:
        self.store = store
        self.approvals = approval_service or ApprovalService(store)
        # P0-1: kernel seam attachment (set by kernel.create_runner or embedders).
        self.kernel: Any = None
        if hasattr(gateway, "complete"):
            self.gateway = gateway
        elif hasattr(gateway, "chat"):
            self.gateway = AdapterModelGateway(gateway)
        elif callable(gateway):
            self.gateway = gateway
        else:
            raise TypeError("gateway must provide complete(), chat(), or be callable")
        self.executor = executor
        self.registry = getattr(executor, "registry", None)
        self.policy = policy or AgentRuntimePolicy()
        self.worker_id = worker_id or f"worker_{uuid.uuid4().hex[:8]}"
        self.system_prompt = system_prompt or (
            "You are an autonomous agent. Use tools to complete the task. "
            "When finished, answer directly without calling more tools."
        )
        self.tool_profile = tool_profile or self.policy.tool_profile or "core"
        self.on_event = on_event
        self.context = dict(context or {})
        self._untrusted_content_seen = bool(self.context.get("untrusted_content", False))
        cfg = getattr(executor, "config", None)
        if "workspace" not in self.context and cfg is not None and getattr(cfg, "workspace", None):
            self.context["workspace"] = cfg.workspace
        # A2/A3: in-memory recovery nudges appended to the next model call.
        # They are deliberately NOT persisted into the run transcript so the
        # session history stays clean.
        self._pending_nudges: list[str] = []
        self._active_run: tuple[str, int] | None = None
        self._model_attempts = 0
        self._truncation_recoveries = 0
        self._finalize_attempts = 0
        self._plan_checkpoint_done = False
        self._repair_nudged: set[str] = set()
        self.quality_gate = QualityGate()
        self.repair_loop = RepairLoop(
            max_attempts=max(0, int(getattr(self.policy, "rubric_repair_limit", 2) or 0))
        )
        # B7: token/cost accounting + context compression state.
        self.token_meter = TokenMeter()
        self._tokens = self.token_meter.tokens
        self._cost_usd = 0.0
        self._estimate_error = None
        self._compressor: Any = None
        self._compression_count = 0
        # C2: 估算校准 — 上次主模型调用的输入估算与真实 usage 的比值。
        self._last_input_estimate: int | None = None
        self._estimate_error: float | None = None
        self._run_started = time.monotonic()
        # B8/B9: per-run gate state.
        self._ppt_checked = False
        self._coded_smoke_nudged = False
        self._verification_seen_after_write = True
        self._gen_cache: dict[str, dict[str, Any]] = {}
        # C1: per-run plan / phase state.
        self._plan: Plan | None = None
        self._plan_repair_attempts = 0
        self._phase: str | None = None
        self._executing_started = False
        # C3: per-run rubric state.
        self._rubric_repair_attempts = 0
        self._rubric_report: RubricReport | None = None
        self._rubric_review_note = ""
        # C6: last model identity / fallback trace attached to events.
        self._last_model_info: dict[str, Any] = {}
        # C7: goal persistence (lazy GoalStore on the same RunStore db).
        self._goal_store: Any = None
        # C12: report style inferred from the task wording.
        self._report_style = "default"

    async def _emit(self, event_type: str, payload: dict[str, Any] | None = None) -> None:
        if self.on_event is None:
            return
        try:
            maybe = self.on_event({"type": event_type, **(payload or {})})
            if asyncio.iscoroutine(maybe):
                await maybe
        except Exception:
            logger.debug("Runner event callback failed", exc_info=True)

    async def _record_model_fallback(self, run_id: str, payload: dict[str, Any]) -> None:
        """C6: 主模型失败自动降级后记录 trace（事件 + SSE）。"""
        try:
            self.store.append_event(run_id, "run.model_fallback", payload)
        except Exception:  # noqa: BLE001
            logger.debug("failed to persist model_fallback", exc_info=True)
        await self._emit("run.model_fallback", payload)

    async def _set_phase(self, run_id: str, phase: str, detail: str = "") -> None:
        """C1: 阶段真实化 — 在真实转换点持久化 run.phase 并推送 SSE。"""
        if self._phase == phase:
            return
        self._phase = phase
        payload: dict[str, Any] = {"run_id": run_id, "phase": phase}
        if detail:
            payload["detail"] = detail
        try:
            self.store.append_event(run_id, "run.phase", payload)
        except Exception:  # noqa: BLE001
            logger.debug("failed to persist run.phase", exc_info=True)
        await self._emit("run.phase", payload)

    def _tool_schemas(self) -> list[dict[str, Any]] | None:
        if self.registry is None:
            return None
        schemas: list[dict[str, Any]] | None = None
        if self.context.get("v2_task_pack"):
            try:
                from entelechy.tools.task_packs import pack_schemas

                schemas = pack_schemas(self.context.get("task_type"), self.registry)
            except Exception:
                schemas = None
        if schemas is None:
            profile = None if self.tool_profile in ("admin", "all") else self.tool_profile
            try:
                schemas = self.registry.to_openai_functions(profile=profile)
            except TypeError:
                try:
                    schemas = self.registry.to_openai_functions()
                except Exception:
                    return None
            except Exception:
                return None
        # C1/cache: 计划创建后整轮保持工具清单稳定（执行首轮即含 plan_update），
        # 避免中途 schema 变化打断 prefix cache；Runner 拦截该内部工具。
        if schemas is not None and self._plan is not None:
            schemas = [*schemas, PLAN_UPDATE_TOOL_SCHEMA]
        return schemas

    def _available_tool_names(self) -> list[str]:
        """C1: 规划器可引用的真实工具名（防止规划自造 scholar_search 之类）。"""
        names: list[str] = []
        for schema in self._tool_schemas() or []:
            fn = schema.get("function") if isinstance(schema, dict) else None
            name = fn.get("name") if isinstance(fn, dict) else None
            if name:
                names.append(str(name))
        return names

    def _plan_budget_note(self, run_id: str) -> str:
        """C1: 每轮注入真实剩余预算，避免检索/试错把工具预算耗尽。"""
        try:
            events = self.store.get_events(run_id, limit=100000)
        except Exception:  # noqa: BLE001
            return ""
        tools_used = 0
        retrieval_used = 0
        iterations = 0
        for e in events:
            etype = e.get("type")
            if etype == "tool.completed":
                tools_used += 1
                payload = e.get("payload") or {}
                if str(payload.get("tool") or "") in _RETRIEVAL_TOOLS:
                    retrieval_used += 1
            elif etype == "model.response":
                iterations += 1
        max_tools = max(1, self.policy.max_tool_calls)
        max_iters = max(1, self.policy.max_iterations)
        retrieval_cap = max(4, max_tools // 3)
        remaining = max_tools - tools_used
        lines = [
            f"预算状态：工具调用已用 {tools_used}/{max_tools}，模型轮次 {iterations}/{max_iters}；"
            f"检索/取证类已用 {retrieval_used} 次（建议上限 {retrieval_cap} 次）。"
        ]
        if remaining <= max(6, max_tools // 6):
            lines.append(
                "预算告急：立即停止扩展检索/试错，先确保交付物已按 path_hint 落盘并调用 "
                "plan_update 汇报，然后给出最终回答。"
            )
        elif remaining <= max_tools // 2:
            lines.append(
                "预算过半：停止新增检索方向，转入产出阶段（写文件/生成交付物），只做必要补充与验证。"
            )
        else:
            lines.append(
                f"纪律：检索/取证不超过 {retrieval_cap} 次工具调用，达到后立即转入产出阶段，"
                "先出完整初稿再补充。"
            )
        return "\n".join(lines)

    def _derive_messages(self, run_id: str) -> list[dict[str, Any]]:
        """P0-2: 模型上下文从事件日志派生（旧 run 自动回退到 run_messages 投影）。"""
        derive = getattr(self.store, "derive_messages", None)
        if callable(derive):
            try:
                return derive(run_id)
            except Exception:  # noqa: BLE001
                logger.debug("derive_messages failed for %s; using transcript", run_id, exc_info=True)
        return self.store.get_transcript(run_id)

    def _messages(self, run_id: str) -> list[Message]:
        messages = [Message(role="system", content=self.system_prompt)]
        # C1/cache: 计划/契约/预算上限固定在缓存前缀，history 只追加；
        # 里程碑状态写入 plan_update 工具结果，预算告急附加到新工具结果。
        if self._plan is not None:
            from entelechy.core.runner_metering import static_budget_context

            messages.append(Message(
                role="system", name="task_planner",
                content=plan_static_context(self._plan, style=self._report_style)
                + "\n\n" + static_budget_context(self.policy),
            ))
        attachment_text = self.context.get("attachment_context_text")
        memory_text = (
            self.context.get("memory_context_text")
            or self.context.get("explicit_memory_text")
        )
        capability_text = self.context.get("capability_context_text")
        prior_deliverables_text = self.context.get("prior_deliverables_text")
        combined_context_parts = [
            p for p in (memory_text, capability_text, prior_deliverables_text, attachment_text) if p
        ]
        combined_context = "\n\n".join(combined_context_parts) if combined_context_parts else None
        vision_blocks = self.context.get("attachment_vision_blocks") or []
        # Prior conversational turns from the same session (earlier runs +
        # legacy chat/task messages), supplied by the API layer so a new run
        # continues the thread. Only plain user/assistant content is carried;
        # tool calls/results stay in their original run transcript.
        prior = self.context.get("prior_messages") or []
        if isinstance(prior, list):
            for item in prior:
                if not isinstance(item, dict):
                    continue
                role = item.get("role")
                content = str(item.get("content") or "").strip()
                if role in {"user", "assistant"} and content:
                    messages.append(Message(role=role, content=content))
        first_user = True
        for row in self._derive_messages(run_id):
            role = row.get("role") or "user"
            content = row.get("content") or ""
            calls = row.get("tool_calls") or []
            if role == "assistant" and calls:
                messages.append(Message(
                    role="assistant", content=content,
                    tool_calls=[normalize_tool_call(tc) for tc in calls],
                ))
            elif role == "tool":
                messages.append(Message(
                    role="tool", content=content, tool_call_id=row.get("tool_call_id")
                ))
            else:
                content_value: Any = content
                if role == "user" and first_user:
                    first_user = False
                    if combined_context or vision_blocks:
                        content_value = compose_user_content(content, combined_context, vision_blocks)
                messages.append(Message(
                    role=role if role in {"system", "user", "assistant"} else "user",
                    content=content_value,
                ))
        # A2/A3 recovery nudges (truncation / finalize / plan checkpoint) ride
        # along as trailing user turns for this model call only.
        for nudge in self._pending_nudges:
            messages.append(Message(role="user", content=nudge))
        return messages

    async def _heartbeat_loop(self) -> None:
        """Keep the run lease alive while a long model/tool call is awaited.

        A4: heartbeats used to happen only between steps, so any call longer
        than ``lease_seconds`` (60s) let the lease expire and the run hung in
        ``running`` forever.
        """
        interval = max(1.0, self.policy.lease_seconds / 3.0)
        while True:
            await asyncio.sleep(interval)
            active = self._active_run
            if active is None:
                return
            run_id, fence = active
            try:
                ok = self.store.heartbeat_run(
                    run_id, self.worker_id, fence, lease_seconds=self.policy.lease_seconds
                )
            except Exception:  # noqa: BLE001
                logger.debug("lease heartbeat failed for %s", run_id, exc_info=True)
                continue
            if not ok:
                logger.warning("lease lost while awaiting call for run %s", run_id)
                return

    async def _lease_guarded(self, awaitable: Any) -> Any:
        """Await *awaitable* while a background task renews the run lease."""
        keeper = asyncio.create_task(self._heartbeat_loop())
        try:
            return await awaitable
        finally:
            keeper.cancel()
            try:
                await keeper
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

    # ---- B7: token/cost budgets + context compression ---------------------

    def _record_usage(self, response: ModelResponse) -> None:
        usage = getattr(response, "usage", None)
        if not isinstance(usage, dict) or not usage:
            self._last_input_estimate = None
            return
        from entelechy.core.runner_metering import resolve_usage_rates

        rates = resolve_usage_rates(
            self.policy, response, self._last_model_info, self.executor
        )
        self.token_meter.record_usage(
            usage,
            input_estimate=self._last_input_estimate,
            **rates,
        )
        self._tokens = self.token_meter.tokens
        self._cost_usd = self.token_meter.cost_usd
        self._estimate_error = self.token_meter.estimate_error
        self._last_input_estimate = None

    def _budget_error(self) -> tuple[str, str] | None:
        return self.token_meter.budget_error(
            max_total_tokens=self.policy.max_total_tokens,
            max_cost_usd=self.policy.max_cost_usd,
        )

    async def _summarize_complete(self, messages: list[Message]) -> ModelResponse:
        """One auxiliary model call used by the compressor (no tools)."""
        timeout = min(float(self.policy.model_call_timeout or 120.0), 120.0)
        # C6: summarization is a light task — routed to the cheap model when available.
        if hasattr(self.gateway, "light_complete"):
            coro = self.gateway.light_complete(messages)
        elif hasattr(self.gateway, "complete"):
            coro = self.gateway.complete(messages)
        else:
            coro = self.gateway(messages, None)
        resp = await self._lease_guarded(asyncio.wait_for(coro, timeout=timeout))
        normalized = normalize_response(resp)
        self._record_usage(normalized)
        return normalized

    def _get_compressor(self, threshold: int) -> Any:
        from entelechy.core.context_compressor import ContextCompressor

        if self._compressor is None:
            max_context = max(2000, int(threshold / 0.8))
            self._compressor = ContextCompressor(
                _RunnerSummarizer(self, max_input_tokens=max_context),
                compression_threshold=0.8,
                max_context_tokens=max_context,
                recent_turns_to_keep=max(1, int(self.policy.compress_keep_turns or 4)),
            )
        return self._compressor

    async def _maybe_compress(self, run_id: str, messages: list[Message]) -> list[Message]:
        threshold = int(self.policy.compress_at_tokens or 0)
        if threshold <= 0 or len(messages) < 6:
            return messages
        try:
            compressor = self._get_compressor(threshold)
            if not compressor.should_compress(messages):
                return messages
        except Exception:  # noqa: BLE001
            return messages
        started = {
            "run_id": run_id,
            "threshold": threshold,
            "message_count": len(messages),
        }
        try:
            self.store.append_event(run_id, "run.compaction_started", started)
        except Exception:  # noqa: BLE001
            logger.debug("failed to persist compaction_started event", exc_info=True)
        await self._emit("run.compaction_started", started)
        try:
            compressed = await compressor.compress(messages)
        except Exception as exc:  # noqa: BLE001
            logger.warning("context compression failed for run %s: %s", run_id, exc)
            failed = {"run_id": run_id, "ok": False, "error": f"{type(exc).__name__}: {exc}"}
            try:
                self.store.append_event(run_id, "run.compaction_finished", failed)
            except Exception:  # noqa: BLE001
                logger.debug("failed to persist compaction_finished event", exc_info=True)
            await self._emit("run.compaction_finished", failed)
            return messages
        if not compressed or len(compressed) >= len(messages):
            skipped = {"run_id": run_id, "ok": False, "reason": "not_reduced"}
            try:
                self.store.append_event(run_id, "run.compaction_finished", skipped)
            except Exception:  # noqa: BLE001
                logger.debug("failed to persist compaction_finished event", exc_info=True)
            await self._emit("run.compaction_finished", skipped)
            return messages
        self._compression_count += 1
        metrics = compressor.last_metrics
        payload: dict[str, Any] = {
            "run_id": run_id,
            "count": self._compression_count,
            "original_messages": getattr(metrics, "original_messages", len(messages)),
            "compressed_messages": len(compressed),
            "original_tokens": getattr(metrics, "original_tokens", None),
            "compressed_tokens": getattr(metrics, "compressed_tokens", None),
            "compression_ratio": getattr(metrics, "compression_ratio", None),
            "key_facts_preserved": getattr(metrics, "key_facts_preserved", None),
            "shadowed_messages": max(0, len(messages) - len(compressed)),
            "threshold": threshold,
        }
        try:
            self.store.append_event(run_id, "run.context_compressed", payload)
        except Exception:  # noqa: BLE001
            logger.debug("failed to persist context_compressed event", exc_info=True)
        await self._emit("run.context_compressed", payload)
        finished = {"run_id": run_id, "ok": True, **payload}
        try:
            self.store.append_event(run_id, "run.compaction_finished", finished)
        except Exception:  # noqa: BLE001
            logger.debug("failed to persist compaction_finished event", exc_info=True)
        await self._emit("run.compaction_finished", finished)
        return compressed

    async def _emit_progress(self, run_id: str, iteration: int) -> None:
        from entelechy.core.runner_metering import build_progress_payload

        payload = build_progress_payload(
            run_id=run_id,
            iteration=iteration,
            tokens=self._tokens,
            cost_usd=self._cost_usd,
            elapsed_s=time.monotonic() - self._run_started,
            cache_stats=self.token_meter.cache_stats,
            estimate_error=self._estimate_error,
            model_info=self._last_model_info,
        )
        try:
            self.store.append_event(run_id, "run.progress", payload)
        except Exception:  # noqa: BLE001
            logger.debug("failed to persist run.progress event", exc_info=True)
        await self._emit("run.progress", payload)

    async def _model(self, run_id: str) -> ModelResponse:
        messages = self._messages(run_id)
        messages = await self._maybe_compress(run_id, messages)
        self._last_input_estimate = sum(
            LLMAdapter.estimate_tokens(m.content) for m in messages
        )
        tools = self._tool_schemas()

        async def _call() -> Any:
            stream_fn = getattr(self.gateway, "complete_stream", None)
            if stream_fn is None:
                if hasattr(self.gateway, "complete"):
                    return await self.gateway.complete(messages, tools=tools)
                return await self.gateway(messages, tools)
            pending: list[str] = []
            last_flush = [-1.0]
            emitted = {"any": False}

            async def flush(force: bool = False) -> None:
                if not pending:
                    return
                now = time.monotonic()
                if not force and now - last_flush[0] < 0.12 and sum(len(p) for p in pending) < 36:
                    return
                delta = "".join(pending)
                pending.clear()
                last_flush[0] = now
                if not delta:
                    return
                try:
                    self.store.append_event(run_id, "answer.delta", {"delta": delta})
                except Exception:  # noqa: BLE001
                    logger.debug("failed to persist answer.delta", exc_info=True)
                await self._emit("answer.delta", {"run_id": run_id, "delta": delta})

            async def on_delta(text: str) -> None:
                if not text:
                    return
                emitted["any"] = True
                pending.append(text)
                await flush(False)

            try:
                resp = await stream_fn(messages, tools=tools, on_delta=on_delta)
                await flush(True)
                return resp
            except Exception:
                await flush(True)
                if not emitted["any"]:
                    # 首 token 前失败：回退非流式路径（含备用模型链与既有重试）。
                    if hasattr(self.gateway, "complete"):
                        return await self.gateway.complete(messages, tools=tools)
                    return await self.gateway(messages, tools)
                raise

        self._model_attempts += 1
        timeout = float(self.policy.model_call_timeout or 0)
        retries = max(0, int(self.policy.model_call_retries or 0))
        last_error: Exception | None = None

        def _retryable(exc: BaseException) -> bool:
            if isinstance(exc, ModelCallError):
                return bool(exc.retryable) and not bool(getattr(exc, "truncated", False))
            if isinstance(exc, (asyncio.TimeoutError, TimeoutError, ConnectionError)):
                return True
            status = getattr(exc, "status_code", None)
            return isinstance(status, int) and (status in {408, 429} or 500 <= status < 600)

        for attempt in range(retries + 1):
            try:
                coro = _call()
                if timeout > 0:
                    coro = asyncio.wait_for(coro, timeout=timeout)
                resp = await self._lease_guarded(coro)
                normalized = normalize_response(resp)
                self._record_usage(normalized)
                model_info: dict[str, Any] = {"profile": self.tool_profile}
                if normalized.model:
                    model_info["model"] = normalized.model
                fallback_from = getattr(normalized, "fallback_from", None)
                if fallback_from:
                    fallback_model = getattr(normalized, "fallback_model", None) or normalized.model
                    model_info["fallback_from"] = fallback_from
                    model_info["fallback_model"] = fallback_model
                    await self._record_model_fallback(run_id, {
                        "run_id": run_id,
                        "from": fallback_from,
                        "to": fallback_model,
                        "attempt": attempt + 1,
                    })
                self._last_model_info = model_info
                return normalized
            except asyncio.TimeoutError as exc:
                last_error = exc
                logger.warning(
                    "model call timed out after %.0fs (attempt %d/%d) for run %s",
                    timeout, attempt + 1, retries + 1, run_id,
                )
                if attempt < retries:
                    await asyncio.sleep(min(2.0 * (attempt + 1), 10.0))
                    continue
                raise ModelCallError(
                    f"模型调用超时（>{timeout:.0f}s，已重试 {retries} 次）",
                    retryable=True,
                    raw=exc,
                ) from exc
            except Exception as exc:
                last_error = exc
                if attempt < retries and _retryable(exc):
                    logger.warning(
                        "model call failed transiently (attempt %d/%d) for run %s: %s: %s",
                        attempt + 1, retries + 1, run_id, type(exc).__name__, exc,
                    )
                    await asyncio.sleep(min(2.0 * (attempt + 1), 10.0))
                    continue
                if isinstance(exc, ModelCallError):
                    raise
                raise ModelCallError(
                    f"模型调用失败：{type(exc).__name__}: {exc}",
                    retryable=_retryable(exc),
                    raw=exc,
                ) from exc
        raise ModelCallError(f"模型调用失败：{last_error}", retryable=True, raw=last_error)

    def _result(self, run: dict[str, Any], *, answer: str | None = None, iterations: int | None = None) -> RunResult:
        if answer is None:
            result = run.get("result")
            answer = (
                str(result.get("answer") or "") if isinstance(result, dict)
                else (str(result) if isinstance(result, str) else "")
            )
        invocations = self.store.list_tool_invocations(run["run_id"])
        if iterations is None:
            iterations = sum(
                1 for e in self.store.get_events(run["run_id"], limit=100000)
                if e["type"] == "model.response"
            )
        return RunResult(
            run_id=run["run_id"], status=run.get("status", "unknown"), answer=answer,
            iterations=iterations,
            tool_calls=[
                {
                    "invocation_id": inv["invocation_id"], "tool": inv["tool_name"],
                    "arguments": inv["arguments"], "status": inv["status"],
                    "error": inv.get("error"), "provider_call_id": inv.get("provider_call_id"),
                }
                for inv in invocations
            ],
            error=run.get("error") or run.get("termination_reason"),
        )

    def _prepare(self, prompt: str, session_id: str, run_id: str | None) -> tuple[dict[str, Any], int]:
        if run_id:
            run = self.store.get_run(run_id)
            if run is None:
                run = self.store.create_run(
                    run_id=run_id, session_id=session_id, kind="native_agent",
                    spec={"task": prompt}, policy=self.policy.to_dict(),
                )
            if prompt and not any(m.get("role") == "user" for m in self.store.get_transcript(run_id)):
                self.store.add_run_message(run_id, run["session_id"], "user", prompt)
            run = self.store.get_run(run_id)
            if run is None:
                raise RunNotFoundError(run_id)
            if run["status"] in TERMINAL_RUN_STATES or run["status"] in {
                "waiting_approval", "paused", "budget_exceeded", "cancelling",
            }:
                return run, int(run["fence_token"])
            if run["status"] == "running":
                owner = run.get("lease_owner")
                expires = run.get("lease_expires_at")
                now = time.time()
                if owner == self.worker_id and (expires is None or float(expires) >= now):
                    return run, int(run["fence_token"])
                if owner and owner != self.worker_id and expires is not None and float(expires) >= now:
                    raise RunConflictError(f"run {run_id} is leased by {owner}")
                if owner and (expires is None or float(expires) < now):
                    # Expired worker: settle executing tools and requeue first.
                    self.store.recover_interrupted_runs()
                    run = self.store.get_run(run_id)
                    if run is None:
                        raise RunNotFoundError(run_id)
                else:
                    # Unleased running run (e.g. resumed after approval).
                    acquired = self.store.acquire_run_lease(
                        run_id, self.worker_id, lease_seconds=self.policy.lease_seconds
                    )
                    if acquired is not None:
                        return acquired, int(acquired["fence_token"])
                    raise RunConflictError(f"unable to lease running run {run_id}")
            if run["status"] == "queued":
                claimed = self.store.claim_run(
                    run["run_id"], self.worker_id, lease_seconds=self.policy.lease_seconds
                )
                if claimed is None:
                    raise RunConflictError(f"unable to claim run {run_id}")
                return claimed, int(claimed["fence_token"])
            return run, int(run["fence_token"])

        run = self.store.create_run(
            session_id=session_id, kind="native_agent",
            spec={"task": prompt}, policy=self.policy.to_dict(),
        )
        self.store.add_run_message(run["run_id"], session_id, "user", prompt)
        claimed = self.store.claim_run(
            run["run_id"], self.worker_id, lease_seconds=self.policy.lease_seconds
        )
        if claimed is None:
            raise RunConflictError(f"unable to claim new run {run['run_id']}")
        return claimed, int(claimed["fence_token"])

    def _fail_run(self, run_id: str, fence: int, detail: str, reason: str, status: str = "failed") -> dict[str, Any]:
        try:
            failed = self.store.transition_run(
                run_id, status, fence_token=fence,
                fields={"error": detail, "termination_reason": reason},
                event_type=f"run.{status}",
            )
        except RunConflictError:
            failed = self.store.get_run(run_id) or {"run_id": run_id, "status": status, "error": detail}
        self._sync_goal(run_id, status)
        return failed

    def _sync_goal(self, run_id: str, status: str | None = None) -> None:
        """C7: 持久化 goal（目标/里程碑/进度），供中断、预算超限、关机后续跑。"""
        try:
            from entelechy.core.goal_store import GoalStore

            if self._goal_store is None:
                self._goal_store = GoalStore(self.store.db_path)
            self._goal_store.upsert_from_run(self.store, run_id, status=status)
        except Exception:  # noqa: BLE001
            logger.debug("goal sync failed for run %s", run_id, exc_info=True)

    def _approval_required(self, inv: dict[str, Any], context: dict[str, Any]) -> bool:
        """Return True when this invocation must wait for a persistent approval."""
        if inv.get("approval_id"):
            # ApprovalService only sets approval_id after consuming allowed_once.
            return False
        classify = getattr(self.executor, "classify_call", None)
        if callable(classify):
            try:
                preflight = classify(inv["tool_name"], inv["arguments"], context)
            except Exception:
                preflight = {}
            if preflight.get("allowed") is False:
                return False
            # The classifier is the authoritative policy result.  Do not
            # fall through to ToolSpec.requires_confirm: that legacy flag is
            # already reflected in the classifier, and checking it again
            # makes FULL_AUTO and project-scoped allows wait for approval.
            if "requires_confirmation" in preflight:
                return bool(preflight["requires_confirmation"])
        spec = None
        if self.registry is not None:
            try:
                spec = self.registry.get(inv["tool_name"])
            except Exception:
                spec = None
        return bool(spec is not None and getattr(spec, "requires_confirm", False))

    async def _watch_tool_cancel(self, run_id: str, cancel_event: asyncio.Event) -> None:
        """Wake a running tool when the durable run requests cancellation."""
        while not cancel_event.is_set():
            await asyncio.sleep(0.2)
            try:
                run = self.store.get_run(run_id)
            except Exception:  # noqa: BLE001
                return
            if not run:
                return
            if run.get("cancel_requested") or run.get("status") in {"cancelling", "cancelled"}:
                cancel_event.set()
                return
            if run.get("status") in TERMINAL_RUN_STATES:
                return

    def _budgeted_tool_content(
        self, run_id: str, inv: dict[str, Any], output: Any, budget: int | None
    ) -> str | None:
        """Bound model-facing result content and spill the full value when needed."""
        content = budget_tool_result(output, budget)
        if content is None:
            return None
        workspace = self.context.get("workspace")
        if not workspace:
            return content
        try:
            from entelechy.core.spill import SpillStore

            raw = (
                output
                if isinstance(output, str)
                else json.dumps(output, ensure_ascii=False, default=str)
            )
            ref = SpillStore(workspace=workspace).save_text(
                str(self.context.get("session_id") or run_id),
                raw,
                suggested_name=f"{inv.get('tool_name') or 'tool'}.txt",
            )
            return (
                f"{content}\n\n[完整工具结果已保存到 {ref['path']} "
                f"（{ref['bytes']} bytes）；可用 file_read/grep 分段读取]"
            )
        except Exception:  # noqa: BLE001
            logger.debug("tool result spill skipped", exc_info=True)
            return content

    async def _execute_tool(self, run_id: str, inv: dict[str, Any], fence: int) -> str:
        invocation_id = inv["invocation_id"]
        preflight_context = {
            **self.context,
            "run_id": run_id,
            "invocation_id": invocation_id,
            "tool_call_id": inv.get("provider_call_id"),
            # W07: every prior tool result is treated as untrusted data.
            "untrusted_content": self._untrusted_content_seen,
        }
        if inv["status"] in {"proposed", "ready"} and self._approval_required(inv, preflight_context):
            self.approvals.request(
                run_id,
                invocation_id,
                workspace=str(preflight_context.get("workspace") or ""),
            )
            await self._emit("approval.requested", {
                "run_id": run_id, "invocation_id": invocation_id, "tool": inv["tool_name"],
            })
            return "waiting_approval"
        if inv["status"] == "proposed":
            self.store.transition_tool_invocation(invocation_id, "ready")
        self.store.transition_tool_invocation(invocation_id, "executing")
        # 1.3.0: hard retrieval quota — once exhausted (or tool budget nearly
        # spent) refuse further retrieval calls without burning the failure
        # budget and tell the model to switch to producing deliverables.
        if self.policy.hard_retrieval_quota and inv["tool_name"] in _RETRIEVAL_TOOLS:
            blocked = self._retrieval_block_reason(run_id, invocation_id)
            if blocked:
                msg = (
                    f"检索配额已用尽（{blocked}）：{inv['tool_name']} 未执行。"
                    "请立即停止检索并转入产出阶段：用已有来源落盘交付物"
                    "（file_write/make_docx/make_pptx 等），补齐缺失章节与引用后再收尾。"
                )
                self.store.complete_tool_invocation(
                    invocation_id, success=False, error=msg, fence_token=fence,
                    tool_content=json.dumps(
                        {"success": False, "quota_exhausted": True, "error": msg},
                        ensure_ascii=False,
                    ),
                )
                await self._emit("tool.completed", {
                    "run_id": run_id, "invocation_id": invocation_id,
                    "tool": inv["tool_name"], "success": False, "quota_exhausted": True,
                })
                return "denied"
        await self._emit("tool.started", {
            "run_id": run_id, "invocation_id": invocation_id, "tool": inv["tool_name"],
        })
        spec = None
        if self.registry is not None:
            try:
                spec = self.registry.get(inv["tool_name"])
            except Exception:
                spec = None
        sandbox_requirement = getattr(spec, "sandbox_requirement", "none") if spec else "none"
        cancel_event = asyncio.Event()
        context = {
            **self.context,
            "run_id": run_id,
            "invocation_id": invocation_id,
            "tool_call_id": inv.get("provider_call_id"),
            # W04 forwards declared requirement; W07 enforces sandbox/network.
            "sandbox_requirement": sandbox_requirement,
            # W05: ApprovalService only sets approval_id after allowed_once
            # consumption, so this invocation is explicitly pre-approved.
            "approval_id": inv.get("approval_id"),
            "approval_granted": bool(inv.get("approval_id")),
            "untrusted_content": self._untrusted_content_seen,
            "idempotency_key": self.store.idempotency_key(run_id, invocation_id),
            # P1-4: native tools (delegate_task/spawn_job/task_board) need the
            # active runner to spawn isolated native sub-agents.
            "_runner": self,
            # C3: sub-agents / deep research report live progress through this.
            "progress_callback": self._make_progress_callback(run_id, inv["tool_name"]),
            "cancel_event": cancel_event,
        }
        idempotent = bool(getattr(spec, "idempotency_support", False)) if spec else bool(
            inv.get("idempotency_support")
        )
        dup_key = self._generation_dup_key(inv["tool_name"], inv["arguments"])
        cached = self._gen_cache.get(dup_key) if dup_key else None
        try:
            if cached is not None:
                duplicate_output = dict(cached)
                duplicate_output.update({
                    "duplicate_suppressed": True,
                    "note": (
                        "相同参数的生成调用本轮已成功执行过，已复用上次结果（不重复生成）。"
                        "请直接使用/导出该产物并在最终回答中汇报。"
                    ),
                })
                result = ExecutionResult(
                    True, duplicate_output, inv["tool_name"], None
                )
            else:
                watcher = asyncio.create_task(self._watch_tool_cancel(run_id, cancel_event))
                try:
                    result = await self.executor.execute_tool(
                        inv["tool_name"], inv["arguments"], context=context
                    )
                finally:
                    watcher.cancel()
                    try:
                        await watcher
                    except (asyncio.CancelledError, Exception):
                        pass
        except asyncio.CancelledError:
            raise
        except BaseException:
            # Leave executing for W08 recovery; never rewrite status here.
            raise
        output_dict = result.output if isinstance(result.output, dict) else {}
        if output_dict.get("cancelled"):
            self.store.complete_tool_invocation(
                invocation_id, success=False, error="tool_cancelled", fence_token=fence,
                tool_content=json.dumps(output_dict, ensure_ascii=False, default=str),
            )
            self._untrusted_content_seen = True
            await self._emit("tool.completed", {
                "run_id": run_id, "invocation_id": invocation_id,
                "tool": inv["tool_name"], "success": False, "cancelled": True,
            })
            return "cancelled"
        current_run = self.store.get_run(run_id)
        cancel_race = bool(
            current_run
            and (
                current_run.get("cancel_requested")
                or current_run.get("status") in {"cancelling", "cancelled"}
            )
        )
        if cancel_race and not idempotent:
            self.store.mark_tool_unknown(
                invocation_id, error="unknown_after_cancel", fence_token=fence
            )
            self._untrusted_content_seen = True
            await self._emit("tool.completed", {
                "run_id": run_id, "invocation_id": invocation_id,
                "tool": inv["tool_name"], "success": False, "unknown": True,
            })
            return "unknown"
        if result.success:
            # C2: 回放给模型的工具消息按 token 预算截断；完整结果仍存 result_preview。
            budget = getattr(spec, "result_token_budget", None) if spec else None
            if budget is None:
                budget = self.policy.result_token_budget
            from entelechy.core.runner_metering import budget_alert_suffix

            tool_content = self._budgeted_tool_content(run_id, inv, result.output, budget)
            suffix = budget_alert_suffix(self._plan_budget_note(run_id))
            if suffix:
                if tool_content is None:
                    tool_content = (
                        result.output if isinstance(result.output, str)
                        else json.dumps(result.output, ensure_ascii=False, default=str)
                    )
                tool_content += suffix
            self.store.complete_tool_invocation(
                invocation_id, success=True, result=result.output, fence_token=fence,
                tool_content=tool_content,
            )
            self._queue_repair_nudge(result.output)
            if inv["tool_name"] in {
                "web_search", "web_fetch", "deep_research", "browser_extract",
                "browser_navigate",
            }:
                self._ppt_research_done = True
            if (
                dup_key
                and isinstance(result.output, dict)
                and result.output.get("success")
                and not result.output.get("duplicate_suppressed")
            ):
                try:
                    self._gen_cache[dup_key] = json.loads(json.dumps(
                        result.output, ensure_ascii=False, default=str
                    ))
                except Exception:  # noqa: BLE001
                    pass
        else:
            self.store.complete_tool_invocation(
                invocation_id, success=False,
                error=result.error or "tool execution failed", fence_token=fence,
            )
        from entelechy.core.tool_trust import tool_result_taints

        if not result.success or tool_result_taints(inv["tool_name"]):
            self._untrusted_content_seen = True
        await self._emit("tool.completed", {
            "run_id": run_id, "invocation_id": invocation_id,
            "tool": inv["tool_name"], "success": bool(result.success),
        })
        if result.success:
            return "succeeded"
        # A workspace-trust denial is an environment gate, not a task failure:
        # it must not consume the failure budget (a parallel batch of denied
        # code/shell calls used to abort the whole run instantly).
        if "workspace_untrusted" in str(result.error or ""):
            return "untrusted"
        # Same reasoning for deterministic policy denials (SSRF guard, path
        # guard, dangerous-command guard): retrying the identical call can
        # never succeed, so burning the failure budget on it kills runs whose
        # real work is already done.
        if "Hard harness denied" in str(result.error or ""):
            return "denied"
        # 模型自造工具名（如 scholar_search）属于可自愈的失误：把注册表错误
        # 回传给模型即可，不应消耗失败预算把整次任务判死。
        if "not found in registry" in str(result.error or ""):
            return "unknown_tool"
        return "failed"

    def _retrieval_quota_cap(self) -> int:
        explicit = int(getattr(self.policy, "retrieval_tool_cap", 0) or 0)
        if explicit > 0:
            return explicit
        return max(4, max(1, int(self.policy.max_tool_calls or 1)) // 3)

    def _retrieval_block_reason(self, run_id: str, exclude_invocation_id: str = "") -> str:
        """1.3.0: 返回检索被硬性拦截的原因（空串=允许）。"""
        try:
            invocations = self.store.list_tool_invocations(run_id)
        except Exception:  # noqa: BLE001
            return ""
        retrieval_used = sum(
            1 for inv in invocations
            if inv.get("invocation_id") != exclude_invocation_id
            and str(inv.get("tool_name") or "") in _RETRIEVAL_TOOLS
        )
        cap = self._retrieval_quota_cap()
        if retrieval_used >= cap:
            return f"检索类工具已用 {retrieval_used}/{cap} 次"
        max_tools = max(1, int(self.policy.max_tool_calls or 1))
        reserve = max(2, min(6, max_tools // 10))
        if len(invocations) >= max_tools - reserve:
            return f"工具预算告急（已提交 {len(invocations)}/{max_tools} 次，保留 {reserve} 次用于产出）"
        return ""

    def _repair_headroom_ok(self, run_id: str) -> bool:
        """1.3.0: 收尾修复护栏 — 轮次/工具预算见底时不再拦回修复，直接如实交付。"""
        try:
            events = self.store.get_events(run_id, limit=100000)
            model_calls = sum(1 for e in events if e.get("type") == "model.response")
            tool_calls = len(self.store.list_tool_invocations(run_id))
        except Exception:  # noqa: BLE001
            return True
        max_iters = max(1, int(self.policy.max_iterations or 1))
        max_tools = max(1, int(self.policy.max_tool_calls or 1))
        return (max_iters - model_calls) > 2 and (max_tools - tool_calls) > 2

    def _is_parallel_safe(self, run_id: str, inv: dict[str, Any]) -> bool:
        """C5: 只读白名单 + 无需审批 + 并发开启 → 可与其他只读调用并发。"""
        if not self.policy.enable_parallel_readonly:
            return False
        if int(self.policy.parallel_readonly_limit or 1) <= 1:
            return False
        name = str(inv.get("tool_name") or "")
        if name not in _PARALLEL_READONLY_TOOLS:
            return False
        try:
            preflight_context = {
                **self.context,
                "run_id": run_id,
                "invocation_id": inv.get("invocation_id"),
                "tool_call_id": inv.get("provider_call_id"),
                "untrusted_content": self._untrusted_content_seen,
            }
            return not self._approval_required(inv, preflight_context)
        except Exception:  # noqa: BLE001
            return False

    def _collect_parallel_group(
        self, run_id: str, pending: list[dict[str, Any]], start: int
    ) -> list[dict[str, Any]]:
        """C5: 从 start 起收集连续的安全只读调用（最多 N 路，写工具/审批项切断分组）。"""
        limit = max(1, int(self.policy.parallel_readonly_limit or 4))
        group: list[dict[str, Any]] = []
        for inv in pending[start:]:
            if not self._is_parallel_safe(run_id, inv):
                break
            group.append(inv)
            if len(group) >= limit:
                break
        return group

    async def _execute_parallel_group(
        self, run_id: str, group: list[dict[str, Any]], fence: int
    ) -> list[str]:
        """C5: 并发执行一组只读调用；结果按批次原始顺序返回，事件由 RunStore 定序。"""
        limit = max(1, int(self.policy.parallel_readonly_limit or 4))
        sem = asyncio.Semaphore(limit)

        async def _one(inv: dict[str, Any]) -> str:
            async with sem:
                return await self._execute_tool(run_id, inv, fence)

        results = await asyncio.gather(*(_one(inv) for inv in group), return_exceptions=True)
        outcomes: list[str] = []
        for item in results:
            if isinstance(item, asyncio.CancelledError):
                raise item
            if isinstance(item, BaseException):
                logger.warning("parallel read-only tool failed for run %s: %s", run_id, item)
                outcomes.append("failed")
            else:
                outcomes.append(str(item))
        return outcomes

    async def run(
        self,
        prompt: str = "",
        *,
        session_id: str = "default",
        run_id: str | None = None,
        spec: dict[str, Any] | None = None,
        policy: dict[str, Any] | None = None,
    ) -> RunResult:
        run, fence = self._prepare(prompt, session_id, run_id)
        run_id = run["run_id"]
        from entelechy.core.tool_trust import resume_taint_state

        self._untrusted_content_seen = resume_taint_state(
            self.store, run_id, self.context
        )
        if run["status"] in TERMINAL_RUN_STATES or run["status"] in {
            "waiting_approval", "paused", "budget_exceeded",
        }:
            return self._result(run)
        if run["status"] == "cancelling":
            return self._result(self._fail_run(run_id, fence, "user_cancelled", "user_cancelled", "cancelled"))
        consecutive_failures = 0
        self._active_run = (run_id, fence)
        self._model_attempts = 0
        self._truncation_recoveries = 0
        self._finalize_attempts = 0
        self._plan_checkpoint_done = False
        self._pending_nudges = []
        self._repair_nudged = set()
        # B7/B8/B9 per-run state.
        self.token_meter = TokenMeter()
        self._tokens = self.token_meter.tokens
        self._cost_usd = 0.0
        self._compressor = None
        self._compression_count = 0
        self._run_started = time.monotonic()
        self._ppt_research_done = False
        self._ppt_research_nudged = False
        self._coded_smoke_nudged = False
        # C1 per-run state.
        self._plan = None
        self._plan_repair_attempts = 0
        self._phase = None
        self._executing_started = False
        # C3 per-run state.
        self._rubric_repair_attempts = 0
        self._rubric_report = None
        self._rubric_review_note = ""
        self._last_model_info = {}
        self.context.pop("plan_text", None)
        # C7: persist goal row early so crashes/interrupts remain resumable.
        self._sync_goal(run_id, "running")
        # B1: expose the user's own task wording to tools so generation tools
        # can derive verification constraints by default.
        task_text = str(prompt or "").strip()
        if not task_text:
            try:
                for msg in self.store.get_transcript(run_id):
                    if msg.get("role") == "user" and str(msg.get("content") or "").strip():
                        task_text = str(msg.get("content") or "")
            except Exception:  # noqa: BLE001
                task_text = ""
        self._gen_cache = {}
        if not self.context.get("project"):
            self.context["project"] = str(
                self.context.get("workspace") or session_id or "default"
            )
        if task_text:
            self.context["task_text"] = task_text[:4000]
            # Phase B: persist the derived task brief once per run so it is
            # replayable and can drive quality gates/repair feedback later.
            try:
                from entelechy.playbooks import resolve_playbook

                playbook = resolve_playbook(task_text)
                if playbook is not None:
                    brief = playbook.build_brief(task_text)
                    self.context["task_playbook"] = playbook.id
                    self.context["task_brief"] = asdict(brief)
                    if not any(
                        e.get("type") == "run.task_brief"
                        for e in self.store.get_events(run_id, limit=100000)
                    ):
                        self.store.append_event(run_id, "run.task_brief", {
                            "playbook": playbook.id,
                            "brief": asdict(brief),
                        })
                    try:
                        from entelechy.core.task_workspace import TaskWorkspace

                        TaskWorkspace(self.context.get("workspace"), run_id).save_brief(brief)
                    except Exception:  # noqa: BLE001
                        logger.debug("task workspace brief save skipped", exc_info=True)
            except Exception:  # noqa: BLE001
                logger.debug("task brief derivation skipped", exc_info=True)
        # C12: report style derived from task wording (research/paper plans).
        try:
            from entelechy.research.report_styles import style_for_task

            self._report_style = style_for_task(task_text)
        except Exception:  # noqa: BLE001
            self._report_style = "default"
        # C2: layered memory (explicit + episodic + reflections) for the task.
        if task_text and not self.context.get("memory_context_text"):
            try:
                from entelechy.core.memory_bootstrap import build_layered_memory

                layered = await build_layered_memory(
                    task_text,
                    explicit_text=str(self.context.get("explicit_memory_text") or ""),
                    session_id=session_id,
                    db_path=str(getattr(self.store, "db_path", "") or "") or None,
                    memory_dir=self.context.get("memory_dir") or None,
                    project=str(self.context.get("project") or ""),
                )
                if layered.get("text"):
                    self.context["memory_context_text"] = layered["text"]
                    try:
                        self.store.append_event(run_id, "run.memory_loaded", {
                            "run_id": run_id,
                            "explicit_chars": layered.get("explicit_chars", 0),
                            "episodes": layered.get("episodes", 0),
                            "reflections": layered.get("reflections", 0),
                            "user_memory_chars": layered.get("user_memory_chars", 0),
                        })
                    except Exception:  # noqa: BLE001
                        pass
            except Exception:  # noqa: BLE001
                logger.debug("layered memory bootstrap skipped", exc_info=True)
        self._ppt_task = bool(
            _PPT_TASK_RE.search(task_text)
        ) and not bool(_PPT_RESEARCH_SKIP_RE.search(task_text))

        # C1: 意图拆解 — 结构化规划；resume 恢复原计划与进度；
        # 规划失败静默降级为现行自由执行，绝不阻塞任务。
        try:
            is_resume = any(
                m.get("role") == "assistant" for m in self.store.get_transcript(run_id)
            )
        except Exception:  # noqa: BLE001
            is_resume = False
        if is_resume:
            self._restore_plan(run_id)
            self._restore_gate_state(run_id)
        elif self.policy.enable_planning and len(task_text) >= 12 and not self._ppt_task:
            await self._set_phase(run_id, "planning", "正在拆解任务")
            try:
                plan = await self._lease_guarded(generate_plan(
                    self.gateway, task_text,
                    workspace=str(self.context.get("workspace") or ""),
                    tool_profile=self.tool_profile,
                    timeout=self.policy.plan_model_timeout,
                    max_milestones=self.policy.plan_max_milestones,
                    available_tools=self._available_tool_names(),
                    max_tool_calls=self.policy.max_tool_calls,
                    max_iterations=self.policy.max_iterations,
                    on_usage=self._record_usage,
                ))
            except Exception:  # noqa: BLE001
                logger.debug("task planning failed", exc_info=True)
                plan = None
            if plan is not None:
                self._plan = plan
                self.context["plan_text"] = render_plan_markdown(plan)
                payload = {"run_id": run_id, **plan.to_dict()}
                try:
                    self.store.append_event(run_id, "run.plan_created", payload)
                except Exception:  # noqa: BLE001
                    logger.debug("failed to persist plan_created", exc_info=True)
                await self._emit("run.plan_created", payload)
                self._sync_goal(run_id, "running")
            else:
                skip_payload = {"run_id": run_id, "reason": "plan_generation_failed"}
                try:
                    self.store.append_event(run_id, "run.plan_skipped", skip_payload)
                except Exception:  # noqa: BLE001
                    pass
                await self._emit("run.plan_skipped", skip_payload)

        while True:
            run = self.store.get_run(run_id)
            if run is None:
                raise RunNotFoundError(run_id)
            if run["status"] in TERMINAL_RUN_STATES or run["status"] in {
                "waiting_approval", "paused", "budget_exceeded",
            }:
                return self._result(run)
            if run["status"] == "cancelling" or run.get("cancel_requested"):
                return self._result(self._fail_run(run_id, fence, "user_cancelled", "user_cancelled", "cancelled"))
            if run.get("pause_requested"):
                try:
                    paused = self.store.pause_run(
                        run_id, fence_token=fence, worker_id=self.worker_id
                    )
                except RunConflictError:
                    paused = self.store.get_run(run_id) or run
                self._sync_goal(run_id, "paused")
                return self._result(paused)

            if not self.store.heartbeat_run(
                run_id, self.worker_id, fence, lease_seconds=self.policy.lease_seconds
            ):
                current = self.store.get_run(run_id) or run
                if current["status"] in TERMINAL_RUN_STATES or current["status"] in {
                    "paused", "waiting_approval", "budget_exceeded",
                }:
                    return self._result(current)
                if current["status"] == "cancelling" or current.get("cancel_requested"):
                    continue
                raise RunConflictError(f"stale worker/lease for run {run_id}")
            invocations = self.store.list_tool_invocations(run_id)
            if any(inv["status"] == "waiting_approval" for inv in invocations):
                try:
                    run = self.store.transition_run(run_id, "waiting_approval", fence_token=fence)
                except RunConflictError:
                    run = self.store.get_run(run_id) or run
                self._sync_goal(run_id, "waiting_approval")
                return self._result(run)

            pending = [inv for inv in invocations if inv["status"] in {"proposed", "ready"}]
            if pending:
                idx = 0
                while idx < len(pending):
                    inv = pending[idx]
                    current = self.store.get_run(run_id) or run
                    if current["status"] == "cancelling" or current.get("cancel_requested"):
                        break
                    if current.get("pause_requested"):
                        try:
                            paused = self.store.pause_run(
                                run_id, fence_token=fence, worker_id=self.worker_id
                            )
                        except RunConflictError:
                            paused = self.store.get_run(run_id) or current
                        self._sync_goal(run_id, "paused")
                        return self._result(paused)
                    if inv["tool_name"] == "plan_update":
                        outcomes = [await self._handle_plan_update(run_id, inv, fence)]
                        idx += 1
                    else:
                        # C5: 同一批只读白名单调用并发执行（≤N 路），写工具保持串行。
                        group = self._collect_parallel_group(run_id, pending, idx)
                        if len(group) > 1:
                            outcomes = list(await self._lease_guarded(
                                self._execute_parallel_group(run_id, group, fence)
                            ))
                            idx += len(group)
                        else:
                            outcomes = [await self._lease_guarded(
                                self._execute_tool(run_id, inv, fence)
                            )]
                            idx += 1
                    if any(o in {"waiting_approval", "unknown", "cancelled"} for o in outcomes):
                        break
                    for outcome in outcomes:
                        if outcome == "failed":
                            consecutive_failures += 1
                        elif outcome == "succeeded":
                            consecutive_failures = 0
                    # "untrusted"/"denied"/"unknown_tool" neither increment nor reset the failure streak
                    if not self.store.heartbeat_run(
                        run_id, self.worker_id, fence, lease_seconds=self.policy.lease_seconds
                    ):
                        current = self.store.get_run(run_id) or run
                        if current["status"] in TERMINAL_RUN_STATES or current["status"] in {
                            "paused", "waiting_approval", "budget_exceeded",
                        }:
                            return self._result(current)
                        if current["status"] == "cancelling" or current.get("cancel_requested"):
                            break
                        raise RunConflictError(f"stale worker/lease for run {run_id}")
                continue

            model_calls = sum(
                1 for e in self.store.get_events(run_id, limit=100000)
                if e["type"] == "model.response"
            )
            if model_calls >= self.policy.max_iterations:
                return self._result(self._fail_with_autosave(
                    run_id, fence,
                    f"budget_exceeded: max_iterations reached ({model_calls}/{self.policy.max_iterations})",
                    "max_iterations", "budget_exceeded",
                ))
            # Failed model calls do not create model.response events, so cap the
            # raw attempt count as well to guarantee termination.
            if self._model_attempts >= self.policy.max_iterations + 8:
                return self._result(self._fail_with_autosave(
                    run_id, fence,
                    f"model error: 模型调用失败次数过多（{self._model_attempts} 次），任务中止",
                    "model_error",
                ))
            if (
                self.policy.max_consecutive_failures > 0
                and consecutive_failures >= self.policy.max_consecutive_failures
            ):
                return self._result(self._fail_with_autosave(
                    run_id, fence,
                    f"tool failure budget reached ({consecutive_failures}/{self.policy.max_consecutive_failures})",
                    "tool_failure_budget", "failed",
                ))

            budget_error = self._budget_error()
            if budget_error:
                message, reason = budget_error
                return self._result(self._fail_with_autosave(
                    run_id, fence, message, reason, "budget_exceeded",
                ))

            # A1: auto_plan used to be dead metadata — honour it with a single
            # bounded plan checkpoint so long tasks re-anchor before drifting.
            if (
                self.policy.auto_plan
                and self.policy.plan_checkpoint_at > 0
                and not self._plan_checkpoint_done
                and model_calls >= self.policy.plan_checkpoint_at
            ):
                self._plan_checkpoint_done = True
                self._pending_nudges.append(_PLAN_CHECKPOINT_NUDGE)
                await self._emit("run.plan_checkpoint", {
                    "run_id": run_id, "iteration": model_calls,
                })

            # B8: PPT tasks must retrieve grounded data before authoring slides.
            if self._ppt_task and not self._ppt_research_done and not self._ppt_research_nudged:
                self._ppt_research_nudged = True
                self._pending_nudges.append(_PPT_RESEARCH_NUDGE)
                try:
                    self.store.append_event(run_id, "run.ppt_research_gate", {
                        "run_id": run_id, "iteration": model_calls,
                    })
                except Exception:  # noqa: BLE001
                    logger.debug("failed to persist ppt_research_gate", exc_info=True)
                await self._emit("run.ppt_research_gate", {
                    "run_id": run_id, "iteration": model_calls,
                })

            if not self._executing_started:
                self._executing_started = True
                await self._set_phase(run_id, "executing", "正在执行任务")
            try:
                resp = await self._model(run_id)
            except ModelCallError as exc:
                # A2: output was cut off by the token budget — ask the model to
                # chunk instead of failing a run whose work is already done.
                if getattr(exc, "truncated", False) and self._truncation_recoveries < 2:
                    self._truncation_recoveries += 1
                    self._pending_nudges.append(_TRUNCATION_NUDGE)
                    await self._emit("run.recovery", {
                        "run_id": run_id, "kind": "truncated_output",
                        "attempt": self._truncation_recoveries,
                    })
                    continue
                return self._result(self._fail_with_autosave(
                    run_id, fence, f"model error: {type(exc).__name__}: {exc}", "model_error"
                ))
            except Exception as exc:
                return self._result(self._fail_with_autosave(
                    run_id, fence, f"model error: {type(exc).__name__}: {exc}", "model_error"
                ))
            # Nudges were consumed by this call.
            self._pending_nudges = []
            await self._emit_progress(run_id, model_calls + 1)
            current = self.store.get_run(run_id)
            if current is None:
                raise RunNotFoundError(run_id)
            if current["status"] == "cancelling" or current.get("cancel_requested"):
                return self._result(self._fail_run(run_id, fence, "user_cancelled", "user_cancelled", "cancelled"))

            if resp.tool_calls:
                existing = len(self.store.list_tool_invocations(run_id))
                if existing + len(resp.tool_calls) > self.policy.max_tool_calls:
                    return self._result(self._fail_with_autosave(
                        run_id, fence,
                        f"工具调用预算耗尽（budget_exceeded）：已提交 {existing} 次，待执行 {len(resp.tool_calls)} 次，"
                        f"上限 {self.policy.max_tool_calls}。任务未完成，当前批次工具调用未执行。",
                        "max_tool_calls", "budget_exceeded",
                    ))
                batch = []
                for tc in resp.tool_calls:
                    spec_obj = None
                    if self.registry is not None:
                        try:
                            spec_obj = self.registry.get(tc.name)
                        except Exception:
                            spec_obj = None
                    batch.append({
                        "id": tc.id, "name": tc.name,
                        "arguments": tc.parsed_arguments or {},
                        "tool_version": getattr(spec_obj, "tool_version", "1") if spec_obj else "1",
                        "side_effect_class": (
                            getattr(spec_obj, "side_effect_scope", "unknown") if spec_obj else "unknown"
                        ),
                        "idempotency_support": bool(
                            getattr(spec_obj, "idempotency_support", False) if spec_obj else False
                        ),
                    })
                try:
                    committed = self.store.commit_assistant_batch(
                        run_id, resp.content or "", batch,
                        iteration=model_calls + 1, fence_token=fence,
                        model_info=dict(self._last_model_info or {"profile": self.tool_profile}),
                    )
                except RunConflictError:
                    return self._result(self.store.get_run(run_id) or current)
                await self._emit("model.tool_batch", {
                    "run_id": run_id, "iteration": model_calls + 1,
                    "invocations": [inv["invocation_id"] for inv in committed["invocations"]],
                })
                continue

            from entelechy.security.redaction import redact_text

            answer = redact_text((resp.content or "").strip())
            if not answer:
                # A3: work may already be finished — ask for a bounded summary
                # before declaring the run failed.
                if self._finalize_attempts < 2 and self._has_completed_work(run_id):
                    self._finalize_attempts += 1
                    self._pending_nudges.append(_FINALIZE_NUDGE)
                    await self._emit("run.recovery", {
                        "run_id": run_id, "kind": "empty_response_finalize",
                        "attempt": self._finalize_attempts,
                    })
                    continue
                return self._result(self._fail_with_autosave(
                    run_id, fence,
                    "模型返回空响应（未调用工具且没有最终答案），任务未完成，请重试。",
                    "empty_model_response",
                ))
            # B9: coding deliverables need at least one real smoke/test run
            # after the last code write before the final answer is accepted.
            if not self._coded_smoke_nudged and self._needs_coding_smoke(run_id):
                self._coded_smoke_nudged = True
                self._pending_nudges.append(_CODING_SMOKE_NUDGE)
                await self._set_phase(run_id, "verifying", "正在验证代码产物")
                try:
                    self.store.append_event(run_id, "run.smoke_gate", {
                        "run_id": run_id, "iteration": model_calls + 1,
                    })
                except Exception:  # noqa: BLE001
                    logger.debug("failed to persist smoke_gate event", exc_info=True)
                await self._emit("run.smoke_gate", {
                    "run_id": run_id, "iteration": model_calls + 1,
                })
                continue
            # C1: 收尾验收门 — 里程碑全 done/skipped 且交付物文件存在；
            # 未达标在预算内自动补做，超限如实带未完成项收尾（不伪造完成）。
            gaps: list[str] = []
            if self._plan is not None:
                gaps = plan_gaps(
                    self._plan, workspace=str(self.context.get("workspace") or "")
                )
                if (
                    gaps
                    and self._plan_repair_attempts < self.policy.plan_repair_limit
                    and self._repair_headroom_ok(run_id)
                ):
                    self._plan_repair_attempts += 1
                    await self._set_phase(run_id, "verifying", "正在核对里程碑验收")
                    self._pending_nudges.append(
                        "【系统提示】收尾验收未通过，以下事项尚未完成：\n"
                        + "\n".join(f"- {g}" for g in gaps)
                        + "\n请继续调用工具补做/修复这些事项，完成后用 plan_update 汇报，"
                        "再给最终回答；确实无法完成的项如实说明原因，不要声称已完成。"
                    )
                    gate_payload = {
                        "run_id": run_id, "attempt": self._plan_repair_attempts, "gaps": gaps,
                    }
                    try:
                        self.store.append_event(run_id, "run.plan_gate", gate_payload)
                    except Exception:  # noqa: BLE001
                        pass
                    await self._emit("run.plan_gate", gate_payload)
                    continue
            # C3: 分域质量 rubric 门 — 验证→修复→再验证（预算内 ≤2 轮）。
            # 以真实产物文件的确定性检查为准，失败项作为结构化反馈定向修复。
            if self.policy.enable_rubric_gate:
                rubric_report = await self._run_rubric_gate(run_id, task_text, answer)
                if rubric_report is not None:
                    self._rubric_report = rubric_report
                    if (
                        not rubric_report.passed
                        and self.repair_loop.can_repair(self._rubric_repair_attempts)
                        and self._repair_headroom_ok(run_id)
                    ):
                        self._rubric_repair_attempts += 1
                        await self._set_phase(run_id, "verifying", "正在按质量 rubric 修复产物")
                        self._pending_nudges.append(self.repair_loop.feedback(
                            rubric_report, self._rubric_repair_attempts
                        ))
                        rubric_payload = {
                            "run_id": run_id,
                            "attempt": self._rubric_repair_attempts,
                            "task_type": rubric_report.task_type,
                            "score": rubric_report.score,
                            "failed": [i.to_dict() for i in rubric_report.failed_items],
                        }
                        try:
                            self.store.append_event(run_id, "run.rubric_gate", rubric_payload)
                        except Exception:  # noqa: BLE001
                            pass
                        await self._emit("run.rubric_gate", rubric_payload)
                        continue
            await self._set_phase(run_id, "delivering", "正在整理交付物")
            rescued = self._autosave(run_id)
            if rescued:
                answer = (
                    answer
                    + "\n\n（系统已自动保存本次生成的交付物：\n"
                    + "\n".join(f"- {path}" for path in rescued)
                    + "）"
                )
            deliverables = self._collect_deliverables(run_id, rescued)
            if self._plan is not None and gaps:
                answer = (
                    answer
                    + "\n\n（计划验收未完全通过，以下事项未完成：\n"
                    + "\n".join(f"- {g}" for g in gaps)
                    + "）"
                )
            # C3: 交付时附「质量自检报告」；C4: 执行报告（做了什么/来源/质量）。
            quality_dict: dict[str, Any] | None = None
            if self._rubric_report is not None:
                quality_dict = self._rubric_report.to_dict()
                if self._rubric_review_note:
                    quality_dict["llm_review"] = self._rubric_review_note
                # 通用/无计划任务不往答案里追加自检报告（避免污染纯问答原文），
                # 仍写入 run 结果供前端质量卡片展示。
                if self._plan is not None or self._rubric_report.task_type != "general":
                    answer = answer + "\n\n" + self._rubric_report.render_text()
                    if self._rubric_review_note:
                        answer = answer + "\n\n**评审建议**：\n" + self._rubric_review_note
                quality_payload = {"run_id": run_id, **quality_dict}
                try:
                    self.store.append_event(run_id, "run.quality_report", quality_payload)
                except Exception:  # noqa: BLE001
                    pass
                await self._emit("run.quality_report", quality_payload)
            execution_report = self._build_execution_report(
                run_id, task_text=task_text, gaps=gaps, deliverables=deliverables,
                quality=quality_dict, iterations=model_calls + 1,
            )
            try:
                from entelechy.core.task_workspace import TaskWorkspace

                TaskWorkspace(self.context.get("workspace"), run_id).save_manifest(
                    deliverables=deliverables, quality=quality_dict, status="succeeded",
                )
            except Exception:  # noqa: BLE001
                logger.debug("task workspace manifest save skipped", exc_info=True)
            result_payload: dict[str, Any] = {"answer": answer, "deliverables": deliverables}
            if quality_dict is not None:
                result_payload["quality_report"] = quality_dict
            result_payload["execution_report"] = execution_report
            if self._plan is not None:
                result_payload["plan_summary"] = self._plan.summary(gaps)
            try:
                final = self.store.finish_run(
                    run_id, status="succeeded",
                    result=result_payload,
                    fence_token=fence, assistant_message={"content": answer},
                    extra_events=[{"type": "model.response", "payload": {
                        "iteration": model_calls + 1, "tool_call_count": 0,
                        "model_info": dict(self._last_model_info or {"profile": self.tool_profile}),
                    }}],
                )
            except RunConflictError:
                final = self.store.get_run(run_id) or current
            self._sync_goal(run_id, "completed")
            # P1-6: self-evolution loop — record episode, skill usage, MEMORY.md lessons.
            await self._post_run_learning(
                run_id=run_id, task_text=task_text, answer=answer,
                session_id=session_id, quality_dict=quality_dict, gaps=gaps,
            )
            await self._emit("run.finished", {
                "run_id": run_id, "status": final.get("status"), "answer": answer,
            })
            return self._result(final, answer=answer, iterations=model_calls + 1)

    async def _post_run_learning(
        self,
        *,
        run_id: str,
        task_text: str,
        answer: str,
        session_id: str,
        quality_dict: dict[str, Any] | None = None,
        gaps: list[str] | None = None,
    ) -> None:
        """P1-6: close the self-evolution loop on the native main path.

        - episode -> EpisodicStore (future layered memory retrieval);
        - skill usage -> SkillMemory (provenance / success rate);
        - failed rubric / unmet milestones -> MEMORY.md lesson (dedup + cap);
        - emit ``run.learning`` event for observability.
        """
        if not getattr(self.policy, "enable_learning_loop", True):
            return
        db_path = str(getattr(self.store, "db_path", "") or "")
        if not db_path:
            return
        summary: dict[str, Any] = {"episode_id": None, "skills": [], "memory_note": ""}
        passed = True
        if isinstance(quality_dict, dict):
            passed = bool(quality_dict.get("passed", True))
        success = passed and not gaps
        try:
            from entelechy.core.memory_bootstrap import record_episode

            ep_id = await record_episode(
                task_text, answer, success=success, trace=[],
                project=str(self.context.get("project") or session_id or "default"),
                db_path=db_path,
            )
            summary["episode_id"] = ep_id
        except Exception:  # noqa: BLE001
            logger.debug("episode recording skipped", exc_info=True)
        # skill usage (auto_capabilities is a list of skill/MCP names)
        skills = self.context.get("auto_capabilities") or []
        skill_dir = self.context.get("skill_dir")
        if skill_dir and isinstance(skills, list) and skills:
            try:
                from entelechy.memory.skill_memory import SkillMemory

                skill_mem = SkillMemory(skill_dir=str(skill_dir))
                recorded: list[str] = []
                for name in skills:
                    if not isinstance(name, str) or not name:
                        continue
                    try:
                        if skill_mem.read_skill(name) is None:
                            continue
                        skill_mem.record_usage(name, success=success)
                        recorded.append(name)
                    except Exception:  # noqa: BLE001
                        continue
                summary["skills"] = recorded
            except Exception:  # noqa: BLE001
                logger.debug("skill usage recording skipped", exc_info=True)
        # MEMORY.md lesson on failure / gaps (only when an explicit memory_dir
        # is configured, so isolated runs never write to the host home dir).
        memory_dir = self.context.get("memory_dir")
        if not success and memory_dir:
            try:
                from entelechy.memory.user_files import UserMemoryFiles

                files = UserMemoryFiles(memory_dir)
                reason = "; ".join(str(g) for g in (gaps or [])[:3]) or "质量 rubric 未通过"
                note = f"[{time.strftime('%Y-%m-%d')}] 任务「{str(task_text)[:60]}」未通过：{reason}"
                files.append_memory(note)
                summary["memory_note"] = note[:200]
            except Exception:  # noqa: BLE001
                logger.debug("MEMORY.md lesson write skipped", exc_info=True)
        try:
            self.store.append_event(run_id, "run.learning", summary)
        except Exception:  # noqa: BLE001
            pass

    # ---- C1 helpers -------------------------------------------------------

    def _restore_plan(self, run_id: str) -> None:
        """resume：从持久化事件恢复计划与里程碑进度。"""
        try:
            events = self.store.get_events(run_id, limit=100000)
        except Exception:  # noqa: BLE001
            return
        plan: Plan | None = None
        for event in events:
            payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
            if event.get("type") == "run.plan_created":
                restored = plan_from_dict(payload)
                if restored is not None:
                    plan = restored
            elif event.get("type") == "run.plan_progress" and plan is not None:
                milestone = plan.milestone(str(payload.get("milestone_id") or ""))
                status = str(payload.get("status") or "")
                if milestone is not None and status in {"done", "blocked", "skipped"}:
                    milestone.status = status
                    milestone.evidence = str(payload.get("evidence") or "")
        if plan is not None:
            self._plan = plan
            self.context["plan_text"] = render_plan_markdown(plan)

    async def _run_rubric_gate(
        self, run_id: str, task_text: str, answer: str
    ) -> RubricReport | None:
        """C3: 评估本次 run 的真实产物质量；无产出证据时跳过（避免打扰纯问答）。"""
        planned = self._plan.task_type if self._plan is not None else None
        task_type = infer_task_type(task_text, planned)
        try:
            invocations = self.store.list_tool_invocations(run_id)
        except Exception:  # noqa: BLE001
            invocations = []
        succeeded = [
            inv for inv in invocations if str(inv.get("status") or "") == "succeeded"
        ]
        if not succeeded:
            return None
        # 无计划的通用任务不强行套 rubric（纯问答/小改动不打扰），领域任务与有计划任务才验收。
        if self._plan is None and task_type == "general":
            return None
        # A coding rubric must inspect real workspace files; an embedder that
        # provides no workspace cannot be judged by it (and should not be
        # forced through an unverifiable repair loop).
        if task_type == "coding" and not self.context.get("workspace"):
            return None
        hints = [
            str(d.get("path_hint") or "")
            for d in (self._plan.deliverables if self._plan is not None else [])
            if isinstance(d, dict)
        ]
        report = self.quality_gate.evaluate(
            task_type,
            workspace=self.context.get("workspace"),
            task_text=task_text,
            invocations=invocations,
            plan_hints=hints,
            answer=answer,
        )
        try:
            from entelechy.core.task_workspace import TaskWorkspace

            TaskWorkspace(self.context.get("workspace"), run_id).save_verification(report)
        except Exception:  # noqa: BLE001
            logger.debug("task workspace verification save skipped", exc_info=True)
        if self.policy.rubric_llm_review and not report.passed:
            note = await llm_quality_review(
                self.gateway, task_text, report, on_usage=self._record_usage
            )
            if note:
                self._rubric_review_note = note
        return report

    def _build_execution_report(
        self,
        run_id: str,
        *,
        task_text: str,
        gaps: list[str],
        deliverables: list[dict[str, Any]],
        quality: dict[str, Any] | None,
        iterations: int,
    ) -> dict[str, Any]:
        """C4: 执行报告 — 做了什么/用了哪些工具与来源/质量自检，随交付返回。"""
        try:
            invocations = self.store.list_tool_invocations(run_id)
        except Exception:  # noqa: BLE001
            invocations = []
        tool_counts: dict[str, int] = {}
        sources: list[str] = []
        seen_sources: set[str] = set()
        for inv in invocations:
            name = str(inv.get("tool_name") or "")
            if inv.get("status") == "succeeded":
                tool_counts[name] = tool_counts.get(name, 0) + 1
            if name in _RETRIEVAL_TOOLS and inv.get("status") == "succeeded":
                preview = str(inv.get("result_preview") or "")
                for url in re.findall(r"https?://[^\s\"'<>\\)\]}]+", preview):
                    cleaned = url.rstrip(".,;)")
                    if cleaned in seen_sources:
                        continue
                    seen_sources.add(cleaned)
                    sources.append(cleaned)
                    if len(sources) >= 10:
                        break
            if len(sources) >= 10:
                break
        plan_summary = (
            self._plan.summary(gaps) if self._plan is not None else None
        )
        return {
            "goal": (self._plan.goal if self._plan is not None else str(task_text or "")[:200]),
            "task_type": (self._plan.task_type if self._plan is not None else infer_task_type(task_text)),
            "plan": plan_summary,
            "unmet": list(gaps or []),
            "deliverables": [
                {"name": d.get("name"), "path": d.get("path"), "kind": d.get("kind")}
                for d in (deliverables or [])[:12]
            ],
            "tools": dict(sorted(tool_counts.items(), key=lambda kv: (-kv[1], kv[0]))),
            "tool_calls": len([i for i in invocations if i.get("status") == "succeeded"]),
            "sources": sources,
            "quality": quality,
            "iterations": iterations,
            "tokens": dict(self._tokens),
            "elapsed_s": round(time.monotonic() - self._run_started, 1),
        }

    def _restore_gate_state(self, run_id: str) -> None:
        """1.3.0: resume 后从已落库事件恢复修复次数，避免审批/暂停回来无限重试。"""
        try:
            events = self.store.get_events(run_id, limit=100000)
        except Exception:  # noqa: BLE001
            return
        self._plan_repair_attempts = sum(
            1 for e in events if e.get("type") == "run.plan_gate"
        )
        self._rubric_repair_attempts = sum(
            1 for e in events if e.get("type") == "run.rubric_gate"
        )

    async def _handle_plan_update(self, run_id: str, inv: dict[str, Any], fence: int) -> str:
        """plan_update 内部工具：Runner 拦截，不走 executor / 审批，无副作用。"""
        invocation_id = inv["invocation_id"]
        args = inv.get("arguments") if isinstance(inv.get("arguments"), dict) else {}
        milestone_id = str(args.get("milestone_id") or "")
        status = str(args.get("status") or "")
        evidence = str(args.get("evidence") or "")[:500]
        plan = self._plan
        milestone = plan.milestone(milestone_id) if plan is not None else None
        if plan is not None and milestone is not None and status in {"done", "blocked", "skipped"}:
            milestone.status = status
            milestone.evidence = evidence
            output: dict[str, Any] = {
                "success": True, "milestone_id": milestone_id, "status": status,
                "milestones_done": sum(
                    1 for m in plan.milestones if m.status in {"done", "skipped"}
                ),
                "milestones_total": len(plan.milestones),
            }
            progress = {
                "run_id": run_id, "milestone_id": milestone_id,
                "status": status, "evidence": evidence,
            }
            try:
                self.store.append_event(run_id, "run.plan_progress", progress)
            except Exception:  # noqa: BLE001
                logger.debug("failed to persist plan_progress", exc_info=True)
            await self._emit("run.plan_progress", progress)
            self._sync_goal(run_id, "running")
        else:
            valid = [m.id for m in plan.milestones] if plan is not None else []
            output = {
                "success": False,
                "error": (
                    f"无效的 milestone_id/status（有效 id：{valid}；"
                    "status∈done/blocked/skipped）"
                ),
            }
        if inv["status"] == "proposed":
            self.store.transition_tool_invocation(invocation_id, "ready")
        self.store.transition_tool_invocation(invocation_id, "executing")
        self.store.complete_tool_invocation(
            invocation_id, success=True, result=output, fence_token=fence,
            tool_content=json.dumps(output, ensure_ascii=False),
        )
        await self._emit("tool.completed", {
            "run_id": run_id, "invocation_id": invocation_id,
            "tool": "plan_update", "success": bool(output.get("success")),
        })
        return "succeeded"

    # ---- A3 helpers -------------------------------------------------------

    def _queue_repair_nudge(self, output: Any) -> None:
        """B1: feed a failed independent verification back to the model once.

        Generation tools now run the verifier automatically; when it fails the
        result carries ``verified_success: false``.  Injecting one concise
        repair turn lets the model fix the artifact inside the same run
        instead of delivering a flawed file with a confident summary.
        """
        if not isinstance(output, dict) or output.get("verified_success") is not False:
            return
        key = str(output.get("artifact_id") or output.get("filename") or "")
        if not key or key in self._repair_nudged or len(self._pending_nudges) >= 4:
            return
        self._repair_nudged.add(key)
        verification = output.get("verification")
        verification = verification if isinstance(verification, dict) else {}
        categories = [str(c) for c in (verification.get("failure_categories") or [])][:5]
        details: list[str] = []
        for check in verification.get("checks") or []:
            if isinstance(check, dict) and check.get("status") == "fail":
                detail = str(check.get("detail") or "").strip()
                if detail:
                    details.append(detail[:180])
            if len(details) >= 3:
                break
        lines = [
            f"【系统提示】生成物 {output.get('filename') or key} 未通过独立验证"
            + (f"（{', '.join(categories)}）" if categories else "")
            + "。"
        ]
        if details:
            lines.append("失败项：" + "；".join(details))
        lines.append(
            "请按失败项修正后重新生成/导出（例如补齐表格/数字/章节或修正格式），"
            "不要忽略该提示，也不要在未修复时声称已通过验证；"
            "若确实无法修复，请在最终回答中如实说明未通过的原因。"
        )
        self._pending_nudges.append("\n".join(lines))

    def _needs_coding_smoke(self, run_id: str) -> bool:
        """B9: True when code was written but never exercised afterwards.

        Looks at this run's invocations: if the last code-file write is not
        followed by a successful test/CLI/import execution, the deliverable
        has not been smoke-checked.
        """
        try:
            invocations = self.store.list_tool_invocations(run_id)
        except Exception:  # noqa: BLE001
            return False
        last_write = -1
        for idx, inv in enumerate(invocations):
            if inv.get("status") != "succeeded":
                continue
            name = str(inv.get("tool_name") or "")
            args = inv.get("arguments") if isinstance(inv.get("arguments"), dict) else {}
            if name == "file_write":
                path = str(args.get("path") or "").lower()
                if path.endswith(_CODE_EXTENSIONS):
                    last_write = idx
            elif name == "shell_execute":
                cmd = str(args.get("command") or "")
                if (
                    any(tok in cmd for tok in ("cat >", "cat >>", "tee ", "sed -i"))
                    and any(ext in cmd.lower() for ext in _CODE_EXTENSIONS)
                ):
                    last_write = idx
        if last_write < 0:
            return False
        for inv in invocations[last_write + 1:]:
            if inv.get("status") != "succeeded":
                continue
            name = str(inv.get("tool_name") or "")
            args = inv.get("arguments") if isinstance(inv.get("arguments"), dict) else {}
            if name in {
                "code_execute", "run_python_analysis", "run_stata_analysis",
            }:
                return False
            if name == "shell_execute":
                cmd = str(args.get("command") or "")
                if any(sig in cmd for sig in _CODE_VERIFY_SIGNALS):
                    return False
        return True

    def _has_completed_work(self, run_id: str) -> bool:
        """True when at least one tool call in this run succeeded."""
        try:
            invocations = self.store.list_tool_invocations(run_id)
        except Exception:  # noqa: BLE001
            return False
        return any(inv.get("status") == "succeeded" for inv in invocations)

    def _autosave(self, run_id: str) -> list[str]:
        """Rescue deliverables that were generated but never exported."""
        try:
            from entelechy.core.deliverables import autosave_deliverables

            return autosave_deliverables(
                self.store, run_id, workspace=self.context.get("workspace")
            )
        except Exception:  # noqa: BLE001
            logger.debug("deliverable autosave failed for %s", run_id, exc_info=True)
            return []

    def _make_progress_callback(self, run_id: str, tool_name: str):
        """C3: sync callback tools can call from threads to report progress."""
        def _cb(*args: Any, **kwargs: Any) -> None:
            payload: dict[str, Any] = {"run_id": run_id, "tool": tool_name}
            if args and isinstance(args[0], dict):
                payload.update(args[0])
            payload.update({k: v for k, v in kwargs.items() if v is not None})
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                return
            loop.create_task(self._persist_tool_progress(run_id, tool_name, payload))

        return _cb

    async def _persist_tool_progress(
        self, run_id: str, tool_name: str, payload: dict[str, Any]
    ) -> None:
        data = {"run_id": run_id, "tool": tool_name, **dict(payload or {})}
        try:
            self.store.append_event(run_id, "tool.progress", data)
        except Exception:  # noqa: BLE001
            logger.debug("failed to persist tool.progress", exc_info=True)
        await self._emit("tool.progress", data)

    @staticmethod
    def _generation_dup_key(tool_name: str, arguments: Any) -> str | None:
        """C5: canonical key for identical generation calls within one run."""
        if str(tool_name) not in _GENERATION_TOOLS:
            return None
        args = arguments if isinstance(arguments, dict) else {}
        clean = {k: v for k, v in args.items() if k not in {"context", "_progress"}}
        try:
            blob = json.dumps(clean, ensure_ascii=False, sort_keys=True, default=str)
        except Exception:  # noqa: BLE001
            return None
        digest = hashlib.sha256(blob.encode("utf-8")).hexdigest()[:24]
        return f"{tool_name}:{digest}"

    def _collect_deliverables(self, run_id: str, rescued: list[str]) -> list[dict[str, Any]]:
        """C5: deliverable cards persisted with the run's final result."""
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        workspace = str(self.context.get("workspace") or "")
        try:
            from entelechy.artifacts.model import resolve_generated_name
            from entelechy.artifacts.store import ArtifactStore

            art_store = ArtifactStore()
            artifacts = art_store.list_artifacts(limit=50, source_run_id=run_id)
            for art in artifacts:
                name = str(art.get("name") or "")
                path = ""
                if workspace and name:
                    try:
                        candidate = Path(workspace) / name
                        if candidate.is_file():
                            path = str(candidate.resolve())
                    except OSError:
                        pass
                if not path and name:
                    try:
                        path = str(resolve_generated_name(name))
                    except Exception:  # noqa: BLE001
                        path = ""
                key = path or name
                if not key or key in seen:
                    continue
                seen.add(key)
                items.append({
                    "name": name or Path(path).name,
                    "title": art.get("title") or name or Path(path).name,
                    "path": path,
                    "kind": art.get("kind") or Path(path).suffix.lstrip("."),
                    "artifact_id": art.get("artifact_id"),
                })
        except Exception:  # noqa: BLE001
            logger.debug("deliverable collection from artifacts failed", exc_info=True)
        for path in rescued or []:
            try:
                resolved = str(Path(path).resolve())
            except OSError:
                resolved = str(path)
            if resolved in seen:
                continue
            seen.add(resolved)
            items.append({
                "name": Path(resolved).name,
                "title": Path(resolved).name,
                "path": resolved,
                "kind": Path(resolved).suffix.lstrip("."),
                "artifact_id": None,
            })
        return items[:20]

    def _fail_with_autosave(
        self, run_id: str, fence: int, detail: str, reason: str, status: str = "failed"
    ) -> dict[str, Any]:
        """Fail the run, but first rescue any deliverable it already produced."""
        rescued = self._autosave(run_id)
        if rescued:
            detail = (
                f"{detail}\n\n已自动保存本次运行生成的交付物：\n"
                + "\n".join(f"- {path}" for path in rescued)
            )
        return self._fail_run(run_id, fence, detail, reason, status)

    async def resume(self, run_id: str, *, session_id: str = "default", prompt: str = "") -> RunResult:
        return await self.run(prompt, session_id=session_id, run_id=run_id)
