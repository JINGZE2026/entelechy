"""Background/async task manager with parallel sub-agents.

Claude Code-style: the main conversation stays interactive while background
tasks (sub-agent runs) execute concurrently.  Each task streams its ReAct
events (thought/action/observation/answer) into a per-task queue for live SSE
subscription, keeps a bounded replay buffer for late subscribers, and writes
its final result back into the originating session.

Sub-agent spawn depth is capped (default 3) to prevent runaway trees.
"""
from __future__ import annotations

import asyncio
from contextlib import AbstractAsyncContextManager
import itertools
import json
import logging
import os
import tempfile
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable

from entelechy.tasks.store import TaskStore

logger = logging.getLogger(__name__)

MAX_SPAWN_DEPTH = 3
DEFAULT_MAX_CONCURRENT = 8
DEFAULT_TASK_TIMEOUT = 1800.0
REPLAY_BUFFER_SIZE = 500

_TERMINAL_STATES = {"succeeded", "failed", "cancelled"}
_PAUSABLE_STATES = {"queued", "running"}


class _CompatTimeout(AbstractAsyncContextManager):
    """Backport ``asyncio.timeout`` for the Python 3.9 runtime we support.

    The timer cancels only the current task and records that cancellation so
    ``__aexit__`` can translate it to ``TimeoutError``. External cancellation
    (pause/shutdown) remains an ordinary ``CancelledError``.
    """

    def __init__(self, delay: float) -> None:
        self._delay = delay
        self._task: asyncio.Task | None = None
        self._handle: asyncio.TimerHandle | None = None
        self._timed_out = False

    async def __aenter__(self):
        self._task = asyncio.current_task()
        if self._task is not None and self._delay is not None:
            loop = asyncio.get_running_loop()

            def _cancel_for_timeout() -> None:
                self._timed_out = True
                if self._task is not None:
                    self._task.cancel()

            self._handle = loop.call_later(max(0.0, self._delay), _cancel_for_timeout)
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if self._handle is not None:
            self._handle.cancel()
        if exc_type is asyncio.CancelledError and self._timed_out:
            raise TimeoutError from exc
        return False


def _task_timeout(delay: float):
    """Return the native timeout context when available, else the backport."""
    timeout = getattr(asyncio, "timeout", None)
    return timeout(delay) if timeout is not None else _CompatTimeout(delay)


@dataclass
class BackgroundTask:
    """Handle for a task running in the background."""

    id: str
    session_id: str
    title: str
    prompt: str
    depth: int = 0
    parent_task_id: str | None = None
    root_task_id: str | None = None
    state: str = "queued"  # queued|running|paused|succeeded|failed|cancelled
    created_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    result: str | None = None
    error: str | None = None
    attempts: int = 0
    max_retries: int = 1
    priority: int = 0
    depends_on: list[str] = field(default_factory=list)
    progress: float | None = None
    current_step: str | None = None
    updated_at: float = field(default_factory=time.time)
    event_seq: int = 0
    checkpoint_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "title": self.title,
            "prompt": self.prompt,
            "state": self.state,
            "depth": self.depth,
            "parent_task_id": self.parent_task_id,
            "root_task_id": self.root_task_id or self.id,
            "created_at": self.created_at,
            "finished_at": self.finished_at,
            "result": self.result,
            "error": self.error,
            "attempts": self.attempts,
            "max_retries": self.max_retries,
            "priority": self.priority,
            "depends_on": list(self.depends_on),
            "progress": self.progress,
            "current_step": self.current_step,
            "updated_at": self.updated_at,
            "event_seq": self.event_seq,
            "checkpoint_id": self.checkpoint_id,
        }


