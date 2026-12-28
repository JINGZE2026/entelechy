"""Structured, redacted previews for pending approvals.

Approval cards previously showed only raw JSON arguments.  This module turns
the invocation arguments into a bounded, human-readable preview (unified diff,
command, external target, risk) without ever reading outside the workspace.
"""
from __future__ import annotations

import difflib
import json
from pathlib import Path
from typing import Any

from entelechy.security.redaction import redact_text, redact_value

MAX_DIFF_LINES = 200
MAX_DIFF_CHARS = 12000
MAX_TEXT_CHARS = 4000
_MAX_READ_BYTES = 512 * 1024

_RISK_LEVELS = {
    "external_send": "high",
    "untrusted_content": "high",
    "workspace_untrusted": "high",
    "sensitive_path": "high",
    "permission_confirmation": "medium",
    "mode_confirmation": "medium",
    "policy_confirmation": "medium",
}
_EXTERNAL_TOOLS = {
    "web_fetch", "web_search", "browser_navigate", "browser_interact",
    "web_extract_structured", "web_form_submit", "http_request",
}
_SHELL_TOOLS = {"shell_execute", "run_command", "terminal_execute", "execute_command"}
_SEND_TOOLS = {"send_notification", "send_alert", "gateway_send"}
_EDIT_TOOLS = {"apply_patch", "edit_file", "replace_in_file"}


def _truncate(text: str, limit: int) -> tuple[str, bool]:
    value = redact_text(str(text or ""))
    if len(value) <= limit:
        return value, False
    return value[: max(0, limit - 1)] + "…", True


def _workspace_file(workspace: str, raw_path: str) -> Path | None:
    if not workspace or not raw_path:
        return None
    try:
        root = Path(workspace).expanduser().resolve()
        candidate = Path(raw_path).expanduser()
        if not candidate.is_absolute():
            candidate = root / candidate
        target = candidate.resolve()
        target.relative_to(root)
    except (OSError, ValueError):
        return None
    try:
        if target.is_file() and target.stat().st_size <= _MAX_READ_BYTES:
            return target
    except OSError:
        return None
    return None


def _read_text_safely(path: Path | None) -> str | None:
    if path is None:
        return None
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _unified_diff(old_text: str, new_text: str, target: str) -> dict[str, Any]:
    label = target or "file"
    lines = list(difflib.unified_diff(
        old_text.splitlines(),
        new_text.splitlines(),
        fromfile=f"a/{label}",
        tofile=f"b/{label}",
        lineterm="",
    ))
    added = sum(1 for line in lines if line.startswith("+") and not line.startswith("+++"))
    removed = sum(1 for line in lines if line.startswith("-") and not line.startswith("---"))
    truncated = len(lines) > MAX_DIFF_LINES
    text = "\n".join(lines[:MAX_DIFF_LINES])
    if len(text) > MAX_DIFF_CHARS:
        text = text[: MAX_DIFF_CHARS - 1] + "…"
        truncated = True
    return {
        "unified": redact_text(text),
        "added_lines": added,
        "removed_lines": removed,
        "truncated": truncated,
    }


def _risk(code: str, reason: str) -> dict[str, Any]:
    level = _RISK_LEVELS.get(code or "", "medium")
    default_reason = {
        "external_send": "该操作会向外部服务发送数据",
        "untrusted_content": "上下文包含来自外部/不可信来源的内容，继续操作前需确认",
        "workspace_untrusted": "当前工作区尚未信任，执行写操作或命令前需确认",
        "sensitive_path": "目标路径涉及敏感位置",
    }.get(code or "", "该工具调用需要你的确认")
    safe_reason, _ = _truncate(reason or default_reason, 300)
    return {"code": code or "permission_confirmation", "reason": safe_reason, "level": level}


