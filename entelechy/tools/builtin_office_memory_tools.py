"""Office document generation and explicit-memory tools.

Extracted from entelechy.tools.register_builtin_tools; call order preserves
the original tool registration order.
"""
from __future__ import annotations

from entelechy.tools.registry import ToolRegistry


def register_office_memory_tools(registry: ToolRegistry) -> None:
    from entelechy.tools import (
        git_branch,
        git_commit,
        git_show,
        git_stash,
    )

    @registry.register(
        name="git_commit",
        description="Commit staged changes with a message.",
        parameters={
            "type": "object",
            "properties": {
                "message": {
                    "type": "string",
                    "description": "Commit message",
                },
                "path": {
                    "type": "string",
                    "description": "Repository root path",
                },
            },
            "required": ["message"],
        },
        requires_confirm=True,
        category="git",
    )
    async def _git_commit(**kwargs):
        return await git_commit(**kwargs)

    @registry.register(
        name="git_branch",
        description="List branches and indicate current branch.",
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Repository root path",
                },
            },
        },
        category="git",
    )
    async def _git_branch(**kwargs):
        return await git_branch(**kwargs)

    @registry.register(
        name="git_show",
        description="Show commit details for a given ref (hash, branch, HEAD).",
        parameters={
            "type": "object",
            "properties": {
                "ref": {
                    "type": "string",
                    "default": "HEAD",
                    "description": "Git ref (commit hash, branch name, HEAD)",
                },
                "path": {
                    "type": "string",
                    "description": "Repository root path",
                },
            },
        },
        category="git",
    )
    async def _git_show(**kwargs):
        return await git_show(**kwargs)

    @registry.register(
        name="git_stash",
        description="Manage git stash (list, push, pop).",
        parameters={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["list", "push", "pop"],
                    "default": "list",
                    "description": "Stash action",
                },
                "path": {
                    "type": "string",
                    "description": "Repository root path",
                },
            },
        },
        category="git",
    )
    async def _git_stash(**kwargs):
        return await git_stash(**kwargs)

    # ---------------------------------------------------------------------------
    # Document Generation Tools (PPTX / DOCX / XLSX)
    # ---------------------------------------------------------------------------

    @registry.register(
        name="make_pptx",
        description=(
            "Generate a polished PowerPoint (.pptx) presentation from structured content and return a "
            "downloadable file link. Use this when the user wants slides, a deck, or a presentation. "
            "Pass 'slides' as a list of {title, layout?, bullets?, notes?} objects. 'image' layout accepts "
            "a local file path, http(s) URL, or data:image/...;base64 URI. 13 layouts: "
            "'bullets' (default), 'two-col' (bullets+right), 'table' (table{headers,rows}), "
            "'quote' (quote+quote_by), 'kpi' (kpis[{value,label,delta}]), 'steps' (steps[{title,desc}]), "
            "'cards' (cards[{icon,title,desc}]), 'compare' (compare[{feature,a,b}], col_a/col_b), "
            "'timeline' (timeline[{year,title,desc}]), 'chart' (chart{type:bar|line|pie|hbar,labels,values}), "
            "'image' (image{url,caption}), 'agenda' (agenda[str]), 'section' (number+subtitle). "
            "Choose a 'theme' from blue/green/gold/purple/slate/red; 'style' classic|center. "
            "The cover slide is generated automatically from title/subtitle: do NOT put a 封面/Cover "
            "slide in 'slides' (cover-like entries are skipped and counted in skipped_cover_slides); "
            "empty 谢谢/Thank you/Q&A closing slides are dropped too; total pages = 1 cover + len(slides). "
            "Design rules: for decks >=6 content slides keep 'bullets' under half the pages and mix "
            "agenda/section/kpi/timeline/steps/cards/compare/table/chart/quote layouts; each bullets "
            "slide <=5 short items (<=28 Chinese chars each). Dense bullet slides are auto-rendered as "
            "two columns; result includes design_audit and warnings when the layout mix is too flat. "
            "The output is automatically adopted as a versioned artifact and checked by the independent "
            "verifier; result includes artifact_id, verification and verified_success."
        ),
        parameters={
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Deck title (title slide)"},
                "slides": {
                    "type": "array",
                    "description": "List of slides. Each: {title, layout, bullets:[str], notes?, right?, table?, quote?, quote_by?, kpis?, steps?, cards?, compare?, timeline?, chart?, image?, agenda?, number?, subtitle?, kicker?}",
                    "items": {"type": "object"},
                },
                "author": {"type": "string", "default": "Entelechy", "description": "Author shown on title slide"},
                "theme": {"type": "string", "default": "blue", "enum": ["blue", "green", "gold", "purple", "slate", "red"], "description": "Color theme"},
                "subtitle": {"type": "string", "description": "Optional subtitle on cover slide"},
                "date_text": {"type": "string", "description": "Optional date string on cover slide"},
                "style": {"type": "string", "default": "classic", "enum": ["classic", "center"], "description": "Cover slide style"},
                "filename": {"type": "string", "description": "Optional output base filename saved under the generated directory (e.g. 'my_deck.pptx'); use artifact_export to move it into the workspace"},
                "constraints": {"type": "object", "description": "Optional verifier constraints, e.g. {min_slides: 4}"},
                "expected_citations": {"type": "array", "items": {"type": "string"}, "description": "Optional citation/source labels that must appear"},
                "expected_numbers": {"type": "array", "items": {"type": "string"}, "description": "Optional key numbers that must appear"},
                "source_text": {"type": "string", "description": "Optional source facts text for numeric consistency"},
                "strict_numbers": {"type": "boolean", "default": False, "description": "Fail on numbers absent from source_text"},
            },
            "required": ["title", "slides"],
        },
        category="document",
    )
    async def _make_pptx(**kwargs):
        from entelechy.tools.artifact_tools import attach_office_verification
        from entelechy.tools.document_gen import make_pptx

        result = await make_pptx(
            title=kwargs.get("title", "未命名演示"),
            slides=kwargs.get("slides") or [],
            author=kwargs.get("author", "Entelechy"),
            theme=kwargs.get("theme", "blue"),
            subtitle=kwargs.get("subtitle", ""),
            date_text=kwargs.get("date_text", ""),
            style=kwargs.get("style", "classic"),
            filename=kwargs.get("filename", ""),
            render_check=True,
        )
        return attach_office_verification(
            result,
            context=kwargs.get("context"),
            constraints=kwargs.get("constraints"),
            expected_citations=kwargs.get("expected_citations"),
            expected_numbers=kwargs.get("expected_numbers"),
            source_text=kwargs.get("source_text"),
            strict_numbers=bool(kwargs.get("strict_numbers", False)),
        )

    @registry.register(
        name="make_docx",
        description=(
            "Generate a Word (.docx) document from structured content and return a downloadable "
            "file link. Use this when the user wants a report, article, letter, or any Word doc. "
            "Pass 'sections' as a list of {heading, body, tables?, images?} or a free-form 'body' string. "
            "REAL TABLES: give each section 'tables': [{headers:[str], rows:[[...]], caption?}] "
            "(markdown pipe tables inside body strings also become native Word tables; use one or the other). "
            "Embed chart PNGs inside the Word file via section.images = [{path, caption?, width_cm?}] "
            "(or body item {type:'image', path, caption?}); relative paths resolve against generated dir "
            "and the workspace. A 参考文献/References section is audited: result.reference_audit reports "
            "total vs with_url, and warnings when entries lack URL/DOI. "
            "The output is automatically adopted as a versioned artifact and checked by the independent "
            "verifier (task-derived constraints/numbers are applied automatically when known); result "
            "includes artifact_id, verification and verified_success — if verified_success is false, fix "
            "the issues and regenerate instead of delivering."
        ),
        parameters={
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Document title"},
                "sections": {
                    "type": "array",
                    "description": "List of {heading, body, tables?, images?} sections. tables: [{headers:[str], rows:[[...]], caption?}] are rendered as native Word tables (caption becomes '表 N caption'). images: [str | {path, caption?, width_cm?}] embeds pictures into the docx (use for chart PNGs). body may also include {type:'table',headers,rows}, {type:'bullets',items} or {type:'image',path,caption?} items, or markdown pipe tables.",
                    "items": {"type": "object"},
                },
                "body": {"type": "string", "description": "Free-form body text (used if sections omitted)"},
                "filename": {"type": "string", "description": "Optional output base filename saved under the generated directory (e.g. 'my_paper.docx')"},
                "constraints": {"type": "object", "description": "Optional verifier constraints, e.g. {min_paragraphs: 3}"},
                "expected_citations": {"type": "array", "items": {"type": "string"}, "description": "Optional citation/source labels that must appear"},
                "expected_numbers": {"type": "array", "items": {"type": "string"}, "description": "Optional key numbers that must appear"},
                "source_text": {"type": "string", "description": "Optional source facts text for numeric consistency"},
                "strict_numbers": {"type": "boolean", "default": False, "description": "Fail on numbers absent from source_text"},
            },
            "required": ["title"],
        },
        category="document",
    )
    async def _make_docx(**kwargs):
        from entelechy.tools.artifact_tools import attach_office_verification
        from entelechy.tools.document_gen import make_docx

        result = await make_docx(
            title=kwargs.get("title", "未命名文档"),
            sections=kwargs.get("sections"),
            body=kwargs.get("body"),
            filename=kwargs.get("filename", ""),
            workspace=str(((kwargs.get("context") or {}).get("workspace") or "")) or None,
            render_check=True,
        )
        return attach_office_verification(
            result,
            context=kwargs.get("context"),
            constraints=kwargs.get("constraints"),
            expected_citations=kwargs.get("expected_citations"),
            expected_numbers=kwargs.get("expected_numbers"),
            source_text=kwargs.get("source_text"),
            strict_numbers=bool(kwargs.get("strict_numbers", False)),
        )

    @registry.register(
        name="make_xlsx",
        description=(
            "Generate an Excel (.xlsx) workbook and return a downloadable file link. Use this "
            "when the user wants a spreadsheet or table — do NOT fall back to code_execute for "
            "formulas/charts. Either pass 'sheets' (list of {name, headers?, rows?, charts?, "
            "col_formats?, cond_formats?, freeze?, filter?}) or a single table via 'headers' + "
            "'rows'. Rows cells starting with '=' (or {formula:'SUM(B2:B10)'}) are written as real "
            "Excel formulas. 'charts': [{type: bar|hbar|line|pie|doughnut|area, title?, values: "
            "['列名'或'A1:B9'], categories: '列名', anchor?}] create native editable charts. "
            "'col_formats': {'列名': '#,##0.00'|'0.0%'}; 'cond_formats': [{col:'列名'或range, "
            "type:'color_scale'|'data_bar'}]. Headers get frozen + auto-filter by default. "
            "The output is automatically verified; if verified_success is false, fix and regenerate."
        ),
        parameters={
            "type": "object",
            "properties": {
                "sheets": {
                    "type": "array",
                    "description": "List of {name, headers?, rows?, charts?, col_formats?, cond_formats?, freeze?, filter?} sheets",
                    "items": {"type": "object"},
                },
                "headers": {
                    "type": "array",
                    "description": "Column headers for a single-table workbook",
                    "items": {"type": "string"},
                },
                "rows": {
                    "type": "array",
                    "description": "Row data (list of lists) for a single-table workbook; '=...' strings become formulas",
                    "items": {"type": "array"},
                },
                "charts": {
                    "type": "array",
                    "description": "Native charts for a single-table workbook: [{type, title?, values, categories?, anchor?}]",
                    "items": {"type": "object"},
                },
                "filename": {"type": "string", "default": "table", "description": "Base filename"},
                "constraints": {"type": "object", "description": "Optional verifier constraints, e.g. {min_rows: 10, required_sheets: ['销售']}"},
                "expected_citations": {"type": "array", "items": {"type": "string"}, "description": "Optional citation/source labels that must appear"},
                "expected_numbers": {"type": "array", "items": {"type": "string"}, "description": "Optional key numbers that must appear"},
                "source_text": {"type": "string", "description": "Optional source facts text for numeric consistency"},
                "strict_numbers": {"type": "boolean", "default": False, "description": "Fail on numbers absent from source_text"},
            },
        },
        category="document",
    )
    async def _make_xlsx(**kwargs):
        from entelechy.tools.artifact_tools import attach_office_verification
        from entelechy.tools.document_gen import make_xlsx

        result = await make_xlsx(
            sheets=kwargs.get("sheets"),
            headers=kwargs.get("headers"),
            rows=kwargs.get("rows"),
            filename=kwargs.get("filename", "table"),
            charts=kwargs.get("charts"),
        )
        return attach_office_verification(
            result,
            context=kwargs.get("context"),
            constraints=kwargs.get("constraints"),
            expected_citations=kwargs.get("expected_citations"),
            expected_numbers=kwargs.get("expected_numbers"),
            source_text=kwargs.get("source_text"),
            strict_numbers=bool(kwargs.get("strict_numbers", False)),
        )

    @registry.register(
        name="make_html",
        description=(
            "Generate a standalone HTML webpage and return a downloadable link. Use this when "
            "the user wants a webpage, landing page, report page, or any HTML file. "
            "Pass 'title' and 'body' (HTML content). Optionally pass 'css' for custom styling. "
            "Result includes web_verification (inline script syntax preflight); if ok=false, fix errors "
            "and regenerate before delivering."
        ),
        parameters={
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Page title"},
                "body": {"type": "string", "description": "HTML body content"},
                "css": {"type": "string", "description": "Optional custom CSS"},
                "filename": {"type": "string", "description": "Optional output filename"},
            },
            "required": ["title", "body"],
        },
        category="document",
    )
    async def _make_html(**kwargs):
        from entelechy.tools.artifact_tools import attach_office_verification
        from entelechy.tools.document_gen import make_html

        result = await make_html(
            title=kwargs.get("title", "未命名页面"),
            body=kwargs.get("body", ""),
            css=kwargs.get("css"),
            filename=kwargs.get("filename"),
        )
        return attach_office_verification(result, context=kwargs.get("context"))

    @registry.register(
        name="memory_remember",
        description=(
            "Save a durable memory that will be injected into future runs in the same workspace "
            "(user preferences, corrections, project context). Use when the user states a lasting "
            "preference/rule or corrects you, so future sessions remember it."
        ),
        parameters={
            "type": "object",
            "properties": {
                "content": {"type": "string", "description": "The fact/preference/rule to remember"},
                "kind": {"type": "string", "enum": ["preference", "correction", "project_context"], "default": "preference"},
                "project": {"type": "string", "description": "Optional workspace/project scope"},
            },
            "required": ["content"],
        },
        category="memory",
    )
    async def _memory_remember(**kwargs):
        from entelechy.tools.memory_tools import memory_remember

        return await memory_remember(
            content=kwargs.get("content", ""),
            kind=kwargs.get("kind", "preference"),
            project=kwargs.get("project", ""),
            context=kwargs.get("context"),
        )

    @registry.register(
        name="memory_search",
        description="Search saved explicit memories (preferences/corrections/project context) for the current workspace.",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search keywords"},
                "limit": {"type": "integer", "default": 5, "description": "Max results"},
            },
            "required": ["query"],
        },
        category="memory",
    )
    async def _memory_search(**kwargs):
        from entelechy.tools.memory_tools import memory_search

        return await memory_search(
            query=kwargs.get("query", ""),
            limit=kwargs.get("limit", 5),
            context=kwargs.get("context"),
        )

    @registry.register(
        name="memory_forget",
        description="Delete an explicit memory by memory_id, or by query (best match). Use when the user asks to forget a preference/fact.",
        parameters={
            "type": "object",
            "properties": {
                "memory_id": {"type": "string", "description": "Exact memory id"},
                "query": {"type": "string", "description": "Fallback: delete the best matching memory"},
                "hard": {
                    "type": "boolean",
                    "default": False,
                    "description": "True: irreversibly purge memory and versions; False: tombstone only",
                },
            },
        },
        category="memory",
    )
    async def _memory_forget(**kwargs):
        from entelechy.tools.memory_tools import memory_forget

        return await memory_forget(
            memory_id=kwargs.get("memory_id", ""),
            query=kwargs.get("query", ""),
            hard=bool(kwargs.get("hard", False)),
            context=kwargs.get("context"),
        )

    # ---------------------------------------------------------------------------
    # Versioned Artifact Tools (W11/W12) — model-callable deliverable pipeline
    # ---------------------------------------------------------------------------

    @registry.register(
        name="artifact_list",
        description=(
            "List recent versioned deliverable artifacts with latest version, verified_success "
            "and user_accepted state. Use before editing/verifying/exporting existing artifacts."
        ),
        parameters={
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "default": 20, "description": "Maximum artifacts to return"},
            },
        },
        category="document",
    )
    async def _artifact_list(**kwargs):
        from entelechy.tools.artifact_tools import artifact_list

        return await artifact_list(
            limit=int(kwargs.get("limit", 20) or 20),
            context=kwargs.get("context"),
        )

    @registry.register(
        name="artifact_generate",
        description=(
            "Generate a versioned DOCX/PPTX deliverable from a structured spec using built-in "
            "templates with automatic citations/references. Templates: docx report|memo|brief; "
            "pptx briefing|executive|review. Spec: {title, subtitle?, author?, sections?: "
            "[{heading, paragraphs?/body?/bullets?, table?{headers,rows}, citations?}]} for docx; "
            "{title, subtitle?, author?, slides?: [{title, layout?, bullets?, notes?, table?, "
            "quote?/quote_by?, kpis?, chart?{type,labels,values,values2?,series_names?,title}, "
            "agenda?, steps?, cards?, image?}], citations?: [...]} for pptx. PPTX layouts: "
            "bullets (default), section, quote, table, image, chart, kpi, agenda/toc, steps, cards. "
            "DOCX bodies support markdown bullet/numbered lists, **bold**, [text](url) links and "
            "| markdown tables |. Returns artifact_id, version, path/uri, lineage and capabilities. "
            "Follow with artifact_verify."
        ),
        parameters={
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["docx", "pptx"], "description": "Artifact kind"},
                "spec": {"type": "object", "description": "Structured document/deck spec"},
                "template": {"type": "string", "description": "Optional template id (report/memo/brief or briefing/executive/review)"},
                "source_files": {"type": "array", "items": {"type": "string"}, "description": "Optional source attachment names/ids"},
                "filename": {"type": "string", "description": "Optional base filename (no path)"},
            },
            "required": ["kind", "spec"],
        },
        category="document",
    )
    async def _artifact_generate(**kwargs):
        from entelechy.tools.artifact_tools import artifact_generate

        return await artifact_generate(
            kind=kwargs.get("kind", ""),
            spec=kwargs.get("spec") or {},
            template=kwargs.get("template"),
            source_files=kwargs.get("source_files"),
            filename=kwargs.get("filename"),
            context=kwargs.get("context"),
        )
