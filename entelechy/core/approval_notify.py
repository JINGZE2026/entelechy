"""Summary-only IM notification for pending approvals.

Approval decisions remain strictly local-only; conversational IM channels can
only receive a short summary with a hint to confirm in the Entelechy desktop
UI.  Arguments, diffs and secrets are never included.
"""
from __future__ import annotations

from typing import Any


def build_approval_notification(
    approval: dict[str, Any] | None,
    preview: dict[str, Any] | None = None,
    *,
    task: str = "",
) -> dict[str, str]:
    approval = approval if isinstance(approval, dict) else {}
    preview = preview if isinstance(preview, dict) else {}
    tool = str(approval.get("tool_name") or preview.get("tool") or "工具")
    title = str(preview.get("title") or tool)
    summary = str(preview.get("summary") or "有一个工具调用等待确认")
    task_line = str(task or "").strip().replace("\n", " ")[:120]
    lines = [
        f"待确认操作：{title}",
        f"工具：{tool}",
    ]
    if task_line:
        lines.append(f"任务：{task_line}")
    if summary:
        lines.append(f"摘要：{summary}")
    lines.append("请在桌面端 Entelechy 的审批卡中查看完整预览并确认（出于安全原因，IM 不支持直接批准/拒绝）。")
    return {
        "title": "Entelechy 审批提醒",
        "message": "\n".join(lines)[:1500],
    }


async def send_approval_notification(
    approval: dict[str, Any] | None,
    *,
    preview: dict[str, Any] | None = None,
    task: str = "",
    gateway: Any | None = None,
) -> dict[str, Any]:
    """Send a summary-only notification via the configured push gateway."""
    payload = build_approval_notification(approval, preview, task=task)
    try:
        if gateway is None:
            from entelechy.gateway.manager import get_gateway

            gateway = get_gateway()
        if getattr(gateway, "bound_count", lambda: 0)() <= 0:
            return {"ok": False, "error": "no bound push gateway channel", **payload}
        result = await gateway.send_default(payload["title"], payload["message"])
        return {"ok": bool(result.get("ok")), "error": result.get("error"),
                "channel": result.get("channel"), **payload}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", **payload}
