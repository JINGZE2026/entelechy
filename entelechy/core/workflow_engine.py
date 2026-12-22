"""Phase3: Workflow Engine - DAG-based task orchestration with parallel execution."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Coroutine

logger = logging.getLogger(__name__)


class TaskStatus(str, Enum):
    PENDING = "pending"
    READY = "ready"       # all deps satisfied, waiting to run
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    SKIPPED = "skipped"   # skipped due to upstream failure
    CANCELLED = "cancelled"


class WorkflowStatus(str, Enum):
    CREATED = "created"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class OnFailure(str, Enum):
    FAIL_FAST = "fail_fast"           # abort workflow on first failure
    CONTINUE = "continue"             # keep running independent tasks
    SKIP_DOWNSTREAM = "skip_downstream"  # skip dependents of failed task


# ── Data classes ──────────────────────────────────────────────

@dataclass
class TaskResult:
    task_id: str
    status: TaskStatus
    output: Any = None
    error: str | None = None
    duration_s: float = 0.0
    started_at: float = 0.0
    completed_at: float = 0.0


@dataclass
class TaskNode:
    task_id: str
    handler: Callable[..., Coroutine] | None = None
    handler_name: str = ""
    dependencies: list[str] = field(default_factory=list)
    params: dict = field(default_factory=dict)
    retry_count: int = 0
    max_retries: int = 2
    timeout_s: float = 300.0
    status: TaskStatus = TaskStatus.PENDING
    result: TaskResult | None = None
    _attempts: int = field(default=0, repr=False)

    def __post_init__(self):
        if self.handler and not self.handler_name:
            self.handler_name = getattr(self.handler, "__name__", "anonymous")


@dataclass
class WorkflowSpec:
    name: str
    description: str = ""
    tasks: list[TaskNode] = field(default_factory=list)
    on_failure: OnFailure = OnFailure.SKIP_DOWNSTREAM
    max_parallel: int = 10
    timeout_s: float = 3600.0
    metadata: dict = field(default_factory=dict)


@dataclass
class WorkflowResult:
    workflow_id: str
    name: str
    status: WorkflowStatus
    task_results: dict[str, TaskResult] = field(default_factory=dict)
    duration_s: float = 0.0
    started_at: float = 0.0
    completed_at: float = 0.0
    error: str | None = None


# ── Workflow Engine ───────────────────────────────────────────

class WorkflowEngine:
    """DAG-based workflow orchestrator with parallel execution and retry.

    Features:
    - Topological sort for dependency resolution
    - Parallel execution of independent tasks (asyncio semaphore)
    - Retry with configurable max_retries
    - Per-task timeout
    - Failure policies: fail_fast / continue / skip_downstream
    - Pause/resume/cancel support
    """

    def __init__(self, max_parallel: int = 10):
        self._workflows: dict[str, _WorkflowRun] = {}
        self._max_parallel = max_parallel
        self._hooks: dict[str, list[Callable]] = defaultdict(list)

    # ── Workflow lifecycle ────────────────────────────────────

    def create(self, spec: WorkflowSpec) -> str:
        """Create a workflow from spec. Returns workflow_id."""
        workflow_id = f"wf_{uuid.uuid4().hex[:12]}"

        # Validate DAG: no cycles
        task_map = {t.task_id: t for t in spec.tasks}
        self._validate_dag(task_map)

        run = _WorkflowRun(
            workflow_id=workflow_id,
            spec=spec,
            task_map=task_map,
            status=WorkflowStatus.CREATED,
        )
        self._workflows[workflow_id] = run
        logger.info("Workflow created: %s (%s) with %d tasks", spec.name, workflow_id, len(spec.tasks))
        return workflow_id

    async def execute(self, workflow_id: str, context: dict | None = None) -> WorkflowResult:
        """Execute a workflow. Returns WorkflowResult when done."""
        run = self._get_run(workflow_id)
        if run.status == WorkflowStatus.RUNNING:
            raise ValueError(f"Workflow {workflow_id} is already running")

        run.status = WorkflowStatus.RUNNING
        run.started_at = time.time()
        context = context or {}

        # Compute initial ready set
        self._update_ready_tasks(run)

        semaphore = asyncio.Semaphore(min(run.spec.max_parallel, self._max_parallel))
        running: dict[str, asyncio.Task] = {}

        try:
            while True:
                # Launch ready tasks
                for task_id in list(run.ready_tasks):
                    if task_id not in running:
                        task_node = run.task_map[task_id]
                        atask = asyncio.create_task(
                            self._run_task(run, task_node, context, semaphore)
                        )
                        running[task_id] = atask

                if not running:
                    break  # nothing left to run

                # Wait for at least one task to complete
                done, _ = await asyncio.wait(
                    running.values(), return_when=asyncio.FIRST_COMPLETED
                )

                for atask in done:
                    task_id = next(tid for tid, t in running.items() if t is atask)
                    del running[task_id]

                    # Propagate results
                    try:
                        atask.result()
                    except Exception as exc:
                        logger.error("Task %s raised: %s", task_id, exc)

                    # Check failure policy
                    if run.spec.on_failure == OnFailure.FAIL_FAST:
                        if run.task_map[task_id].status == TaskStatus.FAILED:
                            self._cancel_all(run)
                            break

                    # Update ready tasks
                    self._update_ready_tasks(run)

                # Check if paused
                if run.status == WorkflowStatus.PAUSED:
                    await run.pause_event.wait()
                    run.status = WorkflowStatus.RUNNING

                # Check if all done
                if all(
                    t.status in (TaskStatus.SUCCESS, TaskStatus.FAILED, TaskStatus.SKIPPED, TaskStatus.CANCELLED)
                    for t in run.task_map.values()
                ):
                    break

        except asyncio.CancelledError:
            run.status = WorkflowStatus.CANCELLED
        except Exception as exc:
            run.status = WorkflowStatus.FAILED
            run.error = str(exc)

        # Finalize
        run.completed_at = time.time()
        if run.status == WorkflowStatus.RUNNING:
            failed_any = any(t.status == TaskStatus.FAILED for t in run.task_map.values())
            run.status = WorkflowStatus.FAILED if failed_any else WorkflowStatus.COMPLETED

        return self._build_result(run)

    def pause(self, workflow_id: str) -> None:
        run = self._get_run(workflow_id)
        if run.status != WorkflowStatus.RUNNING:
            raise ValueError(f"Cannot pause workflow in {run.status} state")
        run.status = WorkflowStatus.PAUSED
        run.pause_event.clear()

    def resume(self, workflow_id: str) -> None:
        run = self._get_run(workflow_id)
        if run.status != WorkflowStatus.PAUSED:
            raise ValueError(f"Cannot resume workflow in {run.status} state")
        run.pause_event.set()

    def cancel(self, workflow_id: str) -> None:
        run = self._get_run(workflow_id)
        self._cancel_all(run)
        run.status = WorkflowStatus.CANCELLED

    def get_status(self, workflow_id: str) -> dict:
        run = self._get_run(workflow_id)
        return {
            "workflow_id": workflow_id,
            "name": run.spec.name,
            "status": run.status.value,
            "tasks": {tid: t.status.value for tid, t in run.task_map.items()},
            "duration_s": (run.completed_at or time.time()) - run.started_at if run.started_at else 0,
        }

    def list_workflows(self) -> list[dict]:
        return [
            {"workflow_id": wid, "name": r.spec.name, "status": r.status.value}
            for wid, r in self._workflows.items()
        ]

    # ── Hooks ─────────────────────────────────────────────────

    def on_task_complete(self, handler: Callable) -> Callable:
        """Decorator: register a hook for task completion."""
        self._hooks["task_complete"].append(handler)
        return handler

    def on_task_fail(self, handler: Callable) -> Callable:
        self._hooks["task_fail"].append(handler)
        return handler

    # ── Internal ──────────────────────────────────────────────

    async def _run_task(
        self, run: _WorkflowRun, node: TaskNode, context: dict, semaphore: asyncio.Semaphore
    ) -> None:
        async with semaphore:
            node.status = TaskStatus.RUNNING
            start = time.time()
            result = TaskResult(task_id=node.task_id, status=TaskStatus.RUNNING, started_at=start)

            for attempt in range(1 + node.max_retries):
                node._attempts = attempt + 1
                try:
                    if node.handler is None:
                        raise ValueError(f"No handler for task {node.task_id}")

                    # Merge context + params
                    kwargs = {**context, **node.params}
                    output = await asyncio.wait_for(
                        node.handler(**kwargs), timeout=node.timeout_s
                    )

                    result.status = TaskStatus.SUCCESS
                    result.output = output
                    result.duration_s = time.time() - start
                    result.completed_at = time.time()
                    node.status = TaskStatus.SUCCESS
                    node.result = result

                    # Fire hooks
                    for hook in self._hooks.get("task_complete", []):
                        try:
                            await hook(node.task_id, result)
                        except Exception:
                            pass
                    return

                except asyncio.TimeoutError:
                    result.error = f"Timeout after {node.timeout_s}s"
                except Exception as exc:
                    result.error = str(exc)

                logger.warning("Task %s attempt %d/%d failed: %s",
                               node.task_id, attempt + 1, 1 + node.max_retries, result.error)

            # All retries exhausted
            result.status = TaskStatus.FAILED
            result.duration_s = time.time() - start
            result.completed_at = time.time()
            node.status = TaskStatus.FAILED
            node.result = result

            # Fire hooks
            for hook in self._hooks.get("task_fail", []):
                try:
                    await hook(node.task_id, result)
                except Exception:
                    pass

    def _update_ready_tasks(self, run: _WorkflowRun) -> None:
        """Move PENDING tasks to READY when all deps are satisfied."""
        run.ready_tasks.clear()
        for tid, node in run.task_map.items():
            if node.status != TaskStatus.PENDING:
                continue
            deps = node.dependencies
            if not deps:
                run.ready_tasks.add(tid)
                node.status = TaskStatus.READY
                continue

            dep_statuses = [run.task_map[d].status for d in deps if d in run.task_map]
            all_done = all(s in (TaskStatus.SUCCESS,) for s in dep_statuses)
            any_failed = any(s in (TaskStatus.FAILED, TaskStatus.SKIPPED) for s in dep_statuses)

            if all_done:
                run.ready_tasks.add(tid)
                node.status = TaskStatus.READY
            elif any_failed and run.spec.on_failure == OnFailure.SKIP_DOWNSTREAM:
                node.status = TaskStatus.SKIPPED
                node.result = TaskResult(
                    task_id=tid, status=TaskStatus.SKIPPED,
                    error="Skipped due to upstream failure",
                )

    def _cancel_all(self, run: _WorkflowRun) -> None:
        for node in run.task_map.values():
            if node.status in (TaskStatus.PENDING, TaskStatus.READY, TaskStatus.RUNNING):
                node.status = TaskStatus.CANCELLED

    def _get_run(self, workflow_id: str) -> _WorkflowRun:
        if workflow_id not in self._workflows:
            raise KeyError(f"Workflow {workflow_id} not found")
        return self._workflows[workflow_id]

    def _build_result(self, run: _WorkflowRun) -> WorkflowResult:
        return WorkflowResult(
            workflow_id=run.workflow_id,
            name=run.spec.name,
            status=run.status,
            task_results={tid: t.result for tid, t in run.task_map.items() if t.result},
            duration_s=(run.completed_at or time.time()) - run.started_at if run.started_at else 0,
            started_at=run.started_at,
            completed_at=run.completed_at,
            error=run.error,
        )

    @staticmethod
    def _validate_dag(task_map: dict[str, TaskNode]) -> None:
        """Detect cycles using DFS."""
        WHITE, GRAY, BLACK = 0, 1, 2
        colors = {tid: WHITE for tid in task_map}

        def dfs(tid: str):
            colors[tid] = GRAY
            for dep in task_map[tid].dependencies:
                if dep not in task_map:
                    raise ValueError(f"Task {tid} depends on unknown task {dep}")
                if colors[dep] == GRAY:
                    raise ValueError(f"Cycle detected: {tid} -> {dep}")
                if colors[dep] == WHITE:
                    dfs(dep)
            colors[tid] = BLACK

        for tid in task_map:
            if colors[tid] == WHITE:
                dfs(tid)


# ── Internal run state ────────────────────────────────────────

class _WorkflowRun:
    __slots__ = (
        "workflow_id", "spec", "task_map", "status",
        "ready_tasks", "started_at", "completed_at", "error", "pause_event",
    )

    def __init__(self, workflow_id: str, spec: WorkflowSpec, task_map: dict, status: WorkflowStatus):
        self.workflow_id = workflow_id
        self.spec = spec
        self.task_map = task_map
        self.status = status
        self.ready_tasks: set[str] = set()
        self.started_at: float = 0.0
        self.completed_at: float = 0.0
        self.error: str | None = None
        self.pause_event = asyncio.Event()
        self.pause_event.set()  # not paused by default