def build_approval_preview(
    tool_name: str,
    arguments: dict[str, Any] | None,
    workspace: str = "",
    *,
    risk_code: str = "",
    risk_reason: str = "",
) -> dict[str, Any]:
    """Return a capped, redacted approval preview; never raises."""
    name = str(tool_name or "tool")
    args = arguments if isinstance(arguments, dict) else {}
    safe_args = redact_value(args)
    code = str(risk_code or "")
    kind = "tool"
    target = ""
    title = name
    summary = ""
    details: dict[str, Any] = {}
    diff: dict[str, Any] | None = None

    try:
        if name == "file_write":
            kind = "file_write"
            target = str(args.get("path") or args.get("file_path") or "")
            new_text = args.get("content", args.get("text", ""))
            if not isinstance(new_text, str):
                new_text = json.dumps(new_text, ensure_ascii=False, default=str)
            old_text = _read_text_safely(_workspace_file(workspace, target)) or ""
            diff = _unified_diff(old_text, new_text, target)
            title = f"写入文件 {target or '未命名文件'}"
            summary = (
                f"将{'修改' if old_text else '创建'} {target or '文件'}："
                f"+{diff['added_lines']} / -{diff['removed_lines']} 行"
            )
            details = {"path": target, "bytes": len(new_text.encode("utf-8", errors="ignore"))}
        elif name in _EDIT_TOOLS:
            kind = "file_edit"
            target = str(args.get("path") or args.get("file") or args.get("file_path") or "")
            patch_text = str(args.get("patch") or args.get("diff") or args.get("content") or "")
            patch_text = redact_text(patch_text)
            truncated = len(patch_text) > MAX_DIFF_CHARS or patch_text.count("\n") > MAX_DIFF_LINES
            safe_patch = patch_text[:MAX_DIFF_CHARS]
            diff = {
                "unified": safe_patch,
                "added_lines": sum(1 for line in patch_text.splitlines() if line.startswith("+") and not line.startswith("+++")),
                "removed_lines": sum(1 for line in patch_text.splitlines() if line.startswith("-") and not line.startswith("---")),
                "truncated": truncated,
            }
            title = f"编辑文件 {target or '文件'}"
            summary = f"将应用补丁到 {target or '文件'}"
            details = {"path": target}
        elif name in _SHELL_TOOLS:
            kind = "command"
            command = str(args.get("command") or args.get("cmd") or "")
            target = command
            command, truncated = _truncate(command, 600)
            title = "执行本机命令"
            summary = f"将执行：{command or '（空命令）'}"
            details = {"command": command, "cwd": str(args.get("cwd") or workspace or "")[:200], "truncated": truncated}
            code = code or "permission_confirmation"
        elif name in _SEND_TOOLS:
            kind = "external_send"
            target = str(args.get("channel") or args.get("recipient") or "")
            title = "发送外部消息"
            summary = f"将向外部渠道发送消息（{target or '默认通道'}）"
            details = {"channel": target}
            code = code or "external_send"
        elif name in _EXTERNAL_TOOLS or name.startswith("browser_"):
            kind = "external"
            target = str(args.get("url") or args.get("query") or args.get("q") or "")
            title = "访问外部资源"
            summary = f"将访问外部地址/检索：{target[:240]}"
            details = {"target": target[:400]}
            code = code or "permission_confirmation"
        else:
            target = str(
                args.get("path") or args.get("file_path") or args.get("filename")
                or args.get("url") or args.get("command") or ""
            )
            title = f"调用工具 {name}"
            summary = f"{name} 需要确认后执行"
    except Exception:  # noqa: BLE001
        summary = f"{name} 需要确认后执行"

    try:
        args_text = json.dumps(safe_args, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        args_text = str(safe_args)
    args_preview, args_truncated = _truncate(args_text, MAX_TEXT_CHARS)
    details_safe = redact_value(details)
    details_safe["arguments_preview"] = args_preview
    if args_truncated:
        details_safe["arguments_truncated"] = True

    return {
        "tool": name,
        "kind": kind,
        "title": title,
        "target": redact_text(str(target or ""))[:500],
        "summary": summary[:600],
        "diff": diff,
        "risk": _risk(code, risk_reason),
        "details": details_safe,
    }


def preview_for_approval(
    approval: dict[str, Any] | None,
    invocation: dict[str, Any] | None,
    run: dict[str, Any] | None = None,
) -> dict[str, Any]:
    approval = approval if isinstance(approval, dict) else {}
    invocation = invocation if isinstance(invocation, dict) else {}
    run = run if isinstance(run, dict) else {}
    spec = run.get("spec") if isinstance(run.get("spec"), dict) else {}
    workspace = str(approval.get("workspace") or spec.get("folder") or "")
    return build_approval_preview(
        str(approval.get("tool_name") or invocation.get("tool_name") or "tool"),
        invocation.get("arguments") if isinstance(invocation.get("arguments"), dict) else {},
        workspace,
    )
