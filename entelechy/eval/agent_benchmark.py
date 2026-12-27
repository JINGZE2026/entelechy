"""Deterministic, task-level evaluation harness for Entelechy agents.

Unlike microbenchmarks, this module measures whether an Agent completed the
requested work: output assertions, tool selection, iteration budget, timeout,
and repeatability. Cases are JSONL so they can be versioned with a project and
run in CI without embedding executable Python in the dataset.
"""
from __future__ import annotations

import asyncio
import json
import re
import statistics
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable, Union


@dataclass
class BenchmarkCase:
    id: str
    prompt: str
    category: str = "general"
    mode: str = "agent"  # agent | chat
    required_substrings: list[str] = field(default_factory=list)
    forbidden_substrings: list[str] = field(default_factory=list)
    answer_regex: str | None = None
    required_tools: list[str] = field(default_factory=list)
    forbidden_tools: list[str] = field(default_factory=list)
    max_iterations: int | None = None
    timeout_seconds: float = 180.0
    metadata: dict[str, Any] = field(default_factory=dict)

    def validate(self) -> None:
        if not self.id.strip():
            raise ValueError("benchmark case id cannot be empty")
        if not self.prompt.strip():
            raise ValueError(f"benchmark case {self.id!r} has an empty prompt")
        if self.mode not in {"agent", "chat"}:
            raise ValueError(f"benchmark case {self.id!r} has invalid mode {self.mode!r}")
        if self.timeout_seconds <= 0:
            raise ValueError(f"benchmark case {self.id!r} timeout must be positive")
        if self.answer_regex:
            re.compile(self.answer_regex)


@dataclass
class CaseResult:
    case_id: str
    category: str
    passed: bool
    score: float
    answer: str = ""
    tools_used: list[str] = field(default_factory=list)
    iterations: int = 0
    duration_seconds: float = 0.0
    checks: dict[str, bool] = field(default_factory=dict)
    issues: list[str] = field(default_factory=list)
    error: str | None = None
    trial: int = 1


