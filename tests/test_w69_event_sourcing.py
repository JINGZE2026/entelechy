"""W69 / P0-2 会话事件溯源：消息事件、派生、checkpoint/rewind/fork、API。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from entelechy.core.executor import ExecutionResult
from entelechy.core.model_gateway import ModelResponse
from entelechy.core.run_store import RunConflictError, RunStore
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
from entelechy.core.session_events import derive_messages_from_events


def _completed_run(store: RunStore, session_id: str = "s1"):
    run = store.create_run(session_id=session_id, kind="native_agent", spec={"task": "demo"})
    run_id = run["run_id"]
    claimed = store.claim_run(run_id, "w1")
    fence = claimed["fence_token"]
    store.add_run_message(run_id, session_id, "user", "用户问题")
    committed = store.commit_assistant_batch(
        run_id, "调用工具", [{"id": "c1", "name": "demo", "arguments": {"q": "x"}}],
        iteration=1, fence_token=fence,
    )
    inv_id = committed["invocations"][0]["invocation_id"]
    store.transition_tool_invocation(inv_id, "ready")
    store.transition_tool_invocation(inv_id, "executing")
    store.complete_tool_invocation(inv_id, success=True, result={"ok": True}, fence_token=fence)
    store.finish_run(
        run_id, status="succeeded", fence_token=fence,
        result={"answer": "done"}, assistant_message={"content": "最终回答"},
    )
    return run_id, fence


def test_message_events_are_single_source_of_truth(tmp_path):
    store = RunStore(tmp_path / "runs.db")
    run_id, _fence = _completed_run(store)
    events = store.get_events(run_id, limit=1000)
    appended = [e for e in events if e["type"] == "message.appended"]
    assert [e["payload"]["role"] for e in appended] == ["user", "assistant", "tool", "assistant"]
    assert appended[1]["payload"]["tool_calls"][0]["name"] == "demo"

    derived = store.derive_messages(run_id)
    transcript = store.get_transcript(run_id)
    assert [m["role"] for m in derived] == [m["role"] for m in transcript]
    assert [m["content"] for m in derived] == [m["content"] for m in transcript]
    assert derived[-1]["content"] == "最终回答"


def test_checkpoint_rewind_is_append_only_and_rebuilds_projection(tmp_path):
    store = RunStore(tmp_path / "runs.db")
    run = store.create_run(session_id="s1", spec={"task": "demo"})
    run_id = run["run_id"]
    claimed = store.claim_run(run_id, "w1")
    fence = claimed["fence_token"]
    store.add_run_message(run_id, "s1", "user", "第一问")
    cp = store.checkpoint_run(run_id, label="after-user")
    assert cp["seq"] > 0 and cp["label"] == "after-user"
    store.commit_assistant_batch(
        run_id, "工具调用", [{"id": "c1", "name": "demo", "arguments": {}}],
        iteration=1, fence_token=fence,
    )
    store.finish_run(
        run_id, status="succeeded", fence_token=fence,
        result={"answer": "done"}, assistant_message={"content": "被回滚的回答"},
    )
    events_before = store.get_events(run_id, limit=1000)
    assert any(e["type"] == "message.appended" and "被回滚的回答" in e["payload"]["content"] for e in events_before)

    rewound = store.rewind_run(run_id, cp["seq"], reason="换方向重问")
    assert [m["content"] for m in rewound["messages"]] == ["第一问"]
    assert [m["role"] for m in store.get_transcript(run_id)] == ["user"]
    assert [m["content"] for m in store.derive_messages(run_id)] == ["第一问"]
    # append-only: old message events still exist; a run.rewound event was added
    events_after = store.get_events(run_id, limit=1000)
    assert len(events_after) > len(events_before)
    assert any(e["type"] == "run.rewound" and e["payload"]["to_seq"] == cp["seq"] for e in events_after)
    assert any(e["type"] == "message.appended" and "被回滚的回答" in e["payload"]["content"] for e in events_after)

    # new messages continue from the rewound boundary
    store.add_run_message(run_id, "s1", "user", "第二问")
    assert [m["content"] for m in store.derive_messages(run_id)] == ["第一问", "第二问"]
    assert [m["content"] for m in store.get_transcript(run_id)] == ["第一问", "第二问"]


def test_rewind_rejects_active_run_and_invalid_seq(tmp_path):
    store = RunStore(tmp_path / "runs.db")
    run = store.create_run(session_id="s1", spec={"task": "demo"})
    store.claim_run(run["run_id"], "w1")
    with pytest.raises(RunConflictError):
        store.rewind_run(run["run_id"], 1)
    paused = store.create_run(session_id="s1", spec={"task": "p2"})
    with pytest.raises(ValueError):
        store.rewind_run(paused["run_id"], -1)


def test_fork_run_replays_events_into_paused_branch(tmp_path):
    store = RunStore(tmp_path / "runs.db")
    run_id, _fence = _completed_run(store)
    cp = store.checkpoint_run(run_id, label="cp")
    events = store.get_events(run_id, limit=1000)
    # fork at the seq right after the user message event
    user_event_seq = next(
        e["seq"] for e in events
        if e["type"] == "message.appended" and e["payload"]["role"] == "user"
    )
    forked = store.fork_run(run_id, at_seq=user_event_seq)
    new_run = forked["run"]
    assert new_run["run_id"] != run_id
    assert new_run["status"] == "paused"
    assert [m["content"] for m in forked["messages"]] == ["用户问题"]
    new_events = store.get_events(new_run["run_id"], limit=1000)
    assert any(e["type"] == "run.forked" and e["payload"]["parent_run_id"] == run_id for e in new_events)
    assert not any(e["type"] == "run.succeeded" for e in new_events)
    assert [m["role"] for m in store.derive_messages(new_run["run_id"])] == ["user"]
    # parent is untouched
    assert len(store.get_transcript(run_id)) == 4
    assert cp["seq"] > 0


def test_legacy_run_without_message_events_falls_back(tmp_path):
    store = RunStore(tmp_path / "runs.db")
    run = store.create_run(session_id="s1", spec={"task": "legacy"})
    store.add_run_message(run["run_id"], "s1", "user", "旧消息")
    with store._connect() as conn:  # simulate pre-1.5 legacy rows
        conn.execute(
            "DELETE FROM run_events WHERE run_id = ? AND type = 'message.appended'",
            (run["run_id"],),
        )
    derived = store.derive_messages(run["run_id"])
    assert [m["content"] for m in derived] == ["旧消息"]


class _Gateway:
    def __init__(self):
        self.messages_seen = []

    async def complete(self, messages, tools=None, **kwargs):
        self.messages_seen.append(list(messages))
        return ModelResponse(content="ok")


class _Executor:
    class _Registry:
        def to_openai_functions(self, profile=None):
            return []

        def get(self, name):
            return None

    registry = _Registry()

    async def execute_tool(self, tool_name, arguments, context=None):
        return ExecutionResult(True, {"ok": True}, tool_name, None)


def test_runner_messages_derive_from_events_with_fallback(tmp_path):
    store = RunStore(tmp_path / "runs.db")
    run = store.create_run(session_id="s1", spec={"task": "demo"})
    run_id = run["run_id"]
    claimed = store.claim_run(run_id, "w1")
    store.add_run_message(run_id, "s1", "user", "直接提问")
    runner = NativeAgentRunner(
        store=store, gateway=_Gateway(), executor=_Executor(),
        policy=AgentRuntimePolicy(enable_planning=False, enable_rubric_gate=False),
        context={"workspace": str(tmp_path)},
    )
    messages = runner._messages(run_id)
    assert any(m.role == "user" and "直接提问" in str(m.content) for m in messages)
    # if derive fails, runner falls back to the projection without crashing
    monkeypatch_orig = store.derive_messages

    def _boom(*args, **kwargs):
        raise RuntimeError("boom")

    store.derive_messages = _boom  # type: ignore[method-assign]
    try:
        messages2 = runner._messages(run_id)
        assert any(m.role == "user" and "直接提问" in str(m.content) for m in messages2)
    finally:
        store.derive_messages = monkeypatch_orig  # type: ignore[method-assign]


def test_derive_messages_handles_rewind_and_upto_seq():
    events = [
        {"seq": 1, "type": "message.appended", "payload": {"role": "user", "content": "a"}},
        {"seq": 2, "type": "message.appended", "payload": {"role": "assistant", "content": "b"}},
        {"seq": 3, "type": "run.rewound", "payload": {"to_seq": 1}},
        {"seq": 4, "type": "message.appended", "payload": {"role": "user", "content": "c"}},
    ]
    out = derive_messages_from_events(events)
    assert [m["content"] for m in out] == ["a", "c"]
    assert [m["content"] for m in derive_messages_from_events(events, upto_seq=2)] == ["a", "b"]


def test_checkpoint_rewind_fork_api(tmp_path, monkeypatch):
    from entelechy import api_server

    store = RunStore(tmp_path / "api.db")
    run_id, _fence = _completed_run(store, session_id="s-api")
    monkeypatch.setattr(api_server, "_is_loopback_client", lambda r: True)
    with TestClient(api_server.create_app()) as client:
        api_server._api_state["run_store"] = store
        assert client.get(f"/runs/{run_id}/checkpoints").json()["checkpoints"] == []
        cp = client.post(f"/runs/{run_id}/checkpoint", json={"label": "hi"}).json()
        assert cp["label"] == "hi" and cp["seq"] > 0
        listed = client.get(f"/runs/{run_id}/checkpoints").json()["checkpoints"]
        assert len(listed) == 1 and listed[0]["seq"] == cp["seq"]

        rewound = client.post(f"/runs/{run_id}/rewind", json={"to_seq": cp["seq"] - 1, "reason": "t"})
        assert rewound.status_code == 200
        assert rewound.json()["to_seq"] == cp["seq"] - 1

        forked = client.post(f"/runs/{run_id}/fork", json={"at_seq": cp["seq"]})
        assert forked.status_code == 200
        body = forked.json()
        assert body["run"]["status"] == "paused"
        assert body["parent_run_id"] == run_id
        assert client.post("/runs/missing/checkpoint", json={}).status_code == 404
        assert client.post(f"/runs/{run_id}/rewind", json={}).status_code == 422
