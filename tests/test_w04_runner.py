"""W04 canonical Runner contract tests (fake gateway/executor, no network)."""
from __future__ import annotations

import json
import time

import pytest

from entelechy.core.executor import ExecutionResult
from entelechy.core.model_gateway import AdapterModelGateway, ModelResponse
from entelechy.core.run_store import RunStore
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
from entelechy.models.llm_adapter import LLMResponse, ToolCall


class FakeGateway:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0
        self.messages_seen = []

    async def complete(self, messages, tools=None):
        self.messages_seen.append(list(messages))
        response = self.responses[self.calls]
        self.calls += 1
        if callable(response):
            return await response(messages, tools)
        if isinstance(response, Exception):
            raise response
        return response


class FakeExecutor:
    def __init__(self):
        self.calls = []

    async def execute_tool(self, tool_name, arguments, context=None):
        self.calls.append((tool_name, arguments, context))
        return ExecutionResult(True, {"tool": tool_name, "args": arguments}, tool_name, None)


def _tool_calls(count):
    return [ToolCall(id=f"c{i}", name="demo", arguments=json.dumps({"i": i})) for i in range(count)]


def _runner(tmp_path, gateway, executor=None, policy=None, **kwargs):
    store = RunStore(tmp_path / "entelechy.db")
    return NativeAgentRunner(
        store=store,
        gateway=gateway,
        executor=executor or FakeExecutor(),
        policy=policy or AgentRuntimePolicy(max_tool_calls=50),
        **kwargs,
    )


