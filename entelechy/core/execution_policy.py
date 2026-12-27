"""Single authoritative tool-call policy resolution.

This module owns the mapping from a tool's declared effect to the existing
permission action and combines hard-harness checks with the session permission
manager.  Executor, Runner and Registry consume the resulting decision instead
of re-deriving confirmation rules independently.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from entelechy.core.permissions import ActionType, PermissionManager, PermissionMode


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    requires_confirmation: bool
    code: str = "ok"
    reason: str = ""
    source: str = "ok"
    effect: ActionType | None = None
    sandbox_requirement: str = ""

    def to_dict(self) -> dict[str, Any]:
        # Keep the historical classify_call shape for existing callers/tests.
        return {
            "allowed": self.allowed,
            "requires_confirmation": self.requires_confirmation,
            "code": self.code,
            "reason": self.reason,
            "source": self.source,
        }


class PolicyResolver:
    """Resolve one tool call without executing it."""

    def __init__(self, registry: Any, config: Any, hard_harness: Any) -> None:
        self.registry = registry
        self.config = config
        self.hard_harness = hard_harness

    @staticmethod
    def _with_runtime_context(config: Any, context: dict | None) -> dict:
        enriched = dict(context or {})
        enriched.setdefault("workspace", getattr(config, "workspace", None))
        return enriched

    @staticmethod
    def permission_target(
        tool_name: str, arguments: dict, spec: Any = None
    ) -> tuple[ActionType, str]:
        if tool_name in {
            "file_read", "file_list", "read_file", "process_document",
            "analyze_spreadsheet", "describe_image",
        }:
            return ActionType.FILE_READ, str(
                arguments.get("path") or arguments.get("file_path") or ""
            )
        if tool_name in {"file_write", "file_generate", "document_generate", "extract_archive"}:
            return ActionType.FILE_WRITE, str(
                arguments.get("path")
                or arguments.get("output_path")
                or arguments.get("file_path")
                or ""
            )
        if tool_name in {"file_delete"}:
            return ActionType.FILE_DELETE, str(arguments.get("path") or "")
        if tool_name == "shell_execute":
            return ActionType.COMMAND_EXEC, str(arguments.get("command") or "")
        if tool_name == "code_execute":
            return ActionType.CODE_EXEC, str(arguments.get("code") or "")
        if tool_name in {"web_search", "web_search_enhanced"}:
            return ActionType.WEB_SEARCH, str(arguments.get("query") or "")
        if tool_name in {"web_fetch", "browser_navigate", "browser_extract"}:
            return ActionType.WEB_FETCH, str(arguments.get("url") or "")
        scope = str(getattr(spec, "side_effect_scope", "") or "") if spec is not None else ""
        if scope == "read":
            return ActionType.FILE_READ, str(
                arguments.get("path") or arguments.get("file_path") or tool_name
            )
        if scope == "workspace_write":
            target = next(
                (
                    str(arguments[key])
                    for key in (
                        "path", "output_path", "file_path", "filename",
                        "target_dir", "data_path",
                    )
                    if arguments.get(key)
                ),
                "",
            )
            return ActionType.FILE_WRITE, target
        if scope == "process":
            return ActionType.CODE_EXEC, str(
                arguments.get("code") or arguments.get("command") or tool_name
            )
        if scope == "network_read":
            return ActionType.WEB_FETCH, str(
                arguments.get("url") or arguments.get("query") or tool_name
            )
        if scope == "network_write":
            return ActionType.NETWORK_WRITE, str(
                arguments.get("url") or arguments.get("server") or tool_name
            )
        return ActionType.TOOL_CALL, tool_name

    def resolve(
        self,
        tool_name: str,
        arguments: dict,
        context: dict | None = None,
        permission_manager: PermissionManager | None = None,
    ) -> PolicyDecision:
        try:
            spec = self.registry.get(tool_name)
        except KeyError:
            return PolicyDecision(
                False, False, "tool_not_found",
                f"Tool '{tool_name}' not found in registry", "registry",
            )
        context_data = self._with_runtime_context(self.config, context)
        workspace = context_data.get("workspace") or getattr(self.config, "workspace", None)
        workspace_trusted = context_data.get("workspace_trusted")
        if not workspace_trusted:
            try:
                from entelechy.core.workspace_trust import WorkspaceTrustStore

                status = WorkspaceTrustStore().status(workspace) if workspace else "unknown"
                workspace_trusted = status == "trusted"
            except Exception:
                workspace_trusted = bool(workspace_trusted)
        hard_decision = self.hard_harness.check(
            tool_name,
            arguments,
            spec,
            workspace=workspace,
            workspace_trusted=bool(workspace_trusted),
            untrusted_content=bool(context_data.get("untrusted_content")),
        )
        if not hard_decision.allowed:
            return PolicyDecision(
                False, False, hard_decision.code, hard_decision.reason,
                "hard_harness", sandbox_requirement=str(
                    getattr(spec, "sandbox_requirement", "") or ""
                ),
            )
        mode = getattr(permission_manager, "mode", None)
        full_auto = mode == PermissionMode.FULL_AUTO
        auto_edit = mode == PermissionMode.AUTO_EDIT
        policy = getattr(permission_manager, "policy", None)
        if policy is not None and tool_name in set(getattr(policy, "denied_tools", []) or []):
            return PolicyDecision(
                False, False, "permission_denied",
                f"Tool '{tool_name}' is denied by policy", "permission", None,
                str(getattr(spec, "sandbox_requirement", "") or ""),
            )
        policy_allows_tool = (
            policy is not None
            and tool_name in set(getattr(policy, "allowed_tools", []) or [])
        )
        action, target = self.permission_target(tool_name, arguments, spec)
        requires_confirmation = bool(hard_decision.requires_confirmation) or (
            not full_auto and bool(spec.requires_confirm)
        )
        code = "ok" if not requires_confirmation else hard_decision.code
        reason = "" if not requires_confirmation else hard_decision.reason
        if permission_manager is not None:
            decision = permission_manager.check(action, target)
            if not decision.allowed:
                return PolicyDecision(
                    False, False, "permission_denied", decision.reason,
                    "permission", action,
                    str(getattr(spec, "sandbox_requirement", "") or ""),
                )
            # FULL_AUTO skips ordinary mode/spec confirmations, but hard-harness
            # confirmations (external_send / untrusted_content) still require an
            # explicit approval.
            if not full_auto:
                requires_confirmation = requires_confirmation or decision.requires_confirmation
                # AUTO_EDIT: pure workspace edits are the reversible actions
                # this mode promises to run automatically.  Hard-harness
                # confirmations (untrusted/external) still win.
                if (
                    auto_edit
                    and action == ActionType.FILE_WRITE
                    and not hard_decision.requires_confirmation
                ):
                    requires_confirmation = bool(decision.requires_confirmation)
                if decision.requires_confirmation and code == "ok":
                    code = "permission_confirmation"
                    reason = decision.reason
            if (
                (permission_manager.is_tool_allowed(tool_name) or policy_allows_tool)
                and not hard_decision.requires_confirmation
            ):
                requires_confirmation = False
                code = "ok"
                reason = ""
        if requires_confirmation and code == "ok":
            code = "permission_confirmation"
            reason = reason or "Tool requires explicit confirmation"
        return PolicyDecision(
            True,
            requires_confirmation,
            code if requires_confirmation else "ok",
            reason if requires_confirmation else "",
            "ok",
            action,
            str(getattr(spec, "sandbox_requirement", "") or ""),
        )
