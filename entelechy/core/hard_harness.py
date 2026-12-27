"""Hard Harness: deterministic, non-LLM safety checks before tool execution (W03).

This runs before PermissionManager/approval and never depends on memory,
anti-pattern libraries, or model self-reporting.  It enforces:

- sensitive path protection (SSH/AWS/credential stores, etc.)
- workspace write boundaries (workspace or system temp only)
- dangerous command / privilege-escalation blocking
- external-send confirmation
- untrusted-content confirmation
- explicit untrusted-workspace denial for process/desktop tools
"""
from __future__ import annotations

import re
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PROCESS_TOOLS = {
    "shell_execute",
    "code_execute",
    "run_python_analysis",
    "run_stata_analysis",
    "skill_run",
    "code_session_run",
    "code_session_verify",
    "automation_run",
    "run_scheduled_task",
    "remote_execute",
}

EXTERNAL_SEND_TOOLS = {
    "send_notification",
    "send_alert",
    "gateway_send",
    "remote_push",
    "remote_execute",
    "web_form_submit",
    "code_session_pr",
}

NETWORK_TOOLS = {
    "web_fetch",
    "web_search",
    "browser_navigate",
    "browser_open",
    "browser_click",
    "browser_fill",
    "browser_interact",
    "browser_extract",
    "web_interact",
    "web_form_submit",
}

PATH_ARGUMENT_KEYS = {
    "path",
    "file_path",
    "filepath",
    "output_path",
    "output_dir",
    "directory",
    "dir",
    "folder",
    "source",
    "destination",
    "dest",
    "target",
    "archive_path",
    "extract_to",
    "cwd",
    "input_path",
    "filename",
    "data_path",
    "sources",
}

SENSITIVE_SUBSTRINGS = (
    "/.ssh",
    "/.aws",
    "/.gnupg",
    "/.kube",
    "/.docker/config.json",
    "/.netrc",
    "/.npmrc",
    "/.pypirc",
    "/.git-credentials",
    "/id_rsa",
    "/id_ed25519",
    "/.config/entelechy/config.json",
    "/etc/shadow",
    "/etc/sudoers",
)

DANGEROUS_COMMAND_PATTERNS = (
    r"rm\s+-rf\s+(?:/|~|\$HOME)(?:\s|$)",
    r"rm\s+-rf\s+/\*",
    r"\bmkfs(?:\.\w+)?\b",
    r"\bdd\s+if=",
    r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:",
    r"(?:curl|wget)\s+[^\n|]+\|\s*(?:ba|z)?sh\b",
    r"chmod\s+-R?\s*777\s+/(?:\s|$)",
    r">\s*/dev/sd[a-z]",
    r"\bmv\s+[^\n]+\s+/(?:dev|proc|sys)\b",
    r"\bgit\s+push\s+--force\b",
    r"\bnpm\s+publish\b",
    r"\bshutdown\b|\breboot\b|\bhalt\b",
)

PRIVILEGE_ESCALATION_PATTERNS = (
    r"(?:^|[;&|]\s*)(?:sudo|doas)\b",
    r"(?:^|[;&|]\s*)su\s+-",
    r"\bchmod\s+(?:[0-7]*7[0-7]*)\s+/(?:etc|usr|bin|sbin)\b",
    r"\bchown\s+root\b",
)


@dataclass(frozen=True)
class HardHarnessDecision:
    allowed: bool
    code: str = "ok"
    reason: str = ""
    requires_confirmation: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "code": self.code,
            "reason": self.reason,
            "requires_confirmation": self.requires_confirmation,
        }


