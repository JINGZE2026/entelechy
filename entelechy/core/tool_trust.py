"""Trust classification for tool results and resumed runs."""
from __future__ import annotations

from typing import Any

# Tools whose output may carry external/untrusted instructions. Local
# workspace built-ins are trusted once the workspace itself is trusted.
TAINTING_TOOLS = frozenset({
    "web_search", "web_fetch", "deep_research", "browser_navigate",
    "browser_interact", "browser_click", "browser_fill", "browser_screenshot",
    "browser_extract", "mcp_call_tool", "mcp_list_tools", "memory_search",
    # P1 programmatic tool calling can orchestrate web_search/web_fetch, so its
    # aggregated output may carry external content and must taint the run.
    "ptc_run",
})


def tool_result_taints(tool_name: str) -> bool:
    """Whether a successful result from this tool should taint later actions."""
    if tool_name in TAINTING_TOOLS:
        return True
    try:
        from entelechy.tools.profiles import BUILTIN_TOOL_NAMES

        return tool_name not in BUILTIN_TOOL_NAMES
    except Exception:  # noqa: BLE001
        return True


def resume_taint_state(store: Any, run_id: str, context: dict[str, Any]) -> bool:
    """Recompute taint from persisted history instead of tainting on any tool row."""
    if bool(context.get("untrusted_content", False)):
        return True
    if any(
        bool(context.get(key))
        for key in (
            "attachment_context_text",
            "memory_context_text",
            "explicit_memory_text",
        )
    ):
        return True
    try:
        tool_messages = [
            m for m in store.get_transcript(run_id) if m.get("role") == "tool"
        ]
        if not tool_messages:
            return False
        invocations = {
            inv.get("invocation_id"): inv for inv in store.list_tool_invocations(run_id)
        }
        for message in tool_messages:
            inv = invocations.get(message.get("invocation_id"))
            if inv is None:
                return True
            if inv.get("status") != "succeeded":
                return True
            if tool_result_taints(str(inv.get("tool_name") or "")):
                return True
        return False
    except Exception:  # noqa: BLE001
        return True
