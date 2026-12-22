"""W06 RunEvent v1, replay stream and legacy SSE adapter tests."""
from __future__ import annotations

import json

import pytest

from entelechy.core.executor import ExecutionResult
from entelechy.core.model_gateway import ModelResponse
from entelechy.core.run_events import (
    LegacyEventAdapter,
    format_sse,
    resolve_after_seq,
    serialize_event,
    stream_legacy_events,
    stream_run_events,
)
from entelechy.core.run_store import RunStore
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
from entelechy.models.llm_adapter import ToolCall


class _Gateway:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    async def complete(self, messages, tools=None):
        resp = self.responses[self.calls]
        self.calls += 1
        return resp


class _Executor:
    def __init__(self, output="ok"):
        self.output = output
        self.calls = 0

    async def execute_tool(self, tool_name, arguments, context=None):
        self.calls += 1
        return ExecutionResult(True, self.output, tool_name, None)


def _succeeded_run(tmp_path, output="ok", answer="final answer"):
    store = RunStore(tmp_path / "entelechy.db")
    gateway = _Gateway([
        ModelResponse(content="calling", tool_calls=[ToolCall(id="c1", name="demo", arguments='{"x": 1}')]),
        ModelResponse(content=answer),
    ])
    executor = _Executor(output=output)
    runner = NativeAgentRunner(
        store=store, gateway=gateway, executor=executor,
        policy=AgentRuntimePolicy(max_tool_calls=10),
    )
    return store, runner, answer


def _parse_sse(body: str) -> list[dict]:
    events = []
    for block in body.split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data:"):
                events.append(json.loads(line[5:].strip()))
    return events


class TestRunEventProtocol:
    def test_v1_envelope_and_replay_cursor(self, tmp_path):
        store = RunStore(tmp_path / "entelechy.db")
        run = store.create_run(session_id="s1")
        store.claim_run(run["run_id"], "w1")
        for i in range(4):
            store.append_event(run["run_id"], "test.tick", {"i": i})
        events = store.get_events(run["run_id"])
        envelope = serialize_event(events[0])
        assert envelope["run_id"] == run["run_id"]
        assert envelope["seq"] == 1
        assert envelope["event_id"] == events[0]["event_id"]
        assert envelope["type"] == "run.created"
        assert envelope["schema_version"] == 1
        assert isinstance(envelope["payload"], dict)
        assert "created_at" in envelope

        assert resolve_after_seq(store, run["run_id"], after=2) == 2
        assert resolve_after_seq(store, run["run_id"], after=0, last_event_id="4") == 4
        target = events[4]  # seq 5
        assert resolve_after_seq(store, run["run_id"], last_event_id=target["event_id"]) == 5
        assert resolve_after_seq(store, run["run_id"], after=2, last_event_id=target["event_id"]) == 5
        assert resolve_after_seq(store, run["run_id"], after=2, last_event_id="missing") == 2

    @pytest.mark.asyncio
    async def test_reconnect_replay_no_gaps_no_duplicates_and_close_does_not_cancel(self, tmp_path):
        store = RunStore(tmp_path / "entelechy.db")
        run = store.create_run(session_id="s1")
        store.claim_run(run["run_id"], "w1")
        for i in range(5):
            store.append_event(run["run_id"], "test.tick", {"i": i})
        total = store.get_events(run["run_id"])
        total_seqs = [e["seq"] for e in total]
        assert total_seqs == list(range(1, 8))  # created + claimed + 5 ticks

        # First consumer disconnects after 3 events.
        gen = stream_run_events(store, run["run_id"], after_seq=0, follow=True, poll_interval=0.01)
        first = []
        async for event in gen:
            first.append(event["seq"])
            if len(first) == 3:
                break
        await gen.aclose()
        assert first == [1, 2, 3]
        # Closing SSE must not cancel/mutate the run.
        assert store.get_run(run["run_id"])["status"] == "running"

        rest = [e["seq"] async for e in stream_run_events(store, run["run_id"], after_seq=3, follow=False)]
        combined = first + rest
        assert combined == total_seqs
        assert len(combined) == len(set(combined))

        by_event_id = [
            e["seq"]
            async for e in stream_run_events(
                store, run["run_id"], last_event_id=total[2]["event_id"], follow=False
            )
        ]
        assert by_event_id == total_seqs[3:]

    def test_sse_format_has_id_and_data(self):
        frame = format_sse({"type": "x", "content": "hi"}, event_id=7)
        assert frame.startswith("id: 7\n")
        assert '"type": "x"' in frame
        assert frame.endswith("\n\n")