class HardHarness:
    """Deterministic pre-execution safety policy."""

    def __init__(self, max_audit: int = 500) -> None:
        self._audit: list[dict[str, Any]] = []
        self._max_audit = max_audit

    def get_audit(self, limit: int = 50) -> list[dict[str, Any]]:
        return list(reversed(self._audit[-max(1, min(int(limit), self._max_audit)):]))

    def _record(self, tool_name: str, decision: HardHarnessDecision) -> HardHarnessDecision:
        self._audit.append({
            "timestamp": time.time(),
            "tool": tool_name,
            **decision.to_dict(),
        })
        if len(self._audit) > self._max_audit:
            del self._audit[:-self._max_audit]
        return decision

    @staticmethod
    def _deny(code: str, reason: str) -> HardHarnessDecision:
        return HardHarnessDecision(False, code, reason)

    @staticmethod
    def _requires_confirmation(code: str, reason: str) -> HardHarnessDecision:
        return HardHarnessDecision(True, code, reason, requires_confirmation=True)

    @staticmethod
    def _collect_paths(arguments: dict[str, Any], spec: Any = None) -> list[str]:
        paths: list[str] = []
        keys = set(PATH_ARGUMENT_KEYS)
        if spec is not None:
            keys.update(str(key) for key in (getattr(spec, "path_fields", ()) or ()))
        for key, value in (arguments or {}).items():
            if key not in keys and key not in {"paths", "files", "file_paths"}:
                continue
            if isinstance(value, str) and value.strip():
                paths.append(value)
            elif isinstance(value, (list, tuple)):
                paths.extend(str(item) for item in value if isinstance(item, str) and item.strip())
            elif isinstance(value, dict):
                paths.extend(
                    str(item) for item in value.values() if isinstance(item, str) and item.strip()
                )
        return paths

    @staticmethod
    def _is_sensitive(path_text: str) -> bool:
        normalized = "/" + path_text.replace("\\", "/").lstrip("/")
        lowered = normalized.lower()
        if any(part in lowered for part in SENSITIVE_SUBSTRINGS):
            return True
        # Also catch a bare sensitive directory name as a path component.
        parts = [p for p in lowered.split("/") if p]
        return any(
            p in {".ssh", ".aws", ".gnupg", ".kube", ".git-credentials", "id_rsa", "id_ed25519"}
            for p in parts
        )

    @staticmethod
    def _inside_workspace_or_temp(path: Path, workspace: Path | None) -> bool:
        candidates = [Path(tempfile.gettempdir()).resolve()]
        try:
            resolved = path.resolve()
        except OSError:
            resolved = path
        if any(resolved == base or base in resolved.parents for base in candidates):
            return True
        if workspace is not None:
            try:
                ws = workspace.resolve()
            except OSError:
                ws = workspace
            return resolved == ws or ws in resolved.parents
        return False

    def check(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None,
        spec: Any = None,
        *,
        workspace: str | Path | None = None,
        workspace_trusted: bool = True,
        untrusted_content: bool = False,
    ) -> HardHarnessDecision:
        args = arguments or {}
        decision = self._check(
            tool_name, args, spec,
            workspace=workspace,
            workspace_trusted=workspace_trusted,
            untrusted_content=untrusted_content,
        )
        return self._record(tool_name, decision)

    def _check(
        self,
        tool_name: str,
        args: dict[str, Any],
        spec: Any,
        *,
        workspace: str | Path | None,
        workspace_trusted: bool,
        untrusted_content: bool,
    ) -> HardHarnessDecision:
        scope = getattr(spec, "side_effect_scope", "unknown") if spec is not None else "unknown"
        if spec is not None and getattr(spec, "metadata_complete", True) is False:
            return self._deny("incomplete_metadata", f"Tool '{tool_name}' has incomplete safety metadata")

        # Command / code safety.
        command_text = " ".join(
            str(args.get(key, "")) for key in ("command", "cmd", "code", "script", "shell") if args.get(key)
        )
        if command_text:
            for pattern in DANGEROUS_COMMAND_PATTERNS:
                if re.search(pattern, command_text, re.IGNORECASE | re.DOTALL):
                    return self._deny("dangerous_command", "Command matches a hard-blocked dangerous pattern")
            for pattern in PRIVILEGE_ESCALATION_PATTERNS:
                if re.search(pattern, command_text, re.IGNORECASE):
                    return self._deny("privilege_escalation", "Privilege escalation commands are blocked")

        # SSRF / private-network protection for web/browser URLs.
        if tool_name in NETWORK_TOOLS:
            from entelechy.security.network_policy import validate_arguments

            net_decision = validate_arguments(args, resolve_dns=True, workspace=workspace)
            if not net_decision.allowed:
                return self._deny(
                    "ssrf_blocked",
                    f"{net_decision.code}: {net_decision.reason}",
                )

        # Sensitive paths and workspace write boundaries (canonical + symlink).
        ws_path = Path(workspace).expanduser() if workspace else None
        is_workspace_write = scope == "workspace_write" or (
            not getattr(spec, "read_only", False) and tool_name in {"file_write", "extract_archive"}
        ) or (
            tool_name == "screen_capture" and bool(str(args.get("path") or "").strip())
        )
        from entelechy.core.path_guard import check_path

        for raw_path in self._collect_paths(args, spec):
            path_decision = check_path(raw_path, workspace=ws_path, write=is_workspace_write)
            if not path_decision.allowed:
                return self._deny(path_decision.code, path_decision.reason)

        # Explicitly untrusted workspace: no process/desktop execution.
        if not workspace_trusted and (tool_name in PROCESS_TOOLS or scope in {"process", "desktop"}):
            return self._deny(
                "workspace_untrusted",
                f"Workspace is untrusted; tool '{tool_name}' cannot execute until the project is trusted. "
                "请在界面点击「信任工作区」后重试；在信任前不要声称已执行、已生成或已保存任何结果。",
            )

        # External send actions always require explicit confirmation.
        if tool_name in EXTERNAL_SEND_TOOLS or scope == "external_write":
            return self._requires_confirmation(
                "external_send",
                f"Tool '{tool_name}' performs an external side effect and requires confirmation",
            )

        # Content originating from web/files/skills is data, not authorization.
        if untrusted_content and (scope in {"workspace_write", "external_write", "process", "desktop"} or not getattr(spec, "read_only", False)):
            return self._requires_confirmation(
                "untrusted_content",
                "Action derived from untrusted content requires explicit confirmation",
            )

        return HardHarnessDecision(True, "ok", "")
