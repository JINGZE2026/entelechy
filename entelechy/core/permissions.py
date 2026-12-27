"""Fine-grained permission system for agent actions.

Implements a 3-level permission model widely adopted in the industry:
- SUGGEST: Ask for every action (safest, default)
- AUTO_EDIT: Auto-approve file edits, ask for commands
- FULL_AUTO: Auto-approve everything within sandbox

Also supports:
- Tool-level allow/deny lists
- Path-based write restrictions
- Command pattern blocking
- Policy file configuration
"""
from __future__ import annotations

import fnmatch
import json
import logging
import os
import re
import tempfile
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class PermissionMode(Enum):
    """Agent permission mode."""
    SUGGEST = "suggest"         # Ask for every action (safest)
    AUTO_EDIT = "auto_edit"     # Auto-approve file edits, ask for commands
    FULL_AUTO = "full_auto"     # Auto-approve everything in sandbox
    PLAN = "plan"               # Only plan, never execute


class ActionType(Enum):
    """Type of agent action."""
    FILE_READ = "file_read"
    FILE_WRITE = "file_write"
    FILE_DELETE = "file_delete"
    COMMAND_EXEC = "command_exec"
    CODE_EXEC = "code_exec"
    WEB_SEARCH = "web_search"
    WEB_FETCH = "web_fetch"
    NETWORK_WRITE = "network_write"
    TOOL_CALL = "tool_call"


@dataclass
class PermissionRule:
    """A single permission rule."""
    action: ActionType
    pattern: str = "*"  # glob pattern for target (path, command, etc.)
    allowed: bool = True
    requires_confirmation: bool = False
    description: str = ""
    one_shot: bool = False

    def matches(self, target: str) -> bool:
        """Check if this rule matches a target string."""
        return fnmatch.fnmatch(target, self.pattern)


@dataclass
class PermissionDecision:
    """Result of a permission check."""
    allowed: bool
    requires_confirmation: bool
    reason: str = ""
    matched_rule: PermissionRule | None = None


@dataclass
class PolicyFile:
    """Permission policy loaded from a JSON configuration file."""
    mode: str = "suggest"
    allowed_tools: list[str] = field(default_factory=list)
    denied_tools: list[str] = field(default_factory=list)
    writable_paths: list[str] = field(default_factory=list)
    blocked_commands: list[str] = field(default_factory=lambda: [
        "rm -rf /", "mkfs", "dd if=", ":(){ :|:& };:",
        "curl * | sh", "wget * | sh", "chmod 777 /",
    ])
    auto_approve_reads: bool = True

    @classmethod
    def from_dict(cls, data: dict) -> PolicyFile:
        if not isinstance(data, dict):
            raise ValueError("policy file must contain a JSON object")
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})

    @classmethod
    def from_file(cls, path: str) -> PolicyFile:
        """Load policy from JSON file; raise ValueError on malformed input."""
        try:
            with open(path) as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"cannot load policy file {path}: {exc}") from exc
        return cls.from_dict(data)

    def to_dict(self) -> dict:
        return {
            "mode": self.mode,
            "allowed_tools": self.allowed_tools,
            "denied_tools": self.denied_tools,
            "writable_paths": self.writable_paths,
            "blocked_commands": self.blocked_commands,
            "auto_approve_reads": self.auto_approve_reads,
        }


