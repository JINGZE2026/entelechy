"""Built-in registration for the P1 programmatic tool calling tool (ptc_run)."""
from __future__ import annotations

from entelechy.tools.ptc import PTC_DEFAULT_MAX_CALLS, PTC_DEFAULT_TIMEOUT, PTC_TOOL_TIMEOUT, ptc_run
from entelechy.tools.registry import ToolRegistry


def register_ptc_tools(registry: ToolRegistry) -> None:
    @registry.register(
        name="ptc_run",
        description=(
            "Programmatic tool calling: run a small restricted Python script that orchestrates "
            "multiple read-only tool calls in one round trip. Scripts have no imports/file I/O; "
            "use call(tool, **kwargs) (or calls(tool, items)) to invoke allowed read-only tools "
            "(file_read, read_file, file_list, get_directory_tree, analyze_spreadsheet, "
            "duckdb_query, process_document, web_search, web_fetch, memory_search, skill_list, "
            "artifact_list, git_status, git_diff, git_log, ...), print() for captured stdout, "
            "and assign the final value to `result`. Each call returns {ok, tool, result|error}; "
            "returns result, per-call log, stdout, and all_ok."
        ),
        parameters={
            "type": "object",
            "properties": {
                "code": {
                    "type": "string",
                    "description": (
                        "Restricted Python script (assignments, loops, ifs, comprehensions, "
                        "functions, safe builtins, call/calls/print helpers); assign final output to result"
                    ),
                },
                "timeout": {
                    "type": "number",
                    "default": PTC_DEFAULT_TIMEOUT,
                    "description": "Overall timeout in seconds (default 30, max 120)",
                },
                "max_calls": {
                    "type": "integer",
                    "default": PTC_DEFAULT_MAX_CALLS,
                    "description": "Maximum inner tool call attempts (default 20, max 100)",
                },
            },
            "required": ["code"],
        },
        category="data",
        read_only=True,
        side_effect_scope="none",
        sandbox_requirement="none",
        requires_confirm=False,
        retry_policy="safe",
        idempotency_support=True,
        timeout=PTC_TOOL_TIMEOUT,
    )
    async def _ptc_run(**kwargs):
        return await ptc_run(
            code=kwargs.get("code", ""),
            timeout=kwargs.get("timeout", PTC_DEFAULT_TIMEOUT),
            max_calls=kwargs.get("max_calls", PTC_DEFAULT_MAX_CALLS),
            context=kwargs.get("context"),
        )
