"""P1-7: 轨迹检查器 —— 基于事件溯源重建逐轮 prompt/工具/耗时/schema 视图。

输入只有 ``RunStore`` 的事件日志与投影（不依赖运行时内存），因此：
- 任意历史 run（包括已 fork/rewind 的 run）都能回放查看；
- 每轮 ``model.response`` 的 prompt 由 ``derive_messages_from_events(upto_seq=...)``
  精确还原，与当时模型看到的消息一致（含 rewind 边界）；
- 工具调用附带耗时（created_at → finished_at）、状态、参数与结果预览；
- 可选附带当前工具 schema 快照，以及五基准记分卡中心（``/benchmarks/scorecards``）。
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from entelechy.core.session_events import derive_messages_from_events


def _preview(value: Any, limit: int = 400) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        try:
            text = json.dumps(value, ensure_ascii=False, default=str)
        except Exception:  # noqa: BLE001
            text = str(value)
    else:
        text = str(value)
    text = text.strip()
    if len(text) > limit:
        return text[:limit] + f"…（截断，共 {len(text)} 字符）"
    return text


def _to_epoch(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        pass
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _duration_ms(start: Any, end: Any) -> int | None:
    s, e = _to_epoch(start), _to_epoch(end)
    if s is None or e is None:
        return None
    return max(0, int(round((e - s) * 1000)))


def build_run_inspector(
    store: Any,
    run_id: str,
    *,
    include_messages: bool = True,
    max_result_chars: int = 400,
    max_prompt_chars: int = 600,
    tools_schema: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build a developer-facing inspection view for one run."""
    run = store.get_run(run_id)
    if run is None:
        raise KeyError(f"run not found: {run_id}")
    events = store.get_events(run_id, limit=1_000_000)
    try:
        invocations = store.list_tool_invocations(run_id)
    except Exception:  # noqa: BLE001
        invocations = []

    turns: list[dict[str, Any]] = []
    turn_by_iteration: dict[int, dict[str, Any]] = {}
    for event in events:
        if event.get("type") != "model.response":
            continue
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        iteration = int(payload.get("iteration") or (len(turns) + 1))
        turn: dict[str, Any] = {
            "iteration": iteration,
            "seq": event.get("seq"),
            "timestamp": event.get("created_at") or event.get("timestamp"),
            "model_info": payload.get("model_info") or {},
            "tool_call_count": payload.get("tool_call_count", 0),
            "prompt": {},
            "tools": [],
        }
        if include_messages:
            derived = derive_messages_from_events(events, upto_seq=int(event.get("seq") or 0))
            role_counts: dict[str, int] = {}
            for msg in derived:
                role_counts[msg["role"]] = role_counts.get(msg["role"], 0) + 1
            turn["prompt"] = {
                "message_count": len(derived),
                "role_counts": role_counts,
                "messages": [
                    {
                        "seq": msg.get("seq"),
                        "role": msg.get("role"),
                        "content_preview": _preview(msg.get("content"), max_prompt_chars),
                        "tool_call_id": msg.get("tool_call_id"),
                        "tool_calls": [
                            (tc.get("name") if isinstance(tc, dict) else str(tc))
                            for tc in (msg.get("tool_calls") or [])
                        ],
                    }
                    for msg in derived[-12:]
                ],
            }
        turns.append(turn)
        turn_by_iteration[iteration] = turn

    tool_errors = 0
    total_tool_ms = 0
    for inv in invocations or []:
        iteration = inv.get("iteration")
        try:
            iteration_int = int(iteration) if iteration is not None else None
        except (TypeError, ValueError):
            iteration_int = None
        turn = turn_by_iteration.get(iteration_int) if iteration_int is not None else None
        if turn is None:
            if not turns:
                turn = {"iteration": 0, "seq": 0, "timestamp": None, "model_info": {}, "tool_call_count": 0, "prompt": {}, "tools": []}
                turns.append(turn)
                turn_by_iteration[0] = turn
            else:
                turn = turns[-1]
        status = str(inv.get("status") or "")
        duration = _duration_ms(inv.get("created_at"), inv.get("finished_at") or inv.get("updated_at"))
        if duration is not None:
            total_tool_ms += duration
        if status in {"failed", "error", "timed_out"}:
            tool_errors += 1
        turn["tools"].append({
            "invocation_id": inv.get("invocation_id"),
            "tool_name": inv.get("tool_name"),
            "status": status,
            "success": bool(inv.get("success")) if inv.get("success") is not None else None,
            "iteration": iteration_int,
            "arguments_preview": _preview(inv.get("arguments"), 300),
            "result_preview": _preview(inv.get("result_preview"), max_result_chars),
            "error": _preview(inv.get("error"), 300),
            "duration_ms": duration,
            "attempt_count": inv.get("attempt_count"),
        })

    event_counts: dict[str, int] = {}
    for event in events:
        etype = str(event.get("type") or "")
        event_counts[etype] = event_counts.get(etype, 0) + 1

    result = run.get("result") if isinstance(run.get("result"), dict) else {}
    quality = result.get("quality_report") if isinstance(result, dict) else None
    schema_summary: dict[str, Any] = {}
    if tools_schema is not None:
        names = []
        for schema in tools_schema:
            fn = (schema or {}).get("function") if isinstance(schema, dict) else None
            if isinstance(fn, dict) and fn.get("name"):
                names.append(str(fn["name"]))
        schema_summary = {
            "tool_count": len(names),
            "tool_names": sorted(names),
            "serialized_chars": len(json.dumps(tools_schema, ensure_ascii=False, default=str)),
        }
    return {
        "run_id": run_id,
        "session_id": run.get("session_id"),
        "status": run.get("status"),
        "kind": run.get("kind"),
        "spec": {
            "task_preview": _preview((run.get("spec") or {}).get("task"), 300),
            "tool_profile": (run.get("policy") or {}).get("tool_profile"),
        },
        "summary": {
            "turn_count": len(turns),
            "tool_call_count": len(invocations or []),
            "tool_error_count": tool_errors,
            "total_tool_duration_ms": total_tool_ms,
            "event_counts": event_counts,
            "quality_passed": quality.get("passed") if isinstance(quality, dict) else None,
            "has_execution_report": bool(isinstance(result, dict) and result.get("execution_report")),
        },
        "turns": turns,
        "schema": schema_summary,
    }


