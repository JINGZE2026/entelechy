#!/usr/bin/env python3
"""Ratchet against architecture debt growth.

This does not claim the large modules are fully decomposed; it freezes the
current post-refactor ceilings so new work cannot silently keep growing them,
and blocks new production imports of the legacy ReActAgent.
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# (path, maximum lines) — lower these as modules are further extracted.
MAX_LINES: dict[str, int] = {
    "entelechy/api_server.py": 2300,
    "entelechy/api_artifacts.py": 400,
    "entelechy/api_automations_research_routes.py": 380,
    "entelechy/api_browser_media_routes.py": 410,
    "entelechy/api_capabilities_routes.py": 120,
    "entelechy/api_code_agent_routes.py": 200,
    "entelechy/api_config_llm_routes.py": 550,
    "entelechy/api_fs_terminal_routes.py": 545,
    "entelechy/api_gateway_routes.py": 120,
    "entelechy/api_memory_evolution_routes.py": 650,
    "entelechy/api_mcp_oauth_routes.py": 140,
    "entelechy/api_telemetry_routes.py": 120,
    "entelechy/api_memory_product_routes.py": 100,
    "entelechy/api_runs_goals_routes.py": 455,
    "entelechy/api_security.py": 30,
    "entelechy/api_session_persistence_routes.py": 85,
    "entelechy/api_sessions_history_routes.py": 105,
    "entelechy/api_task_permissions_index_routes.py": 590,
    "entelechy/core/db_migrations.py": 70,
    "entelechy/tools/__init__.py": 185,
    "entelechy/tools/contract.py": 75,
    "entelechy/tools/builtin_artifact_data_tools.py": 480,
    "entelechy/tools/builtin_automation_git_tools.py": 270,
    "entelechy/tools/builtin_browser_web_tools.py": 245,
    "entelechy/tools/builtin_code_media_tools.py": 315,
    "entelechy/tools/builtin_computer_mcp_tools.py": 305,
    "entelechy/tools/builtin_file_text_tools.py": 505,
    "entelechy/tools/builtin_office_memory_tools.py": 490,
    "entelechy/tools/builtin_paper_agent_tools.py": 555,
    "entelechy/tools/builtin_research_skill_tools.py": 215,
    "entelechy/tools/builtin_system_schedule_tools.py": 335,
    "entelechy/legacy/agent.py": 3275,
    "entelechy/legacy/prompts.py": 220,
    "entelechy/main.py": 2840,
    "entelechy/tools/document_gen.py": 2700,
    "entelechy/core/run_store.py": 2590,
    "entelechy/core/runner.py": 2410,
}

# Only the compatibility facade and top-level public exports may import the
# legacy ReActAgent module directly. Production call-sites go through
# entelechy.legacy.compat; new code must use NativeAgentRunner.
LEGACY_IMPORT_ALLOWLIST = {
    "entelechy/__init__.py",
    "entelechy/legacy/__init__.py",
}


# The compatibility facade has been retired: no production module may import
# it again. Legacy ReActAgent remains only behind top-level public exports.
COMPAT_IMPORT_ALLOWLIST: set[str] = set()


def _imports_module(path: Path, module: str) -> bool:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
    except SyntaxError:
        return True
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == module:
            return True
        if isinstance(node, ast.Import) and any(a.name == module for a in node.names):
            return True
    return False


def _imports_legacy_agent(path: Path) -> bool:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
    except SyntaxError:
        return True
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            if node.module == "entelechy.legacy.agent":
                return True
            if node.module == "entelechy.legacy" and any(a.name == "ReActAgent" for a in node.names):
                return True
        elif isinstance(node, ast.Import):
            if any(a.name == "entelechy.legacy.agent" for a in node.names):
                return True
    return False


def audit() -> list[str]:
    problems: list[str] = []
    for rel, limit in MAX_LINES.items():
        path = ROOT / rel
        if not path.is_file():
            problems.append(f"missing tracked module: {rel}")
            continue
        lines = path.read_text(encoding="utf-8").count("\n") + 1
        if lines > limit:
            problems.append(
                f"{rel}: {lines} lines exceeds architecture ceiling {limit}; "
                "extract a cohesive module instead of growing this file"
            )
    for path in sorted((ROOT / "entelechy").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if rel not in LEGACY_IMPORT_ALLOWLIST and _imports_legacy_agent(path):
            problems.append(
                f"{rel}: direct import of legacy ReActAgent is forbidden; "
                "use entelechy.legacy.compat (existing) or NativeAgentRunner (new code)"
            )
        if rel not in COMPAT_IMPORT_ALLOWLIST and _imports_module(path, "entelechy.legacy.compat"):
            problems.append(
                f"{rel}: new import of legacy.compat is forbidden; use NativeAgentRunner"
            )
    return problems


def main() -> int:
    problems = audit()
    if problems:
        for item in problems:
            print(f"ARCHITECTURE_GUARD_FAIL: {item}", file=sys.stderr)
        return 1
    print(
        f"ARCHITECTURE_GUARD_OK modules={len(MAX_LINES)} "
        f"legacy_importers={len(LEGACY_IMPORT_ALLOWLIST)} "
        f"compat_importers={len(COMPAT_IMPORT_ALLOWLIST)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
