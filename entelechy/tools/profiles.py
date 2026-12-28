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
PROFILE_COMPUTER = "computer"
PROFILE_ADMIN = "admin"
PROFILE_EXPERIMENTAL = "experimental"
VALID_PROFILES = {
    PROFILE_CORE,
    PROFILE_OFFICE,
    PROFILE_CODING,
    PROFILE_WEB,
    PROFILE_COMPUTER,
    PROFILE_ADMIN,
    PROFILE_EXPERIMENTAL,
    "all",
}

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

# P0 工具收敛：这些内置工具不再注册给模型（实现仍保留在 entelechy/tools/ 供内部调用，
# 智能体/API 可直接 import 函数）。下线原因见每组注释。
RETIRED_TOOLS: frozenset[str] = frozenset({
    # 定时任务两套并存：统一保留持久化的 automation_* 引擎
    "schedule_task", "list_tasks", "cancel_task", "run_scheduled_task",
    # 通知：保留 send_notification（桌面/邮件/webhook）与 gateway_send（IM 推送）
    "send_alert", "gateway_status",
    # 浏览器两套 WebBridge 接口：合并为 browser_interact 一个工具
    "web_interact", "web_form_submit", "web_wait_for_element", "web_take_snapshot",
    # 模型自带能力，纯占 schema 且易误触发
    "text_summarize", "text_extract_entities", "text_extract_keywords", "text_detect_language",
    "json_query", "csv_to_json", "yaml_to_json",
    # 手机配对/推送是 REST 内部接口，不是 Agent 能力
    "remote_status", "remote_pair", "remote_set_mode", "remote_qr",
    "remote_push", "remote_pull", "remote_execute",
    # 代码工作台入口已下线，worktree 链路没有 UI 承载
    "code_session_create", "code_session_run", "code_session_verify", "code_session_pr",
    "code_session_list", "code_session_cleanup",
    # 技能安装/卸载/更新走能力中心 UI，不交给模型
    "skill_install", "skill_uninstall", "skill_update",
})

# 重依赖外部程序或占位实现：仍注册，但不进入任何默认 profile，仅 experimental 显式启用。
EXPERIMENTAL_TOOLS: frozenset[str] = frozenset({
    "image_generate",
    "video_generate",
    "model3d_generate",
    "run_stata_analysis",
    "voice_transcribe",
})

# Read-only tools and their read scope.
READ_ONLY_SCOPES: dict[str, str] = {
    "browser_extract": "network_read",
    "browser_screenshot": "network_read",
    "web_search": "network_read",
    "web_fetch": "network_read",
    "file_read": "read",
    "read_file": "read",
    "file_list": "read",
    "process_document": "read",
    "analyze_spreadsheet": "read",
    "describe_image": "read",
    "get_system_info": "read",
    "get_file_info": "read",
    "get_directory_tree": "read",
    "automation_list": "read",
    "git_status": "read",
    "git_diff": "read",
    "git_log": "read",
    "git_show": "read",
    "skill_list": "read",
    "skill_search": "read",
    "mcp_list_tools": "network_read",
    "computer_use_status": "read",
    "window_list": "read",
    "ui_inspect": "read",
    "voice_transcribe": "read",
    "suggest_next": "none",
    "artifact_list": "read",
    "memory_search": "read",
    "duckdb_query": "read",
    "paper_outline": "none",
    "job_status": "read",
    "ptc_run": "none",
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
    # process / sandboxed execution
    "shell_execute": ("process", False),
    "code_execute": ("process", False),
    "run_python_analysis": ("process", False),
    "run_stata_analysis": ("process", False),
    "skill_run": ("process", False),
    "automation_run": ("process", False),
    # external / network side effects
    "image_generate": ("external_write", False),
    "video_generate": ("external_write", False),
    "model3d_generate": ("external_write", False),
    "send_notification": ("external_write", False),
    "gateway_send": ("external_write", False),
    "browser_click": ("network_write", False),
    "browser_fill": ("network_write", False),
    "browser_navigate": ("network_read", False),
    "browser_interact": ("network_write", False),
    "mcp_call_tool": ("network_write", False),
    # local state mutations
    "automation_create": ("state_write", False),
    "automation_delete": ("state_write", False),
    "browser_close": ("state_write", True),
    # delegation / agent-level orchestration
    "parallel_solve": ("delegation", False),
    "deep_research": ("delegation", False),
    # desktop control
    "screen_capture": ("desktop", False),
    "mouse_move": ("desktop", False),
    "mouse_click": ("desktop", False),
    "mouse_drag": ("desktop", False),
    "mouse_scroll": ("desktop", False),
    "keyboard_type": ("desktop", False),
    "keyboard_hotkey": ("desktop", False),
    "app_activate": ("desktop", False),
    "ui_action": ("desktop", False),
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
    "browser_interact",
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
    "mcp_list_tools",
    "mcp_call_tool",
    "suggest_next",
    "ptc_run",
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
}