@dataclass
class BenchmarkReport:
    started_at: float
    duration_seconds: float
    results: list[CaseResult]

    @property
    def pass_rate(self) -> float:
        return sum(result.passed for result in self.results) / len(self.results) if self.results else 0.0

    @property
    def mean_score(self) -> float:
        return statistics.fmean(result.score for result in self.results) if self.results else 0.0

    def summary(self) -> dict[str, Any]:
        durations = sorted(result.duration_seconds for result in self.results)
        by_category: dict[str, dict[str, Any]] = {}
        for result in self.results:
            bucket = by_category.setdefault(result.category, {"total": 0, "passed": 0, "score_sum": 0.0})
            bucket["total"] += 1
            bucket["passed"] += int(result.passed)
            bucket["score_sum"] += result.score
        for bucket in by_category.values():
            bucket["pass_rate"] = bucket["passed"] / bucket["total"]
            bucket["mean_score"] = bucket.pop("score_sum") / bucket["total"]
        return {
            "total": len(self.results),
            "passed": sum(result.passed for result in self.results),
            "pass_rate": self.pass_rate,
            "mean_score": self.mean_score,
            "duration_seconds": self.duration_seconds,
            "latency_p50": statistics.median(durations) if durations else 0.0,
            "latency_p95": _percentile(durations, 0.95),
            "by_category": by_category,
        }

    def to_dict(self, *, include_answers: bool = True) -> dict[str, Any]:
        results = []
        for result in self.results:
            item = asdict(result)
            if not include_answers:
                item.pop("answer", None)
            results.append(item)
        return {"summary": self.summary(), "started_at": self.started_at, "results": results}

    def write_json(self, path: str | Path, *, include_answers: bool = True) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(self.to_dict(include_answers=include_answers), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return target


def _percentile(values: list[float], quantile: float) -> float:
    if not values:
        return 0.0
    index = max(0, min(len(values) - 1, int(round((len(values) - 1) * quantile))))
    return values[index]


def load_cases(path: str | Path) -> list[BenchmarkCase]:
    """Load and validate benchmark cases from JSON or JSONL."""
    source = Path(path)
    text = source.read_text(encoding="utf-8")
    if source.suffix.lower() == ".jsonl":
        rows = [json.loads(line) for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    else:
        payload = json.loads(text)
        rows = payload.get("cases", []) if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        raise ValueError("benchmark dataset must be a JSON array or JSONL records")
    cases = [BenchmarkCase(**row) for row in rows]
    seen: set[str] = set()
    for case in cases:
        case.validate()
        if case.id in seen:
            raise ValueError(f"duplicate benchmark case id: {case.id}")
        seen.add(case.id)
    return cases


AgentFactory = Callable[[], Union[Any, Awaitable[Any]]]


class MockEvalAgent:
    """Deterministic offline stub used by CI smoke evals (no network)."""

    async def run(self, _prompt: str):
        from types import SimpleNamespace

        return SimpleNamespace(
            answer="我是 Entelechy，由内部研发的自进化智能体框架驱动。",
            tool_calls=[], iterations=1,
        )

    async def close(self) -> None:
        return None


class AgentBenchmark:
    """Run fresh, isolated Agent instances against a versioned case suite."""

    def __init__(self, agent_factory: AgentFactory, *, max_concurrent: int = 1) -> None:
        self.agent_factory = agent_factory
        self.max_concurrent = max(1, max_concurrent)

    async def run(self, cases: Iterable[BenchmarkCase], *, repeat: int = 1) -> BenchmarkReport:
        case_list = list(cases)
        for case in case_list:
            case.validate()
        if repeat < 1:
            raise ValueError("repeat must be at least 1")
        semaphore = asyncio.Semaphore(self.max_concurrent)
        started = time.time()

        async def bounded(case: BenchmarkCase, trial: int) -> CaseResult:
            async with semaphore:
                return await self._run_case(case, trial)

        results = await asyncio.gather(
            *(bounded(case, trial) for trial in range(1, repeat + 1) for case in case_list)
        )
        return BenchmarkReport(started, round(time.time() - started, 4), list(results))

    async def _run_case(self, case: BenchmarkCase, trial: int) -> CaseResult:
        started = time.time()
        agent: Any = None
        try:
            agent = self.agent_factory()
            if hasattr(agent, "__await__"):
                agent = await agent
            if case.mode == "chat":
                answer = await asyncio.wait_for(self._collect_chat(agent, case.prompt), case.timeout_seconds)
                raw_result: Any = answer
            else:
                runner = agent.run_with_tools if getattr(agent, "use_native_tools", False) else agent.run
                raw_result = await asyncio.wait_for(runner(case.prompt), case.timeout_seconds)
            return self._score(case, raw_result, started, trial)
        except asyncio.TimeoutError:
            return CaseResult(
                case.id, case.category, False, 0.0,
                duration_seconds=round(time.time() - started, 4),
                issues=[f"timed out after {case.timeout_seconds:.1f}s"],
                error="timeout", trial=trial,
            )
        except Exception as exc:
            return CaseResult(
                case.id, case.category, False, 0.0,
                duration_seconds=round(time.time() - started, 4),
                issues=[f"{type(exc).__name__}: {exc}"],
                error=f"{type(exc).__name__}: {exc}", trial=trial,
            )
        finally:
            if agent is not None:
                close = getattr(agent, "close", None)
                if close:
                    value = close()
                    if hasattr(value, "__await__"):
                        await value

    @staticmethod
    async def _collect_chat(agent: Any, prompt: str) -> str:
        if hasattr(agent, "chat_stream"):
            chunks = []
            async for chunk in agent.chat_stream(prompt):
                chunks.append(str(chunk))
            return "".join(chunks)
        result = await agent.run(prompt)
        return str(getattr(result, "answer", result))

    @staticmethod
    def _score(case: BenchmarkCase, raw_result: Any, started: float, trial: int) -> CaseResult:
        answer = str(getattr(raw_result, "answer", raw_result))
        raw_tools = list(getattr(raw_result, "tool_calls", []) or [])
        tools = [str(item.get("tool", "")) if isinstance(item, dict) else str(item) for item in raw_tools]
        iterations = int(getattr(raw_result, "iterations", 0) or 0)
        checks: dict[str, bool] = {"completed": True}
        issues: list[str] = []

        for text in case.required_substrings:
            ok = text.casefold() in answer.casefold()
            checks[f"contains:{text}"] = ok
            if not ok:
                issues.append(f"answer missing required text: {text}")
        for text in case.forbidden_substrings:
            ok = text.casefold() not in answer.casefold()
            checks[f"forbids:{text}"] = ok
            if not ok:
                issues.append(f"answer contains forbidden text: {text}")
        if case.answer_regex:
            ok = bool(re.search(case.answer_regex, answer, re.IGNORECASE | re.DOTALL))
            checks["answer_regex"] = ok
            if not ok:
                issues.append(f"answer did not match regex: {case.answer_regex}")
        for tool in case.required_tools:
            ok = tool in tools
            checks[f"uses_tool:{tool}"] = ok
            if not ok:
                issues.append(f"required tool not used: {tool}")
        for tool in case.forbidden_tools:
            ok = tool not in tools
            checks[f"forbids_tool:{tool}"] = ok
            if not ok:
                issues.append(f"forbidden tool used: {tool}")
        if case.max_iterations is not None:
            ok = iterations <= case.max_iterations
            checks["iteration_budget"] = ok
            if not ok:
                issues.append(f"iteration budget exceeded: {iterations} > {case.max_iterations}")

        score = sum(checks.values()) / len(checks)
        return CaseResult(
            case.id, case.category, all(checks.values()), round(score, 4),
            answer=answer, tools_used=tools, iterations=iterations,
            duration_seconds=round(time.time() - started, 4), checks=checks,
            issues=issues, trial=trial,
        )
