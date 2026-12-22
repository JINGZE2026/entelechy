"""W17 canonical session replay: tools, approvals and phase history after load."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from entelechy import api_server
from entelechy.core.run_store import RunStore
from entelechy.core.session_replay import project_session_runs


def _store(tmp_path) -> RunStore:
    return RunStore(str(tmp_path / "entelechy.db"))


def test_project_session_runs_replays_tools_answer_and_phases(tmp_path):
    store = _store(tmp_path)
    session_id = "sess-replay-ok"
    task = "分析季度报告"
    run = store.create_run(session_id=session_id, kind="native_agent", spec={"task": task})
    run_id = run["run_id"]
    store.add_run_message(run_id, session_id, "user", task)
    store.transition_run(run_id, "running")
    batch = store.commit_assistant_batch(
        run_id,
        "",
        [{"name": "file_read", "arguments": {"path": "report.md"}, "id": "call_1"}],
        iteration=1,
    )
    inv_id = batch["invocations"][0]["invocation_id"]
    store.transition_tool_invocation(inv_id, "ready")
    store.transition_tool_invocation(inv_id, "executing")
    store.complete_tool_invocation(inv_id, success=True, result={"ok": True, "value": 42})
    store.finish_run(
        run_id,
        status="succeeded",
        result={"answer": "最终答案"},
        assistant_message={"content": "最终答案"},
    )

    projected = project_session_runs(store, session_id)
    assert projected["session_id"] == session_id
    assert len(projected["runs"]) == 1
    item = projected["runs"][0]
    assert item["run_id"] == run_id
    assert item["task"] == task
    assert item["answer"] == "最终答案"
    assert item["status"] == "succeeded"
    assert item["phase"] == "completed"
    assert item["error"] is None
    assert item["tools"][0]["tool_name"] == "file_read"
    assert item["tools"][0]["arguments"] == {"path": "report.md"}
    assert item["tools"][0]["status"] == "succeeded"
    assert "42" in item["tools"][0]["result_preview"]
    phases = [entry["phase"] for entry in item["phase_history"]]
    assert "planning" in phases
    assert phases[-1] == "completed"
    assert item["phase_history"][-1]["detail"] == "任务已完成"


def test_project_session_runs_replays_pending_and_denied_approval(tmp_path):
    store = _store(tmp_path)
    session_id = "sess-replay-approval"
    run = store.create_run(session_id=session_id, kind="native_agent", spec={"task": "写入文件"})
    run_id = run["run_id"]
    store.add_run_message(run_id, session_id, "user", "写入文件")
    store.transition_run(run_id, "running")
    batch = store.commit_assistant_batch(
        run_id,
        "",
        [{"name": "file_write", "arguments": {"path": "x.txt", "content": "hi"}, "id": "call_w"}],
        iteration=1,
    )
    inv_id = batch["invocations"][0]["invocation_id"]
    store.transition_tool_invocation(inv_id, "waiting_approval")
    store.transition_run(run_id, "waiting_approval")
    approval = store.create_approval(inv_id, workspace=str(tmp_path))

    pending = project_session_runs(store, session_id)["runs"][0]
    assert pending["status"] == "waiting_approval"
    assert pending["phase"] == "authorization"
    assert pending["approvals"][0]["request_id"] == approval["request_id"]
    assert pending["approvals"][0]["decision"] is None
    assert pending["approvals"][0]["tool_name"] == "file_write"
    assert pending["approvals"][0]["arguments"] == {"path": "x.txt", "content": "hi"}
    assert pending["tools"][0]["approval"]["request_id"] == approval["request_id"]
    phases = [entry["phase"] for entry in pending["phase_history"]]
    assert "authorization" in phases

    store.resolve_approval(approval["request_id"], "denied", authorizer="local-ui")
    denied = project_session_runs(store, session_id)["runs"][0]
    assert denied["approvals"][0]["decision"] == "denied"
    assert denied["tools"][0]["status"] == "denied"
    assert denied["tools"][0]["error"] == "denied"


def test_session_runs_endpoint_returns_projection(tmp_path, monkeypatch):
    store = _store(tmp_path)
    session_id = "sess-http-replay"
    run = store.create_run(session_id=session_id, kind="native_agent", spec={"task": "HTTP 回放"})
    store.add_run_message(run["run_id"], session_id, "user", "HTTP 回放")
    monkeypatch.setattr(api_server, "_get_or_create_run_store", lambda: store)

    with TestClient(api_server.create_app()) as client:
        resp = client.get(f"/sessions/{session_id}/runs")
        assert resp.status_code == 200
        data = resp.json()
        assert data["session_id"] == session_id
        assert len(data["runs"]) == 1
        assert data["runs"][0]["task"] == "HTTP 回放"
        assert data["runs"][0]["phase"] == "understanding"
        assert data["runs"][0]["tools"] == []
        assert data["runs"][0]["approvals"] == []
