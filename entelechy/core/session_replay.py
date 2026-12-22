"""Projection of canonical RunStore records into replayable session history.

The legacy ``session_messages`` table stores only plain text.  Canonical runs
persist the real execution trail in ``run_messages`` / ``tool_invocations`` /
``approvals`` / ``run_events``; this module rebuilds a UI-friendly view so the
desktop client can replay tool calls, approvals and phase progress after a
restart or when switching sessions.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

STATUS_PHASE: dict[str, str] = {
    "queued": "understanding",
    "running": "executing",
    "waiting_approval": "authorization",
    "paused": "paused",
    "cancelling": "cancelled",
    "cancelled": "cancelled",
    "succeeded": "completed",
    "failed": "failed",
    "budget_exceeded": "budget_exceeded",
    "unknown": "unknown",
}

STATUS_DETAIL: dict[str, str] = {
    "queued": "等待执行",
    "running": "正在执行任务",
    "waiting_approval": "等待用户授权",
    "paused": "任务已暂停",
    "cancelling": "正在取消任务",
    "cancelled": "任务已取消",
    "succeeded": "任务已完成",
    "failed": "任务失败",
    "budget_exceeded": "预算已耗尽，任务已暂停",
    "unknown": "任务状态未知，需核查",
}

_EVENT_PHASES: dict[str, tuple[str, str]] = {
    "run.created": ("understanding", "正在理解任务"),
    "run.claimed": ("executing", "正在执行任务"),
    "run.recovered": ("understanding", "正在恢复任务"),
    "run.resumed": ("executing", "继续执行任务"),
    "run.pause_requested": ("paused", "正在暂停任务"),
    "run.paused": ("paused", "任务已暂停"),
    "run.waiting_approval": ("authorization", "等待用户授权"),
    "run.succeeded": ("completed", "任务已完成"),
    "run.failed": ("failed", "任务失败"),
    "run.cancelled": ("cancelled", "任务已取消"),
    "run.budget_exceeded": ("budget_exceeded", "预算已耗尽，任务已暂停"),
}


def _iso(ts: Any) -> str | None:
    if ts is None:
        return None
    try:
        return datetime.fromtimestamp(float(ts)).astimezone().isoformat()
    except (TypeError, ValueError, OSError):
        return None


def _stringify_preview(value: Any, *, limit: int = 2000) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        text = value
    else:
        try:
            text = json.dumps(value, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            text = str(value)
    if len(text) > limit:
        return text[:limit] + "…"
    return text


def _answer_from_run(run: dict[str, Any], transcript: list[dict[str, Any]]) -> str:
    result = run.get("result")
    if isinstance(result, dict):
        answer = result.get("answer")
        if isinstance(answer, str) and answer.strip():
            return answer
    elif isinstance(result, str) and result.strip():
        return result
    for msg in reversed(transcript):
        if msg.get("role") != "assistant":
            continue
        if msg.get("tool_calls"):
            continue
        content = msg.get("content")
        if isinstance(content, str) and content.strip():
            return content
    return ""


def _task_from_run(run: dict[str, Any], transcript: list[dict[str, Any]]) -> str:
    spec = run.get("spec")
    if isinstance(spec, dict):
        task = spec.get("task")
        if isinstance(task, str) and task.strip():
            return task
    for msg in transcript:
        if msg.get("role") == "user":
            content = msg.get("content")
            if isinstance(content, str) and content.strip():
                return content
    return ""


def _build_phase_history(
    run: dict[str, Any], events: list[dict[str, Any]]
) -> tuple[str, list[dict[str, Any]]]:
    history: list[dict[str, Any]] = []

    def push(phase: str, detail: str | None, at: str | None) -> None:
        if not phase:
            return
        if history and history[-1]["phase"] == phase and history[-1].get("detail") == detail:
            return
        entry: dict[str, Any] = {"phase": phase}
        if detail:
            entry["detail"] = detail
        if at:
            entry["at"] = at
        history.append(entry)

    # C1: runner 已发真实 run.phase 事件时，跳过 run.claimed 与
    # model.response 的 legacy 启发式，阶段以真实事件为准。
    has_real_phases = any(str(e.get("type") or "") == "run.phase" for e in events)
    for event in events:
        event_type = str(event.get("type") or "")
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        at = _iso(event.get("created_at"))
        if event_type == "run.phase":
            push(
                str(payload.get("phase") or ""),
                str(payload.get("detail") or "") or None,
                at,
            )
            continue
        if event_type in _EVENT_PHASES:
            if has_real_phases and event_type == "run.claimed":
                continue
            phase, detail = _EVENT_PHASES[event_type]
            if event_type in {"run.failed", "run.cancelled"}:
                detail = str(payload.get("error") or payload.get("reason") or detail)
            push(phase, detail, at)
            continue
        if event_type == "approval.requested":
            push("authorization", "等待用户授权", at)
        elif event_type == "model.response":
            if not has_real_phases and int(payload.get("tool_call_count") or 0) > 0:
                push("planning", "模型请求调用工具", at)
        elif event_type == "tool.unknown":
            push("unknown", "工具执行结果未知，需核查", at)

    status = str(run.get("status") or "queued")
    final_phase = STATUS_PHASE.get(status, "unknown")
    if not history or history[-1]["phase"] != final_phase:
        detail = STATUS_DETAIL.get(status, status)
        if status == "failed":
            detail = str(run.get("error") or run.get("termination_reason") or detail)
        elif status == "cancelled":
            detail = str(run.get("termination_reason") or detail)
        push(final_phase, detail, _iso(run.get("finished_at") or run.get("updated_at")))
    return final_phase, history


def _plan_from_events(events: list[dict[str, Any]]) -> dict[str, Any] | None:
    """C1: 从 run.plan_created / run.plan_progress / run.plan_gate 重建计划终态。"""
    plan: dict[str, Any] | None = None
    gaps: list[str] = []
    for event in events:
        event_type = str(event.get("type") or "")
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        if event_type == "run.plan_created":
            plan = {k: v for k, v in payload.items() if k != "run_id"}
            milestones = plan.get("milestones")
            if isinstance(milestones, list):
                for m in milestones:
                    if isinstance(m, dict):
                        m.setdefault("status", "pending")
                        m.setdefault("evidence", "")
        elif event_type == "run.plan_progress" and plan is not None:
            for m in plan.get("milestones") or []:
                if isinstance(m, dict) and m.get("id") == payload.get("milestone_id"):
                    if payload.get("status"):
                        m["status"] = payload["status"]
                    if payload.get("evidence"):
                        m["evidence"] = payload["evidence"]
        elif event_type == "run.plan_gate" and plan is not None:
            gaps = [str(g) for g in (payload.get("gaps") or [])]
    if plan is not None:
        plan["gaps"] = gaps
    return plan


def _project_approval(approval: dict[str, Any], args: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "request_id": approval.get("request_id"),
        "invocation_id": approval.get("invocation_id"),
        "tool_name": approval.get("tool_name"),
        "arguments": args or {},
        "decision": approval.get("decision"),
        "scope": approval.get("scope") or "once",
        "authorizer": approval.get("authorizer"),
        "created_at": approval.get("created_at"),
        "decided_at": approval.get("decided_at"),
    }


def project_run(store: Any, run: dict[str, Any]) -> dict[str, Any]:
    run_id = str(run["run_id"])
    transcript = store.get_transcript(run_id)
    invocations = store.list_tool_invocations(run_id)
    approvals = store.list_approvals(run_id)
    events = store.get_events(run_id, limit=100000)

    args_by_invocation = {
        str(inv.get("invocation_id")): (inv.get("arguments") or {})
        for inv in invocations
    }
    approval_by_invocation: dict[str, dict[str, Any]] = {}
    approvals_out: list[dict[str, Any]] = []
    for approval in approvals:
        inv_id = str(approval.get("invocation_id") or "")
        projected = _project_approval(approval, args_by_invocation.get(inv_id))
        approvals_out.append(projected)
        approval_by_invocation[inv_id] = projected

    tools: list[dict[str, Any]] = []
    for inv in invocations:
        inv_id = str(inv.get("invocation_id") or "")
        tools.append({
            "invocation_id": inv_id,
            "tool_name": inv.get("tool_name"),
            "arguments": inv.get("arguments") or {},
            "status": inv.get("status"),
            "error": inv.get("error"),
            "result_preview": _stringify_preview(inv.get("result_preview")),
            "created_at": inv.get("created_at"),
            "finished_at": inv.get("finished_at"),
            "approval": approval_by_invocation.get(inv_id),
        })

    phase, phase_history = _build_phase_history(run, events)
    status = str(run.get("status") or "queued")
    error = run.get("error")
    if not error and status in {"failed", "budget_exceeded"}:
        error = run.get("termination_reason")

    deliverables: list[dict[str, Any]] = []
    quality_report: dict[str, Any] | None = None
    execution_report: dict[str, Any] | None = None
    result_obj = run.get("result")
    if isinstance(result_obj, str):
        try:
            result_obj = json.loads(result_obj)
        except Exception:  # noqa: BLE001
            result_obj = None
    if isinstance(result_obj, dict):
        if isinstance(result_obj.get("deliverables"), list):
            deliverables = [d for d in result_obj["deliverables"] if isinstance(d, dict)]
        if isinstance(result_obj.get("quality_report"), dict):
            quality_report = result_obj["quality_report"]
        if isinstance(result_obj.get("execution_report"), dict):
            execution_report = result_obj["execution_report"]
    if quality_report is None:
        for event in reversed(events):
            if str(event.get("type") or "") != "run.quality_report":
                continue
            payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
            quality_report = {k: v for k, v in payload.items() if k != "run_id"}
            break

    return {
        "run_id": run_id,
        "session_id": run.get("session_id"),
        "status": status,
        "task": _task_from_run(run, transcript),
        "answer": _answer_from_run(run, transcript),
        "deliverables": deliverables,
        "quality_report": quality_report,
        "execution_report": execution_report,
        "error": error,
        "termination_reason": run.get("termination_reason"),
        "created_at": run.get("created_at"),
        "updated_at": run.get("updated_at"),
        "finished_at": run.get("finished_at"),
        "phase": phase,
        "phase_history": phase_history,
        "plan": _plan_from_events(events),
        "tools": tools,
        "approvals": approvals_out,
    }


def project_session_runs(store: Any, session_id: str, *, limit: int = 50) -> dict[str, Any]:
    try:
        size = max(1, min(int(limit), 200))
    except (TypeError, ValueError):
        size = 50
    runs = store.list_runs(session_id=session_id, limit=size)
    # list_runs returns newest first; conversation replay needs chronological order.
    runs = sorted(runs, key=lambda r: float(r.get("created_at") or 0.0))
    projected: list[dict[str, Any]] = []
    for run in runs:
        try:
            projected.append(project_run(store, run))
        except Exception:  # noqa: BLE001 - one broken run must not blank the session
            projected.append({
                "run_id": run.get("run_id"),
                "session_id": session_id,
                "status": run.get("status"),
                "task": (run.get("spec") or {}).get("task", "") if isinstance(run.get("spec"), dict) else "",
                "answer": "",
                "error": "历史记录解析失败",
                "termination_reason": run.get("termination_reason"),
                "created_at": run.get("created_at"),
                "updated_at": run.get("updated_at"),
                "finished_at": run.get("finished_at"),
                "phase": STATUS_PHASE.get(str(run.get("status") or ""), "unknown"),
                "phase_history": [],
                "tools": [],
                "approvals": [],
            })
    return {"session_id": session_id, "runs": projected}