class TestLegacyAdapter:
    @pytest.mark.asyncio
    async def test_runner_events_translate_to_legacy_protocol(self, tmp_path):
        long_output = "X" * 800
        store, runner, answer = _succeeded_run(tmp_path, output=long_output, answer="final answer")
        result = await runner.run("do it", session_id="s1")
        assert result.status == "succeeded"

        legacy = [e async for e in stream_legacy_events(store, result.run_id, follow=False)]
        types = [e["type"] for e in legacy]
        assert "phase" in types
        assert "action" in types
        assert "observation" in types
        assert "answer" in types
        assert "done" in types
        assert legacy[0]["phase"] == "understanding"
        action = next(e for e in legacy if e["type"] == "action")
        assert action["tool"] == "demo"
        assert action["arguments"] == {"x": 1}
        observation = next(e for e in legacy if e["type"] == "observation")
        assert len(observation["content"]) == 500  # UI summary is truncated
        final_answer = next(e for e in legacy if e["type"] == "answer")
        assert final_answer["content"] == answer
        done = legacy[-1]
        assert done["type"] == "done"
        assert done["status"] == "succeeded"
        assert done["session_id"] == "s1"
        # Canonical tool message keeps the full result, unaffected by 500-char UI limit.
        tool_msgs = [m for m in store.get_transcript(result.run_id) if m["role"] == "tool"]
        assert len(tool_msgs[0]["content"]) == 800

    @pytest.mark.asyncio
    async def test_legacy_maps_failure_budget_and_denied(self, tmp_path):
        store = RunStore(tmp_path / "entelechy.db")
        run = store.create_run(session_id="s1")
        store.claim_run(run["run_id"], "w1")
        store.transition_run(run["run_id"], "failed", fence_token=1, fields={"error": "boom"})
        legacy = [e async for e in stream_legacy_events(store, run["run_id"], follow=False)]
        types = [e["type"] for e in legacy]
        assert "error" in types and "done" in types
        assert next(e for e in legacy if e["type"] == "error")["content"] == "boom"
        assert legacy[-1]["status"] == "failed"

        budget = store.create_run(session_id="s2")
        store.claim_run(budget["run_id"], "w1")
        store.transition_run(
            budget["run_id"], "budget_exceeded", fence_token=1,
            fields={"error": "budget_exceeded: max_tool_calls"},
        )
        budget_legacy = [e async for e in stream_legacy_events(store, budget["run_id"], follow=False)]
        assert any(e["type"] == "error" for e in budget_legacy)
        assert any(e["type"] == "phase" and e.get("phase") == "budget_exceeded" for e in budget_legacy)
        assert budget_legacy[-1]["status"] == "budget_exceeded"

        denied_run = store.create_run(session_id="s3")
        store.claim_run(denied_run["run_id"], "w1")
        batch = store.commit_assistant_batch(
            denied_run["run_id"], "", [{"id": "c1", "name": "demo", "arguments": {}}],
            iteration=1, fence_token=1,
        )
        inv_id = batch["invocations"][0]["invocation_id"]
        approval = store.request_approval(denied_run["run_id"], inv_id)
        store.resolve_approval(approval["request_id"], "denied", authorizer="local-ui")
        denied_legacy = [e async for e in stream_legacy_events(store, denied_run["run_id"], follow=False)]
        obs = [e for e in denied_legacy if e["type"] == "observation"]
        assert obs[-1]["content"] == "user_denied"
        assert any(e["type"] == "phase" and e.get("phase") == "authorization" for e in denied_legacy)

    def test_tool_ready_only_emits_authorization_when_approval_granted(self):
        adapter = LegacyEventAdapter(store=None)
        ordinary = adapter.feed({
            "run_id": "r1", "seq": 1, "event_id": "e1", "type": "tool.ready",
            "payload": {"invocation_id": "i1", "tool_name": "file_read", "from": "proposed", "to": "ready"},
        })
        assert ordinary == []
        granted = adapter.feed({
            "run_id": "r1", "seq": 2, "event_id": "e2", "type": "tool.ready",
            "payload": {
                "invocation_id": "i2", "tool_name": "file_write",
                "from": "waiting_approval", "to": "ready", "approval_id": "req1",
            },
        })
        assert any(e["type"] == "phase" and e.get("phase") == "authorization" for e in granted)

    def test_content_delta_accumulates_cumulative_answer(self):
        adapter = LegacyEventAdapter(store=None)
        first = adapter.feed({
            "run_id": "r1", "seq": 1, "event_id": "e1", "type": "content.delta",
            "payload": {"content": "Hel", "message_id": "m1", "model_attempt": 2},
        })
        second = adapter.feed({
            "run_id": "r1", "seq": 2, "event_id": "e2", "type": "content.delta",
            "payload": {"content": "lo", "message_id": "m1", "model_attempt": 2},
        })
        assert first[0]["type"] == "answer" and first[0]["content"] == "Hel"
        assert first[0]["message_id"] == "m1" and first[0]["model_attempt"] == 2
        assert second[0]["type"] == "answer" and second[0]["content"] == "Hello"


class TestRunEventsApi:
    @pytest.mark.asyncio
    async def test_sse_replay_last_event_id_and_legacy_format(self, tmp_path, monkeypatch):
        from fastapi.testclient import TestClient
        from entelechy import api_server

        store, runner, answer = _succeeded_run(tmp_path, output="ok", answer="sse answer")
        result = await runner.run("stream", session_id="s1")
        previous = api_server._api_state.get("run_store")
        api_server._api_state["run_store"] = store
        try:
            client = TestClient(api_server.create_app())
            response = client.get(f"/runs/{result.run_id}/events?follow=false&after=0")
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/event-stream")
            events = _parse_sse(response.text)
            seqs = [e["seq"] for e in events]
            assert seqs == sorted(seqs)
            assert "run.succeeded" in [e["type"] for e in events]

            headers = {"Last-Event-ID": "3"}
            replay = client.get(f"/runs/{result.run_id}/events?follow=false", headers=headers)
            replay_seqs = [e["seq"] for e in _parse_sse(replay.text)]
            assert replay_seqs == [s for s in seqs if s > 3]

            legacy = client.get(f"/runs/{result.run_id}/events?follow=false&format=legacy")
            legacy_events = _parse_sse(legacy.text)
            assert any(e["type"] == "answer" and e["content"] == answer for e in legacy_events)
            assert legacy_events[-1]["type"] == "done"

            assert client.get("/runs/nope/events?follow=false").status_code == 404
            assert client.get(f"/runs/{result.run_id}/events?format=bad").status_code == 400
        finally:
            if previous is None:
                api_server._api_state.pop("run_store", None)
            else:
                api_server._api_state["run_store"] = previous
