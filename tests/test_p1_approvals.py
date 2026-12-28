"""P1 approval UX: rich previews, batch decisions, IM summary notification."""
from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient

from entelechy import api_server
from entelechy.config import AgentConfig
from entelechy.core.approval_notify import build_approval_notification, send_approval_notification
from entelechy.core.approval_preview import build_approval_preview
from entelechy.core.approval_service import ApprovalService
from entelechy.core.run_store import RunStore


def test_file_write_preview_builds_bounded_diff_and_redacts_secrets(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "report.md").write_text("# 报告\n旧内容\n", encoding="utf-8")
    preview = build_approval_preview(
        "file_write",
        {"path": "report.md", "content": "# 报告\n新内容\n"},
        str(ws),
    )
    assert preview["kind"] == "file_write"
    assert preview["target"] == "report.md"
    assert preview["diff"]["unified"]
    assert "-旧内容" in preview["diff"]["unified"]
    assert "+新内容" in preview["diff"]["unified"]
    assert preview["diff"]["added_lines"] >= 1 and preview["diff"]["removed_lines"] >= 1

    redacted = build_approval_preview(
        "file_write",
        {"path": "secret.txt", "content": "api_key=sk-abcdefghijklmnopqrstuvwxyz012345"},
        str(ws),
    )
    assert "sk-abcdefghijklmnopqrstuvwxyz012345" not in json.dumps(redacted, ensure_ascii=False)
    dumped = json.dumps(redacted, ensure_ascii=False)
    assert "***" in dumped or "[REDACTED]" in dumped

    outside = tmp_path / "outside.txt"
    outside.write_text("TOP SECRET OUTSIDE", encoding="utf-8")
    outside_preview = build_approval_preview(
        "file_write", {"path": str(outside), "content": "new"}, str(ws)
    )
    assert "TOP SECRET OUTSIDE" not in json.dumps(outside_preview, ensure_ascii=False)
    assert outside_preview["diff"]["removed_lines"] == 0


def test_preview_kinds_and_risk_levels():
    cmd = build_approval_preview("shell_execute", {"command": "echo hi"}, "/tmp")
    assert cmd["kind"] == "command" and "echo hi" in cmd["summary"]
    fetch = build_approval_preview(
        "web_fetch", {"url": "https://example.com"}, "/tmp",
        risk_code="untrusted_content", risk_reason="外部内容",
    )
    assert fetch["kind"] == "external"
    assert fetch["risk"]["level"] == "high" and fetch["risk"]["code"] == "untrusted_content"
    send = build_approval_preview("send_notification", {"title": "t", "message": "m"}, "/tmp")
    assert send["kind"] == "external_send" and send["risk"]["level"] == "high"
    huge = build_approval_preview("custom_tool", {"blob": "x" * 10000}, "/tmp")
    assert huge["details"].get("arguments_truncated") is True
    assert len(huge["details"]["arguments_preview"]) <= 4000


def _waiting_run(store: RunStore, *, task: str = "write file", path: str = "a.txt"):
    run = store.create_run(session_id=f"s-{uuid.uuid4().hex[:6]}", kind="task", spec={"task": task})
    store.add_run_message(run["run_id"], run["session_id"], "user", task)
    claimed = store.claim_run(run["run_id"], "worker-1")
    assert claimed is not None
    batch = store.commit_assistant_batch(
        run["run_id"],
        "calling",
        [{"id": f"call-{uuid.uuid4().hex[:4]}", "name": "file_write", "arguments": {"path": path, "content": "hello\n"}}],
        iteration=1,
        fence_token=claimed["fence_token"],
    )
    inv = batch["invocations"][0]
    approval = ApprovalService(store).request(
        run["run_id"], inv["invocation_id"], workspace=str(store.db_path.parent)
    )
    return run["run_id"], inv["invocation_id"], approval["request_id"]


