"""RunEvent v1 protocol, replay stream and legacy SSE adapter (W06).

Committed events in ``run_events`` are the only source of truth for SSE.
Reconnects replay from ``Last-Event-ID`` / ``after`` and slow consumers poll
the DB rather than blocking execution.  The legacy adapter converts v1 events
into the existing ``phase/action/observation/answer/error/done`` protocol.
"""
from __future__ import annotations

import asyncio
import json
import time
from typing import Any, AsyncIterator

from entelechy.core.run_store import RunStore, TERMINAL_RUN_STATES

RUN_EVENT_SCHEMA_VERSION = 1
STREAM_IDLE_STATES = TERMINAL_RUN_STATES | {"waiting_approval", "paused", "budget_exceeded"}


def serialize_event(event: dict[str, Any]) -> dict[str, Any]:
    """Return the stable RunEvent v1 wire envelope."""
    payload = event.get("payload")
    if not isinstance(payload, dict):
        payload = {}
    return {
        "run_id": event["run_id"],
        "seq": int(event["seq"]),
        "event_id": event["event_id"],
        "type": event["type"],
        "schema_version": int(event.get("schema_version") or RUN_EVENT_SCHEMA_VERSION),
        "created_at": event.get("created_at"),
        "payload": payload,
    }


def format_sse(event: dict[str, Any], *, event_id: int | str | None = None) -> str:
    """Format one JSON event as an SSE frame (data line always present)."""
    lines: list[str] = []
    if event_id is not None:
        lines.append(f"id: {event_id}")
    lines.append(f"data: {json.dumps(event, ensure_ascii=False)}")
    return "\n".join(lines) + "\n\n"


def resolve_after_seq(
    store: RunStore,
    run_id: str,
    *,
    after: int | None = 0,
    last_event_id: str | None = None,
) -> int:
    """Resolve replay cursor from explicit ``after`` and/or ``Last-Event-ID``."""
    cursor = max(0, int(after or 0))
    if not last_event_id:
        return cursor
    raw = str(last_event_id).strip()
    if not raw:
        return cursor
    if raw.isdigit():
        return max(cursor, int(raw))
    # EventSource may echo the event_id string.
    for event in store.get_events(run_id, after_seq=0, limit=1_000_000):
        if event["event_id"] == raw:
            return max(cursor, int(event["seq"]))
    return cursor


async def stream_run_events(
    store: RunStore,
    run_id: str,
    *,
    after_seq: int = 0,
    last_event_id: str | None = None,
    follow: bool = True,
    poll_interval: float = 0.05,
    idle_timeout: float | None = None,
    batch_size: int = 200,
) -> AsyncIterator[dict[str, Any]]:
    """Yield committed v1 events in seq order.

    Slow clients simply delay the next poll; execution/state commits never wait
    on SSE.  Closing the generator never cancels the run.
    """
    cursor = resolve_after_seq(store, run_id, after=after_seq, last_event_id=last_event_id)
    idle_since = time.monotonic()
    while True:
        events = store.get_events(run_id, after_seq=cursor, limit=batch_size)
        if events:
            for event in events:
                cursor = max(cursor, int(event["seq"]))
                yield serialize_event(event)
            idle_since = time.monotonic()
        else:
            if not follow:
                return
            run = store.get_run(run_id)
            if run is None or run.get("status") in STREAM_IDLE_STATES:
                # One final read closes the race between status and event commit.
                for event in store.get_events(run_id, after_seq=cursor, limit=batch_size):
                    cursor = max(cursor, int(event["seq"]))
                    yield serialize_event(event)
                return
            if idle_timeout is not None and time.monotonic() - idle_since >= idle_timeout:
                return
        if follow:
            await asyncio.sleep(poll_interval)