class BackgroundTaskManager:
    """Spawns, tracks, streams and cancels background sub-agent tasks."""

    def __init__(
        self,
        agent_factory: Callable[[], Awaitable[Any]] | None = None,
        session_manager: Any = None,
        max_concurrent: int = DEFAULT_MAX_CONCURRENT,
        task_timeout: float = DEFAULT_TASK_TIMEOUT,
        state_path: str | Path | None = None,
    ) -> None:
        self._agent_factory = agent_factory
        self._session_manager = session_manager
        self._max_concurrent = max_concurrent
        self._task_timeout = task_timeout
        self._tasks: dict[str, BackgroundTask] = {}
        self._async_tasks: dict[str, asyncio.Task] = {}
        self._writeback_done: set[str] = set()
        self._history: dict[str, deque] = {}
        self._subscribers: dict[str, set[asyncio.Queue]] = {}
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._counter = itertools.count(1)
        self._singleton_lock = asyncio.Lock()
        self._dispatch_condition = asyncio.Condition()
        self._waiting: dict[str, BackgroundTask] = {}
        self._active_count = 0
        self._retry_base_delay = 1.0
        self._retry_max_delay = 60.0
        self._state_path: Path | None = Path(state_path).expanduser() if state_path else None
        self._store: TaskStore | None = None
        if self._state_path is not None:
            self._store = TaskStore(self._db_path(self._state_path))
        self._checkpoint_dir = self._default_checkpoint_dir()
        self._checkpoint_manager = None
        self._load_state()

    @staticmethod
    def _db_path(state_path: Path) -> Path:
        """Map the legacy JSON path to its SQLite sibling.

        ``background_tasks.json`` -> ``background_tasks.db``; a path that
        already ends in ``.db`` is used as-is.
        """
        if state_path.suffix.lower() in {".db", ".sqlite", ".sqlite3"}:
            return state_path
        return state_path.with_suffix(".db")

    def _default_checkpoint_dir(self) -> Path:
        if self._state_path is not None:
            return self._state_path.parent / "background_checkpoints"
        return Path(tempfile.gettempdir()) / "entelechy" / "background_checkpoints"

    def _get_checkpoint_manager(self):
        if self._checkpoint_manager is None:
            from entelechy.core.checkpoint import CheckpointManager

            self._checkpoint_manager = CheckpointManager(str(self._checkpoint_dir))
        return self._checkpoint_manager

    # -- singleton ---------------------------------------------------------

    _instance: "BackgroundTaskManager | None" = None

    @classmethod
    def get_engine(cls) -> "BackgroundTaskManager":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def configure_persistence(self, state_path: str | Path | None) -> None:
        """Enable durable task state for a long-running API process."""
        self._state_path = Path(state_path).expanduser() if state_path else None
        self._store = TaskStore(self._db_path(self._state_path)) if self._state_path else None
        self._checkpoint_dir = self._default_checkpoint_dir()
        self._checkpoint_manager = None
        self._load_state()

    def _load_state(self) -> None:
        if self._store is not None:
            if self._state_path is not None and self._state_path.is_file():
                self._store.migrate_legacy_json(self._state_path)
            self._store.recover_running()
            try:
                records = self._store.list(limit=10000, include_events=True)
            except Exception:
                logger.exception("Unable to restore background task state from %s", self._store.path)
                return
            for raw in records:
                task_id = str(raw.get("task_id") or "")
                if not task_id or task_id in self._tasks:
                    continue
                try:
                    self._tasks[task_id] = self._task_from_queue_record(raw)
                except Exception:
                    logger.exception("ignoring bad task record")
                    continue
                events = raw.get("events") or []
                self._history[task_id] = deque(events[-REPLAY_BUFFER_SIZE:], maxlen=REPLAY_BUFFER_SIZE)
                if events:
                    task = self._tasks[task_id]
                    task.event_seq = max(
                        task.event_seq, max(int(e.get("seq", 0)) for e in events)
                    )
            return

        # Legacy JSON fallback (kept for callers that never configure SQLite).
        if self._state_path is None or not self._state_path.is_file():
            return
        try:
            payload = json.loads(self._state_path.read_text(encoding="utf-8"))
            records = payload.get("tasks", []) if isinstance(payload, dict) else payload
            histories = payload.get("histories", {}) if isinstance(payload, dict) else {}
            for raw in records:
                if not isinstance(raw, dict) or not raw.get("id") or raw["id"] in self._tasks:
                    continue
                state = raw.get("state", "queued")
                if state == "running":
                    state = "queued"
                    raw["error"] = "任务在进程重启后等待恢复"
                raw_dependencies = raw.get("depends_on", [])
                if not isinstance(raw_dependencies, list):
                    raw_dependencies = []
                task = BackgroundTask(
                    id=str(raw["id"]), session_id=str(raw.get("session_id", "default")),
                    title=str(raw.get("title", "后台任务")), prompt=str(raw.get("prompt", "")),
                    depth=int(raw.get("depth", 0)), state=state,
                    parent_task_id=raw.get("parent_task_id"),
                    root_task_id=raw.get("root_task_id"),
                    created_at=float(raw.get("created_at", time.time())),
                    finished_at=raw.get("finished_at"), result=raw.get("result"),
                    error=raw.get("error"), attempts=int(raw.get("attempts", 0)),
                    max_retries=int(raw.get("max_retries", 1)),
                    priority=int(raw.get("priority", 0)), progress=raw.get("progress"),
                    depends_on=[str(dep) for dep in raw_dependencies if dep],
                    current_step=raw.get("current_step"),
                    updated_at=float(raw.get("updated_at", time.time())),
                    event_seq=int(raw.get("event_seq", 0)),
                    checkpoint_id=raw.get("checkpoint_id"),
                )
                self._tasks[task.id] = task
                restored = histories.get(task.id, []) if isinstance(histories, dict) else []
                self._history[task.id] = deque(restored[-REPLAY_BUFFER_SIZE:], maxlen=REPLAY_BUFFER_SIZE)
                if self._history[task.id]:
                    task.event_seq = max(task.event_seq, max(int(e.get("seq", 0)) for e in self._history[task.id]))
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            logger.warning("Unable to restore background task state from %s", self._state_path)

    @staticmethod
    def _task_from_queue_record(raw: dict[str, Any]) -> BackgroundTask:
        payload = raw.get("payload") or {}
        meta = raw.get("meta") or {}
        state = str(raw.get("status") or "queued")
        return BackgroundTask(
            id=str(raw["task_id"]),
            session_id=str(payload.get("session_id", "default")),
            title=str(payload.get("title", "后台任务")),
            prompt=str(payload.get("prompt", "")),
            depth=int(payload.get("depth", 0)),
            parent_task_id=payload.get("parent_task_id"),
            root_task_id=payload.get("root_task_id") or meta.get("root_task_id"),
            state=state,
            created_at=float(raw.get("created_at") or time.time()),
            finished_at=raw.get("finished_at"),
            result=raw.get("result"),
            error=raw.get("error"),
            attempts=int(raw.get("attempts") or 0),
            max_retries=max(0, int(raw.get("max_attempts") or 1) - 1),
            priority=int(raw.get("priority") or 0),
            depends_on=[str(dep) for dep in (raw.get("depends_on") or []) if dep],
            progress=raw.get("progress"),
            current_step=raw.get("current_step"),
            updated_at=float(raw.get("updated_at") or time.time()),
            event_seq=int(meta.get("event_seq", 0)),
            checkpoint_id=raw.get("checkpoint"),
        )

    def _queue_record(self, task: BackgroundTask) -> dict[str, Any]:
        return {
            "task_id": task.id,
            "type": "agent_task",
            "payload": {
                "session_id": task.session_id,
                "title": task.title,
                "prompt": task.prompt,
                "depth": task.depth,
                "parent_task_id": task.parent_task_id,
                "root_task_id": task.root_task_id or task.id,
            },
            "status": task.state,
            "attempts": task.attempts,
            "max_attempts": max(1, int(task.max_retries) + 1),
            "checkpoint": task.checkpoint_id,
            "result": task.result,
            "error": task.error,
            "priority": task.priority,
            "depends_on": list(task.depends_on),
            "progress": task.progress,
            "current_step": task.current_step,
            "created_at": task.created_at,
            "updated_at": task.updated_at,
            "finished_at": task.finished_at,
            "events": list(self._history.get(task.id, [])),
            "meta": {"event_seq": task.event_seq},
        }

    def queue_stats(self) -> dict[str, Any]:
        """Durable queue snapshot for the tray / task center."""
        if self._store is not None:
            stats = self._store.stats()
            stats["active"] = stats["queued"] + stats["running"] + stats["paused"]
            return stats
        counts: dict[str, int] = {}
        for task in self._tasks.values():
            counts[task.state] = counts.get(task.state, 0) + 1
        return {
            "total": len(self._tasks),
            "counts": counts,
            "running": counts.get("running", 0),
            "queued": counts.get("queued", 0),
            "paused": counts.get("paused", 0),
            "failed": counts.get("failed", 0),
            "active": counts.get("queued", 0) + counts.get("running", 0) + counts.get("paused", 0),
            "recent": None,
        }

    def _persist(self) -> None:
        if self._store is not None:
            try:
                self._store.upsert_many(self._queue_record(t) for t in self._tasks.values())
            except Exception:
                logger.exception("Unable to persist background task state")
            return
        if self._state_path is None:
            return
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "version": 2,
                "tasks": [self._task_record(t) for t in self._tasks.values()],
                "histories": {tid: list(events) for tid, events in self._history.items()},
            }
            tmp = self._state_path.with_suffix(self._state_path.suffix + ".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self._state_path)
        except OSError:
            logger.exception("Unable to persist background task state")

    @staticmethod
    def _task_record(task: BackgroundTask) -> dict[str, Any]:
        record = task.to_dict()
        record["prompt"] = task.prompt
        return record

    @classmethod
    def reset_engine(cls) -> None:
        cls._instance = None

    def set_agent_factory(self, factory: Callable[[], Awaitable[Any]]) -> None:
        self._agent_factory = factory

    def set_session_manager(self, session_manager: Any) -> None:
        self._session_manager = session_manager

    # -- events ------------------------------------------------------------

    def _publish(self, task_id: str, event: dict[str, Any]) -> None:
        event = dict(event)
        task = self._tasks.get(task_id)
        if task is not None:
            task.event_seq += 1
            task.updated_at = time.time()
            event.setdefault("seq", task.event_seq)
            if event.get("type") == "progress":
                raw_progress = event.get("progress", event.get("percent"))
                if raw_progress is not None:
                    try:
                        task.progress = max(0.0, min(100.0, float(raw_progress)))
                    except (TypeError, ValueError):
                        pass
                task.current_step = event.get("step") or event.get("phase") or event.get("detail") or task.current_step
            elif event.get("type") == "status":
                task.current_step = event.get("state") or task.current_step
        self._history.setdefault(task_id, deque(maxlen=REPLAY_BUFFER_SIZE)).append(event)
        for q in list(self._subscribers.get(task_id, ())):
            q.put_nowait(event)
        self._persist()

    # -- spawn / control ---------------------------------------------------

    def spawn(
        self,
        session_id: str,
        prompt: str,
        title: str = "后台任务",
        depth: int = 0,
        priority: int = 0,
        max_retries: int = 1,
        depends_on: list[str] | None = None,
        parent_task_id: str | None = None,
        root_task_id: str | None = None,
    ) -> BackgroundTask:
        if depth > MAX_SPAWN_DEPTH:
            raise ValueError(f"子代理嵌套深度超过上限（{MAX_SPAWN_DEPTH} 层）")
        if not -100 <= priority <= 100:
            raise ValueError("任务优先级必须在 -100 到 100 之间")
        if max_retries < 0 or max_retries > 10:
            raise ValueError("max_retries 必须在 0 到 10 之间")
        dependencies = list(dict.fromkeys(str(dep) for dep in (depends_on or []) if dep))
        if len(dependencies) > 32:
            raise ValueError("depends_on 最多支持 32 个前置任务")
        unknown = [dep for dep in dependencies if dep not in self._tasks]
        if unknown:
            raise ValueError(f"前置任务不存在: {unknown[0]}")
        parent: BackgroundTask | None = None
        if parent_task_id:
            parent = self._tasks.get(parent_task_id)
            if parent is None:
                raise ValueError(f"父任务不存在: {parent_task_id}")
        resolved_root = (
            root_task_id
            or (parent.root_task_id if parent is not None and parent.root_task_id else None)
            or (parent.id if parent is not None else None)
        )
        task = BackgroundTask(
            id=f"bgtask_{int(time.time())}_{next(self._counter)}",
            session_id=session_id,
            title=title,
            prompt=prompt,
            depth=depth,
            parent_task_id=parent.id if parent is not None else None,
            priority=priority,
            max_retries=max_retries,
            depends_on=dependencies,
        )
        task.root_task_id = resolved_root or task.id
        self._tasks[task.id] = task
        self._history[task.id] = deque(maxlen=REPLAY_BUFFER_SIZE)
        self._publish(task.id, {"type": "status", "state": "queued", "task_id": task.id})
        self._persist()
        self._async_tasks[task.id] = asyncio.create_task(
            self._run(task), name=f"background-task:{task.id}"
        )
        return task

    def get(self, task_id: str) -> BackgroundTask | None:
        return self._tasks.get(task_id)

    def list_tasks(self, session_id: str | None = None) -> list[BackgroundTask]:
        tasks = list(self._tasks.values())
        if session_id is not None:
            tasks = [t for t in tasks if t.session_id == session_id]
        return sorted(tasks, key=lambda t: (t.priority, t.created_at), reverse=True)

    def cancel(self, task_id: str) -> bool:
        task = self._tasks.get(task_id)
        if task is None or task.state in _TERMINAL_STATES:
            return False
        atask = self._async_tasks.get(task_id)
        if atask is not None and not atask.done():
            atask.cancel()
        task.state = "cancelled"
        task.finished_at = time.time()
        task.error = "Task cancelled by user"
        self._publish(task_id, {"type": "status", "state": "cancelled", "task_id": task_id})
        self._persist()
        return True

    def pause(self, task_id: str) -> bool:
        """Pause a queued or running task without consuming a retry budget.

        A running agent is cancelled at its current stream boundary. Resume
        starts a fresh agent with the same prompt while retaining task history,
        progress and attempt accounting for transparent UI recovery.
        """
        task = self._tasks.get(task_id)
        if task is None or task.state not in _PAUSABLE_STATES:
            return False
        atask = self._async_tasks.get(task_id)
        task.state = "paused"
        task._resume_pending = False
        task.error = None
        task.finished_at = None
        self._publish(task_id, {"type": "status", "state": "paused", "task_id": task_id})
        self._persist()
        if atask is not None and not atask.done():
            atask.cancel()
        return True

    def resume(self, task_id: str) -> BackgroundTask | None:
        """Resume a paused task, returning its existing task handle."""
        task = self._tasks.get(task_id)
        if task is None or task.state != "paused":
            return None
        existing = self._async_tasks.get(task_id)
        task.state = "queued"
        task.finished_at = None
        task.error = None
        task._resume_pending = bool(existing is not None and not existing.done())
        self._publish(task.id, {"type": "status", "state": "queued", "task_id": task.id, "resume": True})
        self._persist()
        if existing is not None and not existing.done():
            existing.cancel()
            self._async_tasks[task.id] = asyncio.create_task(
                self._resume_after_cancel(task, existing), name=f"background-task:{task.id}:resume-wait"
            )
        else:
            task._resume_pending = False
            self._async_tasks[task.id] = asyncio.create_task(self._run(task), name=f"background-task:{task.id}:resume")
        return task

    def retry(self, task_id: str) -> BackgroundTask | None:
        """Requeue a failed/cancelled task and return its existing handle."""
        task = self._tasks.get(task_id)
        if task is None or task.state not in {"failed", "cancelled"}:
            return None
        if task.attempts > task.max_retries:
            return None
        existing = self._async_tasks.get(task_id)
        if existing is not None and not existing.done():
            return None
        task.state = "queued"
        task.finished_at = None
        task.error = None
        self._publish(task.id, {"type": "status", "state": "queued", "task_id": task.id, "retry": True})
        self._persist()
        self._async_tasks[task.id] = asyncio.create_task(self._run(task), name=f"background-task:{task.id}:retry")
        return task

    async def resume_pending(self) -> int:
        """Resume queued tasks restored from durable state after factory setup."""
        resumed = 0
        for task in sorted(self._tasks.values(), key=lambda t: (t.priority, t.created_at), reverse=True):
            if task.state == "queued" and task.id not in self._async_tasks:
                self._async_tasks[task.id] = asyncio.create_task(
                    self._run(task), name=f"background-task:{task.id}:resume"
                )
                resumed += 1
        return resumed

    # -- streaming ---------------------------------------------------------

    def replay(self, task_id: str) -> list[dict[str, Any]]:
        return list(self._history.get(task_id, ()))

    def subscribe(self, task_id: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        self._subscribers.setdefault(task_id, set()).add(q)
        return q

    def unsubscribe(self, task_id: str, q: asyncio.Queue) -> None:
        self._subscribers.get(task_id, set()).discard(q)

    async def stream(self, task_id: str) -> AsyncIterator[dict[str, Any]]:
        """Replay buffered events, then follow live until terminal state."""
        if task_id not in self._tasks:
            raise KeyError(f"Unknown background task: {task_id}")
        # Subscribe before taking the replay snapshot. If a task reaches a
        # terminal state between replay and subscribe, the terminal event is
        # otherwise missed and clients wait forever on an already-finished job.
        q = self.subscribe(task_id)
        try:
            for event in self.replay(task_id):
                yield event
            task = self._tasks.get(task_id)
            if task is not None and (task.state in _TERMINAL_STATES or task.state == "paused"):
                # A terminal transition may have been published just after
                # the replay snapshot. Drain queued events so the client still
                # receives the final status frame before the stream closes.
                while True:
                    try:
                        event = q.get_nowait()
                    except asyncio.QueueEmpty:
                        break
                    yield event
                return
            while True:
                event = await q.get()
                yield event
                if event.get("type") == "status" and (
                    event.get("state") in _TERMINAL_STATES or event.get("state") == "paused"
                ):
                    return
        finally:
            self.unsubscribe(task_id, q)

    # -- execution ---------------------------------------------------------

    async def _run(self, task: BackgroundTask) -> None:
        # A queued task can be cancelled before it acquires the semaphore.
        # Preserve that terminal state instead of briefly changing it to
        # running and later reporting a false failure.
        if task.state in {"cancelled", "paused"}:
            if task.state != "paused":
                task.finished_at = task.finished_at or time.time()
            self._persist()
            self._async_tasks.pop(task.id, None)
            return
        if not await self._acquire_dispatch_slot(task):
            self._async_tasks.pop(task.id, None)
            return
        task.state = "running"
        task.attempts += 1
        self._publish(task.id, {"type": "status", "state": "running", "task_id": task.id})
        self._persist()
        agent = None
        try:
            agent = await self._make_agent(task)
            if task.checkpoint_id:
                try:
                    restored = await self._get_checkpoint_manager().restore(agent, task.checkpoint_id)
                    if not restored:
                        logger.warning("Checkpoint %s for task %s could not be restored", task.checkpoint_id, task.id)
                except Exception:
                    logger.exception("Failed to restore checkpoint %s for task %s", task.checkpoint_id, task.id)
            try:
                result_text = ""
                stream_error: str | None = None
                try:
                    async with _task_timeout(self._task_timeout):
                        async for line in agent.run_stream(self._effective_prompt(task)):
                            try:
                                event = json.loads(line) if isinstance(line, str) else line
                            except (json.JSONDecodeError, TypeError):
                                continue
                            self._publish(task.id, event)
                            if event.get("type") == "phase":
                                # Surface the same lifecycle protocol used by
                                # foreground tasks in the background console.
                                # Progress is deliberately coarse: it reflects
                                # the verified phase, not token volume.
                                phase = str(event.get("phase") or "")
                                phase_progress = {
                                    "understanding": 8,
                                    "planning": 20,
                                    "authorization": 35,
                                    "executing": 58,
                                    "verifying": 78,
                                    "delivering": 92,
                                    "completed": 100,
                                }.get(phase)
                                if phase_progress is not None:
                                    task.progress = phase_progress
                                task.current_step = str(event.get("detail") or phase or task.current_step)
                                task.updated_at = time.time()
                                self._persist()
                            elif event.get("type") == "answer":
                                result_text = event.get("content", result_text)
                            elif event.get("type") == "observation":
                                await self._save_agent_checkpoint(task, agent, "observation")
                            elif event.get("type") == "error":
                                stream_error = str(event.get("content") or "Agent stream failed")
                except asyncio.CancelledError:
                    raise
                except TimeoutError:
                    task.state = "failed"
                    task.error = f"Task timed out after {self._task_timeout:.0f}s"
                    await self._save_agent_checkpoint(task, agent, "timeout")
                    self._persist()
                    return
                if stream_error:
                    task.state = "failed"
                    task.error = stream_error
                    await self._save_agent_checkpoint(task, agent, "error")
                    self._persist()
                    return
                task.result = result_text
                task.state = "succeeded"
                await self._save_agent_checkpoint(task, agent, "done")
                self._persist()
                self._publish(
                    task.id,
                    {"type": "done", "task_id": task.id, "result": result_text},
                )
                self._write_back(task, result_text)
            finally:
                try:
                    close = getattr(agent, "close", None)
                    if close is not None:
                        await close()
                except Exception:
                    logger.exception("Failed to close background task agent %s", task.id)
        except asyncio.CancelledError:
            # pause() sets the state before cancelling the coroutine. Preserve
            # that intent so a pause is not reported as a user cancellation.
            if task.state != "paused" and not getattr(task, "_resume_pending", False):
                task.state = "cancelled"
                task.finished_at = time.time()
                self._publish(task.id, {"type": "status", "state": "cancelled", "task_id": task.id})
            await self._save_agent_checkpoint(task, agent, "paused" if task.state == "paused" else "cancelled")
            self._persist()
        except Exception as exc:
            logger.exception("Background task %s failed", task.id)
            task.state = "failed"
            task.error = str(exc)
            self._publish(task.id, {"type": "error", "content": str(exc), "task_id": task.id})
            await self._save_agent_checkpoint(task, agent, "error")
            self._persist()
        finally:
            if task.state != "paused":
                task.finished_at = task.finished_at or time.time()
            if task.state == "running":
                task.state = "failed"
            if self._history.get(task.id) and task.state in _TERMINAL_STATES:
                self._publish(
                    task.id, {"type": "status", "state": task.state, "task_id": task.id}
                )
            retry_delay = self._retry_delay(task) if task.state == "failed" else None
            if retry_delay is not None:
                task.state = "queued"
                task.finished_at = None
                self._publish(task.id, {
                    "type": "retry", "task_id": task.id,
                    "attempt": task.attempts + 1, "delay": retry_delay,
                })
            self._persist()
            if self._async_tasks.get(task.id) is asyncio.current_task():
                self._async_tasks.pop(task.id, None)
            await self._release_dispatch_slot()
            if retry_delay is not None:
                self._async_tasks[task.id] = asyncio.create_task(
                    self._retry_after(task, retry_delay), name=f"background-task:{task.id}:auto-retry"
                )

    async def _save_agent_checkpoint(self, task: BackgroundTask, agent: Any, label: str) -> str | None:
        """Persist the live agent context at a stream boundary.

        Checkpoint failures are deliberately non-fatal: task execution should
        still complete even when the filesystem is temporarily unavailable.
        """
        if agent is None:
            return None
        try:
            checkpoint_id = await self._get_checkpoint_manager().save(
                agent,
                session_id=task.session_id,
                label=label,
                extra={
                    "background_task_id": task.id,
                    "event_seq": task.event_seq,
                    "task_state": task.state,
                },
            )
            task.checkpoint_id = checkpoint_id
            self._persist()
            self._publish(task.id, {
                "type": "checkpoint",
                "task_id": task.id,
                "checkpoint_id": checkpoint_id,
                "label": label,
            })
            return checkpoint_id
        except Exception:
            logger.exception("Failed to save checkpoint for background task %s", task.id)
            return None

    async def _resume_after_cancel(self, task: BackgroundTask, previous: asyncio.Task) -> None:
        """Wait for a paused run to release its slot before starting again."""
        try:
            await asyncio.gather(previous, return_exceptions=True)
            task._resume_pending = False
            if task.state == "queued":
                task.finished_at = None
                current = asyncio.create_task(self._run(task), name=f"background-task:{task.id}:resume")
                self._async_tasks[task.id] = current
        except asyncio.CancelledError:
            return

    async def _acquire_dispatch_slot(self, task: BackgroundTask) -> bool:
        async with self._dispatch_condition:
            self._waiting[task.id] = task
            self._dispatch_condition.notify_all()
        # Let a burst of submissions register before selecting the first slot,
        # so priority is honored even when the caller does not yield between
        # spawn() calls.  This sleep must happen outside the condition lock.
        await asyncio.sleep(0)
        async with self._dispatch_condition:
            try:
                while True:
                    if task.state in {"cancelled", "paused"}:
                        self._waiting.pop(task.id, None)
                        self._dispatch_condition.notify_all()
                        return False
                    if task.state in _TERMINAL_STATES:
                        self._waiting.pop(task.id, None)
                        self._dispatch_condition.notify_all()
                        return False
                    candidates = [
                        t for t in self._waiting.values()
                        if t.state == "queued" and self._dependencies_ready(t)
                    ]
                    candidates.sort(key=lambda t: (t.priority, -t.created_at), reverse=True)
                    if self._active_count < max(1, self._max_concurrent) and candidates and candidates[0].id == task.id:
                        self._waiting.pop(task.id, None)
                        self._active_count += 1
                        return True
                    await self._dispatch_condition.wait()
            except asyncio.CancelledError:
                self._waiting.pop(task.id, None)
                self._dispatch_condition.notify_all()
                raise

    def _dependencies_ready(self, task: BackgroundTask) -> bool:
        """Return whether dependencies are complete, failing dependents early."""
        if not task.depends_on:
            return True
        dependencies = [self._tasks.get(dep) for dep in task.depends_on]
        failed = next(
            (dep for dep in dependencies if dep is not None and dep.state in {"failed", "cancelled"}),
            None,
        )
        if failed is not None:
            task.state = "failed"
            task.error = f"前置任务未完成: {failed.id} ({failed.state})"
            task.finished_at = time.time()
            self._publish(task.id, {"type": "error", "content": task.error, "task_id": task.id})
            self._publish(task.id, {"type": "status", "state": "failed", "task_id": task.id})
            return False
        return all(dep is not None and dep.state == "succeeded" for dep in dependencies)

    async def _release_dispatch_slot(self) -> None:
        async with self._dispatch_condition:
            self._active_count = max(0, self._active_count - 1)
            self._dispatch_condition.notify_all()

    def _retry_delay(self, task: BackgroundTask) -> float | None:
        if task.attempts > task.max_retries:
            return None
        return min(self._retry_max_delay, self._retry_base_delay * (2 ** max(0, task.attempts - 1)))

    async def _retry_after(self, task: BackgroundTask, delay: float) -> None:
        try:
            await asyncio.sleep(delay)
            if task.state == "queued":
                await self._run(task)
        except asyncio.CancelledError:
            return

    async def _make_agent(self, task: BackgroundTask) -> Any:
        if self._agent_factory is None:
            raise RuntimeError("BackgroundTaskManager has no agent factory configured")
        agent = await self._agent_factory()
        agent.depth = task.depth
        agent.background_task_id = task.id
        # Nested background tasks must write back to and inherit the same
        # conversation session as their parent task.
        agent.session_id = task.session_id
        return agent

    def _effective_prompt(self, task: BackgroundTask) -> str:
        """Add successful dependency outputs to a downstream task's context."""
        if not task.depends_on:
            return task.prompt
        context: list[str] = []
        for dependency_id in task.depends_on:
            dependency = self._tasks.get(dependency_id)
            if dependency is None or dependency.state != "succeeded" or not dependency.result:
                continue
            # Keep prompt growth bounded when a workflow fan-in has many large
            # reports; the full output remains available from the parent task.
            result = dependency.result[-12000:]
            context.append(f"前置任务 {dependency.id}（{dependency.title}）结果：\n{result}")
        if not context:
            return task.prompt
        return f"{task.prompt}\n\n【前置任务结果】\n\n" + "\n\n".join(context)

    async def shutdown(self) -> None:
        """Cancel and await all outstanding background tasks."""
        running = [task for task in self._async_tasks.values() if not task.done()]
        for async_task in running:
            async_task.cancel()
        if running:
            await asyncio.gather(*running, return_exceptions=True)
        self._async_tasks.clear()
        self._subscribers.clear()

    def _write_back(self, task: BackgroundTask, result_text: str) -> None:
        if self._session_manager is None or not result_text:
            return
        if task.id in self._writeback_done:
            return
        try:
            content = f"[后台任务完成] {task.title}\n{result_text}"
            self._session_manager.add_message(task.session_id, "assistant", content)
            self._writeback_done.add(task.id)
        except Exception:
            logger.exception("Failed to write back result of task %s", task.id)


def register_spawn_tool(agent: Any, depth: int) -> None:
    """Register a `spawn_background_task` tool on *agent* at the given depth.

    Refuses to spawn when the child would exceed MAX_SPAWN_DEPTH, so the main
    conversation (depth 0) can spawn depth-1 background sub-agents.
    """
    manager = get_manager()

    async def _handler(title: str, prompt: str, context=None):
        child_depth = depth + 1
        if child_depth > MAX_SPAWN_DEPTH:
            return {
                "success": False,
                "result": None,
                "error": f"已达子代理嵌套深度上限（{MAX_SPAWN_DEPTH} 层），无法继续派生后台任务",
            }
        task = manager.spawn(
            session_id=getattr(agent, "session_id", "default"),
            prompt=prompt,
            title=title or "后台任务",
            depth=child_depth,
            parent_task_id=getattr(agent, "background_task_id", None),
        )
        return {
            "success": True,
            "result": f"后台任务已启动：{task.id}（{task.title}）。主对话可继续，任务完成后结果会写回会话。",
            "error": None,
        }

    from entelechy.tools.registry import ToolSpec

    spec = ToolSpec(
        name="spawn_background_task",
        description=(
            "Spawn a background sub-agent task that runs concurrently with this "
            "conversation. Returns a task id immediately; the result is written "
            "back to the session when finished. Use for long-running independent work."
        ),
        parameters={
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Short title describing the task"},
                "prompt": {"type": "string", "description": "Full task prompt for the background sub-agent"},
            },
            "required": ["title", "prompt"],
        },
        handler=_handler,
        category="subagent",
        source="subagent",
    )
    agent.registry.register_spec(spec)


def get_manager() -> BackgroundTaskManager:
    """Module-level accessor that mirrors the AutomationEngine singleton."""
    return BackgroundTaskManager.get_engine()