@pytest.mark.asyncio
async def test_im_notification_is_summary_only_and_never_decides():
    class FakeGateway:
        def __init__(self):
            self.sent = []

        def bound_count(self):
            return 1

        async def send_default(self, title, message):
            self.sent.append((title, message))
            return {"ok": True, "channel": "feishu"}

    approval = {"request_id": "apr_1", "tool_name": "file_write"}
    preview = build_approval_preview("file_write", {"path": "a.txt", "content": "secret-body"}, "/tmp")
    gw = FakeGateway()
    result = await send_approval_notification(approval, preview=preview, task="写报告", gateway=gw)
    assert result["ok"] is True and result["channel"] == "feishu"
    title, message = gw.sent[0]
    assert "审批提醒" in title
    assert "file_write" in message and "桌面端" in message
    assert "secret-body" not in message and "arguments_preview" not in message
    payload = build_approval_notification(approval, preview, task="写\n报告")
    assert "写 报告" in payload["message"]
    assert len(payload["message"]) <= 1500


def test_batch_decision_partial_success_audit_and_errors(tmp_path):
    store = RunStore(tmp_path / "entelechy.db")
    _, _, req1 = _waiting_run(store)
    _, _, req2 = _waiting_run(store, path="b.txt")
    service = ApprovalService(store)
    result = service.decide_batch(
        [
            {"request_id": req1, "decision": "allowed_once"},
            {"request_id": req2, "decision": "denied", "reason": "no"},
            {"request_id": "apr_missing", "decision": "allowed_once"},
            {"request_id": req1, "decision": "allowed_once"},
        ],
        authorizer="local-ui", client_kind="local", batch_id="batch_x",
    )
    assert result["succeeded"] == 2 and result["failed"] == 2
    assert "batch_x" in result["batch_id"]
    codes = [item.get("error_code") for item in result["results"] if not item["ok"]]
    assert codes == ["not_found", "duplicate"]
    runs = store.list_runs(limit=10)
    reasons = []
    for run in runs:
        for event in store.get_events(run["run_id"]):
            if event["type"] == "approval.decided":
                reasons.append(event["payload"].get("reason"))
    assert any("batch_x" in str(r) for r in reasons)

    with pytest.raises(ValueError):
        service.decide_batch([], authorizer="local-ui", client_kind="local")
    with pytest.raises(ValueError):
        service.decide_batch([{"request_id": "x"} for _ in range(51)], authorizer="local-ui", client_kind="local")
    from entelechy.core.approval_service import ApprovalAuthorizationError

    with pytest.raises(ApprovalAuthorizationError):
        service.decide_batch([{"request_id": req1}], authorizer="local-ui", client_kind="remote")


def test_pending_and_batch_http_routes_preview_and_local_only(tmp_path, monkeypatch):
    store = RunStore(tmp_path / "entelechy.db")
    run_id, _, req1 = _waiting_run(store, path="report.md")
    _, _, req2 = _waiting_run(store, path="other.md")
    cfg = AgentConfig()
    cfg.memory.db_path = str(tmp_path / "entelechy.db")
    cfg.workspace = str(tmp_path)
    monkeypatch.setattr(api_server, "_is_loopback_client", lambda request: True)
    app = api_server.create_app()
    with TestClient(app) as client:
        api_server._api_state["run_store"] = store
        api_server._api_state["config"] = cfg
        pending = client.get("/approvals/pending").json()
        assert pending["count"] == 2
        assert pending["approvals"][0]["preview"]["kind"] == "file_write"
        assert pending["approvals"][0]["preview"]["risk"]["code"]

        batch = client.post("/approvals/batch", json={
            "items": [{"request_id": req1, "decision": "allowed_once"}],
            "authorizer": "local-ui",
        })
        assert batch.status_code == 200
        body = batch.json()
        assert body["succeeded"] == 1 and body["failed"] == 0
        assert store.get_approval(req1)["decision"] == "allowed_once"
        assert store.get_approval(req2)["decision"] is None

        monkeypatch.setattr(api_server, "_is_loopback_client", lambda request: False)
        denied = client.post("/approvals/batch", json={"items": [{"request_id": req2}]})
        assert denied.status_code == 403
        notify_denied = client.post(f"/approvals/{req2}/notify", json={})
        assert notify_denied.status_code == 403

    assert "/approvals/batch" in api_server._LOCAL_ONLY_MUTATION_PREFIXES
    assert "/config/budget" in api_server._LOCAL_ONLY_MUTATION_PREFIXES
