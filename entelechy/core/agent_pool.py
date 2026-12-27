"""Agent pool for multi-agent parallel execution with isolation.

Manages a pool of agent instances that can run tasks in parallel,
each with its own sandboxed environment. Supports:
- Process-level isolation between agents
- Worktree-based git isolation for parallel coding
- Producer-verifier pattern for quality assurance
- Cross-agent message passing
- Resource management and cleanup
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)


class AgentRole(Enum):
    """Role of an agent in the pool."""
    WORKER = "worker"       # General task executor
    REVIEWER = "reviewer"   # Reviews worker output
    COORDINATOR = "coordinator"  # Coordinates multiple workers


class AgentState(Enum):
    """State of a pool agent."""
    IDLE = "idle"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class AgentTask:
    """A task to be executed by a pool agent."""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    description: str = ""
    prompt: str = ""
    role: AgentRole = AgentRole.WORKER
    depends_on: list[str] = field(default_factory=list)  # Task IDs
    worktree: str | None = None  # Git worktree path for isolation
    timeout: int = 300  # seconds
    metadata: dict[str, Any] = field(default_factory=dict)
    result: Any = None
    state: AgentState = AgentState.IDLE
    started_at: float = 0.0
    completed_at: float = 0.0
    error: str | None = None
    result_data: dict[str, Any] = field(default_factory=dict)
    artifacts: list[dict[str, Any]] = field(default_factory=list)
    attempts: int = 0

    @property
    def duration(self) -> float:
        if self.completed_at and self.started_at:
            return self.completed_at - self.started_at
        return 0.0

    def to_dict(self) -> dict[str, Any]:
        """Return a transport-safe snapshot for APIs and recovery tooling."""
        return {
            "id": self.id,
            "description": self.description,
            "role": self.role.value,
            "depends_on": list(self.depends_on),
            "worktree": self.worktree,
            "timeout": self.timeout,
            "metadata": dict(self.metadata),
            "result": self.result,
            "result_data": dict(self.result_data),
            "artifacts": list(self.artifacts),
            "state": self.state.value,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "duration": self.duration,
            "error": self.error,
            "attempts": self.attempts,
        }


@dataclass
class PoolConfig:
    """Agent pool configuration."""
    max_agents: int = 4
    use_worktrees: bool = False  # Git worktree isolation
    sandbox_enabled: bool = True
    default_timeout: int = 300
    verification_enabled: bool = True  # Producer-verifier pattern
    workspace: str = ""


class AgentPool:
    """Pool of isolated agent instances for parallel task execution.

    Usage:
        pool = AgentPool(PoolConfig(workspace="/path/to/project"))
        task1 = pool.submit("Fix the login bug", description="Fix auth bug")
        task2 = pool.submit("Add unit tests", description="Write tests")
        results = await pool.collect()
    """

    def __init__(self, config: PoolConfig | None = None) -> None:
        self.config = config or PoolConfig()
        self._tasks: dict[str, AgentTask] = {}
        self._running: dict[str, asyncio.Task] = {}  # task_id -> asyncio.Task
        self._worktrees: list[str] = []  # Active worktrees
        self._scratch_dirs: set[str] = set()  # Non-git fallback isolation dirs
        self._completed_results: dict[str, Any] = {}

    def submit(
        self,
        prompt: str,
        description: str = "",
        role: AgentRole = AgentRole.WORKER,
        depends_on: list[str] | None = None,
        timeout: int | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> AgentTask:
        """Submit a task to the pool.

        Args:
            prompt: The task prompt for the agent.
            description: Human-readable description.
            role: Agent role (worker/reviewer/coordinator).
            depends_on: List of task IDs this task depends on.
            timeout: Task timeout in seconds.
            metadata: Additional metadata.

        Returns:
            AgentTask with assigned ID.
        """
        task = AgentTask(
            description=description or prompt[:50],
            prompt=prompt,
            role=role,
            depends_on=depends_on or [],
            timeout=timeout or self.config.default_timeout,
            metadata=metadata or {},
        )
        self._tasks[task.id] = task
        return task

    async def execute_all(self) -> dict[str, Any]:
        """Execute all submitted tasks with proper dependency handling.

        Tasks without dependencies run in parallel (up to max_agents).
        Tasks with dependencies wait for their dependencies to complete.
        """
        pending = {tid: t for tid, t in self._tasks.items() if t.state == AgentState.IDLE}
        if not pending:
            return self._completed_results

        semaphore = asyncio.Semaphore(max(1, self.config.max_agents))

        # Build execution layers based on dependencies
        layers = self._build_execution_layers(pending)

        for layer_idx, layer in enumerate(layers):
            logger.info("Executing layer %d with %d tasks", layer_idx, len(layer))

            # Run all tasks in this layer in parallel (up to max_agents)
            running_tasks: list[asyncio.Task] = []
            for task in layer:
                async def _bounded(current: AgentTask = task) -> AgentTask:
                    async with semaphore:
                        return await self._execute_task(current)

                atask = asyncio.create_task(_bounded(), name=f"agent-pool-{task.id}")
                self._running[task.id] = atask
                atask.add_done_callback(lambda _done, tid=task.id: self._running.pop(tid, None))
                running_tasks.append(atask)

            # Wait for all tasks in this layer
            if running_tasks:
                await asyncio.gather(*running_tasks, return_exceptions=True)

        return self._completed_results

    async def _execute_task(self, task: AgentTask) -> AgentTask:
        """Execute a single agent task."""
        # Check dependencies
        for dep_id in task.depends_on:
            dep = self._tasks.get(dep_id)
            if dep and dep.state != AgentState.COMPLETED:
                task.state = AgentState.FAILED
                task.error = f"Dependency {dep_id} not completed"
                return task

        # Set up isolation
        worktree_path = None
        if self.config.use_worktrees:
            worktree_path = await self._create_worktree(task.id)
            task.worktree = worktree_path

        try:
            task.state = AgentState.RUNNING
            task.started_at = time.time()
            task.attempts += 1

            # Execute the task (this is where the actual agent runs)
            result = await self._run_agent(task)
            task.result, task.result_data = self._normalize_result(result)
            if worktree_path:
                task.artifacts = self._collect_artifacts(worktree_path)
                self._materialize_artifacts(task, worktree_path)
                task.result_data["artifacts"] = task.artifacts
            task.state = AgentState.COMPLETED

        except asyncio.TimeoutError:
            task.state = AgentState.FAILED
            task.error = f"Task timed out after {task.timeout}s"
        except asyncio.CancelledError:
            task.state = AgentState.CANCELLED
            task.error = "Task cancelled"
            raise
        except Exception as exc:
            task.state = AgentState.FAILED
            task.error = str(exc)
        finally:
            task.completed_at = time.time()

            # Verify result if verification is enabled
            if task.state == AgentState.COMPLETED and self.config.verification_enabled:
                if task.role == AgentRole.WORKER:
                    verified = await self._verify_result(task)
                    if not verified:
                        task.state = AgentState.FAILED
                        task.error = "Verification failed"

            # Clean up worktree
            if worktree_path:
                await self._cleanup_worktree(worktree_path)

            if task.state == AgentState.COMPLETED:
                self._completed_results[task.id] = task.result

        return task

    async def _run_agent(self, task: AgentTask) -> Any:
        """Run an agent for the given task.

        This creates a new ReActAgent instance with appropriate configuration
        and runs the task prompt through it.
        """
        from entelechy.config import AgentConfig
        from entelechy.core.native_task import run_native_task

        workspace = task.worktree or self.config.workspace or os.getcwd()
        workspace_path = Path(workspace).resolve()
        runtime_dir = workspace_path / ".entelechy_runtime"
        runtime_dir.mkdir(parents=True, exist_ok=True)
        memory = {"db_path": str(runtime_dir / "memory.db")}
        config = AgentConfig(workspace=str(workspace_path), memory=memory)

        # Inject dependency results into context
        dep_context = ""
        for dep_id in task.depends_on:
            dep = self._tasks.get(dep_id)
            if dep and dep.result:
                dep_context += f"\n[Dependency {dep_id} result]: {json.dumps(dep.result, default=str)[:500]}\n"

        full_prompt = task.prompt
        if dep_context:
            full_prompt = f"Context from previous tasks:{dep_context}\n\nTask: {task.prompt}"

        try:
            result = await asyncio.wait_for(
                run_native_task(config, full_prompt, max_iterations=config.max_react_iterations),
                timeout=task.timeout,
            )
            return result
        except asyncio.TimeoutError:
            raise
        except Exception as exc:
            logger.error("Agent execution failed for task %s: %s", task.id, exc)
            raise

    @staticmethod
    def _normalize_result(result: Any) -> tuple[Any, dict[str, Any]]:
        """Keep the legacy answer while exposing the full agent result."""
        if hasattr(result, "answer"):
            data = {
                key: getattr(result, key)
                for key in ("answer", "iterations", "tool_calls", "skill_name")
                if hasattr(result, key)
            }
            return data.get("answer", ""), data
        if isinstance(result, dict):
            return result.get("answer", result), dict(result)
        return result, {"answer": result}

    @staticmethod
    def _collect_artifacts(worktree: str) -> list[dict[str, Any]]:
        """Collect small, relative artifact metadata before isolation cleanup."""
        root = Path(worktree).resolve()
        artifacts: list[dict[str, Any]] = []
        if not root.is_dir():
            return artifacts
        changed: set[str] | None = None
        try:
            status = subprocess.run(
                ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all"],
                capture_output=True, text=True, timeout=5, check=False,
            )
            if status.returncode == 0:
                changed = set()
                for line in status.stdout.splitlines():
                    if len(line) >= 4:
                        item = line[3:].strip().split(" -> ")[-1]
                        changed.add(item)
        except (OSError, subprocess.SubprocessError):
            pass
        for path in root.rglob("*"):
            if not path.is_file() or ".git" in path.parts or ".entelechy_runtime" in path.parts:
                continue
            try:
                relative = str(path.relative_to(root))
                if changed is not None and relative not in changed:
                    continue
                size = path.stat().st_size
                if size > 10 * 1024 * 1024:
                    continue
                artifacts.append({"path": relative, "size": size})
            except OSError:
                continue
        return artifacts[:1000]

    def _materialize_artifacts(self, task: AgentTask, worktree: str) -> None:
        """Copy worker files out of an ephemeral worktree before cleanup."""
        if not self.config.workspace:
            return
        source_root = Path(worktree).resolve()
        destination_root = Path(self.config.workspace).resolve() / ".entelechy_artifacts" / task.id
        for artifact in task.artifacts:
            relative = Path(artifact["path"])
            source = (source_root / relative).resolve()
            try:
                source.relative_to(source_root)
                destination = (destination_root / relative).resolve()
                destination.relative_to(destination_root)
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
                artifact["artifact_path"] = str(destination)
            except (OSError, ValueError) as exc:
                logger.warning("Failed to preserve artifact %s: %s", relative, exc)

    async def _verify_result(self, task: AgentTask) -> bool:
        """Verify a worker's result using a reviewer agent."""
        try:
            review_prompt = (
                f"Review the following task result for correctness and completeness.\n\n"
                f"Task: {task.description}\n"
                f"Result: {json.dumps(task.result, default=str)[:2000]}\n\n"
                f"Is this result correct and complete? Answer YES or NO with explanation."
            )
            review_task = AgentTask(
                description=f"Review: {task.description}",
                prompt=review_prompt,
                role=AgentRole.REVIEWER,
                timeout=60,
            )
            result = await self._run_agent(review_task)
            # Simple heuristic: check if review says YES
            return "yes" in str(result).lower()[:50]
        except Exception as exc:
            logger.warning("Verification failed for task %s: %s", task.id, exc)
            return False  # A verifier outage is not evidence of correctness.

    async def _create_worktree(self, task_id: str) -> str | None:
        """Create a git worktree for task isolation."""
        if not self.config.workspace:
            return None

        workspace = str(Path(self.config.workspace).resolve())
        worktree_path = os.path.join(workspace, f".entelechy_worktree_{task_id}")

        try:
            proc = await asyncio.create_subprocess_exec(
                "git", "worktree", "add", "--detach", worktree_path, "HEAD",
                cwd=workspace,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            await proc.wait()
            if proc.returncode == 0:
                self._worktrees.append(worktree_path)
                return worktree_path
            else:
                logger.warning("Failed to create git worktree for task %s; using scratch isolation", task_id)
                scratch = tempfile.mkdtemp(prefix=f".entelechy_scratch_{task_id}_", dir=workspace)
                self._scratch_dirs.add(scratch)
                return scratch
        except FileNotFoundError:
            logger.debug("git not available; using scratch isolation")
            scratch = tempfile.mkdtemp(prefix=f".entelechy_scratch_{task_id}_", dir=workspace)
            self._scratch_dirs.add(scratch)
            return scratch

    async def _cleanup_worktree(self, path: str) -> None:
        """Remove a git worktree after task completion."""
        if path in self._scratch_dirs:
            shutil.rmtree(path, ignore_errors=True)
            self._scratch_dirs.discard(path)
            return
        try:
            proc = await asyncio.create_subprocess_exec(
                "git", "worktree", "remove", path, "--force",
                cwd=self.config.workspace,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            await proc.wait()
            if path in self._worktrees:
                self._worktrees.remove(path)
        except Exception as exc:
            logger.warning("Failed to cleanup worktree %s: %s", path, exc)

    def _build_execution_layers(self, tasks: dict[str, AgentTask]) -> list[list[AgentTask]]:
        """Build execution layers from task dependencies.

        Tasks in the same layer can run in parallel.
        Tasks in different layers have sequential dependencies.
        """
        layers: list[list[AgentTask]] = []
        assigned: set[str] = set()

        while len(assigned) < len(tasks):
            layer = []
            for tid, task in tasks.items():
                if tid in assigned:
                    continue
                # Check if all dependencies are in previous layers
                deps_satisfied = all(
                    dep_id in assigned
                    for dep_id in task.depends_on
                )
                if deps_satisfied:
                    layer.append(task)

            if not layer:
                # Circular dependency or error
                remaining = [task for tid, task in tasks.items() if tid not in assigned]
                logger.error("Cannot resolve dependencies for tasks: %s",
                             [t.id for t in remaining])
                for task in remaining:
                    task.state = AgentState.FAILED
                    task.error = "Circular or unresolved task dependency"
                break

            for task in layer:
                assigned.add(task.id)
            layers.append(layer)

        return layers

    async def cancel(self, task_id: str) -> bool:
        """Cancel a running task."""
        if task_id in self._running:
            self._running[task_id].cancel()
            if task_id in self._tasks:
                self._tasks[task_id].state = AgentState.CANCELLED
                self._tasks[task_id].error = "Task cancelled"
            return True
        return False

    async def cleanup(self) -> None:
        """Clean up all resources (worktrees, running tasks)."""
        # Cancel running tasks
        for task_id, atask in list(self._running.items()):
            atask.cancel()
            if task_id in self._tasks:
                self._tasks[task_id].state = AgentState.CANCELLED

        if self._running:
            await asyncio.gather(*list(self._running.values()), return_exceptions=True)

        # Clean up worktrees
        for worktree in list(self._worktrees):
            await self._cleanup_worktree(worktree)
        for scratch in list(self._scratch_dirs):
            await self._cleanup_worktree(scratch)

    def get_status(self) -> dict[str, Any]:
        """Get pool status."""
        state_counts = {}
        for task in self._tasks.values():
            state = task.state.value
            state_counts[state] = state_counts.get(state, 0) + 1

        return {
            "total_tasks": len(self._tasks),
            "running": len(self._running),
            "states": state_counts,
            "active_worktrees": len(self._worktrees),
            "active_scratch_dirs": len(self._scratch_dirs),
            "max_agents": self.config.max_agents,
        }
