"""P0-2: 会话事件溯源 —— 事件是唯一事实来源，消息列表由事件投影派生。

约定：
- 每次向 ``run_messages`` 写入消息时，同一事务内追加一条
  ``message.appended`` 事件（含 role/content/tool_call_id/tool_calls 等）；
- ``derive_messages_from_events(events)`` 只读事件重建模型上下文，
  等价于对事件日志做左折叠；
- ``run.rewound`` 事件把派生边界回退到 ``payload.to_seq``（事件只追加、
  永不删除），之后的派生仍从此边界继续；
- 旧的 run 没有 ``message.appended`` 事件时，调用方回退到 ``run_messages`` 投影。
"""
from __future__ import annotations

from typing import Any, Iterable

MESSAGE_APPENDED_EVENT = "message.appended"
RUN_REWOUND_EVENT = "run.rewound"


def message_event_payload(
    *,
    message_id: str | None,
    role: str,
    content: str,
    tool_call_id: str | None = None,
    invocation_id: str | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
    created_at: str | None = None,
) -> dict[str, Any]:
    return {
        "message_id": message_id,
        "role": role,
        "content": content or "",
        "tool_call_id": tool_call_id,
        "invocation_id": invocation_id,
        "tool_calls": tool_calls or [],
        "created_at": created_at,
    }


def derive_messages_from_events(
    events: Iterable[dict[str, Any]],
    *,
    upto_seq: int | None = None,
) -> list[dict[str, Any]]:
    """Fold run events into the canonical message list.

    - only ``message.appended`` events produce messages;
    - ``run.rewound`` rolls the list back to messages at seq <= to_seq;
    - ``upto_seq`` bounds the replay (for checkpoints / forks).
    """
    messages: list[dict[str, Any]] = []
    for event in events:
        if not isinstance(event, dict):
            continue
        seq = int(event.get("seq") or 0)
        if upto_seq is not None and seq > int(upto_seq):
            break
        etype = str(event.get("type") or "")
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        if etype == MESSAGE_APPENDED_EVENT:
            messages.append({
                "seq": seq,
                "message_id": payload.get("message_id"),
                "role": str(payload.get("role") or "user"),
                "content": str(payload.get("content") or ""),
                "tool_call_id": payload.get("tool_call_id"),
                "invocation_id": payload.get("invocation_id"),
                "tool_calls": payload.get("tool_calls") or [],
                "created_at": payload.get("created_at") or "",
            })
        elif etype == RUN_REWOUND_EVENT:
            boundary = payload.get("to_seq")
            if boundary is not None:
                try:
                    boundary_int = int(boundary)
                except (TypeError, ValueError):
                    continue
                messages = [m for m in messages if int(m.get("seq") or 0) <= boundary_int]
    return messages


def has_message_events(events: Iterable[dict[str, Any]]) -> bool:
    return any(
        isinstance(e, dict) and e.get("type") == MESSAGE_APPENDED_EVENT
        for e in events
    )
