"""Tool execution coordinator."""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Callable, Awaitable

from entelechy.config import AgentConfig
from entelechy.core.permissions import ActionType, PermissionManager
from entelechy.tools.registry import ToolRegistry

logger = logging.getLogger(__name__)

# Type for confirmation callback: (tool_name, arguments) → bool
ConfirmCallback = Callable[[str, dict], Awaitable[bool]]


@dataclass
class ExecutionResult:
    """Result of executing a single planned step."""

    success: bool
    output: Any
    tool_used: str | None
    error: str | None


class Executor:
    """Coordinates tool execution for a single plan step."""

    def __init__(self, tool_registry: ToolRegistry, config: AgentConfig) -> None:
        self.registry = tool_registry
        self.config = config
        self._confirm_callback: ConfirmCallback | None = None
        self._permission_manager: PermissionManager | None = None
        # W03: deterministic safety gate before permission/approval/execution.
        from entelechy.core.hard_harness import HardHarness

        self.hard_harness = HardHarness()

    def set_permission_manager(self, manager: PermissionManager) -> None:
        """Apply the same permission policy to every tool execution path."""
        self._permission_manager = manager

    def set_confirm_callback(self, callback: ConfirmCallback) -> None:
        """Set a callback for interactive permission confirmation.

        The callback receives (tool_name, arguments) and returns True
        if the user confirms, False to deny.
        """
        self._confirm_callback = callback

    async def execute_step(self, step: str, context: dict = None) -> ExecutionResult:
        """Execute *step*, parsing any embedded tool call."""
        try:
            tool_name, arguments = self._parse_tool_call(step)
            if tool_name is None:
                # No tool detected – treat step as free-text output
                return ExecutionResult(
                    success=True,
                    output=step,
                    tool_used=None,
                    error=None,
                )

            available = {t.name for t in self.registry.list_tools()}
            if tool_name not in available:
                return ExecutionResult(
                    success=False,
                    output=None,
                    tool_used=tool_name,
                    error=f"Tool '{tool_name}' not found in registry",
                )

            return await self._execute_checked(tool_name, arguments, self._with_runtime_context(context))
        except Exception as exc:
            logger.exception("Step execution failed: %s", exc)
            return ExecutionResult(
                success=False,
                output=None,
                tool_used=None,
                error=f"{type(exc).__name__}: {exc}",
            )

    def _parse_tool_call(self, step: str) -> tuple[str | None, dict]:
        """Extract {"tool": "...", "arguments": {...}} from *step*."""
        # Markdown code block
        m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", step, re.DOTALL)
        if m:
            try:
                data = json.loads(m.group(1))
                if "tool" in data:
                    return data["tool"], data.get("arguments", {})
            except json.JSONDecodeError:
                pass

        # Raw JSON – find outermost braces
        start = step.find("{")
        end = step.rfind("}")
        if start != -1 and end != -1 and end > start:
            try:
                data = json.loads(step[start : end + 1])
                if "tool" in data:
                    return data["tool"], data.get("arguments", {})
            except json.JSONDecodeError:
                pass

        return None, {}

    async def execute_tool(self, tool_name: str, arguments: dict, context: dict = None) -> ExecutionResult:
        """Execute a tool directly by name and arguments (no parsing needed).

        This is the preferred path for native function calling, where the
        LLM returns structured tool_name + arguments instead of raw text.
        """
        try:
            available = {t.name for t in self.registry.list_tools()}
            if tool_name not in available:
                return ExecutionResult(
                    success=False,
                    output=None,
                    tool_used=tool_name,
                    error=f"Tool '{tool_name}' not found in registry",
                )

            return await self._execute_checked(tool_name, arguments, self._with_runtime_context(context))
        except Exception as exc:
            logger.exception("Direct tool execution failed: %s", exc)
            return ExecutionResult(
                success=False,
                output=None,
                tool_used=tool_name,
                error=f"{type(exc).__name__}: {exc}",
            )

    @staticmethod
    def _permission_target(tool_name: str, arguments: dict) -> tuple[ActionType, str]:
        if tool_name in {"file_read", "file_list", "read_file", "process_document", "analyze_spreadsheet", "describe_image"}:
            return ActionType.FILE_READ, str(arguments.get("path") or arguments.get("file_path") or "")
        if tool_name in {"file_write", "file_generate", "document_generate", "extract_archive"}:
            return ActionType.FILE_WRITE, str(arguments.get("path") or arguments.get("output_path") or arguments.get("file_path") or "")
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
        return ActionType.TOOL_CALL, tool_name

    def _with_runtime_context(self, context: dict | None) -> dict:
        """Attach the configured workspace without mutating caller state."""
        enriched = dict(context or {})
        enriched.setdefault("workspace", getattr(self.config, "workspace", None))
        return enriched

    def classify_call(
        self,
        tool_name: str,
        arguments: dict,
        context: dict | None = None,
    ) -> dict[str, Any]:
        """Preflight a tool call without executing it (W05 approval detection).

        Returns ``allowed``, ``requires_confirmation``, ``code``, ``reason`` and
        ``source`` (``hard_harness`` / ``permission`` / ``ok``).
        """
        try:
            spec = self.registry.get(tool_name)
        except KeyError:
            return {
                "allowed": False,
                "requires_confirmation": False,
                "code": "tool_not_found",
                "reason": f"Tool '{tool_name}' not found in registry",
                "source": "registry",
            }
        context_data = self._with_runtime_context(context)
        workspace = context_data.get("workspace") or getattr(self.config, "workspace", None)
        workspace_trusted = context_data.get("workspace_trusted")
        # Trust can be granted mid-session (user clicks "信任工作区" after a
        # denial).  A stale False in context must never permanently disable
        # code/shell tools: re-read the trust store on every call in that case.
        if not workspace_trusted:
            try:
                from entelechy.core.workspace_trust import WorkspaceTrustStore

                status = WorkspaceTrustStore().status(workspace) if workspace else "unknown"
                # W07: unknown projects start in restricted mode; only an
                # explicit trusted decision allows process/desktop execution.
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
            return {
                "allowed": False,
                "requires_confirmation": False,
                "code": hard_decision.code,
                "reason": hard_decision.reason,
                "source": "hard_harness",
            }
        requires_confirmation = bool(spec.requires_confirm) or hard_decision.requires_confirmation
        code = hard_decision.code if hard_decision.requires_confirmation else "ok"
        reason = hard_decision.reason
        if self._permission_manager is not None:
            action, target = self._permission_target(tool_name, arguments)
            decision = self._permission_manager.check(action, target)
            if not decision.allowed:
                return {
                    "allowed": False,
                    "requires_confirmation": False,
                    "code": "permission_denied",
                    "reason": decision.reason,
                    "source": "permission",
                }
            requires_confirmation = requires_confirmation or decision.requires_confirmation
            if decision.requires_confirmation and code == "ok":
                code = "permission_confirmation"
                reason = decision.reason
        return {
            "allowed": True,
            "requires_confirmation": requires_confirmation,
            "code": code if requires_confirmation else "ok",
            "reason": reason if requires_confirmation else "",
            "source": "ok",
        }

    async def _execute_checked(
        self,
        tool_name: str,
        arguments: dict,
        context: dict | None,
    ) -> ExecutionResult:
        """Enforce hard harness, policy and registry confirmation exactly once, then execute."""
        preflight = self.classify_call(tool_name, arguments, context)
        if preflight["allowed"]:
            # P2-10: schema validation runs before permission/approval/execution.
            try:
                spec = self.registry.get(tool_name)
                from entelechy.tools.schema_validation import (
                    format_validation_errors,
                    validate_arguments,
                )

                schema_errors = validate_arguments(getattr(spec, "parameters", None), arguments)
                if schema_errors:
                    return ExecutionResult(
                        False, None, tool_name,
                        format_validation_errors(tool_name, schema_errors),
                    )
            except KeyError:
                pass
        if not preflight["allowed"]:
            if preflight["source"] == "hard_harness":
                error = f"Hard harness denied ({preflight['code']}): {preflight['reason']}"
            elif preflight["source"] == "permission":
                error = f"Permission denied: {preflight['reason']}"
            else:
                error = preflight["reason"]
            return ExecutionResult(False, None, tool_name, error)
        requires_confirmation = bool(preflight["requires_confirmation"])

        confirmed = bool((context or {}).get("approval_granted"))
        if requires_confirmation and not confirmed:
            if self._confirm_callback is None:
                return ExecutionResult(
                    False, None, tool_name,
                    f"Tool '{tool_name}' requires explicit user confirmation",
                )
            confirmed = await self._confirm_callback(tool_name, arguments)
            if not confirmed:
                return ExecutionResult(False, None, tool_name, "User denied permission for this tool call")

        # Re-validate immediately before execution (closes symlink/TOCTOU window
        # between preflight/approval and dispatch).
        recheck = self.classify_call(tool_name, arguments, context)
        if not recheck["allowed"]:
            if recheck["source"] == "hard_harness":
                error = f"Hard harness denied ({recheck['code']}): {recheck['reason']}"
            elif recheck["source"] == "permission":
                error = f"Permission denied: {recheck['reason']}"
            else:
                error = recheck["reason"]
            return ExecutionResult(False, None, tool_name, error)

        result = await self.registry.execute(
            tool_name,
            arguments,
            context=context,
            user_confirmed=confirmed,
        )
        from entelechy.security.redaction import redact_text, redact_value

        safe_output = redact_value(result.get("result"))
        safe_error = redact_text(result.get("error")) if result.get("error") is not None else None
        return ExecutionResult(
            success=result["success"],
            output=safe_output,
            tool_used=tool_name,
            error=safe_error,
        )
