"""Phase3: Enhanced Scheduler - Cron-like task scheduling with persistence."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Coroutine

logger = logging.getLogger(__name__)


class ScheduleStatus(str, Enum):
    ACTIVE = "active"
    PAUSED = "paused"
    EXPIRED = "expired"
    ONE_SHOT_DONE = "one_shot_done"


class TriggerType(str, Enum):
    CRON = "cron"           # cron expression
    INTERVAL = "interval"   # every N seconds
    ONCE = "once"           # one-shot at specific time
    EVENT = "event"         # triggered by event name


# ── Data classes ──────────────────────────────────────────────

@dataclass
class CronExpr:
    """Simplified cron expression parser (minute hour day month weekday)."""
    minute: str = "*"
    hour: str = "*"
    day: str = "*"
    month: str = "*"
    weekday: str = "*"  # 0=Sunday, 6=Saturday

    def matches(self, t: float | None = None) -> bool:
        """Check if the given timestamp matches this cron expression."""
        import datetime
        now = datetime.datetime.fromtimestamp(t or time.time())
        return (
            self._matches_field(self.minute, now.minute, 0, 59) and
            self._matches_field(self.hour, now.hour, 0, 23) and
            self._matches_field(self.day, now.day, 1, 31) and
            self._matches_field(self.month, now.month, 1, 12) and
            self._matches_field(self.weekday, now.weekday() + 1 if now.weekday() != 6 else 0, 0, 6)
        )

    @staticmethod
    def _matches_field(expr: str, value: int, lo: int, hi: int) -> bool:
        if expr == "*":
            return True
        for part in expr.split(","):
            if "/" in part:
                base, step = part.split("/")
                start = lo if base == "*" else int(base)
                step = int(step)
                if (value - start) % step == 0 and value >= start:
                    return True
            elif "-" in part:
                a, b = part.split("-")
                if int(a) <= value <= int(b):
                    return True
            else:
                if value == int(part):
                    return True
        return False

    @classmethod
    def from_string(cls, expr: str) -> CronExpr:
        """Parse 'min hour day month weekday' format."""
        parts = expr.strip().split()
        if len(parts) != 5:
            raise ValueError(f"Expected 5 cron fields, got {len(parts)}: {expr}")
        return cls(minute=parts[0], hour=parts[1], day=parts[2],
                   month=parts[3], weekday=parts[4])


@dataclass
class ScheduledJob:
    job_id: str
    name: str
    handler: Callable[..., Coroutine] | None = None
    handler_name: str = ""
    trigger_type: TriggerType = TriggerType.CRON
    cron: CronExpr | None = None
    interval_s: float = 0.0
    run_at: float | None = None           # timestamp for one-shot
    event_name: str | None = None          # for event trigger
    params: dict = field(default_factory=dict)
    max_runs: int = 0                      # 0 = unlimited
    timeout_s: float = 300.0
    retry_count: int = 0
    max_retries: int = 2
    status: ScheduleStatus = ScheduleStatus.ACTIVE
    runs_executed: int = 0
    last_run_at: float = 0.0
    last_error: str | None = None
    created_at: float = field(default_factory=time.time)
    expires_at: float | None = None
    tags: list[str] = field(default_factory=list)

    def __post_init__(self):
        if self.handler and not self.handler_name:
            self.handler_name = getattr(self.handler, "__name__", "anonymous")


@dataclass
class JobExecution:
    job_id: str
    run_id: str
    started_at: float
    completed_at: float = 0.0
    status: str = "running"
    output: Any = None
    error: str | None = None
    duration_s: float = 0.0


# ── Scheduler V2 ──────────────────────────────────────────────

class SchedulerV2:
    """Enhanced cron-like scheduler with persistence and event triggers.

    Features:
    - Cron expressions, intervals, one-shot, event triggers
    - Async execution with per-job timeout and retry
    - Persistence to JSON (schedule + state, not handlers)
    - Pause/resume per job or globally
    - Execution history
    - Tags for grouping
    """

    def __init__(self, persist_path: str | None = None, check_interval: float = 60.0):
        self._jobs: dict[str, ScheduledJob] = {}
        self._history: list[JobExecution] = []
        self._event_waiters: dict[str, list[asyncio.Event]] = {}
        self._persist_path = persist_path
        self._check_interval = check_interval
        self._running = False
        self._loop_task: asyncio.Task | None = None
        self._max_history = 1000

        if persist_path and os.path.exists(persist_path):
            self._load(persist_path)

    # ── Job management ────────────────────────────────────────

    def add_cron(self, name: str, cron_expr: str,
                 handler: Callable | None = None, **kwargs) -> str:
        job_id = f"job_{uuid.uuid4().hex[:8]}"
        job = ScheduledJob(
            job_id=job_id, name=name, handler=handler,
            trigger_type=TriggerType.CRON,
            cron=CronExpr.from_string(cron_expr),
            **kwargs,
        )
        self._jobs[job_id] = job
        logger.info("Cron job added: %s (%s) [%s]", name, job_id, cron_expr)
        return job_id

    def add_interval(self, name: str, interval_s: float,
                     handler: Callable | None = None, **kwargs) -> str:
        job_id = f"job_{uuid.uuid4().hex[:8]}"
        job = ScheduledJob(
            job_id=job_id, name=name, handler=handler,
            trigger_type=TriggerType.INTERVAL, interval_s=interval_s,
            **kwargs,
        )
        self._jobs[job_id] = job
        logger.info("Interval job added: %s (%s) [every %.0fs]", name, job_id, interval_s)
        return job_id

    def add_once(self, name: str, run_at: float,
                 handler: Callable | None = None, **kwargs) -> str:
        job_id = f"job_{uuid.uuid4().hex[:8]}"
        job = ScheduledJob(
            job_id=job_id, name=name, handler=handler,
            trigger_type=TriggerType.ONCE, run_at=run_at,
            **kwargs,
        )
        self._jobs[job_id] = job
        logger.info("One-shot job added: %s (%s) [at %.0f]", name, job_id, run_at)
        return job_id

    def add_event(self, name: str, event_name: str,
                  handler: Callable | None = None, **kwargs) -> str:
        job_id = f"job_{uuid.uuid4().hex[:8]}"
        job = ScheduledJob(
            job_id=job_id, name=name, handler=handler,
            trigger_type=TriggerType.EVENT, event_name=event_name,
            **kwargs,
        )
        self._jobs[job_id] = job
        logger.info("Event job added: %s (%s) [on %s]", name, job_id, event_name)
        return job_id

    def remove(self, job_id: str) -> bool:
        if job_id in self._jobs:
            del self._jobs[job_id]
            logger.info("Job removed: %s", job_id)
            return True
        return False

    def pause_job(self, job_id: str) -> None:
        if job_id in self._jobs:
            self._jobs[job_id].status = ScheduleStatus.PAUSED

    def resume_job(self, job_id: str) -> None:
        if job_id in self._jobs:
            self._jobs[job_id].status = ScheduleStatus.ACTIVE

    # ── Event triggers ────────────────────────────────────────

    async def fire_event(self, event_name: str, data: dict | None = None) -> int:
        """Fire an event, triggering all matching jobs. Returns count triggered."""
        count = 0
        for job in self._jobs.values():
            if (job.trigger_type == TriggerType.EVENT and
                    job.event_name == event_name and
                    job.status == ScheduleStatus.ACTIVE):
                await self._execute_job(job, event_data=data)
                count += 1
        # Wake event waiters
        for evt in self._event_waiters.pop(event_name, []):
            evt.set()
        return count

    # ── Scheduler loop ────────────────────────────────────────

    async def start(self) -> None:
        """Start the scheduler loop."""
        if self._running:
            return
        self._running = True
        self._loop_task = asyncio.create_task(self._loop())
        logger.info("SchedulerV2 started (check every %.0fs)", self._check_interval)

    async def stop(self) -> None:
        """Stop the scheduler loop."""
        self._running = False
        if self._loop_task:
            self._loop_task.cancel()
            try:
                await self._loop_task
            except asyncio.CancelledError:
                pass
        if self._persist_path:
            self._save(self._persist_path)
        logger.info("SchedulerV2 stopped")

    async def _loop(self) -> None:
        while self._running:
            now = time.time()
            for job in list(self._jobs.values()):
                if job.status != ScheduleStatus.ACTIVE:
                    continue
                if job.max_runs > 0 and job.runs_executed >= job.max_runs:
                    continue
                if job.expires_at and now > job.expires_at:
                    job.status = ScheduleStatus.EXPIRED
                    continue

                should_run = False
                if job.trigger_type == TriggerType.CRON and job.cron:
                    should_run = job.cron.matches(now)
                elif job.trigger_type == TriggerType.INTERVAL:
                    if job.last_run_at == 0:
                        should_run = True
                    elif now - job.last_run_at >= job.interval_s:
                        should_run = True
                elif job.trigger_type == TriggerType.ONCE:
                    if job.run_at and now >= job.run_at and job.runs_executed == 0:
                        should_run = True

                if should_run:
                    asyncio.create_task(self._execute_job(job))

            await asyncio.sleep(self._check_interval)

    async def _execute_job(self, job: ScheduledJob, event_data: dict | None = None) -> None:
        run_id = f"run_{uuid.uuid4().hex[:8]}"
        execution = JobExecution(job_id=job.job_id, run_id=run_id, started_at=time.time())

        for attempt in range(1 + job.max_retries):
            try:
                if job.handler is None:
                    raise ValueError(f"No handler for job {job.job_id}")

                kwargs = {**job.params}
                if event_data:
                    kwargs["event_data"] = event_data

                output = await asyncio.wait_for(
                    job.handler(**kwargs), timeout=job.timeout_s
                )
                execution.status = "success"
                execution.output = output
                break

            except asyncio.TimeoutError:
                execution.error = f"Timeout after {job.timeout_s}s"
            except Exception as exc:
                execution.error = str(exc)

            logger.warning("Job %s attempt %d failed: %s", job.job_id, attempt + 1, execution.error)

        execution.completed_at = time.time()
        execution.duration_s = execution.completed_at - execution.started_at

        job.runs_executed += 1
        job.last_run_at = execution.completed_at
        if execution.status != "success":
            job.last_error = execution.error

        if job.trigger_type == TriggerType.ONCE and job.runs_executed >= 1:
            job.status = ScheduleStatus.ONE_SHOT_DONE

        # Record history
        self._history.append(execution)
        if len(self._history) > self._max_history:
            self._history = self._history[-self._max_history:]

    # ── Query ─────────────────────────────────────────────────

    @property
    def jobs(self) -> dict[str, ScheduledJob]:
        return dict(self._jobs)

    def get_job(self, job_id: str) -> ScheduledJob | None:
        return self._jobs.get(job_id)

    def get_history(self, job_id: str | None = None, limit: int = 50) -> list[JobExecution]:
        hist = self._history
        if job_id:
            hist = [h for h in hist if h.job_id == job_id]
        return hist[-limit:]

    def get_status(self) -> dict:
        return {
            "running": self._running,
            "total_jobs": len(self._jobs),
            "active": sum(1 for j in self._jobs.values() if j.status == ScheduleStatus.ACTIVE),
            "paused": sum(1 for j in self._jobs.values() if j.status == ScheduleStatus.PAUSED),
            "total_runs": len(self._history),
        }

    def by_tag(self, tag: str) -> list[ScheduledJob]:
        return [j for j in self._jobs.values() if tag in j.tags]

    # ── Persistence ───────────────────────────────────────────

    def _save(self, path: str) -> None:
        data = {
            "jobs": {
                jid: {
                    "job_id": j.job_id, "name": j.name, "handler_name": j.handler_name,
                    "trigger_type": j.trigger_type.value,
                    "cron": {"minute": j.cron.minute, "hour": j.cron.hour, "day": j.cron.day,
                             "month": j.cron.month, "weekday": j.cron.weekday} if j.cron else None,
                    "interval_s": j.interval_s, "run_at": j.run_at,
                    "event_name": j.event_name, "params": j.params,
                    "max_runs": j.max_runs, "status": j.status.value,
                    "runs_executed": j.runs_executed, "last_run_at": j.last_run_at,
                    "tags": j.tags, "created_at": j.created_at, "expires_at": j.expires_at,
                }
                for jid, j in self._jobs.items()
            }
        }
        try:
            Path(path).write_text(json.dumps(data, indent=2), encoding="utf-8")
        except Exception as exc:
            logger.warning("Scheduler persist failed: %s", exc)

    def _load(self, path: str) -> None:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("Scheduler load failed: %s", exc)
            return

        for jid, jd in data.get("jobs", {}).items():
            cron = None
            if jd.get("cron"):
                cron = CronExpr(**jd["cron"])
            job = ScheduledJob(
                job_id=jd["job_id"], name=jd["name"],
                trigger_type=TriggerType(jd["trigger_type"]),
                cron=cron, interval_s=jd.get("interval_s", 0),
                run_at=jd.get("run_at"), event_name=jd.get("event_name"),
                params=jd.get("params", {}), max_runs=jd.get("max_runs", 0),
                status=ScheduleStatus(jd.get("status", "active")),
                runs_executed=jd.get("runs_executed", 0),
                last_run_at=jd.get("last_run_at", 0),
                tags=jd.get("tags", []),
                created_at=jd.get("created_at", time.time()),
                expires_at=jd.get("expires_at"),
            )
            self._jobs[jid] = job
