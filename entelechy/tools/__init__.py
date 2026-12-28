"""Tool package initialization — registers all built-in tools."""
from __future__ import annotations

import logging
from datetime import datetime

from entelechy.tools.browser import (
    browser_click,
    browser_close,
    browser_extract,
    browser_fill,
    browser_navigate,
    browser_screenshot,
)
from entelechy.tools.code_execute import code_execute
from entelechy.tools.data_conversion import (
    csv_to_json,
    json_query,
    json_to_csv,
    xml_to_json,
    yaml_to_json,
)
from entelechy.tools.file_tools import (
    analyze_spreadsheet,
    describe_image,
    extract_archive,
    file_list,
    file_read,
    file_write,
    process_document,
    read_file,
)
from entelechy.tools.git_tools import (
    git_add,
    git_branch,
    git_commit,
    git_diff,
    git_log,
    git_show,
    git_stash,
    git_status,
)
from entelechy.tools.notification import send_alert, send_notification
from entelechy.tools.registry import ToolRegistry
from entelechy.tools.scheduling import cancel_task, list_tasks, run_task, schedule_task
from entelechy.tools.shell import shell_execute
from entelechy.tools.system_info import get_directory_tree, get_file_info, get_system_info
from entelechy.tools.text_processing import (
    text_detect_language,
    text_extract_entities,
    text_extract_keywords,
    text_summarize,
    text_translate,
)
from entelechy.tools.web_enhanced import (
    web_extract_structured,
    web_form_submit,
    web_interact,
    web_take_snapshot,
    web_wait_for_element,
)
from entelechy.tools.web_fetch import web_fetch
from entelechy.tools.web_search import web_search
from entelechy.tools.skill_tools import (
    skill_list,
    skill_search,
    skill_install,
    skill_uninstall,
    skill_update,
    skill_run,
)
from entelechy.tools.computer_use import (
    app_activate,
    computer_use_status,
    keyboard_hotkey,
    keyboard_type,
    mouse_click,
    mouse_drag,
    mouse_move,
    mouse_scroll,
    screen_capture,
    ui_action,
    ui_inspect,
    window_list,
)
from entelechy.tools.code_tools import (
    code_session_create,
    code_session_run,
    code_session_verify,
    code_session_pr,
    code_session_list,
    code_session_cleanup,
)
from entelechy.tools.voice_tools import voice_transcribe
from entelechy.tools.media_tools import (
    video_generate,
    model3d_generate,
)
from entelechy.tools.remote_tools import (
    remote_status,
    remote_pair,
    remote_set_mode,
    remote_qr,
    remote_push,
    remote_pull,
    remote_execute,
)
from entelechy.tools.gateway_tools import (
    gateway_status,
    gateway_send,
)

logger = logging.getLogger(__name__)


def register_builtin_tools(registry: ToolRegistry) -> None:
    """Register all built-in tools to the given registry."""
    # Tell ToolRegistry.register that these registers are built-in tools so
    # they receive explicit W03 metadata; cleared before returning below.
    registry._registering_builtins = True

    from entelechy.tools.builtin_browser_web_tools import register_browser_web_tools
    register_browser_web_tools(registry)

    from entelechy.tools.builtin_file_text_tools import register_file_text_tools
    register_file_text_tools(registry)

    from entelechy.tools.builtin_system_schedule_tools import register_system_schedule_tools
    register_system_schedule_tools(registry)

    from entelechy.tools.builtin_automation_git_tools import register_automation_git_tools
    register_automation_git_tools(registry)

    from entelechy.tools.builtin_office_memory_tools import register_office_memory_tools
    register_office_memory_tools(registry)

    from entelechy.tools.builtin_artifact_data_tools import register_artifact_data_tools
    register_artifact_data_tools(registry)

    from entelechy.tools.builtin_paper_agent_tools import register_paper_agent_tools
    register_paper_agent_tools(registry)

    from entelechy.tools.builtin_research_skill_tools import register_research_skill_tools
    register_research_skill_tools(registry)

    from entelechy.tools.builtin_code_media_tools import register_code_media_tools
    register_code_media_tools(registry)

    from entelechy.tools.builtin_computer_mcp_tools import register_computer_mcp_tools
    register_computer_mcp_tools(registry)
    from entelechy.tools.builtin_ptc_tools import register_ptc_tools
    register_ptc_tools(registry)

    # Phase 1 tool contract: explicit path fields for tools whose arguments are
    # not covered by the historical HardHarness key list.  HardHarness consumes
    # these fields so path safety follows the contract, not a name whitelist.
    _path_fields = {
        "file_read": ("path",),
        "file_write": ("path",),
        "file_list": ("path",),
        "read_file": ("file_path",),
        "process_document": ("file_path",),
        "analyze_spreadsheet": ("file_path",),
        "describe_image": ("file_path",),
        "extract_archive": ("archive_path", "extract_to"),
        "make_chart": ("data_path", "filename"),
        "duckdb_query": ("sources",),
        "screen_capture": ("path",),
        "artifact_export": ("target_dir", "filename"),
        "apply_patch": ("path",),
    }
    for _name, _fields in _path_fields.items():
        try:
            registry.get(_name).path_fields = tuple(_fields)
        except KeyError:
            continue

    from entelechy.tools.contract import apply_tool_contract

    apply_tool_contract(registry)

    registry._registering_builtins = False
    logger.info("All built-in tools registered (%d total)", len(registry.list_tools()))