def load_scorecards(scorecards_dir: str | Path | None = None) -> dict[str, Any]:
    """Load benchmark scorecards (``benchmarks/scorecards/*.json``) for the observability center."""
    if scorecards_dir is None:
        scorecards_dir = Path(__file__).resolve().parents[2] / "benchmarks" / "scorecards"
    root = Path(scorecards_dir)
    cards: list[dict[str, Any]] = []
    if root.is_dir():
        for path in sorted(root.glob("*.json")):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            meta = raw.get("meta") if isinstance(raw.get("meta"), dict) else {}
            tasks = []
            for task in raw.get("tasks") or []:
                if not isinstance(task, dict):
                    continue
                tasks.append({
                    "id": task.get("id"),
                    "domain": task.get("domain"),
                    "status": task.get("status"),
                    "elapsed_s": task.get("elapsed_s"),
                    "iterations": task.get("iterations"),
                    "tool_calls": task.get("tool_calls"),
                    "score": task.get("score"),
                    "error": task.get("error"),
                })
            cards.append({
                "label": meta.get("label") or path.stem,
                "overall_score": meta.get("overall_score"),
                "suite": meta.get("suite"),
                "version": meta.get("version"),
                "git_commit": meta.get("git_commit"),
                "model": meta.get("model"),
                "provider": meta.get("provider"),
                "finished_at": meta.get("finished_at"),
                "tasks": tasks,
            })
    return {"count": len(cards), "scorecards": cards}