WEB_TOOLS: set[str] = {
    "web_search",
    "web_fetch",
    "browser_navigate",
    "browser_click",
    "browser_fill",
    "browser_interact",
    "browser_screenshot",
    "browser_extract",
    "browser_close",
}

# Computer use (macOS GUI 直操)：看到屏幕 → 读界面元素 → 鼠标/键盘/窗口操作。
# 独立成 computer profile，不常驻 core；命中电脑/桌面/GUI 意图时自动升级，
# 也可用 tool_profile="computer" 显式启用。
COMPUTER_TOOLS: set[str] = {
    "computer_use_status",
    "screen_capture",
    "mouse_move",
    "mouse_click",
    "mouse_drag",
    "mouse_scroll",
    "keyboard_type",
    "keyboard_hotkey",
    "app_activate",
    "window_list",
    "ui_inspect",
    "ui_action",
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
        "Browser and web research tools (desktop native browser relay first)",
        frozenset(CORE_TOOLS | WEB_TOOLS),
    ),
    PROFILE_COMPUTER: ToolProfile(
        PROFILE_COMPUTER,
        "macOS desktop GUI control (screen capture, accessibility tree, mouse/keyboard/window)",
        frozenset(CORE_TOOLS | COMPUTER_TOOLS),
    ),
    PROFILE_ADMIN: ToolProfile(
        PROFILE_ADMIN,
        "All registered tools (admin/debug profile)",
        frozenset(),
    ),
    PROFILE_EXPERIMENTAL: ToolProfile(
        PROFILE_EXPERIMENTAL,
        "Heavy or placeholder tools (media generation, Stata) — opt-in only",
        frozenset(EXPERIMENTAL_TOOLS),
    ),
}


def profiles_for(name: str, category: str = "", source: str = "builtin") -> list[str]:
    """Return profiles containing the tool.

    Custom/runtime tools (MCP, evolved skills, registered test tools) default
    to ``core`` so they remain visible to the model.  ``admin`` always matches
    via the filter.
    """
    if source == "builtin" and name in EXPERIMENTAL_TOOLS:
        # 重依赖/占位工具：不因 category 落进 office/coding，只在显式 experimental 下可见。
        return [PROFILE_EXPERIMENTAL]
    profiles: list[str] = []
    if name in CORE_TOOLS or source != "builtin":
        profiles.append(PROFILE_CORE)
    if name in OFFICE_TOOLS or category in {"document", "analysis", "multimodal", "text", "data"}:
        profiles.append(PROFILE_OFFICE)
    if name in CODING_TOOLS or category in {"git", "code"}:
        profiles.append(PROFILE_CODING)
    if name in WEB_TOOLS or category == "browser":
        profiles.append(PROFILE_WEB)
    if name in COMPUTER_TOOLS or category == "computer_use":
        profiles.append(PROFILE_COMPUTER)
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
    PROFILE_COMPUTER: [
        (
            r"(?i)\b(?:computer\s*use|desktop\s*app|gui\s*automation|screen\s*capture|"
            r"screenshot|mouse|keyboard|double[- ]click|right[- ]click|accessibility\s*tree)\b",
            2,
        ),
        (
            r"截屏|屏幕录制|屏幕截图|桌面截图|全屏截图|桌面软件|桌面应用|桌面上的|屏幕上的|"
            r"图形界面|鼠标|键盘|双击|右键|拖拽|拖动|操作电脑|控制电脑|操作桌面|控制桌面|"
            r"点击.{0,10}(?:按钮|图标|菜单|选项|输入框|链接)|"
            r"(?:操作|切换|拖动|移动|调整|关闭|聚焦).{0,4}窗口|"
            r"(?:打开|操作|控制).{0,6}(?:系统设置|访达|备忘录|提醒事项|日历|邮件|微信客户端|"
            r"Finder|Safari|Excel|Word|PowerPoint|Photoshop|Figma)",
            2,
        ),
        # 弱信号：单独出现不足以升级 profile，只与同类弱信号叠加生效。
        (r"电脑|桌面|菜单栏|系统设置|访达|Finder|应用图标|菜单项", 1),
    ],
}

# Tie-break order when two profiles score equally.
_INTENT_PRIORITY = {
    PROFILE_CODING: 3, PROFILE_WEB: 2, PROFILE_OFFICE: 1, PROFILE_COMPUTER: 0,
}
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

    Budget defaults only fill missing values; explicit user config is never
    silently raised.  Coding tasks default to 45/80, others to 30/60.
    """
    base = str(policy.get("tool_profile") or PROFILE_CORE)
    exp = (explicit or "").strip().lower()
    selected = exp if exp in VALID_PROFILES else select_tool_profile(task, base)
    policy["tool_profile"] = selected
    default_iterations, default_tool_calls = (45, 80) if selected == PROFILE_CODING else (30, 60)
    try:
        if not policy.get("max_iterations"):
            policy["max_iterations"] = default_iterations
        if not policy.get("max_tool_calls"):
            policy["max_tool_calls"] = default_tool_calls
        if "auto_plan" not in policy:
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
