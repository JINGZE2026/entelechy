"""Tool metadata classification and profile definitions (W03).

Built-in tools are classified once here instead of editing 92 decorators.  Each
tool receives side-effect, retry, idempotency, sandbox and profile metadata.
Unknown custom tools default to the core profile; built-in tools missing from
the classification are flagged ``metadata_complete=False`` and must be fixed
rather than silently guessed.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

PROFILE_CORE = "core"
PROFILE_OFFICE = "office"
PROFILE_CODING = "coding"
PROFILE_WEB = "web"
PROFILE_ADMIN = "admin"
VALID_PROFILES = {PROFILE_CORE, PROFILE_OFFICE, PROFILE_CODING, PROFILE_WEB, PROFILE_ADMIN, "all"}

VALID_SIDE_EFFECT_SCOPES = {
    "none",
    "read",
    "network_read",
    "network_write",
    "workspace_write",
    "state_write",
    "external_write",
    "process",
    "desktop",
    "delegation",
    "unknown",
}
VALID_RETRY_POLICIES = {"safe", "idempotent", "manual", "never"}
VALID_SANDBOX_REQUIREMENTS = {"none", "workspace", "sandbox", "network", "desktop"}
# Populated after READ_ONLY_SCOPES / SIDE_EFFECT_TOOLS below.
BUILTIN_TOOL_NAMES: frozenset[str] = frozenset()

# Read-only tools and their read scope.
READ_ONLY_SCOPES: dict[str, str] = {
    "browser_extract": "network_read",
    "browser_screenshot": "network_read",
    "web_search": "network_read",
    "web_fetch": "network_read",
    "web_wait_for_element": "network_read",
    "web_take_snapshot": "network_read",
    "file_read": "read",
    "read_file": "read",
    "file_list": "read",
    "process_document": "read",
    "analyze_spreadsheet": "read",
    "describe_image": "read",
    "get_system_info": "read",
    "get_file_info": "read",
    "get_directory_tree": "read",
    "list_tasks": "read",
    "automation_list": "read",
    "git_status": "read",
    "git_diff": "read",
    "git_log": "read",
    "git_show": "read",
    "skill_list": "read",
    "skill_search": "read",
    "code_session_list": "read",
    "remote_status": "read",
    "remote_qr": "read",
    "gateway_status": "read",
    "computer_use_status": "read",
    "voice_transcribe": "read",
    "text_summarize": "none",
    "text_extract_entities": "none",
    "text_extract_keywords": "none",
    "text_detect_language": "none",
    "json_query": "none",
    "csv_to_json": "none",
    "json_to_csv": "none",
    "yaml_to_json": "none",
    "xml_to_json": "none",
    "suggest_next": "none",
    "artifact_list": "read",
    "memory_search": "read",
    "duckdb_query": "read",
    "paper_outline": "none",
    "job_status": "read",
}

# Side-effect tools: name -> (scope, idempotency_support).
SIDE_EFFECT_TOOLS: dict[str, tuple[str, bool]] = {
    # workspace writes
    "file_write": ("workspace_write", True),
    "extract_archive": ("workspace_write", False),
    "make_pptx": ("workspace_write", False),
    "make_docx": ("workspace_write", False),
    "make_xlsx": ("workspace_write", False),
    "make_html": ("workspace_write", False),
    "make_chart": ("workspace_write", True),
    "kernel_reset": ("state_write", True),
    "paper_build": ("workspace_write", True),
    "app_scaffold": ("workspace_write", True),
    "apply_patch": ("workspace_write", True),
    "app_check": ("process", False),
    "delegate_task": ("delegation", False),
    "spawn_job": ("delegation", False),
    "task_board": ("state_write", False),
    # W11/W12 versioned artifact toolchain exposed to the model
    "artifact_generate": ("workspace_write", False),
    "artifact_edit": ("workspace_write", False),
    "artifact_export": ("workspace_write", False),
    "artifact_verify": ("state_write", False),
    "memory_remember": ("state_write", False),
    "memory_forget": ("state_write", False),
    "artifact_handoff": ("desktop", False),
    "git_add": ("workspace_write", False),
    "git_commit": ("workspace_write", False),
    "git_branch": ("workspace_write", False),
    "git_stash": ("workspace_write", False),
    "skill_install": ("workspace_write", False),
    "skill_uninstall": ("workspace_write", False),
    "skill_update": ("workspace_write", False),
    "code_session_create": ("workspace_write", False),
    "code_session_cleanup": ("workspace_write", False),
    # process / sandboxed execution
    "shell_execute": ("process", False),
    "code_execute": ("process", False),
    "run_python_analysis": ("process", False),
    "run_stata_analysis": ("process", False),
    "skill_run": ("process", False),
    "code_session_run": ("process", False),
    "code_session_verify": ("process", False),
    "automation_run": ("process", False),
    "run_scheduled_task": ("process", False),
    "remote_execute": ("process", False),
    # external / network side effects
    "image_generate": ("external_write", False),
    "video_generate": ("external_write", False),
    "model3d_generate": ("external_write", False),
    "send_notification": ("external_write", False),
    "send_alert": ("external_write", False),
    "gateway_send": ("external_write", False),
    "remote_pair": ("external_write", False),
    "remote_set_mode": ("external_write", False),
    "remote_push": ("external_write", False),
    "remote_pull": ("external_write", False),
    "code_session_pr": ("external_write", False),
    "browser_click": ("network_write", False),
    "browser_fill": ("network_write", False),
    "browser_navigate": ("network_read", False),
    "web_interact": ("network_write", False),
    "web_form_submit": ("external_write", False),
    # local state mutations
    "schedule_task": ("state_write", False),
    "cancel_task": ("state_write", False),
    "automation_create": ("state_write", False),
    "automation_delete": ("state_write", False),
    "browser_close": ("state_write", True),
    # delegation / agent-level orchestration
    "parallel_solve": ("delegation", False),
    "deep_research": ("delegation", False),
    "spawn_background_task": ("state_write", False),
    # desktop control
    "screen_capture": ("desktop", False),
    "mouse_move": ("desktop", False),
    "mouse_click": ("desktop", False),
    "mouse_scroll": ("desktop", False),
    "keyboard_type": ("desktop", False),
    "keyboard_hotkey": ("desktop", False),
    "app_activate": ("desktop", False),
}

BUILTIN_TOOL_NAMES = frozenset(READ_ONLY_SCOPES) | frozenset(SIDE_EFFECT_TOOLS)

# Core profile is intentionally compact: roughly 30 tools.
CORE_TOOLS: set[str] = {
    "file_read",
    "read_file",
    "file_list",
    "file_write",
    "get_file_info",
    "get_directory_tree",
    "process_document",
    "analyze_spreadsheet",
    "describe_image",
    "web_search",
    "web_fetch",
    # B3: browser acceptance is part of the default toolset — web deliverables
    # must be opened, screenshotted and clicked through before delivery.
    "browser_navigate",
    "browser_screenshot",
    "browser_extract",
    "browser_click",
    "browser_fill",
    "browser_close",
    "shell_execute",
    "code_execute",
    "run_python_analysis",
    "duckdb_query",
    "make_chart",
    "kernel_reset",
    "paper_outline",
    "paper_build",
    "app_scaffold",
    "app_check",
    "apply_patch",
    "delegate_task",
    "spawn_job",
    "job_status",
    "task_board",
    "deep_research",
    "text_summarize",
    "text_extract_entities",
    "text_extract_keywords",
    "text_detect_language",
    "json_query",
    "csv_to_json",
    "json_to_csv",
    "yaml_to_json",
    "xml_to_json",
    "make_docx",
    "make_pptx",
    "make_xlsx",
    "make_html",
    "artifact_list",
    "artifact_generate",
    "artifact_edit",
    "artifact_verify",
    "artifact_export",
    "artifact_handoff",
    "memory_remember",
    "memory_search",
    "memory_forget",
    "git_status",
    "git_diff",
    "git_log",
    "git_show",
    "skill_list",
    "skill_search",
    "suggest_next",
}

OFFICE_TOOLS: set[str] = {
    "make_pptx",
    "make_docx",
    "make_xlsx",
    "make_html",
    "duckdb_query",
    "make_chart",
    "kernel_reset",
    "paper_outline",
    "paper_build",
    "artifact_list",
    "artifact_generate",
    "artifact_edit",
    "artifact_verify",
    "artifact_export",
    "artifact_handoff",
    "process_document",
    "analyze_spreadsheet",
    "describe_image",
    "image_generate",
    "video_generate",
    "model3d_generate",
    "text_summarize",
    "text_extract_entities",
    "text_extract_keywords",
    "text_detect_language",
    "json_query",
    "csv_to_json",
    "json_to_csv",
    "yaml_to_json",
    "xml_to_json",
}

CODING_TOOLS: set[str] = {
    "file_read",
    "read_file",
    "file_list",
    "file_write",
    "app_scaffold",
    "app_check",
    "apply_patch",
    "get_file_info",
    "get_directory_tree",
    "shell_execute",
    "code_execute",
    "git_status",
    "git_diff",
    "git_log",
    "git_show",
    "git_add",
    "git_commit",
    "git_branch",
    "git_stash",
    "run_python_analysis",
    "run_stata_analysis",
    "code_session_create",
    "code_session_run",
    "code_session_verify",
    "code_session_pr",
    "code_session_list",
    "code_session_cleanup",
}

WEB_TOOLS: set[str] = {
    "web_search",
    "web_fetch",
    "web_extract_structured",
    "web_interact",
    "web_form_submit",
    "web_wait_for_element",
    "web_take_snapshot",
    "browser_navigate",
    "browser_click",
    "browser_fill",
    "browser_screenshot",
    "browser_extract",
    "browser_close",
}


@dataclass(frozen=True)
class ToolProfile:
    name: str
    description: str
    tools: frozenset[str] = field(default_factory=frozenset)


TOOL_PROFILES: dict[str, ToolProfile] = {
    PROFILE_CORE: ToolProfile(
        PROFILE_CORE,
        "Default compact tool set for everyday local tasks",
        frozenset(CORE_TOOLS),
    ),
    PROFILE_OFFICE: ToolProfile(
        PROFILE_OFFICE,
        "Office/document generation and analysis tools",
        frozenset(CORE_TOOLS | OFFICE_TOOLS),
    ),
    PROFILE_CODING: ToolProfile(
        PROFILE_CODING,
        "Repository inspection, git and sandboxed coding tools",
        frozenset(CORE_TOOLS | CODING_TOOLS),
    ),
    PROFILE_WEB: ToolProfile(
        PROFILE_WEB,
        "Browser and web research tools",
        frozenset(CORE_TOOLS | WEB_TOOLS),
    ),
    PROFILE_ADMIN: ToolProfile(
        PROFILE_ADMIN,
        "All registered tools (admin/debug profile)",
        frozenset(),
    ),
}


def profiles_for(name: str, category: str = "", source: str = "builtin") -> list[str]:
    """Return profiles containing the tool.

    Custom/runtime tools (MCP, evolved skills, registered test tools) default
    to ``core`` so they remain visible to the model.  ``admin`` always matches
    via the filter.
    """
    profiles: list[str] = []
    if name in CORE_TOOLS or source != "builtin":
        profiles.append(PROFILE_CORE)
    if name in OFFICE_TOOLS or category in {"document", "analysis", "multimodal", "text", "data"}:
        profiles.append(PROFILE_OFFICE)
    if name in CODING_TOOLS or category in {"git", "code"}:
        profiles.append(PROFILE_CODING)
    if name in WEB_TOOLS or category == "browser":
        profiles.append(PROFILE_WEB)
    if not profiles:
        # Built-in tools outside the named profiles remain available via
        # the admin/all profile rather than silently bloating core.
        profiles.append(PROFILE_ADMIN)
    return sorted(set(profiles))


def resolve_tool_metadata(
    name: str,
    category: str = "general",
    requires_confirm: bool = False,
    source: str = "builtin",
) -> dict[str, Any]:
    """Resolve deterministic metadata for a tool registration."""
    if name in READ_ONLY_SCOPES:
        scope = READ_ONLY_SCOPES[name]
        read_only = True
        retry_policy = "safe"
        idempotency_support = True
    elif name in SIDE_EFFECT_TOOLS:
        scope, idempotency_support = SIDE_EFFECT_TOOLS[name]
        read_only = False
        retry_policy = "idempotent" if idempotency_support and scope == "workspace_write" else "manual"
    elif source != "builtin":
        # Custom runtime tools: conservative non-read-only state mutation.
        scope = "state_write" if not requires_confirm else "workspace_write"
        read_only = False
        retry_policy = "manual"
        idempotency_support = False
    else:
        # All built-in tools are classified above.  Unknown names reaching here
        # are runtime/custom tools registered through the same decorator; keep
        # them conservative (not read-only) rather than guessing read access.
        scope = "state_write" if not requires_confirm else "workspace_write"
        read_only = False
        retry_policy = "manual"
        idempotency_support = False

    if scope in {"read", "workspace_write"}:
        sandbox_requirement = "workspace"
    elif scope == "process":
        sandbox_requirement = "sandbox"
    elif scope in {"network_read", "network_write", "external_write"}:
        sandbox_requirement = "network"
    elif scope == "desktop":
        sandbox_requirement = "desktop"
    else:
        sandbox_requirement = "none"

    return {
        "read_only": read_only,
        "side_effect_scope": scope,
        "retry_policy": retry_policy,
        "idempotency_support": idempotency_support,
        "sandbox_requirement": sandbox_requirement,
        "tool_version": "1",
        "profiles": profiles_for(name, category, source),
        "metadata_complete": scope != "unknown",
    }


def estimate_schema_tokens(schemas: list[dict[str, Any]]) -> int:
    """Cheap deterministic token estimate (chars/4) used for budget checks."""
    text = json.dumps(schemas, ensure_ascii=False, sort_keys=True)
    return max(1, len(text) // 4)


_CODE_INTENT_RE = re.compile(
    r"(?i)("
    r"\b(?:bug|fix|refactor|pytest|unittest|vitest|npm|cargo|git|commit|diff|"
    r"pull request|pr|worktree|code|coding|function|class|api|backend|frontend|"
    r"build|compile|debug|traceback|exception|patch|regex|sql|repo|repository)\b"
    r"|代码|编程|函数|重构|调试|单元测试|"
    r"修复.{0,8}(?:问题|缺陷|bug|错误|失败|故障)|"
    r"实现.{0,10}(?:功能|接口|模块|页面|脚本|函数|组件|命令)|"
    r"修改.{0,8}(?:文件|代码|源码|仓库)|"
    r"工作树|提交|分支|合并|脚本|算法|编译|构建|类型错误|依赖冲突|"
    r"跑通测试|写.{0,4}测试|加.{0,4}测试"
    r")"
)

# Intent scoring (A1).  Strong signals weigh 2, weak signals weigh 1 and are
# only decisive together with a real signal of the same profile.  The previous
# single regex classified ANY task containing "报错/异常/堆栈/测试" as coding —
# e.g. "…用浏览器打开检查控制台无报错" (a web deliverable) lost the browser
# tools it needed.  Web and office intents were never detected at all.
_INTENT_RULES: dict[str, list[tuple[str, int]]] = {
    PROFILE_CODING: [
        (
            r"(?i)\b(?:bug|fix|refactor|pytest|unittest|vitest|npm|cargo|git|commit|diff|"
            r"pull request|pr|worktree|code|coding|function|class|api|backend|frontend|"
            r"build|compile|debug|traceback|exception|patch|regex|sql|repo|repository)\b",
            2,
        ),
        (
            r"代码|编程|函数|重构|调试|单元测试|工作树|提交|分支|合并|脚本|算法|编译|构建|"
            r"类型错误|依赖冲突",
            2,
        ),
        (r"修复.{0,8}(?:问题|缺陷|bug|错误|失败|故障)", 2),
        (r"实现.{0,10}(?:功能|接口|模块|页面|脚本|函数|组件|命令)", 2),
        (r"修改.{0,8}(?:文件|代码|源码|仓库)", 2),
        (r"跑通测试|写.{0,4}测试|加.{0,4}测试", 2),
        (r"(?:创建|开发|编写|实现).{0,12}(?:包|模块|库|类|命令行|cli|接口|服务)", 2),
        # Weak: a lone "报错/异常/堆栈/测试" is not a coding task, and neither
        # is a bare language mention ("用 python 分析 csv").
        (r"报错|异常|堆栈|测试", 1),
        (r"(?i)\b(?:python|node|java|golang|rust|typescript)\b", 1),
    ],
    PROFILE_WEB: [
        (
            r"(?i)\b(?:html|css|javascript|landing page|website|webpage|web page|browser|"
            r"console|dom|responsive|viewport)\b",
            2,
        ),
        (
            r"网页|网站|落地页|着陆页|前端页面|交互页面|静态页|单文件\s*html|浏览器|控制台|"
            r"响应式|汉堡菜单|手风琴|返回顶部",
            2,
        ),
    ],
    PROFILE_OFFICE: [
        (r"(?i)\b(?:docx|xlsx|pptx|word|excel|powerpoint|spreadsheet|slide deck)\b", 2),
        (r"(?i)word\s*文档|excel\s*工作簿|工作簿|幻灯片|演示文稿|\bppt\b", 2),
    ],
}

# Tie-break order when two profiles score equally.
_INTENT_PRIORITY = {PROFILE_CODING: 3, PROFILE_WEB: 2, PROFILE_OFFICE: 1}
_INTENT_THRESHOLD = 2


def score_task_intents(task: str) -> dict[str, int]:
    """Return per-profile intent scores for a task description."""
    text = str(task or "")
    return {
        profile: sum(weight for pattern, weight in rules if re.search(pattern, text))
        for profile, rules in _INTENT_RULES.items()
    }


def select_tool_profile(task: str, default: str = PROFILE_CORE) -> str:
    """Pick the right built-in tool profile for a task.

    Coding / web / office intents upgrade the default ``core`` profile so the
    matching tools (worktree + test gate, browser verification, media
    generation) are visible in the normal chat flow.  A profile is selected
    only when its intent score reaches the threshold, so incidental words
    ("控制台无报错") never hijack the tool set.  Explicit non-core profiles
    (office/web/admin/all) are preserved.
    """
    if default not in VALID_PROFILES or default in (PROFILE_ADMIN, "all"):
        return default
    if default != PROFILE_CORE:
        return default
    scores = score_task_intents(task)
    if not scores:
        return default
    profile, score = max(
        scores.items(), key=lambda kv: (kv[1], _INTENT_PRIORITY.get(kv[0], 0))
    )
    return profile if score >= _INTENT_THRESHOLD else default


def resolve_task_profile(task: str, policy: dict[str, Any], explicit: str | None = None) -> str:
    """Resolve & apply the per-task tool profile and budget into ``policy``.

    Mutates ``policy`` (tool_profile / step + tool budgets / auto_plan) and
    returns the chosen profile name. Used by the canonical Run creation path.

    Budgets (A1): every task gets at least 30 model turns / 60 tool calls —
    the old 15/50 default made multi-deliverable office/research tasks hit
    ``budget_exceeded`` while the file was already finished.  Coding keeps its
    larger 45/80 budget.
    """
    base = str(policy.get("tool_profile") or PROFILE_CORE)
    exp = (explicit or "").strip().lower()
    selected = exp if exp in VALID_PROFILES else select_tool_profile(task, base)
    policy["tool_profile"] = selected
    min_iterations, min_tool_calls = (45, 80) if selected == PROFILE_CODING else (30, 60)
    try:
        policy["max_iterations"] = max(int(policy.get("max_iterations") or 0), min_iterations)
        policy["max_tool_calls"] = max(int(policy.get("max_tool_calls") or 0), min_tool_calls)
        # auto_plan is now actually honoured by the runner (plan checkpoint).
        policy["auto_plan"] = True
    except (TypeError, ValueError):
        pass
    return selected


def filter_by_profile(specs: list[Any], profile: str | None) -> list[Any]:
    """Filter ToolSpec-like objects by profile name.

    ``None`` / ``admin`` / ``all`` returns everything.  Non-core profiles are
    additive over core.
    """
    if profile in (None, "", PROFILE_ADMIN, "all"):
        return list(specs)
    if profile not in VALID_PROFILES:
        raise ValueError(f"Unknown tool profile: {profile}")
    selected: list[Any] = []
    for spec in specs:
        spec_profiles = getattr(spec, "profiles", None) or profiles_for(
            getattr(spec, "name", ""),
            getattr(spec, "category", ""),
            getattr(spec, "source", "builtin"),
        )
        if profile == PROFILE_CORE:
            if PROFILE_CORE in spec_profiles:
                selected.append(spec)
        elif PROFILE_CORE in spec_profiles or profile in spec_profiles:
            selected.append(spec)
    return selected
