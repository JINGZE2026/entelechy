"""Persistent automation engine for Entelechy.

Runs the agent on a schedule (once / interval / daily / weekly) and keeps a
small run history. Designed to be driven by the FastAPI lifespan (start/stop)
and also reachable from the agent's own ``automation_*`` tools via the
module-level singleton returned by :func:`get_engine`.

Execution model
---------------
Each due automation spawns a short-lived task that builds a fresh agent via the
``agent_factory`` (set by the API server) and runs ``agent.run(prompt)``. The
result (or error) is recorded in ``Automation.runs`` and, if the automation has
``notify`` enabled, handed to the ``on_run`` callback (used to push a
notification). State is persisted to a JSON file so schedules survive restarts.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

logger = logging.getLogger(__name__)

# Schedule kinds supported by the UI + tools.
SCHEDULE_TYPES = ("once", "interval", "daily", "weekly")
WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


@dataclass
class RunRecord:
    run_at: float
    status: str  # "success" | "error"
    output: str
    error: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Automation:
    id: str
    name: str
    prompt: str
    schedule_type: str = "daily"
    # schedule parameters (subset used depending on schedule_type)
    at: Optional[float] = None            # once: epoch seconds
    interval_seconds: Optional[int] = None  # interval
    hour: Optional[int] = None            # daily/weekly
    minute: Optional[int] = None          # daily/weekly
    weekdays: Optional[list[int]] = None  # weekly: 0=Mon .. 6=Sun
    enabled: bool = True
    notify: bool = False
    notify_channel: Optional[str] = None  # gateway channel id ("" = default)
    created_at: float = field(default_factory=time.time)
    next_run: Optional[float] = None
    last_run: Optional[float] = None
    last_status: Optional[str] = None
    runs: list[RunRecord] = field(default_factory=list)
    session_id: Optional[str] = None

    # ----- scheduling math -----
    def compute_next(self, now: Optional[float] = None) -> Optional[float]:
        now = now if now is not None else time.time()
        if self.schedule_type == "once":
            return self.at
        if self.schedule_type == "interval":
            if not self.interval_seconds:
                return None
            base = self.last_run or now
            return base + float(self.interval_seconds)
        if self.schedule_type == "daily":
            return _next_daily(now, self.hour or 9, self.minute or 0)
        if self.schedule_type == "weekly":
            return _next_weekly(
                now, self.weekdays or [0], self.hour or 9, self.minute or 0
            )
        return None

    def to_dict(self) -> dict:
        d = asdict(self)
        d["runs"] = [r.to_dict() for r in self.runs]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Automation":
        runs = [RunRecord(**r) for r in d.get("runs", []) if isinstance(r, dict)]
        known = {f for f in cls.__dataclass_fields__}
        clean = {k: v for k, v in d.items() if k in known}
        auto = cls(**clean)
        auto.runs = runs
        return auto


def _next_daily(now: float, hour: int, minute: int) -> float:
    dt = datetime.fromtimestamp(now).replace(
        hour=hour, minute=minute, second=0, microsecond=0
    )
    if dt.timestamp() <= now:
        dt = dt + timedelta(days=1)
    return dt.timestamp()


def _next_weekly(now: float, weekdays: list[int], hour: int, minute: int) -> float:
    base = datetime.fromtimestamp(now).replace(second=0, microsecond=0)
    for i in range(0, 8):
        cand = base + timedelta(days=i)
        if cand.weekday() in weekdays:
            t = cand.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if t.timestamp() > now:
                return t.timestamp()
    return (base + timedelta(days=7)).timestamp()


# Type aliases for the injectable hooks.
AgentFactory = Callable[[str], Awaitable[Any]]
RunHook = Callable[[Automation, RunRecord], Awaitable[None]]


class AutomationEngine:
    """In-process scheduler + executor for automations."""

    def __init__(self, storage_path: Path):
        self._path = Path(storage_path)
        self._automations: dict[str, Automation] = {}
        self._lock = asyncio.Lock()
        self._running = False
        self._task: Optional[asyncio.Task] = None
        self._in_flight: set[str] = set()
        self._agent_factory: Optional[AgentFactory] = None
        self._on_run: Optional[RunHook] = None
        self._load()

    # ----- dependency injection (set by api_server) -----
    def set_agent_factory(self, f: AgentFactory) -> None:
        self._agent_factory = f

    def set_on_run(self, f: RunHook) -> None:
        self._on_run = f

    # ----- lifecycle -----
    async def ensure_started(self) -> None:
        if self._running:
            return
        self._running = True
        now = time.time()
        for a in self._automations.values():
            if a.enabled and a.next_run is None:
                a.next_run = a.compute_next(now)
        self._save()
        self._task = asyncio.create_task(self._loop())
        logger.info("Automation engine started (%d loaded)", len(self._automations))

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        logger.info("Automation engine stopped")

    async def _loop(self) -> None:
        while self._running:
            try:
                now = time.time()
                due: list[Automation] = []
                async with self._lock:
                    for a in list(self._automations.values()):
                        if (
                            a.enabled
                            and a.id not in self._in_flight
                            and a.next_run
                            and a.next_run <= now + 1.0
                        ):
                            self._in_flight.add(a.id)
                            due.append(a)
                for a in due:
                    asyncio.create_task(self._execute(a))
            except Exception as exc:  # pragma: no cover - defensive
                logger.exception("automation loop error: %s", exc)
            await asyncio.sleep(2)

    # ----- execution -----
    async def _execute(self, a: Automation) -> None:
        record: Optional[RunRecord] = None
        agent: Any = None
        try:
            if self._agent_factory is None:
                raise RuntimeError(
                    "Automation executor is not configured; the prompt was not run"
                )
            agent = await self._agent_factory(a.prompt)
            # Inject a recognizable session marker so the run is traceable.
            result = await agent.run(a.prompt)
            output = getattr(result, "answer", str(result))
            record = RunRecord(run_at=time.time(), status="success", output=output[:4000])
            a.last_status = "success"
        except Exception as exc:
            record = RunRecord(
                run_at=time.time(),
                status="error",
                output="",
                error=f"{type(exc).__name__}: {exc}"[:2000],
            )
            a.last_status = "error"
            logger.exception("automation %s failed: %s", a.id, exc)
        finally:
            if agent is not None:
                close = getattr(agent, "close", None)
                if callable(close):
                    try:
                        maybe_awaitable = close()
                        if asyncio.iscoroutine(maybe_awaitable):
                            await maybe_awaitable
                    except Exception:
                        logger.exception("automation %s agent cleanup failed", a.id)
            a.last_run = record.run_at
            a.runs.insert(0, record)
            a.runs = a.runs[:20]
            if a.schedule_type == "once":
                a.enabled = False
                a.next_run = None
            else:
                a.next_run = a.compute_next(a.last_run or time.time())
            self._in_flight.discard(a.id)
            async with self._lock:
                self._save()
            if self._on_run is not None:
                try:
                    await self._on_run(a, record)
                except Exception:
                    logger.exception("automation on_run callback failed")

    # ----- public API -----
    async def create(
        self,
        name: str,
        prompt: str,
        schedule_type: str = "daily",
        at: Optional[float] = None,
        interval_seconds: Optional[int] = None,
        hour: Optional[int] = None,
        minute: Optional[int] = None,
        weekdays: Optional[list[int]] = None,
        enabled: bool = True,
        notify: bool = False,
        notify_channel: Optional[str] = None,
    ) -> Automation:
        if schedule_type not in SCHEDULE_TYPES:
            raise ValueError(f"unsupported schedule_type: {schedule_type}")
        # Sensible defaults so a bare "daily" still fires.
        if schedule_type in ("daily", "weekly") and hour is None:
            hour = 9
            minute = 0 if minute is None else minute
        if schedule_type == "weekly" and not weekdays:
            weekdays = [0]
        if schedule_type == "once" and at is None:
            at = time.time() + 60
        a = Automation(
            id="auto_" + uuid.uuid4().hex[:12],
            name=name or prompt[:30],
            prompt=prompt,
            schedule_type=schedule_type,
            at=at,
            interval_seconds=interval_seconds,
            hour=hour,
            minute=minute,
            weekdays=weekdays,
            enabled=enabled,
            notify=notify,
            notify_channel=notify_channel,
        )
        a.next_run = a.compute_next()
        async with self._lock:
            self._automations[a.id] = a
            self._save()
        return a

    async def list_all(self) -> list[Automation]:
        return sorted(
            self._automations.values(),
            key=lambda a: (a.next_run or 0),
        )

    async def get(self, auto_id: str) -> Optional[Automation]:
        return self._automations.get(auto_id)

    def is_in_flight(self, auto_id: str) -> bool:
        """Return whether an automation is currently executing."""
        return auto_id in self._in_flight

    async def persist(self) -> None:
        """Persist caller-updated schedule metadata under the engine lock."""
        async with self._lock:
            self._save()

    async def delete(self, auto_id: str) -> bool:
        async with self._lock:
            if auto_id in self._automations:
                del self._automations[auto_id]
                self._save()
                return True
        return False

    async def set_enabled(self, auto_id: str, enabled: bool) -> Optional[Automation]:
        a = self._automations.get(auto_id)
        if not a:
            return None
        a.enabled = enabled
        if enabled and a.next_run is None:
            a.next_run = a.compute_next()
        async with self._lock:
            self._save()
        return a

    async def force_run(self, auto_id: str) -> Optional[Automation]:
        a = self._automations.get(auto_id)
        if not a:
            return None
        if a.id in self._in_flight:
            return a
        self._in_flight.add(a.id)
        try:
            await self._execute(a)
        finally:
            self._in_flight.discard(a.id)
        return a

    # ----- persistence -----
    def _load(self) -> None:
        try:
            if self._path.exists():
                data = json.loads(self._path.read_text(encoding="utf-8"))
                for d in data.get("automations", []):
                    try:
                        a = Automation.from_dict(d)
                        self._automations[a.id] = a
                    except Exception:
                        logger.exception("ignoring bad automation record")
        except Exception:
            logger.exception("failed to load automations")

    def _save(self) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            data = {"automations": [a.to_dict() for a in self._automations.values()]}
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            tmp.replace(self._path)
        except Exception:
            logger.exception("failed to save automations")


_ENGINE: Optional[AutomationEngine] = None


def get_engine() -> AutomationEngine:
    """Return the process-wide automation engine singleton."""
    global _ENGINE
    if _ENGINE is None:
        from entelechy.config import get_data_paths

        path = get_data_paths().automations_file
        path.parent.mkdir(parents=True, exist_ok=True)
        _ENGINE = AutomationEngine(path)
    return _ENGINE
