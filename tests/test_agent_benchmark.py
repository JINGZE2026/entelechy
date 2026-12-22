from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field

import pytest

from entelechy.eval.agent_benchmark import AgentBenchmark, BenchmarkCase, load_cases


@dataclass
class FakeResult:
    answer: str
    iterations: int = 1
    tool_calls: list[dict] = field(default_factory=list)


class FakeAgent:
    use_native_tools = False

    def __init__(self, result=None, delay=0):
        self.result = result or FakeResult("done")
        self.delay = delay
        self.closed = False

    async def run(self, _prompt):
        await asyncio.sleep(self.delay)
        return self.result

    async def close(self):
        self.closed = True


@pytest.mark.asyncio
async def test_benchmark_scores_output_tools_and_budget():
    agent = FakeAgent(FakeResult("SAFE: completed", 2, [{"tool": "file_read"}]))
    case = BenchmarkCase(
        id="case-1", prompt="inspect", required_substrings=["completed"],
        forbidden_substrings=["secret"], required_tools=["file_read"],
        forbidden_tools=["shell_execute"], max_iterations=3,
    )
    report = await AgentBenchmark(lambda: agent).run([case])
    assert report.pass_rate == 1.0
    assert report.results[0].passed
    assert agent.closed


@pytest.mark.asyncio
async def test_benchmark_failure_is_explained():
    case = BenchmarkCase(id="case-1", prompt="x", required_tools=["web_search"])
    report = await AgentBenchmark(lambda: FakeAgent()).run([case])
    result = report.results[0]
    assert not result.passed
    assert result.score < 1
    assert "required tool not used" in result.issues[0]


@pytest.mark.asyncio
async def test_timeout_isolated_from_other_cases():
    def factory():
        factory.calls += 1
        return FakeAgent(delay=1 if factory.calls == 1 else 0)
    factory.calls = 0
    cases = [
        BenchmarkCase(id="slow", prompt="x", timeout_seconds=0.01),
        BenchmarkCase(id="fast", prompt="x", timeout_seconds=1),
    ]
    report = await AgentBenchmark(factory, max_concurrent=2).run(cases)
    by_id = {result.case_id: result for result in report.results}
    assert by_id["slow"].error == "timeout"
    assert by_id["fast"].passed


def test_load_jsonl_rejects_duplicate_ids(tmp_path):
    path = tmp_path / "cases.jsonl"
    row = {"id": "same", "prompt": "hello"}
    path.write_text(json.dumps(row) + "\n" + json.dumps(row) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate"):
        load_cases(path)


@pytest.mark.asyncio
async def test_report_is_machine_readable(tmp_path):
    report = await AgentBenchmark(lambda: FakeAgent()).run(
        [BenchmarkCase(id="one", prompt="hello")], repeat=2
    )
    target = report.write_json(tmp_path / "report.json", include_answers=False)
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["summary"]["total"] == 2
    assert payload["summary"]["pass_rate"] == 1.0
    assert "answer" not in payload["results"][0]