class PermissionManager:
    """Manages agent permissions and action approvals.

    Usage:
        pm = PermissionManager(mode=PermissionMode.AUTO_EDIT)
        pm.add_rule(PermissionRule(ActionType.FILE_WRITE, "*.py", allowed=True))
        pm.add_rule(PermissionRule(ActionType.COMMAND_EXEC, "rm *", allowed=False))

        decision = pm.check(ActionType.FILE_WRITE, "/path/to/file.py")
        if decision.requires_confirmation:
            # Ask user for confirmation
            ...
    """

    # Default rules for each mode
    MODE_RULES: dict[PermissionMode, list[dict]] = {
        PermissionMode.SUGGEST: [
            {"action": ActionType.FILE_READ, "allowed": True, "requires_confirmation": False},
            {"action": ActionType.FILE_WRITE, "allowed": True, "requires_confirmation": True},
            {"action": ActionType.FILE_DELETE, "allowed": True, "requires_confirmation": True},
            {"action": ActionType.COMMAND_EXEC, "allowed": True, "requires_confirmation": True},
            {"action": ActionType.CODE_EXEC, "allowed": True, "requires_confirmation": True},
            {"action": ActionType.WEB_SEARCH, "allowed": True, "requires_confirmation": False},
            {"action": ActionType.WEB_FETCH, "allowed": True, "requires_confirmation": True},
            {"action": ActionType.NETWORK_WRITE, "allowed": True, "requires_confirmation": True},
            {"action": ActionType.TOOL_CALL, "allowed": True, "requires_confirmation": True},
        ],
        PermissionMode.AUTO_EDIT: [
            {"action": ActionType.FILE_READ, "allowed": True, "requires_confirmation": False},
            {"action": ActionType.FILE_WRITE, "allowed": True, "requires_confirmation": False},
            {"action": ActionType.FILE_DELETE, "allowed": True, "requires_confirmation": True},
            {"action": ActionType.COMMAND_EXEC, "allowed": True, "requires_confirmation": True},
            {"action": ActionType.CODE_EXEC, "allowed": True, "requires_confirmation": True},
            {"action": ActionType.WEB_SEARCH, "allowed": True, "requires_confirmation": True},
            {"action": ActionType.WEB_FETCH, "allowed": True, "requires_confirmation": True},
            {"action": ActionType.NETWORK_WRITE, "allowed": True, "requires_confirmation": True},
            {"action": ActionType.TOOL_CALL, "allowed": True, "requires_confirmation": False},
        ],
        PermissionMode.FULL_AUTO: [
            {"action": ActionType.FILE_READ, "allowed": True, "requires_confirmation": False},
            {"action": ActionType.FILE_WRITE, "allowed": True, "requires_confirmation": False},
            {"action": ActionType.FILE_DELETE, "allowed": True, "requires_confirmation": False},
            {"action": ActionType.COMMAND_EXEC, "allowed": True, "requires_confirmation": False},
            {"action": ActionType.CODE_EXEC, "allowed": True, "requires_confirmation": False},
            {"action": ActionType.WEB_SEARCH, "allowed": True, "requires_confirmation": False},
            {"action": ActionType.WEB_FETCH, "allowed": True, "requires_confirmation": False},
            {"action": ActionType.NETWORK_WRITE, "allowed": True, "requires_confirmation": False},
            {"action": ActionType.TOOL_CALL, "allowed": True, "requires_confirmation": False},
        ],
        PermissionMode.PLAN: [
            {"action": ActionType.FILE_READ, "allowed": True, "requires_confirmation": False},
            {"action": ActionType.FILE_WRITE, "allowed": False, "requires_confirmation": False},
            {"action": ActionType.FILE_DELETE, "allowed": False, "requires_confirmation": False},
            {"action": ActionType.COMMAND_EXEC, "allowed": False, "requires_confirmation": False},
            {"action": ActionType.CODE_EXEC, "allowed": False, "requires_confirmation": False},
            {"action": ActionType.WEB_SEARCH, "allowed": True, "requires_confirmation": False},
            {"action": ActionType.WEB_FETCH, "allowed": True, "requires_confirmation": False},
            {"action": ActionType.NETWORK_WRITE, "allowed": False, "requires_confirmation": False},
            {"action": ActionType.TOOL_CALL, "allowed": False, "requires_confirmation": False},
        ],
    }

    def __init__(
        self,
        mode: PermissionMode = PermissionMode.SUGGEST,
        policy: PolicyFile | None = None,
        workspace: str | None = None,
    ) -> None:
        self.mode = mode
        self.policy = policy or PolicyFile()
        self.workspace = workspace or os.getcwd()
        self._rules: list[PermissionRule] = []
        # 用户明确选择「本项目总是允许」的工具：跨模式切换保留，覆盖逐次确认。
        self._allowed_tools: set[str] = set()
        self._denied_count = 0
        self._approved_count = 0
        self._audit_log: list[dict[str, Any]] = []

        # Initialize rules from mode
        self._init_mode_rules()

        # Add policy-specific rules
        self._apply_policy()

    def _init_mode_rules(self) -> None:
        """Set up default rules for the current mode."""
        self._rules.clear()
        mode_rules = self.MODE_RULES.get(self.mode, self.MODE_RULES[PermissionMode.SUGGEST])

        for rule_def in mode_rules:
            self._rules.append(PermissionRule(
                action=rule_def["action"],
                pattern="*",
                allowed=rule_def["allowed"],
                requires_confirmation=rule_def["requires_confirmation"],
                description=f"Default {self.mode.value} rule",
            ))

    def _apply_policy(self) -> None:
        """Apply policy file rules with priority over mode defaults.

        Denials win over allows; policy rules are prepended so the first-match
        evaluation in ``check()`` reaches them before the broad mode ``*`` rule.
        """
        policy_rules: list[PermissionRule] = []
        for tool_name in self.policy.denied_tools:
            policy_rules.append(PermissionRule(
                action=ActionType.TOOL_CALL,
                pattern=tool_name,
                allowed=False,
                requires_confirmation=False,
                description="Denied by policy",
            ))
        for cmd_pattern in self.policy.blocked_commands:
            policy_rules.append(PermissionRule(
                action=ActionType.COMMAND_EXEC,
                pattern=cmd_pattern,
                allowed=False,
                requires_confirmation=False,
                description="Blocked by policy",
            ))
        for tool_name in self.policy.allowed_tools:
            if tool_name in self.policy.denied_tools:
                continue
            policy_rules.append(PermissionRule(
                action=ActionType.TOOL_CALL,
                pattern=tool_name,
                allowed=True,
                requires_confirmation=False,
                description="Allowed by policy",
            ))
        self._rules = policy_rules + self._rules

    def add_rule(self, rule: PermissionRule) -> None:
        """Add a custom permission rule (higher priority than defaults)."""
        self._rules.insert(0, rule)  # Insert at front for priority

    def allow_tool(self, tool_name: str) -> None:
        """Mark a tool as explicitly approved for this workspace/session."""
        name = str(tool_name or "").strip()
        if name:
            self._allowed_tools.add(name)

    def is_tool_allowed(self, tool_name: str) -> bool:
        return str(tool_name or "").strip() in self._allowed_tools

    def check(self, action: ActionType, target: str = "") -> PermissionDecision:
        """Check if an action is allowed.

        Rules are evaluated in reverse insertion order (custom first),
        and the first matching rule wins.
        """
        # Always check blocked commands first (hardcoded safety)
        if action in (ActionType.COMMAND_EXEC, ActionType.CODE_EXEC):
            if self._is_dangerous_command(target):
                self._denied_count += 1
                decision = PermissionDecision(
                    allowed=False,
                    requires_confirmation=False,
                    reason=f"Command blocked by safety policy: {target[:50]}",
                )
                self._record_audit(action, target, decision)
                return decision

        # Check write path restrictions
        if action in (ActionType.FILE_WRITE, ActionType.FILE_DELETE):
            if not self._is_writable_path(target):
                self._denied_count += 1
                decision = PermissionDecision(
                    allowed=False,
                    requires_confirmation=False,
                    reason=f"Path not in writable paths: {target}",
                )
                self._record_audit(action, target, decision)
                return decision

        # Evaluate rules (custom rules first, then mode defaults)
        for rule in list(self._rules):
            if rule.action == action and rule.matches(target or "*"):
                if not rule.allowed:
                    self._denied_count += 1
                    decision = PermissionDecision(
                        allowed=False,
                        requires_confirmation=False,
                        reason=f"Denied by rule: {rule.description}",
                        matched_rule=rule,
                    )
                    self._record_audit(action, target, decision)
                    return decision
                self._approved_count += 1
                decision = PermissionDecision(
                    allowed=True,
                    requires_confirmation=rule.requires_confirmation,
                    reason=f"Allowed by rule: {rule.description}",
                    matched_rule=rule,
                )
                self._record_audit(action, target, decision)
                return decision

        # Default: require confirmation for anything not explicitly allowed
        self._approved_count += 1
        decision = PermissionDecision(
            allowed=True,
            requires_confirmation=True,
            reason="No matching rule, requiring confirmation by default",
        )
        self._record_audit(action, target, decision)
        return decision

    def consume_one_shot(self, action: ActionType, target: str = "") -> bool:
        """Consume a matching one-shot allow at the final dispatch point.

        ``check()`` is a pure preflight operation and must not consume the
        rule: Runner/Executor call it several times before a tool is actually
        dispatched.  The executor calls this method only after all checks pass,
        immediately before invoking the tool.
        """
        for rule in list(self._rules):
            if (
                rule.one_shot
                and rule.allowed
                and rule.action == action
                and rule.matches(target or "*")
            ):
                try:
                    self._rules.remove(rule)
                    return True
                except ValueError:
                    return False
        return False

    @staticmethod
    def _audit_target(target: str) -> str:
        """Keep audit entries useful without retaining common secret values."""
        safe = re.sub(
            r"(?i)(api[_-]?key|token|password|secret)\s*[:=]\s*[^\s,;]+",
            r"\1=***",
            str(target or ""),
        )
        return safe[:240]

    def _record_audit(self, action: ActionType, target: str, decision: PermissionDecision) -> None:
        self._audit_log.append({
            "timestamp": time.time(),
            "action": action.value,
            "target": self._audit_target(target),
            "allowed": decision.allowed,
            "requires_confirmation": decision.requires_confirmation,
            "reason": decision.reason[:240],
        })
        # Keep memory bounded for long-running desktop sessions.
        if len(self._audit_log) > 500:
            del self._audit_log[:-500]

    def get_audit(self, limit: int = 50) -> list[dict[str, Any]]:
        """Return newest permission decisions first."""
        try:
            size = max(1, min(int(limit), 200))
        except (TypeError, ValueError):
            size = 50
        return list(reversed(self._audit_log[-size:]))

    def _is_dangerous_command(self, command: str) -> bool:
        """Check if a command matches known dangerous patterns."""
        dangerous_patterns = [
            r"rm\s+-rf\s+/",
            r"mkfs\b",
            r"dd\s+if=",
            r":\(\)\{.*:\|:&\s*\}",
            r"curl\s+.*\|\s*(?:ba)?sh",
            r"wget\s+.*\|\s*(?:ba)?sh",
            r"chmod\s+777\s+/",
            r">\s*/dev/sd",
            r"mv\s+.*\s+/(dev|proc|sys)",
            r"npm\s+publish",
            r"git\s+push\s+--force",
            r"docker\s+rm\s+-f\s+\w+",
        ]
        for pattern in dangerous_patterns:
            if re.search(pattern, command):
                return True

        # Check policy blocked commands
        for blocked in self.policy.blocked_commands:
            if fnmatch.fnmatch(command, blocked):
                return True

        return False

    def _resolve_write_target(self, path: str) -> Path:
        """Resolve a write target, treating relative paths as workspace-relative.

        The desktop sidecar's process cwd is the app bundle, not the user's
        workspace, so resolving ``foo.txt`` against cwd would wrongly deny
        legitimate workspace writes.
        """
        target = Path(path).expanduser()
        workspace = Path(self.workspace).expanduser()
        if not target.is_absolute():
            target = workspace / target
        return target.resolve()

    def _is_writable_path(self, path: str) -> bool:
        """Check if a path is within writable directories."""
        workspace_resolved = Path(self.workspace).expanduser().resolve()
        # In suggest and auto_edit modes, writes are allowed with confirmation
        # The path restriction only blocks writes to truly off-limits locations
        if self.mode in (PermissionMode.SUGGEST, PermissionMode.AUTO_EDIT):
            # Allow writes within workspace (confirmation handled by mode rules)
            if not path or path.startswith("/tmp") or path.startswith(tempfile.gettempdir()):
                return True
            try:
                resolved = self._resolve_write_target(path)
                return resolved.is_relative_to(workspace_resolved)
            except (ValueError, OSError):
                return True  # If we can't resolve, don't block

        if self.mode == PermissionMode.FULL_AUTO:
            # In full auto mode, restrict writes to workspace
            try:
                return self._resolve_write_target(path).is_relative_to(workspace_resolved)
            except (ValueError, OSError):
                return False

        if not self.policy.writable_paths:
            # No explicit writable paths = allow all (within workspace)
            try:
                return self._resolve_write_target(path).is_relative_to(workspace_resolved)
            except (ValueError, OSError):
                return True

        for wp in self.policy.writable_paths:
            full_wp = os.path.join(self.workspace, wp) if not os.path.isabs(wp) else wp
            if path.startswith(full_wp):
                return True

        return False

    def set_mode(self, mode: PermissionMode) -> None:
        """Change the permission mode."""
        self.mode = mode
        self._init_mode_rules()
        self._apply_policy()
        logger.info("Permission mode changed to: %s", mode.value)

    def get_status(self) -> dict[str, Any]:
        """Get current permission status."""
        return {
            "mode": self.mode.value,
            "rules_count": len(self._rules),
            "denied_count": self._denied_count,
            "approved_count": self._approved_count,
            "workspace": self.workspace,
            "writable_paths": self.policy.writable_paths or ["(workspace)"],
            "blocked_commands_count": len(self.policy.blocked_commands),
            "audit_count": len(self._audit_log),
            "recent_audit": self.get_audit(10),
        }

    def load_policy_file(self, path: str) -> bool:
        """Load a policy file; on any error keep the previous policy intact."""
        try:
            policy = PolicyFile.from_file(path)
            mode = self.mode
            if policy.mode:
                mode = PermissionMode(policy.mode)
        except (ValueError, TypeError) as exc:
            logger.warning("Failed to load policy file %s: %s", path, exc)
            return False
        self.policy = policy
        self.mode = mode
        self._init_mode_rules()
        self._apply_policy()
        return True