class LegacyEventAdapter:
    """Translate committed RunEvent v1 events into legacy SSE dictionaries."""

    def __init__(self, store: RunStore | None = None) -> None:
        self.store = store
        self._answer_buffers: dict[str, str] = {}
        # C1: runs that emitted real run.phase events; the model.response
        # "planning" heuristic must not overwrite their true phase.
        self._real_phase_runs: set[str] = set()

    def _run(self, run_id: str) -> dict[str, Any]:
        if self.store is None:
            return {}
        try:
            return self.store.get_run(run_id) or {}
        except Exception:
            return {}

    def feed(self, event: dict[str, Any]) -> list[dict[str, Any]]:
        run_id = event.get("run_id", "")
        seq = event.get("seq")
        event_id = event.get("event_id")
        event_type = event.get("type", "")
        payload = event.get("payload")
        if not isinstance(payload, dict):
            payload = {}
        meta = {"run_id": run_id, "seq": seq, "event_id": event_id}

        def out(data: dict[str, Any]) -> dict[str, Any]:
            return {**data, **meta}

        if event_type in {"run.created", "run.claimed"}:
            detail = "正在理解任务" if event_type == "run.created" else "正在执行任务"
            return [out({"type": "phase", "phase": "understanding", "detail": detail})]
        if event_type == "run.recovered":
            return [out({"type": "phase", "phase": "understanding", "detail": "正在恢复任务"})]
        if event_type == "run.resumed":
            return [out({"type": "phase", "phase": "executing", "detail": "继续执行任务"})]
        if event_type == "model.response":
            # 新一轮模型调用开始：清空上一轮的流式草稿缓冲，后续 delta 从零累加。
            self._answer_buffers[run_id] = ""
            if run_id not in self._real_phase_runs and int(payload.get("tool_call_count") or 0) > 0:
                return [out({"type": "phase", "phase": "planning", "detail": "模型请求调用工具"})]
            return []
        if event_type == "run.phase":
            self._real_phase_runs.add(run_id)
            return [out({
                "type": "phase",
                "phase": payload.get("phase") or "executing",
                "detail": payload.get("detail"),
            })]
        if event_type == "run.plan_created":
            plan = {k: v for k, v in payload.items() if k != "run_id"}
            return [out({"type": "plan", "event": "plan_created", "plan": plan})]
        if event_type == "run.plan_progress":
            return [out({
                "type": "plan",
                "event": "plan_progress",
                "milestone_id": payload.get("milestone_id"),
                "status": payload.get("status"),
                "evidence": payload.get("evidence") or "",
            })]
        if event_type == "run.plan_gate":
            return [out({
                "type": "plan",
                "event": "plan_gate",
                "attempt": payload.get("attempt"),
                "gaps": payload.get("gaps") or [],
            })]
        if event_type == "run.plan_skipped":
            return [out({
                "type": "plan",
                "event": "plan_skipped",
                "reason": payload.get("reason") or "",
            })]
        if event_type == "run.rubric_gate":
            return [out({
                "type": "quality",
                "event": "rubric_gate",
                "attempt": payload.get("attempt"),
                "task_type": payload.get("task_type"),
                "score": payload.get("score"),
                "failed": payload.get("failed") or [],
            })]
        if event_type == "run.quality_report":
            report = {k: v for k, v in payload.items() if k != "run_id"}
            return [out({"type": "quality", "event": "quality_report", "report": report})]
        if event_type == "tool.progress":
            done = payload.get("done")
            total = payload.get("total")
            detail = payload.get("detail") or payload.get("phase") or "子任务进度"
            return [out({
                "type": "phase",
                "phase": "delegating",
                "detail": detail,
                "tool": payload.get("tool"),
                "subagent": payload.get("role"),
                "done": done,
                "total": total,
                "ok": payload.get("ok"),
            })]
        if event_type == "run.progress":
            return [out({
                "type": "metrics",
                "event": "progress",
                "iteration": payload.get("iteration"),
                "input_tokens": payload.get("input_tokens"),
                "output_tokens": payload.get("output_tokens"),
                "total_tokens": payload.get("total_tokens"),
                "cache_hit_tokens": payload.get("cache_hit_tokens"),
                "cache_miss_tokens": payload.get("cache_miss_tokens"),
                "cache_hit_rate": payload.get("cache_hit_rate"),
                "cost_usd": payload.get("cost_usd"),
                "elapsed_s": payload.get("elapsed_s"),
            })]
        if event_type == "run.context_compressed":
            return [out({
                "type": "metrics",
                "event": "context_compressed",
                "count": payload.get("count"),
                "original_messages": payload.get("original_messages"),
                "compressed_messages": payload.get("compressed_messages"),
                "original_tokens": payload.get("original_tokens"),
                "compressed_tokens": payload.get("compressed_tokens"),
            })]
        if event_type == "tool.proposed":
            return [out({
                "type": "action",
                "tool": payload.get("tool_name"),
                "arguments": payload.get("arguments") or {},
                "invocation_id": payload.get("invocation_id"),
            })]
        if event_type == "approval.requested":
            arguments = payload.get("arguments") or {}
            if not arguments and self.store is not None and payload.get("invocation_id"):
                try:
                    inv = self.store.get_tool_invocation(payload["invocation_id"])
                    if inv:
                        arguments = inv.get("arguments") or {}
                except Exception:
                    arguments = {}
            preview = None
            try:
                from entelechy.core.approval_preview import build_approval_preview

                workspace = ""
                if self.store is not None and payload.get("request_id"):
                    approval = self.store.get_approval(payload["request_id"])
                    if approval:
                        workspace = str(approval.get("workspace") or "")
                preview = build_approval_preview(
                    str(payload.get("tool_name") or ""), arguments, workspace
                )
            except Exception:  # noqa: BLE001
                preview = None
            return [out({
                "type": "phase",
                "phase": "authorization",
                "detail": "等待用户授权",
                "tool": payload.get("tool_name"),
                "requires_confirmation": True,
                "request_id": payload.get("request_id"),
                "arguments": arguments,
                "preview": preview,
            })]
        if event_type in {"run.pause_requested", "run.paused"}:
            return [out({"type": "phase", "phase": "paused", "detail": "任务已暂停"})]
        if event_type == "tool.unknown":
            return [out({"type": "phase", "phase": "unknown", "detail": "工具执行结果未知，需核查"})]
        if event_type == "run.waiting_approval":
            return []
        if event_type == "tool.ready":
            # Only approval-granted transitions are user-facing; proposed->ready
            # for ordinary read tools must not emit a bogus authorization phase.
            if payload.get("approval_id") or payload.get("from") == "waiting_approval":
                return [out({"type": "phase", "phase": "authorization", "detail": "用户已授权，继续执行"})]
            return []
        if event_type == "tool.executing":
            return []
        if event_type == "tool.succeeded":
            content = payload.get("result_preview")
            if content is None:
                content = "ok"
            return [out({"type": "observation", "content": str(content)[:500]})]
        if event_type == "tool.failed":
            content = payload.get("error") or payload.get("result_preview") or "tool failed"
            return [out({"type": "observation", "content": str(content)[:500]})]
        if event_type == "tool.denied":
            decision = str(payload.get("decision") or "denied")
            content = "user_denied" if decision == "denied" else f"approval_{decision}"
            return [out({"type": "observation", "content": content})]
        if event_type in {"content.delta", "answer.delta"}:
            delta = str(payload.get("content") or payload.get("delta") or "")
            buf = self._answer_buffers.get(run_id, "") + delta
            self._answer_buffers[run_id] = buf
            legacy = {
                "type": "answer", "content": buf,
                "message_id": payload.get("message_id"),
                "model_attempt": payload.get("model_attempt"),
            }
            return [out(legacy)]
        if event_type == "run.budget_exceeded":
            content = payload.get("error") or "budget_exceeded"
            return [
                out({"type": "error", "content": str(content)}),
                out({"type": "phase", "phase": "budget_exceeded", "detail": "预算已耗尽，任务已暂停"}),
                out({"type": "done", "done": True, "status": "budget_exceeded", "run_id": run_id}),
            ]
        if event_type == "run.failed":
            run = self._run(run_id)
            content = payload.get("error") or payload.get("reason") or run.get("error") or "run failed"
            return [
                out({"type": "phase", "phase": "failed", "detail": str(content)}),
                out({"type": "error", "content": str(content)}),
                out({"type": "done", "done": True, "status": "failed", "run_id": run_id,
                     "session_id": run.get("session_id")}),
            ]
        if event_type == "run.cancelled":
            return [
                out({"type": "error", "content": "任务已取消"}),
                out({"type": "phase", "phase": "cancelled", "detail": "任务已取消"}),
                out({"type": "done", "done": True, "status": "cancelled", "run_id": run_id,
                     "session_id": self._run(run_id).get("session_id")}),
            ]
        if event_type == "run.succeeded":
            run = self._run(run_id)
            result = run.get("result")
            answer = payload.get("answer")
            if answer is None:
                answer = result.get("answer") if isinstance(result, dict) else (result if isinstance(result, str) else "")
            answer = str(answer or self._answer_buffers.get(run_id, ""))
            self._answer_buffers[run_id] = answer
            deliverables: list[str] = []
            quality = None
            execution_report = None
            if isinstance(result, dict):
                for item in result.get("deliverables") or []:
                    if isinstance(item, dict) and item.get("name"):
                        deliverables.append(str(item["name"]))
                quality = result.get("quality_report")
                execution_report = result.get("execution_report")
            done_payload: dict[str, Any] = {
                "type": "done", "done": True, "status": "succeeded", "run_id": run_id,
                "session_id": run.get("session_id"), "deliverables": deliverables,
            }
            if quality:
                done_payload["quality"] = quality
            if execution_report:
                done_payload["execution_report"] = execution_report
            return [
                out({"type": "phase", "phase": "delivering", "detail": "正在整理最终交付"}),
                out({"type": "answer", "content": answer}),
                out({"type": "phase", "phase": "completed", "detail": "任务已完成"}),
                out(done_payload),
            ]
        return []


async def stream_legacy_events(
    store: RunStore,
    run_id: str,
    *,
    after_seq: int = 0,
    last_event_id: str | None = None,
    follow: bool = True,
    poll_interval: float = 0.05,
    idle_timeout: float | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """Yield legacy phase/action/observation/answer/error/done events."""
    adapter = LegacyEventAdapter(store)
    async for event in stream_run_events(
        store,
        run_id,
        after_seq=after_seq,
        last_event_id=last_event_id,
        follow=follow,
        poll_interval=poll_interval,
        idle_timeout=idle_timeout,
    ):
        for legacy in adapter.feed(event):
            yield legacy
