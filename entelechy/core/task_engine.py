"""Task planning and execution engine for Entelechy.

This module provides the TaskEngine class which:
1. Parses user tasks into structured plans
2. Executes each step using available tools
3. Tracks progress and handles confirmations
4. Returns comprehensive results
"""
from __future__ import annotations

import asyncio
import json
import logging
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Awaitable

from entelechy.config import AgentConfig
from entelechy.core.planner import Planner
from entelechy.core.result import AgentResult
from entelechy.models.llm_adapter import LLMAdapter, Message

logger = logging.getLogger(__name__)


class StepStatus(Enum):
    """Status of a task step."""
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    WAITING_CONFIRMATION = "waiting_confirmation"
    SKIPPED = "skipped"


class TaskStatus(Enum):
    """Status of a task."""
    CREATED = "created"
    PLANNING = "planning"
    RUNNING = "running"
    WAITING_CONFIRMATION = "waiting_confirmation"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class TaskStep:
    """A single step in a task plan."""
    id: str
    description: str
    status: StepStatus = StepStatus.PENDING
    result: Any = None
    error: str | None = None
    tool_used: str | None = None
    requires_confirmation: bool = False
    confirmation_prompt: str = ""
    started_at: str | None = None
    completed_at: str | None = None
    depends_on: list[str] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)