class TestRunnerCoreLoop:
    @pytest.mark.asyncio
    async def test_six_tool_calls_execute_and_finalize(self, tmp_path):
        gateway = FakeGateway([
            ModelResponse(content="calling", tool_calls=_tool_calls(6)),
            ModelResponse(content="done"),
        ])
        executor = FakeExecutor()
        runner = _runner(tmp_path, gateway, executor, AgentRuntimePolicy(max_tool_calls=10))
        result = await runner.run("six tools", session_id="s1")

        assert result.status == "succeeded"
        assert result.answer == "done"
        assert gateway.calls == 2
        assert len(executor.calls) == 6
        assert len(result.tool_calls) == 6
        assert all(t["status"] == "succeeded" for t in result.tool_calls)

        store = runner.store
        run = store.get_run(result.run_id)
        assert run["status"] == "succeeded"
        transcript = store.get_transcript(result.run_id)
        assistant_tool_msgs = [m for m in transcript if m["role"] == "assistant" and m.get("tool_calls")]
        tool_msgs = [m for m in transcript if m["role"] == "tool"]
        assert len(assistant_tool_msgs) == 1
        assert len(assistant_tool_msgs[0]["tool_calls"]) == 6
        assert len(tool_msgs) == 6
        assert {m["tool_call_id"] for m in tool_msgs} == {f"c{i}" for i in range(6)}
        events = [e["type"] for e in store.get_events(result.run_id)]
        assert "model.response" in events
        assert "tool.proposed" in events
        assert "tool.executing" in events
        assert events.count("tool.succeeded") == 6
        assert events[-1] == "run.succeeded" or (
            events[-1] == "run.learning" and events[-2] == "run.succeeded"
        )
        # The second model call must see the tool results in its message context.
        second_messages = gateway.messages_seen[1]
        assert any(m.role == "tool" for m in second_messages)

    @pytest.mark.asyncio
    async def test_prior_messages_are_prepended_before_current_run_transcript(self, tmp_path):
        gateway = FakeGateway([ModelResponse(content="continued")])
        runner = _runner(
            tmp_path,
            gateway,
            context={
                "prior_messages": [
                    {"role": "user", "content": "earlier question"},
                    {"role": "assistant", "content": "earlier answer"},
                    {"role": "system", "content": "ignored"},
                ]
            },
        )
        result = await runner.run("new question", session_id="s1")
        assert result.status == "succeeded"
        seen = gateway.messages_seen[0]
        assert [m.role for m in seen] == ["system", "user", "assistant", "user"]
        assert seen[1].content == "earlier question"
        assert seen[2].content == "earlier answer"
        assert seen[3].content == "new question"

    @pytest.mark.asyncio
    async def test_budget_exceeded_is_explicit_and_does_not_call_tools(self, tmp_path):
        gateway = FakeGateway([ModelResponse(content="calling", tool_calls=_tool_calls(3))])
        executor = FakeExecutor()
        runner = _runner(tmp_path, gateway, executor, AgentRuntimePolicy(max_tool_calls=2))
        result = await runner.run("too many", session_id="s1")

        assert result.status == "budget_exceeded"
        assert "budget_exceeded" in (result.error or "")
        assert gateway.calls == 1
        assert executor.calls == []
        assert result.tool_calls == []
        assert runner.store.get_run(result.run_id)["status"] == "budget_exceeded"

    @pytest.mark.asyncio
    async def test_max_iterations_explicit(self, tmp_path):
        gateway = FakeGateway([
            ModelResponse(content="", tool_calls=_tool_calls(1)),
            ModelResponse(content="should not be called"),
        ])
        executor = FakeExecutor()
        runner = _runner(
            tmp_path, gateway, executor, AgentRuntimePolicy(max_iterations=1, max_tool_calls=10)
        )
        result = await runner.run("iterate", session_id="s1")
        assert result.status == "budget_exceeded"
        assert "max_iterations" in (result.error or "")
        assert gateway.calls == 1
        assert len(executor.calls) == 1

    @pytest.mark.asyncio
    async def test_batch_restart_resumes_without_replaying_completed_tool(self, tmp_path):
        gateway = FakeGateway([
            ModelResponse(content="calling", tool_calls=_tool_calls(3)),
            ModelResponse(content="finished after resume"),
        ])
        executor = FakeExecutor()
        events = []

        def on_event(ev):
            events.append(ev)
            if ev["type"] == "tool.completed" and len([e for e in events if e["type"] == "tool.completed"]) == 1:
                raise KeyboardInterrupt("simulated crash between tools")

        runner = _runner(tmp_path, gateway, executor, AgentRuntimePolicy(max_tool_calls=10), on_event=on_event)
        with pytest.raises(KeyboardInterrupt):
            await runner.run("crash batch", session_id="s1")

        runs = runner.store.list_runs(session_id="s1")
        assert len(runs) == 1
        run_id = runs[0]["run_id"]
        invocations = runner.store.list_tool_invocations(run_id)
        assert [i["status"] for i in invocations] == ["succeeded", "proposed", "proposed"]
        assert len(executor.calls) == 1

        # Simulate process restart: expire the old lease, then resume.
        with runner.store._connect() as conn:
            conn.execute("UPDATE agent_runs SET lease_expires_at = ? WHERE run_id = ?", (time.time() - 5, run_id))

        resumed_executor = FakeExecutor()
        resumed = _runner(
            tmp_path, gateway, resumed_executor,
            AgentRuntimePolicy(max_tool_calls=10), worker_id="worker-2",
        )
        result = await resumed.run("", session_id="s1", run_id=run_id)

        assert result.status == "succeeded"
        assert result.answer == "finished after resume"
        assert gateway.calls == 2
        # First tool was not replayed; only the remaining two were executed.
        assert [c[1]["i"] for c in resumed_executor.calls] == [1, 2]
        final_invocations = resumed.store.list_tool_invocations(run_id)
        assert [i["status"] for i in final_invocations] == ["succeeded", "succeeded", "succeeded"]
        tool_msgs = [m for m in resumed.store.get_transcript(run_id) if m["role"] == "tool"]
        assert len(tool_msgs) == 3
        assert len({m["tool_call_id"] for m in tool_msgs}) == 3

    @pytest.mark.asyncio
    async def test_cancel_during_model_call_stops_before_tools(self, tmp_path):
        store = RunStore(tmp_path / "entelechy.db")

        async def cancel_and_return(messages, tools):
            store.cancel_run("run_cancel", reason="test_cancel")
            return ModelResponse(content="calling", tool_calls=_tool_calls(1))

        gateway = FakeGateway([cancel_and_return])
        executor = FakeExecutor()
        runner = NativeAgentRunner(
            store=store, gateway=gateway, executor=executor,
            policy=AgentRuntimePolicy(max_tool_calls=10),
        )
        result = await runner.run("cancel me", session_id="s1", run_id="run_cancel")

        assert result.status == "cancelled"
        assert executor.calls == []
        assert gateway.calls == 1
        events = [e["type"] for e in store.get_events("run_cancel")]
        assert "run.cancel_requested" in events
        assert "run.cancelled" in events

    @pytest.mark.asyncio
    async def test_model_error_marks_run_failed(self, tmp_path):
        gateway = FakeGateway([RuntimeError("provider down")])
        executor = FakeExecutor()
        runner = _runner(tmp_path, gateway, executor)
        result = await runner.run("fail", session_id="s1")
        assert result.status == "failed"
        assert "model error" in (result.error or "")
        assert executor.calls == []


class TestModelGatewayAdapter:
    @pytest.mark.asyncio
    async def test_wraps_llm_adapter_and_records_usage(self):
        class _Adapter:
            async def chat(self, messages, **kwargs):
                return LLMResponse(
                    content="ok",
                    usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                    model="fake-model",
                    tool_calls=[ToolCall(id="x", name="demo", arguments='{"a": 1}')],
                )

        gw = AdapterModelGateway(_Adapter())
        response = await gw.complete([], tools=[])
        assert response.content == "ok"
        assert response.tool_calls[0].name == "demo"
        assert gw.attempts == 1
        assert gw.usage_totals["total_tokens"] == 15

    def test_agent_policy_from_config(self):
        from entelechy.config import AgentConfig

        policy = AgentRuntimePolicy.from_config(AgentConfig())
        assert policy.max_tool_calls >= 50
        assert policy.tool_profile == "core"
