"""W09 minimal Playwright UI smoke (mock API, built dist).

Covers:
1. send -> legacy SSE stream -> approval card (pending) -> allow once -> backend
   decision projection ('已批准') -> follow-up run events -> final answer.
2. deny path: card becomes '已拒绝', decision payload is 'denied'.
3. restart pending approvals banner -> allow once -> run continues.
4. status projection: paused / cancelled / unknown labels.

The backend itself is mocked at the HTTP layer, so this validates the desktop
UI state machine (not packaged Tauri E2E).
"""
from __future__ import annotations

import json
import re
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import sync_playwright

DIST = Path(__file__).resolve().parent.parent / "dist"


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def start_static_server(port: int) -> subprocess.Popen:
    proc = subprocess.Popen(
        [sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "--directory", str(DIST)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(50):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return proc
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("static server did not start")


def sse(events: list[dict]) -> str:
    return "".join(f"data: {json.dumps(e, ensure_ascii=False)}\n\n" for e in events)


class MockBackend:
    def __init__(self) -> None:
        self.pending: list[dict] = []
        self.decisions: list[dict] = []
        self.control_calls: list[dict] = []
        self.run_payloads: dict[str, list[dict]] = {}
        self.session_messages: dict[str, list[dict]] = {}

    def approval(self, request_id: str, run_id: str, tool: str) -> dict:
        return {
            "request_id": request_id,
            "run_id": run_id,
            "invocation_id": f"inv-{request_id}",
            "tool_name": tool,
            "arguments": {"path": "a.txt", "content": "hello"},
            "session_id": f"sess-{run_id}",
            "run_status": "waiting_approval",
            "folder": "",
            "task": f"审批任务 {request_id}",
            "expires_at": None,
            "created_at": 0,
        }

    def handle(self, route) -> None:
        req = route.request
        parsed = urlparse(req.url)
        path = parsed.path
        qs = parse_qs(parsed.query)
        cors = {
            "access-control-allow-origin": "*",
            "access-control-allow-headers": "*",
            "access-control-allow-methods": "GET,POST,PATCH,DELETE,OPTIONS",
            "content-type": "application/json",
        }
        if req.method == "OPTIONS":
            route.fulfill(status=204, headers=cors, body="")
            return

        # ---- reads ----
        if path == "/health":
            route.fulfill(status=200, headers=cors, body=json.dumps({"status": "healthy", "needs_setup": False}))
            return
        if path == "/config":
            route.fulfill(status=200, headers=cors, body=json.dumps({
                "llm": {"provider": "mock", "model": "mock-model", "base_url": "http://localhost:1/v1", "temperature": 0.2, "max_tokens": 2048},
                "memory": {}, "evolution": {}, "tools": {},
            }))
            return
        if path == "/config/models":
            route.fulfill(status=200, headers=cors, body=json.dumps({"providers": []}))
            return
        if path == "/tools":
            route.fulfill(status=200, headers=cors, body=json.dumps({"count": 0, "categories": [], "tools": []}))
            return
        if path == "/skills":
            route.fulfill(status=200, headers=cors, body="[]")
            return
        if path == "/cost":
            route.fulfill(status=200, headers=cors, body=json.dumps({
                "total_calls": 0, "total_prompt_tokens": 0, "total_completion_tokens": 0,
                "total_tokens": 0, "total_cost_usd": 0, "by_model": {}, "by_session": {},
            }))
            return
        if path == "/checkpoint":
            route.fulfill(status=200, headers=cors, body="[]")
            return
        if path == "/history":
            route.fulfill(status=200, headers=cors, body="[]")
            return
        if path == "/permissions":
            route.fulfill(status=200, headers=cors, body=json.dumps({
                "mode": "suggest",
                "rules_count": 0,
                "denied_count": 0,
                "approved_count": 0,
                "workspace": "/tmp/ws",
                "writable_paths": [],
                "blocked_commands_count": 0,
                "audit_count": 0,
                "recent_audit": [],
            }))
            return
        if path == "/approvals/pending":
            route.fulfill(status=200, headers=cors, body=json.dumps({
                "approvals": list(self.pending), "count": len(self.pending),
            }))
            return
        if path.startswith("/sessions/"):
            sid = path.split("/sessions/", 1)[1]
            route.fulfill(status=200, headers=cors, body=json.dumps(self.session_messages.get(sid, [])))
            return
        if path == "/tasks/background":
            route.fulfill(status=200, headers=cors, body=json.dumps({"tasks": []}))
            return
        if path.startswith("/runs/") and path.endswith(("/pause", "/resume")):
            run_id = path.split("/runs/", 1)[1].rsplit("/", 1)[0]
            action = path.rsplit("/", 1)[1]
            self.control_calls.append({"action": action, "run_id": run_id, "body": req.post_data or ""})
            route.fulfill(status=200, headers=cors, body=json.dumps({
                "run_id": run_id,
                "status": "paused" if action == "pause" else "queued",
            }))
            return
        if path.startswith("/runs/") and path.endswith("/events"):
            run_id = path.split("/runs/", 1)[1].rsplit("/events", 1)[0]
            after = int((qs.get("after") or ["0"])[0] or 0)
            events = self.run_payloads.get(run_id, [])
            if run_id == "run-pause" and after >= 2:
                events = [
                    {"type": "phase", "phase": "executing", "detail": "继续执行", "seq": 3, "run_id": "run-pause"},
                    {"type": "answer", "content": "暂停恢复完成", "seq": 4, "run_id": "run-pause"},
                    {"type": "phase", "phase": "completed", "detail": "任务已完成", "seq": 5, "run_id": "run-pause"},
                    {"type": "done", "session_id": "sess-run-pause", "seq": 6, "run_id": "run-pause"},
                ]
            route.fulfill(
                status=200,
                headers={**cors, "content-type": "text/event-stream", "cache-control": "no-cache"},
                body=sse(events),
            )
            return

        # ---- writes ----
        if path == "/task/stream" and req.method == "POST":
            body = json.loads(req.post_data or "{}")
            task = body.get("task") or ""
            events: list[dict] = []
            if "写入报告" in task:
                self.pending = [self.approval("req-allow", "run-allow", "file_write")]
                self.run_payloads["run-allow"] = [
                    {"type": "phase", "phase": "executing", "detail": "写入中"},
                    {"type": "observation", "content": "wrote a.txt (approved-write)"},
                    {"type": "answer", "content": "已完成：写入 a.txt"},
                    {"type": "done", "session_id": "sess-run-allow"},
                ]
                events = [
                    {"type": "phase", "phase": "executing", "detail": "读取资料"},
                    {"type": "action", "tool": "read_file", "arguments": {"path": "README.md"}},
                    {"type": "observation", "content": "read ok"},
                    {
                        "type": "phase",
                        "phase": "authorization",
                        "requires_confirmation": True,
                        "tool": "file_write",
                        "arguments": {"path": "a.txt", "content": "hello"},
                        "detail": "写入工作区文件需要授权",
                        "request_id": "req-allow",
                        "run_id": "run-allow",
                        "seq": 4,
                    },
                ]
            elif "删除文件" in task:
                self.pending = [self.approval("req-deny", "run-deny", "file_delete")]
                self.run_payloads["run-deny"] = [
                    {"type": "phase", "phase": "executing", "detail": "结束处理"},
                    {"type": "answer", "content": "已拒绝：未删除文件"},
                    {"type": "done", "session_id": "sess-run-deny"},
                ]
                events = [
                    {
                        "type": "phase",
                        "phase": "authorization",
                        "requires_confirmation": True,
                        "tool": "file_delete",
                        "arguments": {"path": "important.txt"},
                        "detail": "删除文件需要授权",
                        "request_id": "req-deny",
                        "run_id": "run-deny",
                        "seq": 1,
                    },
                ]
            elif "后台延续任务" in task:
                # Simulate a restarted server: a pending approval exists already.
                self.pending = [self.approval("req-restart", "run-restart", "file_write")]
                self.pending[0]["task"] = "重启前的写文件任务"
                self.run_payloads["run-restart"] = [
                    {"type": "observation", "content": "wrote a.txt (restarted)"},
                    {"type": "answer", "content": "重启后继续完成写入"},
                    {"type": "done", "session_id": "sess-run-restart"},
                ]
                self.session_messages["sess-run-restart"] = [
                    {"role": "user", "content": "重启前的写文件任务", "timestamp": "2026-12-17T00:00:00Z"},
                ]
                events = [
                    {"type": "answer", "content": "本轮完成"},
                    {"type": "done", "session_id": "sess-run-quick"},
                ]
            elif "暂停恢复测试" in task:
                events = [
                    {"type": "phase", "phase": "executing", "detail": "执行中", "seq": 1, "run_id": "run-pause"},
                    {"type": "phase", "phase": "paused", "detail": "已暂停", "seq": 2, "run_id": "run-pause"},
                ]
            elif "暂停一下" in task:
                events = [{"type": "phase", "phase": "paused", "detail": "已暂停"}, {"type": "done"}]
            elif "取消任务" in task:
                events = [{"type": "phase", "phase": "cancelled", "detail": "已取消"}, {"type": "done"}]
            elif "核查任务" in task:
                events = [{"type": "phase", "phase": "unknown", "detail": "需核查"}, {"type": "done"}]
            elif "预算超标" in task:
                events = [{"type": "phase", "phase": "budget_exceeded", "detail": "预算耗尽"}, {"type": "done"}]
            else:
                events = [{"type": "answer", "content": "默认完成"}, {"type": "done"}]
            route.fulfill(
                status=200,
                headers={**cors, "content-type": "text/event-stream", "cache-control": "no-cache"},
                body=sse(events),
            )
            return
        if path == "/permissions/approve" and req.method == "POST":
            body = json.loads(req.post_data or "{}")
            self.decisions.append(body)
            rid = body.get("request_id")
            decision = body.get("decision", "allowed_once")
            run_id = None
            for p in list(self.pending):
                if p["request_id"] == rid:
                    run_id = p["run_id"]
            self.pending = [p for p in self.pending if p["request_id"] != rid]
            route.fulfill(status=200, headers=cors, body=json.dumps({
                "ok": True, "request_id": rid, "decision": decision, "run_id": run_id,
            }))
            return

        route.fulfill(status=200, headers=cors, body="{}")


def wait_busy_done(page) -> None:
    page.wait_for_selector(".composer__send", timeout=5000)


def main() -> int:
    port = free_port()
    server = start_static_server(port)
    mock = MockBackend()
    url = f"http://127.0.0.1:{port}/"
    api_re = re.compile(r"^http://localhost:8000/.*")

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page()
        page.add_init_script("localStorage.setItem('entelechy_api', 'http://localhost:8000');")
        page.route(api_re, mock.handle)
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_selector(".composer textarea", timeout=10000)

        def send(text: str) -> None:
            page.fill(".composer textarea", text)
            page.click(".composer__send")
            wait_busy_done(page)

        # 1) stream -> approval card -> allow -> resumed events -> final answer
        send("请写入报告")
        page.wait_for_selector(".msg--assistant .authorization-card--pending:has-text('file_write')", timeout=5000)
        page.click(".msg--assistant .authorization-card__actions button:has-text('允许一次')")
        page.wait_for_selector(".msg--assistant .authorization-card--approved", timeout=5000)
        page.wait_for_selector("text=已完成：写入 a.txt", timeout=5000)
        assert mock.decisions[-1]["decision"] == "allowed_once", mock.decisions[-1]
        assert "待审批任务" not in page.inner_text(".main"), "banner should clear after allow"

        # 2) deny path
        send("请删除文件")
        page.wait_for_selector(".msg--assistant .authorization-card--pending:has-text('file_delete')", timeout=5000)
        page.click(".msg--assistant .authorization-card--pending button:has-text('拒绝')")
        page.wait_for_selector(".msg--assistant .authorization-card--denied:has-text('file_delete')", timeout=5000)
        page.wait_for_selector("text=已拒绝：未删除文件", timeout=5000)
        assert mock.decisions[-1]["decision"] == "denied", mock.decisions[-1]

        # 3) restart pending approval banner survives and can continue
        send("后台延续任务")
        page.wait_for_selector(".authorization-card--pending:has-text('待审批任务（1）')", timeout=5000)
        banner = page.locator(".authorization-card--pending")
        assert "重启前的写文件任务" in banner.inner_text()
        banner.locator("button:has-text('允许一次')").click()
        page.wait_for_selector("text=重启后继续完成写入", timeout=5000)
        assert mock.decisions[-1]["request_id"] == "req-restart", mock.decisions[-1]
        assert page.locator(".authorization-card--pending").count() == 0

        # 4) status projection: paused / budget / cancelled / unknown
        for text, label in [
            ("暂停一下", "已暂停"),
            ("预算超标", "预算已暂停"),
            ("取消任务", "已取消"),
            ("核查任务", "需核查"),
        ]:
            send(text)
            page.wait_for_selector(f".execution-summary__state:has-text('{label}')", timeout=5000)

        # 5) canonical paused Run exposes a resume control that calls
        # POST /runs/{id}/resume and follows the same Run from the last seq.
        send("暂停恢复测试")
        page.wait_for_selector(".composer__resume", timeout=5000)
        page.click(".composer__resume")
        page.wait_for_selector("text=暂停恢复完成", timeout=5000)
        assert any(
            c["action"] == "resume" and c["run_id"] == "run-pause" for c in mock.control_calls
        ), mock.control_calls

        browser.close()
    server.terminate()
    server.wait(timeout=5)
    print("W09 UI smoke PASS: allow/deny/restart-pending/status projection")
    return 0


if __name__ == "__main__":
    sys.exit(main())