@dataclass
class Task:
    """A task with its plan and execution state."""
    id: str
    description: str
    status: TaskStatus = TaskStatus.CREATED
    plan: list[TaskStep] = field(default_factory=list)
    created_at: str | None = None
    started_at: str | None = None
    completed_at: str | None = None
    current_step_index: int = 0
    auto_confirm: bool = False
    metadata: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        """Convert task to dictionary for serialization."""
        return {
            "id": self.id,
            "description": self.description,
            "status": self.status.value,
            "plan": [
                {
                    "id": s.id,
                    "description": s.description,
                    "status": s.status.value,
                    "result": s.result,
                    "error": s.error,
                    "tool_used": s.tool_used,
                    "requires_confirmation": s.requires_confirmation,
                    "confirmation_prompt": s.confirmation_prompt,
                    "started_at": s.started_at,
                    "completed_at": s.completed_at,
                    "depends_on": s.depends_on,
                    "metadata": s.metadata,
                }
                for s in self.plan
            ],
            "created_at": self.created_at,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "current_step_index": self.current_step_index,
            "auto_confirm": self.auto_confirm,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Task":
        """Rehydrate a task checkpoint without executing any code."""
        plan = []
        for raw in data.get("plan", []):
            if not isinstance(raw, dict):
                continue
            step = TaskStep(
                id=str(raw.get("id", uuid.uuid4().hex[:8])),
                description=str(raw.get("description", "")),
                status=StepStatus(raw.get("status", StepStatus.PENDING.value)),
                result=raw.get("result"),
                error=raw.get("error"),
                tool_used=raw.get("tool_used"),
                requires_confirmation=bool(raw.get("requires_confirmation", False)),
                confirmation_prompt=str(raw.get("confirmation_prompt", "")),
                started_at=raw.get("started_at"),
                completed_at=raw.get("completed_at"),
                depends_on=list(raw.get("depends_on", [])),
                metadata=dict(raw.get("metadata", {})),
            )
            plan.append(step)
        return cls(
            id=str(data["id"]),
            description=str(data.get("description", "")),
            status=TaskStatus(data.get("status", TaskStatus.CREATED.value)),
            plan=plan,
            created_at=data.get("created_at"),
            started_at=data.get("started_at"),
            completed_at=data.get("completed_at"),
            current_step_index=int(data.get("current_step_index", 0)),
            auto_confirm=bool(data.get("auto_confirm", False)),
            metadata=dict(data.get("metadata", {})),
        )


# Risky tools that require confirmation by default
RISKY_TOOLS = {
    "file_write", "write_file", "file_delete", "delete_file",
    "shell", "shell_execute", "execute_command",
    "code_execute", "execute_code", "python",
    "browser", "web_browser", "send_email",
    "git_push", "deploy", "publish",
}


class TaskEngine:
    """Engine for planning and executing complex tasks.

    Usage:
        engine = TaskEngine(agent)
        task = await engine.create_task("分析项目代码结构")
        result = await engine.execute_task(task.id)
    """

    def __init__(self, agent, checkpoint_dir: str | Path | None = None) -> None:
        """Initialize with a ReActAgent instance."""
        self.agent = agent
        self.tasks: dict[str, Task] = {}
        self._confirmation_callbacks: list[Callable[[str, str, dict], Awaitable[bool]]] = []
        self._progress_callbacks: list[Callable[[str, TaskStep], Awaitable[None]]] = []
        self._running_tasks: dict[str, asyncio.Task] = {}
        if checkpoint_dir:
            requested_checkpoint_dir = Path(checkpoint_dir)
        else:
            from entelechy.config import get_data_paths

            requested_checkpoint_dir = get_data_paths().config_dir / "task-checkpoints"
        try:
            requested_checkpoint_dir.mkdir(parents=True, exist_ok=True)
            self.checkpoint_dir: Path | None = requested_checkpoint_dir
        except OSError as exc:
            # A read-only home (frozen apps, CI, or a managed sandbox) must not
            # make the Agent impossible to construct. Keep checkpoint support
            # alive in a writable temp location and surface the fallback.
            fallback = Path(tempfile.gettempdir()) / "entelechy" / "task-checkpoints"
            try:
                fallback.mkdir(parents=True, exist_ok=True)
                self.checkpoint_dir = fallback
                logger.warning(
                    "Task checkpoint directory %s is unavailable (%s); using %s",
                    requested_checkpoint_dir, exc, fallback,
                )
            except OSError:
                self.checkpoint_dir = None
                logger.warning("Task checkpoints disabled; no writable directory")

    def add_confirmation_callback(self, callback: Callable[[str, str, dict], Awaitable[bool]]) -> None:
        """Add a callback for confirmation requests.

        Args:
            callback: async function(task_id, step_id, context) -> bool
        """
        self._confirmation_callbacks.append(callback)

    def add_progress_callback(self, callback: Callable[[str, TaskStep], Awaitable[None]]) -> None:
        """Add a callback for progress updates.

        Args:
            callback: async function(task_id, step) -> None
        """
        self._progress_callbacks.append(callback)

    async def create_task(self, description: str, auto_confirm: bool = False) -> Task:
        """Create a new task with a generated plan.

        Args:
            description: The user's task description
            auto_confirm: Whether to skip confirmation prompts

        Returns:
            Task object with generated plan
        """
        from datetime import datetime
        task_id = str(uuid.uuid4())[:8]
        now = datetime.now().isoformat()

        task = Task(
            id=task_id,
            description=description,
            status=TaskStatus.PLANNING,
            created_at=now,
            auto_confirm=auto_confirm,
        )
        self.tasks[task_id] = task

        # Generate plan using the agent's planner
        try:
            plan_result = await self.agent.planner.plan(description)
            for i, step_desc in enumerate(plan_result.steps):
                step = TaskStep(
                    id=f"{task_id}_step_{i}",
                    description=step_desc,
                    status=StepStatus.PENDING,
                )
                task.plan.append(step)
            task.status = TaskStatus.CREATED
            logger.info("Task %s planned with %d steps", task_id, len(task.plan))
        except Exception as exc:
            logger.exception("Task planning failed: %s", exc)
            # Fallback: single-step plan
            task.plan.append(TaskStep(
                id=f"{task_id}_step_0",
                description=description,
                status=StepStatus.PENDING,
            ))
            task.status = TaskStatus.CREATED

        return task

    async def execute_task(self, task_id: str) -> Task:
        """Execute a task plan step by step.

        Args:
            task_id: The task ID to execute

        Returns:
            Updated Task object
        """
        from datetime import datetime
        task = self.tasks.get(task_id)
        if not task:
            raise ValueError(f"Task {task_id} not found")

        if task.status in (TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED):
            return task

        task.status = TaskStatus.RUNNING
        task.started_at = datetime.now().isoformat()
        current = asyncio.current_task()
        if current is not None:
            self._running_tasks[task_id] = current

        try:
            for i, step in enumerate(task.plan):
                if task.status == TaskStatus.CANCELLED:
                    break

                # Resumed tasks must not repeat steps whose results are
                # already checkpointed. Re-running a completed side effect
                # (commit, upload, notification, etc.) is unsafe.
                if step.status == StepStatus.COMPLETED:
                    continue

                task.current_step_index = i

                # Check dependencies
                if step.depends_on:
                    dep_completed = all(
                        any(s.id == dep and s.status == StepStatus.COMPLETED for s in task.plan)
                        for dep in step.depends_on
                    )
                    if not dep_completed:
                        step.status = StepStatus.PENDING
                        step.error = "Dependencies not met"
                        continue

                # Execute the step
                result = await self._execute_step(task, step)

                # Notify progress callbacks
                for cb in self._progress_callbacks:
                    try:
                        await cb(task_id, step)
                    except Exception as exc:
                        logger.warning("Progress callback failed: %s", exc)

                self._maybe_checkpoint(task_id, label="step")

                # Handle confirmation requirement
                if step.requires_confirmation and not task.auto_confirm:
                    task.status = TaskStatus.WAITING_CONFIRMATION
                    # Wait for confirmation
                    confirmed = await self._request_confirmation(task_id, step)
                    if confirmed:
                        task.status = TaskStatus.RUNNING
                        # Re-execute with confirmation
                        step.status = StepStatus.IN_PROGRESS
                        result = await self._execute_step(task, step, confirmed=True)
                    else:
                        step.status = StepStatus.SKIPPED
                        step.error = "User denied confirmation"
                        task.status = TaskStatus.RUNNING
                        continue

                if step.status == StepStatus.FAILED:
                    # Decide whether to continue or abort
                    if not self._should_continue_on_error(task, step):
                        task.status = TaskStatus.FAILED
                        break

            if task.status not in (
                TaskStatus.FAILED,
                TaskStatus.CANCELLED,
                TaskStatus.WAITING_CONFIRMATION,
            ):
                failed_steps = any(s.status == StepStatus.FAILED for s in task.plan)
                # Continuing after a failed step is useful for diagnostic
                # workflows, but a task with an unhandled failure must never
                # be reported as completed. Callers can explicitly opt into
                # best-effort semantics with ``allow_failed_steps`` metadata.
                if failed_steps and not task.metadata.get("allow_failed_steps", False):
                    task.status = TaskStatus.FAILED
                else:
                    task.status = TaskStatus.COMPLETED
                task.completed_at = datetime.now().isoformat()

        except asyncio.CancelledError:
            # Cancellation must stop the active await (LLM/tool call) and be
            # reflected in the persisted task state, rather than merely being
            # noticed on the next loop iteration.
            task.status = TaskStatus.CANCELLED
            task.completed_at = datetime.now().isoformat()
            for step in task.plan:
                if step.status == StepStatus.IN_PROGRESS:
                    step.status = StepStatus.SKIPPED
                    step.error = "Task cancelled"
            self._maybe_checkpoint(task_id, label="cancelled")
            return task
        except Exception as exc:
            logger.exception("Task execution failed: %s", exc)
            task.status = TaskStatus.FAILED
            task.metadata["error"] = str(exc)
            self._maybe_checkpoint(task_id, label="failed")

        finally:
            self._running_tasks.pop(task_id, None)

        return task

    async def confirm_step(self, task_id: str, step_id: str, confirmed: bool) -> Task:
        """Confirm or deny a step waiting for confirmation.

        Args:
            task_id: The task ID
            step_id: The step ID
            confirmed: True to confirm, False to deny

        Returns:
            Updated Task object
        """
        task = self.tasks.get(task_id)
        if not task:
            raise ValueError(f"Task {task_id} not found")

        step = next((s for s in task.plan if s.id == step_id), None)
        if not step:
            raise ValueError(f"Step {step_id} not found in task {task_id}")

        if confirmed:
            step.status = StepStatus.IN_PROGRESS
            task.status = TaskStatus.RUNNING
            await self._execute_step(task, step, confirmed=True)
        else:
            step.status = StepStatus.SKIPPED
            step.error = "User denied confirmation"
            task.status = TaskStatus.RUNNING

        # Continue execution
        return await self.execute_task(task_id)

    def save_checkpoint(self, task_id: str, label: str | None = None) -> str:
        """Atomically save a task plan and its current execution state."""
        if self.checkpoint_dir is None:
            raise RuntimeError("Task checkpoints are disabled: no writable directory")
        task = self.tasks.get(task_id)
        if not task:
            raise ValueError(f"Task {task_id} not found")
        checkpoint_id = f"{task_id}_{uuid.uuid4().hex[:10]}"
        state = {
            "version": 1,
            "checkpoint_id": checkpoint_id,
            "task_id": task_id,
            "label": label,
            "created_at": time.time(),
            "task": task.to_dict(),
        }
        path = self.checkpoint_dir / f"{checkpoint_id}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(state, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        tmp.replace(path)
        return checkpoint_id

    def restore_checkpoint(self, checkpoint_id: str) -> Task:
        """Restore a task checkpoint into this engine without running it."""
        if self.checkpoint_dir is None:
            raise RuntimeError("Task checkpoints are disabled: no writable directory")
        if Path(checkpoint_id).name != checkpoint_id:
            raise ValueError("Invalid checkpoint id")
        path = self.checkpoint_dir / f"{checkpoint_id}.json"
        if not path.exists():
            raise ValueError(f"Checkpoint {checkpoint_id} not found")
        state = json.loads(path.read_text(encoding="utf-8"))
        task = Task.from_dict(state["task"])
        if task.status in (
            TaskStatus.RUNNING,
            TaskStatus.WAITING_CONFIRMATION,
            TaskStatus.FAILED,
            TaskStatus.CANCELLED,
        ):
            for step in task.plan:
                if step.status in (
                    StepStatus.IN_PROGRESS,
                    StepStatus.WAITING_CONFIRMATION,
                    StepStatus.FAILED,
                ):
                    step.status = StepStatus.PENDING
                    step.error = None
            task.status = TaskStatus.CREATED
            task.completed_at = None
        self.tasks[task.id] = task
        return task

    async def resume_from_checkpoint(self, checkpoint_id: str) -> Task:
        """Restore a checkpoint and continue from its first unfinished step."""
        task = self.restore_checkpoint(checkpoint_id)
        return await self.execute_task(task.id)

    def list_checkpoints(self, task_id: str | None = None) -> list[dict[str, Any]]:
        """List task checkpoints, newest first."""
        if self.checkpoint_dir is None:
            return []
        result = []
        for path in sorted(self.checkpoint_dir.glob("*.json"), reverse=True):
            try:
                state = json.loads(path.read_text(encoding="utf-8"))
                if task_id and state.get("task_id") != task_id:
                    continue
                result.append(
                    {
                        "checkpoint_id": state.get("checkpoint_id", path.stem),
                        "task_id": state.get("task_id", ""),
                        "label": state.get("label"),
                        "created_at": state.get("created_at", 0),
                    }
                )
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                continue
        return result

    def _maybe_checkpoint(self, task_id: str, label: str) -> None:
        """Best-effort automatic checkpointing; never masks task outcomes."""
        if self.checkpoint_dir is None:
            return
        try:
            self.save_checkpoint(task_id, label=label)
        except Exception as exc:
            logger.warning("Task checkpoint failed for %s: %s", task_id, exc)

    async def cancel_task(self, task_id: str) -> Task:
        """Cancel a running task.

        Args:
            task_id: The task ID to cancel

        Returns:
            Updated Task object
        """
        task = self.tasks.get(task_id)
        if not task:
            raise ValueError(f"Task {task_id} not found")

        if task.status in (TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED):
            return task
        task.status = TaskStatus.CANCELLED
        from datetime import datetime
        task.completed_at = datetime.now().isoformat()
        running = self._running_tasks.get(task_id)
        current = asyncio.current_task()
        if running is not None and running is not current:
            running.cancel()
        return task

    async def _execute_step(self, task: Task, step: TaskStep, confirmed: bool = False) -> Any:
        """Execute a single task step.

        Args:
            task: The parent task
            step: The step to execute
            confirmed: Whether user has confirmed risky operations

        Returns:
            Step execution result
        """
        from datetime import datetime
        step.status = StepStatus.IN_PROGRESS
        step.started_at = datetime.now().isoformat()

        # Determine if this step involves risky tools before starting any
        # model/tool work.
        step_desc_lower = step.description.lower()
        risky_detected = any(rt in step_desc_lower for rt in RISKY_TOOLS)

        if risky_detected and not confirmed and not task.auto_confirm:
            step.requires_confirmation = True
            step.confirmation_prompt = f"步骤涉及潜在风险操作: {step.description}"
            step.status = StepStatus.WAITING_CONFIRMATION
            return None

        max_retries = max(0, int(task.metadata.get("max_retries", 0)))
        timeout = task.metadata.get("step_timeout_seconds")
        timeout_value = float(timeout) if timeout is not None else None

        async def invoke_agent():
            prompt = (
                f"执行任务步骤: {step.description}\n\n这是任务 '{task.description}' "
                f"的第 {task.current_step_index + 1} 步，共 {len(task.plan)} 步。"
            )
            if self.agent.use_native_tools:
                return await self.agent.run_with_tools(prompt)
            return await self.agent.run(prompt)

        for attempt in range(max_retries + 1):
            try:
                result = (
                    await asyncio.wait_for(invoke_agent(), timeout=timeout_value)
                    if timeout_value is not None
                    else await invoke_agent()
                )
                step.result = {
                    "answer": result.answer,
                    "iterations": result.iterations,
                    "tool_calls": result.tool_calls,
                }
                step.tool_used = ", ".join(
                    tc.get("tool", "unknown") for tc in result.tool_calls
                ) if result.tool_calls else None
                step.metadata["attempts"] = attempt + 1
                step.status = StepStatus.COMPLETED
                step.completed_at = datetime.now().isoformat()
                return step.result
            except asyncio.CancelledError:
                raise
            except asyncio.TimeoutError:
                error = f"Step timed out after {timeout_value:g}s"
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
            step.error = error
            step.metadata["attempts"] = attempt + 1
            if attempt < max_retries:
                logger.warning(
                    "Retrying task %s step %s (%d/%d): %s",
                    task.id, step.id, attempt + 1, max_retries, error,
                )
                continue
            logger.error("Step execution failed: %s", error)
            step.status = StepStatus.FAILED
            step.completed_at = datetime.now().isoformat()
            return None

    async def _request_confirmation(self, task_id: str, step: TaskStep) -> bool:
        """Request user confirmation for a risky step.

        Args:
            task_id: The task ID
            step: The step requiring confirmation

        Returns:
            True if confirmed, False otherwise
        """
        for cb in self._confirmation_callbacks:
            try:
                context = {
                    "task_description": self.tasks[task_id].description,
                    "step_description": step.description,
                    "step_number": self.tasks[task_id].plan.index(step) + 1,
                    "total_steps": len(self.tasks[task_id].plan),
                }
                result = await cb(task_id, step.id, context)
                if result:
                    return True
            except Exception as exc:
                logger.warning("Confirmation callback failed: %s", exc)
        return False

    def _should_continue_on_error(self, task: Task, failed_step: TaskStep) -> bool:
        """Determine if task should continue after a step failure.

        Args:
            task: The parent task
            failed_step: The step that failed

        Returns:
            True to continue, False to abort
        """
        # By default, continue unless it's a critical step
        # Could be enhanced with step criticality metadata
        return True

    def get_task(self, task_id: str) -> Task | None:
        """Get a task by ID.

        Args:
            task_id: The task ID

        Returns:
            Task object or None
        """
        return self.tasks.get(task_id)

    def list_tasks(self) -> list[Task]:
        """List all tasks.

        Returns:
            List of Task objects
        """
        return list(self.tasks.values())

    def get_task_summary(self, task_id: str) -> dict:
        """Get a summary of task execution.

        Args:
            task_id: The task ID

        Returns:
            Summary dictionary
        """
        task = self.tasks.get(task_id)
        if not task:
            return {"error": "Task not found"}

        completed = sum(1 for s in task.plan if s.status == StepStatus.COMPLETED)
        failed = sum(1 for s in task.plan if s.status == StepStatus.FAILED)
        skipped = sum(1 for s in task.plan if s.status == StepStatus.SKIPPED)
        pending = sum(1 for s in task.plan if s.status == StepStatus.PENDING)

        return {
            "task_id": task.id,
            "description": task.description,
            "status": task.status.value,
            "progress": f"{completed}/{len(task.plan)}",
            "completed_steps": completed,
            "failed_steps": failed,
            "skipped_steps": skipped,
            "pending_steps": pending,
            "total_steps": len(task.plan),
            "results": [
                {
                    "step": s.description,
                    "status": s.status.value,
                    "result": s.result.get("answer", "") if isinstance(s.result, dict) else str(s.result)[:200],
                }
                for s in task.plan
            ],
        }
