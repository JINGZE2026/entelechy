"""File, document, text and data conversion tools.

Extracted from entelechy.tools.register_builtin_tools; call order preserves
the original tool registration order.
"""
from __future__ import annotations

from entelechy.tools.registry import ToolRegistry


def register_file_text_tools(registry: ToolRegistry) -> None:
    from entelechy.tools import (
        analyze_spreadsheet,
        code_execute,
        csv_to_json,
        describe_image,
        extract_archive,
        file_list,
        file_read,
        file_write,
        json_query,
        process_document,
        read_file,
        shell_execute,
        text_detect_language,
        text_extract_entities,
        text_extract_keywords,
        text_summarize,
        web_fetch,
        yaml_to_json,
    )

    @registry.register(
        name="file_read",
        description="Read contents of a text file within the workspace.",
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "File path (relative or absolute, jailed to workspace)",
                },
                "offset": {
                    "type": "integer",
                    "default": 0,
                    "description": "Line offset to start reading",
                },
                "limit": {
                    "type": "integer",
                    "default": 1000,
                    "description": "Max lines to read",
                },
            },
            "required": ["path"],
        },
        category="filesystem",
    )
    async def _file_read(**kwargs):
        return await file_read(**kwargs)

    @registry.register(
        name="file_write",
        description=(
            "Write or overwrite a file within the workspace. For .html/.htm/.js/.mjs files "
            "the result includes web_verification (inline script syntax check via Node when available); "
            "if ok=false you must fix the reported errors and write again before delivering."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "File path (relative or absolute, jailed to workspace)",
                },
                "content": {
                    "type": "string",
                    "description": "Text content to write",
                },
                "mode": {
                    "type": "string",
                    "enum": ["write", "append"],
                    "default": "write",
                    "description": "Write mode",
                },
            },
            "required": ["path", "content"],
        },
        requires_confirm=True,
        category="filesystem",
    )
    async def _file_write(**kwargs):
        return await file_write(**kwargs)

    @registry.register(
        name="file_list",
        description="List files in a directory within the workspace.",
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "default": ".",
                    "description": "Directory path",
                },
                "pattern": {
                    "type": "string",
                    "default": "*",
                    "description": "Glob pattern filter",
                },
                "recursive": {
                    "type": "boolean",
                    "default": False,
                    "description": "Search recursively",
                },
            },
        },
        category="filesystem",
    )
    async def _file_list(**kwargs):
        return await file_list(**kwargs)

    @registry.register(
        name="code_execute",
        description="Execute Python code in a sandboxed subprocess with AST safety checks.",
        parameters={
            "type": "object",
            "properties": {
                "code": {
                    "type": "string",
                    "description": "Python source code to execute",
                },
                "language": {
                    "type": "string",
                    "default": "python",
                    "description": "Programming language (only python supported)",
                },
                "timeout": {
                    "type": "number",
                    "default": 30.0,
                    "description": "Execution timeout in seconds",
                },
            },
            "required": ["code"],
        },
        requires_confirm=True,
        category="execution",
        cancelable=True,
    )
    async def _code_execute(**kwargs):
        return await code_execute(**kwargs)

    @registry.register(
        name="web_fetch",
        description=(
            "Fetch a web page by URL and return its main text content. Handles UTF-8/GBK HTML "
            "charsets automatically. For PDF links (research reports, papers), pass allow_pdf=true "
            "to extract PDF text with page markers."
        ),
        parameters={
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "URL to fetch",
                },
                "max_length": {
                    "type": "integer",
                    "default": 1000000,
                    "description": "Maximum content length to return in characters",
                },
                "allow_pdf": {
                    "type": "boolean",
                    "default": False,
                    "description": "Allow downloading PDF URLs and extracting text (PyMuPDF)",
                },
            },
            "required": ["url"],
        },
        category="information",
    )
    async def _web_fetch(**kwargs):
        from entelechy.tools.search_cache import cached_call

        key_payload = {
            k: kwargs.get(k) for k in ("url", "max_length", "main_only", "allow_pdf")
        }
        return await cached_call("web_fetch", key_payload, lambda: web_fetch(**kwargs))

    @registry.register(
        name="shell_execute",
        description="Execute a shell command safely. Commands are checked against a blocklist and risk-assessed before execution.",
        parameters={
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": "Shell command to execute",
                },
                "timeout": {
                    "type": "number",
                    "default": 30.0,
                    "description": "Execution timeout in seconds",
                },
                "cwd": {
                    "type": "string",
                    "description": "Working directory for the command",
                },
            },
            "required": ["command"],
        },
        requires_confirm=True,
        category="execution",
    )
    async def _shell_execute(**kwargs):
        return await shell_execute(**kwargs)

    # New file processing tools

    @registry.register(
        name="read_file",
        description="Intelligently read file content, supporting various formats (PDF, DOCX, XLSX, CSV, PPTX, images, archives, JSON, XML, YAML, etc.). Automatically detects file type and extracts content appropriately.",
        parameters={
            "type": "object",
            "properties": {
                "file_path": {
                    "type": "string",
                    "description": "Path to the file to read",
                },
            },
            "required": ["file_path"],
        },
        category="filesystem",
    )
    async def _read_file(**kwargs):
        return await read_file(**kwargs)

    @registry.register(
        name="extract_archive",
        description="Extract archive file (ZIP, RAR, 7Z, TAR, GZ) and process its contents. Automatically extracts all files and returns their content.",
        parameters={
            "type": "object",
            "properties": {
                "archive_path": {
                    "type": "string",
                    "description": "Path to the archive file",
                },
                "extract_to": {
                    "type": "string",
                    "description": "Directory to extract to (optional, defaults to uploads/extracted_*)",
                },
            },
            "required": ["archive_path"],
        },
        category="filesystem",
    )
    async def _extract_archive(**kwargs):
        return await extract_archive(**kwargs)

    @registry.register(
        name="process_document",
        description="Process document file (PDF, DOCX) and extract text, tables, and metadata. Optionally follow an instruction (e.g., 'summarize', 'extract key points').",
        parameters={
            "type": "object",
            "properties": {
                "file_path": {
                    "type": "string",
                    "description": "Path to the document file",
                },
                "instruction": {
                    "type": "string",
                    "description": "Instruction for processing (optional, e.g., 'summarize', 'extract key points')",
                },
            },
            "required": ["file_path"],
        },
        category="filesystem",
    )
    async def _process_document(**kwargs):
        return await process_document(**kwargs)

    @registry.register(
        name="analyze_spreadsheet",
        description=(
            "Profile a spreadsheet (XLSX/XLS/CSV): reads ALL sheets (CSV auto-detects "
            "UTF-8/GB18030), returns shape, column types, missing rates, numeric describe "
            "(mean/std/quartiles), categorical top values, strong correlations and preview "
            "rows. Use this first to inspect data structure/columns, then run_python_analysis "
            "for regressions, tests and charts."
        ),
        parameters={
            "type": "object",
            "properties": {
                "file_path": {
                    "type": "string",
                    "description": "Path to the spreadsheet file",
                },
                "instruction": {
                    "type": "string",
                    "description": "Instruction for analysis (optional, e.g., 'generate report', 'find trends')",
                },
            },
            "required": ["file_path"],
        },
        category="filesystem",
    )
    async def _analyze_spreadsheet(**kwargs):
        return await analyze_spreadsheet(**kwargs)

    @registry.register(
        name="describe_image",
        description="Describe image content. Analyzes image metadata and prepares it for vision model processing.",
        parameters={
            "type": "object",
            "properties": {
                "file_path": {
                    "type": "string",
                    "description": "Path to the image file",
                },
                "instruction": {
                    "type": "string",
                    "default": "Describe this image in detail",
                    "description": "Instruction for image description",
                },
            },
            "required": ["file_path"],
        },
        category="multimodal",
    )
    async def _describe_image(**kwargs):
        return await describe_image(**kwargs)

    # ---------------------------------------------------------------------------
    # Text Processing Tools
    # ---------------------------------------------------------------------------

    @registry.register(
        name="text_summarize",
        description="Summarize text content. Extracts key points and creates a concise summary.",
        parameters={
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "Text to summarize",
                },
                "max_length": {
                    "type": "integer",
                    "default": 200,
                    "description": "Maximum summary length in words",
                },
                "focus": {
                    "type": "string",
                    "description": "Optional focus area for summarization",
                },
            },
            "required": ["text"],
        },
        category="text",
    )
    async def _text_summarize(**kwargs):
        return await text_summarize(**kwargs)

    @registry.register(
        name="text_extract_entities",
        description="Extract named entities from text (emails, URLs, phone numbers, etc.).",
        parameters={
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "Text to extract entities from",
                },
                "entity_types": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of entity types to extract (e.g., ['emails', 'urls'])",
                },
            },
            "required": ["text"],
        },
        category="text",
    )
    async def _text_extract_entities(**kwargs):
        return await text_extract_entities(**kwargs)

    @registry.register(
        name="text_extract_keywords",
        description="Extract keywords from text using frequency analysis.",
        parameters={
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "Text to extract keywords from",
                },
                "max_keywords": {
                    "type": "integer",
                    "default": 10,
                    "description": "Maximum number of keywords to return",
                },
            },
            "required": ["text"],
        },
        category="text",
    )
    async def _text_extract_keywords(**kwargs):
        return await text_extract_keywords(**kwargs)

    @registry.register(
        name="text_detect_language",
        description="Detect the language of text.",
        parameters={
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "Text to detect language from",
                },
            },
            "required": ["text"],
        },
        category="text",
    )
    async def _text_detect_language(**kwargs):
        return await text_detect_language(**kwargs)

    # ---------------------------------------------------------------------------
    # Data Conversion Tools
    # ---------------------------------------------------------------------------

    @registry.register(
        name="json_query",
        description="Query JSON data using dot notation (e.g., 'users[0].name').",
        parameters={
            "type": "object",
            "properties": {
                "json_data": {
                    "type": "string",
                    "description": "JSON string or dict to query",
                },
                "query": {
                    "type": "string",
                    "description": "Query string (dot notation)",
                },
            },
            "required": ["json_data", "query"],
        },
        category="data",
    )
    async def _json_query(**kwargs):
        return await json_query(**kwargs)

    @registry.register(
        name="csv_to_json",
        description="Convert CSV data to JSON format.",
        parameters={
            "type": "object",
            "properties": {
                "csv_data": {
                    "type": "string",
                    "description": "CSV string or file path",
                },
                "delimiter": {
                    "type": "string",
                    "default": ",",
                    "description": "CSV delimiter character",
                },
                "has_header": {
                    "type": "boolean",
                    "default": True,
                    "description": "Whether CSV has header row",
                },
            },
            "required": ["csv_data"],
        },
        category="data",
    )
    async def _csv_to_json(**kwargs):
        return await csv_to_json(**kwargs)

    @registry.register(
        name="yaml_to_json",
        description="Convert YAML data to JSON format.",
        parameters={
            "type": "object",
            "properties": {
                "yaml_data": {
                    "type": "string",
                    "description": "YAML string or file path",
                },
            },
            "required": ["yaml_data"],
        },
        category="data",
    )
    async def _yaml_to_json(**kwargs):
        return await yaml_to_json(**kwargs)
