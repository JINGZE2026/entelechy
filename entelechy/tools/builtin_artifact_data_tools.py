"""Artifact tools and sandboxed data-analysis tools.

Extracted from entelechy.tools.register_builtin_tools; call order preserves
the original tool registration order.
"""
from __future__ import annotations

from entelechy.tools.registry import ToolRegistry


def register_artifact_data_tools(registry: ToolRegistry) -> None:
    @registry.register(
        name="artifact_edit",
        description=(
            "Apply a partial edit to an existing DOCX/PPTX artifact and create a new immutable "
            "version. DOCX: operation=replace_paragraph with paragraph_index (1-based) or find, "
            "plus text (or find+replace). PPTX: operation=replace_slide_text with slide_index "
            "(1-based) and shape_index+text or find+replace."
        ),
        parameters={
            "type": "object",
            "properties": {
                "artifact_id": {"type": "string", "description": "Artifact id (art_...)"},
                "operation": {"type": "string", "enum": ["replace_paragraph", "replace_slide_text"], "description": "Edit operation"},
                "paragraph_index": {"type": "integer", "description": "DOCX paragraph index (1-based)"},
                "slide_index": {"type": "integer", "description": "PPTX slide index (1-based)"},
                "shape_index": {"type": "integer", "description": "Optional PPTX shape index (1-based)"},
                "find": {"type": "string", "description": "Text to locate"},
                "replace": {"type": "string", "description": "Replacement text for find"},
                "text": {"type": "string", "description": "Full replacement text"},
            },
            "required": ["artifact_id"],
        },
        category="document",
    )
    async def _artifact_edit(**kwargs):
        from entelechy.tools.artifact_tools import artifact_edit

        return await artifact_edit(
            artifact_id=kwargs.get("artifact_id", ""),
            operation=kwargs.get("operation"),
            paragraph_index=kwargs.get("paragraph_index"),
            find=kwargs.get("find"),
            replace=kwargs.get("replace"),
            text=kwargs.get("text"),
            slide_index=kwargs.get("slide_index"),
            shape_index=kwargs.get("shape_index"),
            context=kwargs.get("context"),
        )

    @registry.register(
        name="artifact_verify",
        description=(
            "Run the independent artifact verifier on the current version: openability, structure "
            "constraints, citation markers resolved to references, key numbers vs source facts. "
            "Persists verification and returns verdict/verified_success/failure_categories/checks; "
            "verified_success is separate from generation success and user acceptance."
        ),
        parameters={
            "type": "object",
            "properties": {
                "artifact_id": {"type": "string", "description": "Artifact id (art_...)"},
                "constraints": {"type": "object", "description": "Optional constraints (min_slides/min_paragraphs/required_sections/...)"},
                "expected_citations": {"type": "array", "items": {"type": "string"}, "description": "Optional expected citations/sources"},
                "expected_numbers": {"type": "array", "items": {"type": "string"}, "description": "Optional key numbers that must appear"},
                "source_text": {"type": "string", "description": "Optional source facts text for number consistency"},
                "strict_numbers": {"type": "boolean", "default": False, "description": "Fail on numbers absent from source_text"},
            },
            "required": ["artifact_id"],
        },
        category="document",
    )
    async def _artifact_verify(**kwargs):
        from entelechy.tools.artifact_tools import artifact_verify

        return await artifact_verify(
            artifact_id=kwargs.get("artifact_id", ""),
            expected_citations=kwargs.get("expected_citations"),
            expected_numbers=kwargs.get("expected_numbers"),
            source_text=kwargs.get("source_text"),
            strict_numbers=bool(kwargs.get("strict_numbers", False)),
            constraints=kwargs.get("constraints"),
            context=kwargs.get("context"),
        )

    @registry.register(
        name="artifact_export",
        description=(
            "Export the current artifact version to a local file inside the workspace (default "
            "workspace root) and return the exported real path, hash and size. Use the returned path "
            "verbatim in your final answer (never rewrite it as /workspace/...). If the target exists "
            "you get code=conflict with a hint: retry with overwrite=true or choose another filename."
        ),
        parameters={
            "type": "object",
            "properties": {
                "artifact_id": {"type": "string", "description": "Artifact id (art_...)"},
                "filename": {"type": "string", "description": "Optional exported filename"},
                "overwrite": {"type": "boolean", "default": False, "description": "Allow overwriting an existing export"},
                "target_dir": {"type": "string", "description": "Optional directory inside the workspace"},
            },
            "required": ["artifact_id"],
        },
        category="document",
    )
    async def _artifact_export(**kwargs):
        from entelechy.tools.artifact_tools import artifact_export

        return await artifact_export(
            artifact_id=kwargs.get("artifact_id", ""),
            filename=kwargs.get("filename"),
            overwrite=bool(kwargs.get("overwrite", False)),
            target_dir=kwargs.get("target_dir"),
            context=kwargs.get("context"),
        )

    @registry.register(
        name="artifact_handoff",
        description=(
            "Hand a complex artifact edit off to the OS default external editor. Requires user "
            "confirmation; set dry_run=true to only return the command without launching."
        ),
        parameters={
            "type": "object",
            "properties": {
                "artifact_id": {"type": "string", "description": "Artifact id (art_...)"},
                "dry_run": {"type": "boolean", "default": False, "description": "Return command without launching"},
            },
            "required": ["artifact_id"],
        },
        requires_confirm=True,
        category="document",
    )
    async def _artifact_handoff(**kwargs):
        from entelechy.tools.artifact_tools import artifact_handoff

        return await artifact_handoff(
            artifact_id=kwargs.get("artifact_id", ""),
            dry_run=bool(kwargs.get("dry_run", False)),
            context=kwargs.get("context"),
        )

    @registry.register(
        name="run_python_analysis",
        description=(
            "Run Python data analysis (numpy, pandas, scipy, statsmodels, sklearn, matplotlib) "
            "and return stdout + generated plots/data files as downloadable links. Use this for "
            "data analysis, statistics, regression, charts, or any computational work. "
            "Matplotlib Chinese fonts are preconfigured; any open figure is auto-saved at exit or "
            "plt.show() even without an explicit savefig(). Only files created by this run are "
            "returned. Data-analysis default (do NOT use code_execute for data analysis). "
            "Stateful kernel: variables/DataFrames you assign persist across calls in the same "
            "session, so turn 2 can reuse `df` from turn 1; code is syntax-checked before running "
            "and `WORKSPACE` (also in env ENTELECHY_WORKSPACE) points to the workspace root. "
            "If the user provided a CSV file, pass its path in 'input_data' so the code "
            "reads it via pd.read_csv('input_data.csv'); if it is Excel (.xlsx/.xls), pass its path "
            "and use pd.read_excel('input_data.xlsx') (or 'input_data.xls'); plain CSV text becomes "
            "input_data.csv. Use analyze_spreadsheet first to inspect sheets/columns/口径."
        ),
        parameters={
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "Python code to execute"},
                "filename": {"type": "string", "description": "Base name for auto-saved chart/output files"},
                "description": {"type": "string", "description": "Optional analysis description"},
                "input_data": {"type": "string", "description": "Optional CSV text, CSV path (input_data.csv) or Excel path (input_data.xlsx/.xls)"},
                "timeout": {"type": "integer", "default": 120, "description": "Execution timeout in seconds (5-600)"},
            },
            "required": ["code"],
        },
        category="analysis",
        # The tool exposes its own timeout argument (up to 600s); the generic
        # 60s registry default used to cut real analyses off mid-run.
        timeout=600.0,
    )
    async def _run_python_analysis(**kwargs):
        from entelechy.tools.document_gen import run_python_analysis
        return await run_python_analysis(
            code=kwargs.get("code", ""),
            filename=kwargs.get("filename", "analysis"),
            description=kwargs.get("description", ""),
            input_data=kwargs.get("input_data"),
            timeout=kwargs.get("timeout", 120),
            context=kwargs.get("context"),
        )

    @registry.register(
        name="duckdb_query",
        description=(
            "C8: SQL analytics over workspace data files (DuckDB engine when installed, "
            "SQLite fallback otherwise). Read-only single SELECT/WITH query. CSV/TSV/JSON/"
            "Excel files become tables named after the file stem; omit 'sources' to auto-load "
            "data files in the workspace. Returns columns/rows/row_count/tables. Prefer this "
            "over hand-written pandas for grouping, aggregation, pivot, joins and window stats."
        ),
        parameters={
            "type": "object",
            "properties": {
                "sql": {"type": "string", "description": "Single read-only SELECT/WITH SQL statement"},
                "sources": {
                    "description": "Optional data files: path string, list of paths, or mapping table_name -> path; default = workspace csv/tsv/json/xlsx files",
                    "anyOf": [
                        {"type": "string"},
                        {"type": "array", "items": {"type": "string"}},
                        {"type": "object", "additionalProperties": {"type": "string"}},
                    ],
                },
                "limit": {"type": "integer", "default": 200, "description": "Max rows returned (1-2000)"},
            },
            "required": ["sql"],
        },
        category="data",
    )
    async def _duckdb_query(**kwargs):
        from entelechy.tools.data_sql import query_data_sql

        context = kwargs.get("context") or {}
        return query_data_sql(
            str(kwargs.get("sql") or ""),
            sources=kwargs.get("sources"),
            limit=int(kwargs.get("limit") or 200),
            workspace=str(context.get("workspace") or ""),
        )

    @registry.register(
        name="make_chart",
        description=(
            "C8: declarative chart builder — build or edit a chart from a data file by "
            "parameters (chart_type=bar/barh/line/pie/scatter/hist/area, x, y, agg=sum/mean/"
            "count/median/min/max, group_by, title, top_n, filename, output=png|html). "
            "output=png saves a static image; output=html saves an interactive self-contained "
            "HTML chart with hover tooltips. No matplotlib code needed; call again with changed "
            "parameters to get an edited chart saved in the workspace."
        ),
        parameters={
            "type": "object",
            "properties": {
                "data_path": {"type": "string", "description": "CSV/TSV/Excel/JSON path in workspace"},
                "chart_type": {"type": "string", "enum": ["bar", "barh", "line", "pie", "scatter", "hist", "area"], "default": "bar"},
                "x": {"type": "string", "description": "Category / x-axis column"},
                "y": {"description": "Metric column name or list of names", "anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}]},
                "agg": {"type": "string", "enum": ["sum", "mean", "count", "median", "min", "max"], "default": "sum"},
                "group_by": {"type": "string", "description": "Optional series/group column"},
                "title": {"type": "string"},
                "xlabel": {"type": "string"},
                "ylabel": {"type": "string"},
                "filename": {"type": "string", "description": "Output filename (default chart_<x>_<y>_<type>.png|.html)"},
                "top_n": {"type": "integer", "default": 0, "description": "Keep top N categories (0=all)"},
                "output": {"type": "string", "enum": ["png", "html"], "default": "png", "description": "png=static image, html=interactive HTML chart"},
            },
            "required": ["data_path", "x"],
        },
        category="analysis",
    )
    async def _make_chart(**kwargs):
        from entelechy.tools.data_viz import make_chart

        context = kwargs.get("context") or {}
        return make_chart(
            data_path=str(kwargs.get("data_path") or ""),
            chart_type=str(kwargs.get("chart_type") or "bar"),
            x=str(kwargs.get("x") or ""),
            y=kwargs.get("y") or "",
            agg=str(kwargs.get("agg") or "sum"),
            group_by=kwargs.get("group_by") or None,
            title=str(kwargs.get("title") or ""),
            xlabel=str(kwargs.get("xlabel") or ""),
            ylabel=str(kwargs.get("ylabel") or ""),
            filename=str(kwargs.get("filename") or ""),
            top_n=int(kwargs.get("top_n") or 0),
            workspace=str(context.get("workspace") or ""),
            output=str(kwargs.get("output") or "png"),
        )

    @registry.register(
        name="kernel_reset",
        description=(
            "C8: clear the persisted analysis kernel state (variables/DataFrames) for the "
            "current session so the next run_python_analysis call starts from a clean namespace."
        ),
        parameters={
            "type": "object",
            "properties": {
                "session": {"type": "string", "description": "Optional explicit kernel session key"},
            },
        },
        category="analysis",
    )
    async def _kernel_reset(**kwargs):
        from entelechy.tools.document_gen import reset_kernel_state

        context = kwargs.get("context") or {}
        session_key = kwargs.get("session") or context.get("session_id") or context.get("run_id")
        return reset_kernel_state(str(session_key) if session_key else None)

    @registry.register(
        name="paper_outline",
        description=(
            "C9 paper pipeline step 1: generate a structured paper outline (sections with word "
            "budgets, purposes, citation targets, abstract points, writing rules). Pass the user "
            "task text as 'topic' (and optional 'sources' found by web_search/deep_research). "
            "Then write each section and assemble with paper_build."
        ),
        parameters={
            "type": "object",
            "properties": {
                "topic": {"type": "string", "description": "Paper topic or the full user task text"},
                "sections": {"type": "array", "items": {"type": "string"}, "description": "Required section names in order (optional; auto-detected from topic text)"},
                "sources": {"type": "array", "items": {"type": "object"}, "description": "Optional retrieved sources [{title,url,year}]"},
                "min_words": {"type": "integer", "default": 4000},
                "min_references": {"type": "integer", "default": 8},
            },
            "required": ["topic"],
        },
        category="document",
    )
    async def _paper_outline(**kwargs):
        from entelechy.core.paper_pipeline import build_outline, parse_sections_from_task

        topic = str(kwargs.get("topic") or "")
        sections = kwargs.get("sections") or parse_sections_from_task(topic) or None
        return build_outline(
            topic,
            sections=sections,
            sources=kwargs.get("sources"),
            min_words=int(kwargs.get("min_words") or 4000),
            min_references=int(kwargs.get("min_references") or 8),
        )

    @registry.register(
        name="paper_build",
        description=(
            "C9 paper pipeline final step: assemble title/abstract/keywords/sections (with optional "
            "bullets and table {headers,rows,caption})/references into a formatted docx (CJK fonts, "
            "headings, table grid, numbered references) and return citation audit + stats. "
            "Use [n] markers in paragraphs matching the 1-based references list; fix warnings and "
            "rebuild. Prefer this over raw make_docx for academic papers."
        ),
        parameters={
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "abstract": {"type": "string"},
                "keywords": {"anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}]},
                "authors": {"anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}]},
                "institution": {"type": "string"},
                "sections": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "heading": {"type": "string"},
                            "paragraphs": {"anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}]},
                            "bullets": {"type": "array", "items": {"type": "string"}},
                            "table": {"type": "object"},
                        },
                        "required": ["heading"],
                    },
                },
                "references": {
                    "type": "array",
                    "items": {"anyOf": [{"type": "string"}, {"type": "object"}]},
                    "description": "Reference list: strings or {text,url,year}; [n] in text maps to 1-based order",
                },
                "filename": {"type": "string", "description": "Output docx filename/path in workspace (default paper.docx)"},
            },
            "required": ["title", "sections"],
        },
        category="document",
    )
    async def _paper_build(**kwargs):
        from pathlib import Path as _Path

        from entelechy.core.paper_pipeline import build_paper_docx

        context = kwargs.get("context") or {}
        ws = _Path(str(context.get("workspace") or ".")).expanduser()
        filename = str(kwargs.get("filename") or "paper.docx").strip() or "paper.docx"
        if not filename.lower().endswith(".docx"):
            filename += ".docx"
        out_path = _Path(filename).expanduser()
        if not out_path.is_absolute():
            out_path = ws / out_path
        spec = {
            key: kwargs.get(key)
            for key in ("title", "abstract", "keywords", "authors", "institution", "sections", "references")
        }
        return build_paper_docx(spec, out_path)

    @registry.register(
        name="app_scaffold",
        description=(
            "C10 app development loop step 1: scaffold a runnable project in the workspace. "
            "kind=html (single-file app), python-cli (main.py + tests) or flask-api (app.py + tests). "
            "Returns created files, entry point, run command and next steps; then run app_check."
        ),
        parameters={
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["html", "python-cli", "flask-api"], "default": "html"},
                "name": {"type": "string", "description": "Project/app name (also default filename stem)"},
                "features": {"type": "array", "items": {"type": "string"}, "description": "Optional feature hints, e.g. persistence/localStorage"},
            },
            "required": ["kind"],
        },
        category="code",
    )
    async def _app_scaffold(**kwargs):
        from entelechy.tools.app_dev import scaffold_app

        context = kwargs.get("context") or {}
        return scaffold_app(
            str(kwargs.get("kind") or "html"),
            name=str(kwargs.get("name") or "app"),
            features=kwargs.get("features") or [],
            workspace=str(context.get("workspace") or ""),
        )

    @registry.register(
        name="app_check",
        description=(
            "C10 app development loop step 2: run whitelisted deterministic checks on the app in "
            "the workspace (py_compile, pytest if tests exist, node --check for JS, HTML structure "
            "and inline script syntax). Returns {ok, checks, errors, fix_hints}; fix reported "
            "errors and call again until ok=true before delivering."
        ),
        parameters={
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "Optional file/dir relative to workspace (default: whole workspace)"},
                "timeout": {"type": "integer", "default": 60, "description": "pytest timeout seconds"},
            },
        },
        category="code",
    )
    async def _app_check(**kwargs):
        from entelechy.tools.app_dev import check_app

        context = kwargs.get("context") or {}
        return check_app(
            str(kwargs.get("target") or ""),
            workspace=str(context.get("workspace") or ""),
            timeout=float(kwargs.get("timeout") or 60),
        )

    @registry.register(
        name="apply_patch",
        description=(
            "C10: apply unified-diff hunks to one file in the workspace (hunk-level accept). "
            "Pass 'patch' in unified diff format (@@ -a,b +c,d @@); optional 'hunks' (1-based list) "
            "applies only selected hunks. Path must stay inside the workspace; if any selected hunk "
            "does not match, nothing is written. Returns applied/skipped hunk numbers and line counts."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Target file path (relative to workspace)"},
                "patch": {"type": "string", "description": "Unified diff text with @@ hunks"},
                "hunks": {"type": "array", "items": {"type": "integer"}, "description": "Optional 1-based hunk indexes to accept"},
            },
            "required": ["path", "patch"],
        },
        category="code",
    )
    async def _apply_patch(**kwargs):
        from entelechy.tools.app_dev import apply_patch_hunks

        context = kwargs.get("context") or {}
        return apply_patch_hunks(
            str(kwargs.get("path") or ""),
            str(kwargs.get("patch") or ""),
            hunks=kwargs.get("hunks"),
            workspace=str(context.get("workspace") or ""),
        )
