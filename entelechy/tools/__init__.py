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

    @registry.register(
        name="browser_navigate",
        description=(
            "Navigate to a URL. Prefers the desktop built-in browser tab (real WKWebView with "
            "your logins and cookies); falls back to Playwright/WebBridge/static fetch."
        ),
        parameters={
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "Target URL to navigate to",
                },
                "wait_for": {
                    "type": "string",
                    "description": "CSS selector to wait for (WebBridge only)",
                },
            },
            "required": ["url"],
        },
        category="browser",
    )
    async def _browser_navigate(**kwargs):
        return await browser_navigate(**kwargs)

    @registry.register(
        name="browser_click",
        description=(
            "Click an element on the page by CSS selector. Works on the desktop browser tab "
            "(WKWebView), the Playwright engine, or WebBridge."
        ),
        parameters={
            "type": "object",
            "properties": {
                "selector": {
                    "type": "string",
                    "description": "CSS selector for the element to click",
                },
            },
            "required": ["selector"],
        },
        category="browser",
    )
    async def _browser_click(**kwargs):
        return await browser_click(**kwargs)

    @registry.register(
        name="browser_fill",
        description=(
            "Fill an input field by CSS selector. Works on the desktop browser tab (WKWebView), "
            "the Playwright engine, or WebBridge."
        ),
        parameters={
            "type": "object",
            "properties": {
                "selector": {
                    "type": "string",
                    "description": "CSS selector for the input element",
                },
                "value": {
                    "type": "string",
                    "description": "Text to fill into the input",
                },
            },
            "required": ["selector", "value"],
        },
        category="browser",
    )
    async def _browser_fill(**kwargs):
        return await browser_fill(**kwargs)

    @registry.register(
        name="browser_screenshot",
        description=(
            "Take a screenshot of the page or a specific element. Uses the Playwright engine "
            "or WebBridge (the desktop WKWebView tab has no screenshot channel)."
        ),
        parameters={
            "type": "object",
            "properties": {
                "selector": {
                    "type": "string",
                    "description": "Optional CSS selector for a specific element",
                },
            },
        },
        category="browser",
    )
    async def _browser_screenshot(**kwargs):
        return await browser_screenshot(**kwargs)

    @registry.register(
        name="browser_extract",
        description=(
            "Extract structured text, links, and metadata from the current page. Reads the "
            "desktop browser tab (WKWebView) first, then Playwright/WebBridge/static."
        ),
        parameters={
            "type": "object",
            "properties": {
                "selector": {
                    "type": "string",
                    "description": "Optional CSS selector to scope extraction",
                },
            },
        },
        category="browser",
    )
    async def _browser_extract(**kwargs):
        return await browser_extract(**kwargs)

    @registry.register(
        name="web_search",
        description=(
            "Search the web for up-to-date information. Uses Tavily (if TAVILY_API_KEY "
            "is set) for agent-optimized results, otherwise queries Bing/360/DuckDuckGo. "
            "By default it also fetches the top result pages so you receive real content, "
            "not just titles — use this to ground answers in current web sources. "
            "For a broad topic, pass multiple 'queries' (list) to run them in parallel and "
            "merge the results for wider coverage."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search query string (single query)",
                },
                "queries": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of queries to run in parallel and merge (wider coverage)",
                },
                "max_results": {
                    "type": "integer",
                    "default": 10,
                    "description": "Maximum number of results",
                },
                "fetch_content": {
                    "type": "boolean",
                    "default": True,
                    "description": "If true, fetch the top result pages and attach their text so you can answer from real content",
                },
                "backend": {
                    "type": "string",
                    "enum": ["auto", "tavily", "bing", "ddg_lite", "ddg_html"],
                    "default": "auto",
                    "description": "Which search backend to use (auto races all and picks the first that works)",
                },
            },
            "required": ["query"],
        },
        category="information",
    )
    async def _web_search(**kwargs):
        from entelechy.tools.search_cache import cached_call

        key_payload = {
            k: kwargs.get(k) for k in ("query", "max_results", "backend", "fetch_content", "queries")
        }
        return await cached_call("web_search", key_payload, lambda: web_search(**kwargs))

    @registry.register(
        name="image_generate",
        description=(
            "Generate an image from a text prompt (text-to-image). Use this whenever the user "
            "asks to draw, illustrate, create, visualize, or make a picture of something. "
            "Requires an image-generation API key (OPENAI_API_KEY or IMAGE_API_KEY). The result "
            "is saved and returned as a reference that will be displayed inline. When you report "
            "the result, embed the returned markdown image link so the user can see it."
        ),
        parameters={
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "string",
                    "description": "Detailed description of the image to generate",
                },
                "size": {
                    "type": "string",
                    "enum": ["1024x1024", "1024x1536", "1536x1024", "512x512", "1792x1024", "1024x1792"],
                    "default": "1024x1024",
                    "description": "Image size (model-dependent; gpt-image-1 supports 1024x1024/1024x1536/1536x1024)",
                },
                "n": {
                    "type": "integer",
                    "default": 1,
                    "description": "Number of images to generate (1-4)",
                },
            },
            "required": ["prompt"],
        },
        category="multimodal",
    )
    async def _image_generate(**kwargs):
        from entelechy.models.image_gen import ImageGenerator

        gen = ImageGenerator()
        try:
            images = await gen.generate(
                prompt=kwargs.get("prompt", ""),
                size=kwargs.get("size", "1024x1024"),
                n=max(1, min(int(kwargs.get("n", 1) or 1), 4)),
            )
        except RuntimeError as exc:
            return {
                "error": str(exc),
                "hint": "设置 OPENAI_API_KEY 或 IMAGE_API_KEY（任意 OpenAI 兼容图像接口）后即可生成真实图片；当前未配置故无法生成。",
            }
        refs = [f"![生成图]({im.url})" for im in images]
        return {
            "count": len(images),
            "images": [
                {"url": im.url, "path": im.path, "revised_prompt": im.revised_prompt}
                for im in images
            ],
            "markdown": "\n".join(refs),
        }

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

    # ---------------------------------------------------------------------------
    # System Info Tools
    # ---------------------------------------------------------------------------

    @registry.register(
        name="get_system_info",
        description="Get system information (OS, Python version, hardware).",
        parameters={
            "type": "object",
            "properties": {
                "include_python": {
                    "type": "boolean",
                    "default": True,
                    "description": "Whether to include Python information",
                },
                "include_hardware": {
                    "type": "boolean",
                    "default": True,
                    "description": "Whether to include hardware information",
                },
            },
        },
        category="system",
    )
    async def _get_system_info(**kwargs):
        return await get_system_info(**kwargs)

    @registry.register(
        name="get_file_info",
        description="Get detailed information about a file (size, dates, hashes).",
        parameters={
            "type": "object",
            "properties": {
                "file_path": {
                    "type": "string",
                    "description": "Path to the file",
                },
                "include_hash": {
                    "type": "boolean",
                    "default": False,
                    "description": "Whether to compute file hash (MD5, SHA256)",
                },
            },
            "required": ["file_path"],
        },
        category="system",
    )
    async def _get_file_info(**kwargs):
        return await get_file_info(**kwargs)

    @registry.register(
        name="get_directory_tree",
        description="Get directory tree structure.",
        parameters={
            "type": "object",
            "properties": {
                "directory_path": {
                    "type": "string",
                    "description": "Path to the directory",
                },
                "max_depth": {
                    "type": "integer",
                    "default": 3,
                    "description": "Maximum depth to traverse",
                },
                "include_files": {
                    "type": "boolean",
                    "default": True,
                    "description": "Whether to include files in the tree",
                },
            },
            "required": ["directory_path"],
        },
        category="system",
    )
    async def _get_directory_tree(**kwargs):
        return await get_directory_tree(**kwargs)

    # ---------------------------------------------------------------------------
    # Scheduling Tools
    # ---------------------------------------------------------------------------

    @registry.register(
        name="schedule_task",
        description=(
            "Compatibility alias for the persistent automation engine. Schedule an Agent "
            "prompt for real background execution; run failures are recorded and never "
            "reported as successful. Prefer automation_create for new workflows."
        ),
        parameters={
            "type": "object",
            "properties": {
                "task": {
                    "type": "string",
                    "description": "Task description or command to execute",
                },
                "delay": {
                    "type": "number",
                    "description": "Delay in seconds before execution (mutually exclusive with 'at')",
                },
                "at": {
                    "type": "string",
                    "description": "ISO format datetime string for execution time (mutually exclusive with 'delay')",
                },
                "interval": {
                    "type": "number",
                    "description": "If provided, repeat task at this interval (in seconds)",
                },
            },
            "required": ["task"],
        },
        category="scheduling",
    )
    async def _schedule_task(**kwargs):
        return await schedule_task(**kwargs)

    @registry.register(
        name="list_tasks",
        description="List all scheduled tasks.",
        parameters={
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "description": "Filter by status (e.g., 'scheduled', 'completed')",
                },
            },
        },
        category="scheduling",
    )
    async def _list_tasks(**kwargs):
        return await list_tasks(**kwargs)

    @registry.register(
        name="cancel_task",
        description="Cancel a scheduled task.",
        parameters={
            "type": "object",
            "properties": {
                "task_id": {
                    "type": "string",
                    "description": "Task identifier",
                },
            },
            "required": ["task_id"],
        },
        category="scheduling",
    )
    async def _cancel_task(**kwargs):
        return await cancel_task(**kwargs)

    @registry.register(
        name="run_scheduled_task",
        description=(
            "Run a scheduled task immediately and return its real Agent result. "
            "Returns success=false when no executor is configured or execution fails."
        ),
        parameters={
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "Task identifier"},
            },
            "required": ["task_id"],
        },
        category="scheduling",
    )
    async def _run_scheduled_task(**kwargs):
        return await run_task(**kwargs)

    # ---------------------------------------------------------------------------
    # Notification Tools
    # ---------------------------------------------------------------------------

    @registry.register(
        name="send_notification",
        description="Send a notification (desktop, email, or webhook).",
        parameters={
            "type": "object",
            "properties": {
                "message": {
                    "type": "string",
                    "description": "Notification message",
                },
                "title": {
                    "type": "string",
                    "description": "Optional notification title",
                },
                "method": {
                    "type": "string",
                    "enum": ["desktop", "email", "webhook"],
                    "default": "desktop",
                    "description": "Notification method",
                },
            },
            "required": ["message"],
        },
        category="notification",
    )
    async def _send_notification(**kwargs):
        return await send_notification(**kwargs)

    @registry.register(
        name="send_alert",
        description="Send an alert notification with severity level.",
        parameters={
            "type": "object",
            "properties": {
                "alert": {
                    "type": "string",
                    "description": "Alert message",
                },
                "severity": {
                    "type": "string",
                    "enum": ["info", "warning", "error", "critical"],
                    "default": "info",
                    "description": "Alert severity",
                },
            },
            "required": ["alert"],
        },
        category="notification",
    )
    async def _send_alert(**kwargs):
        return await send_alert(**kwargs)

    # ---------------------------------------------------------------------------
    # Automation Tools (scheduled background tasks)
    # ---------------------------------------------------------------------------

    @registry.register(
        name="automation_create",
        description=(
            "Create a scheduled automation that runs a prompt on a timer in the background, "
            "without you being present. Use this when the user wants a recurring or future "
            "task: daily briefings, periodic reports, reminders, monitoring, etc. "
            "schedule_type: 'once' (needs 'at' as ISO datetime), 'interval' (needs "
            "'interval_seconds'), 'daily' (needs 'hour'/'minute'), or 'weekly' (needs "
            "'weekdays' as a list 0=Mon..6=Sun plus 'hour'/'minute')."
        ),
        parameters={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Human-readable name for the automation"},
                "prompt": {"type": "string", "description": "The instruction to run when it fires"},
                "schedule_type": {
                    "type": "string",
                    "enum": ["once", "interval", "daily", "weekly"],
                    "default": "daily",
                },
                "at": {
                    "type": "string",
                    "description": "For 'once': ISO datetime, e.g. 2026-08-12T09:00:00",
                },
                "interval_seconds": {
                    "type": "integer",
                    "description": "For 'interval': seconds between runs",
                },
                "hour": {"type": "integer", "description": "For daily/weekly: hour 0-23"},
                "minute": {"type": "integer", "description": "For daily/weekly: minute 0-59"},
                "weekdays": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": "For weekly: days 0=Mon..6=Sun",
                },
                "notify": {
                    "type": "boolean",
                    "default": False,
                    "description": "If true, send a notification with the result when it runs",
                },
                "enabled": {"type": "boolean", "default": True},
            },
            "required": ["prompt"],
        },
        category="automation",
    )
    async def _automation_create(**kwargs):
        from entelechy.automation.engine import get_engine

        engine = get_engine()
        at = None
        if kwargs.get("at"):
            try:
                at = datetime.fromisoformat(kwargs["at"]).timestamp()
            except ValueError:
                return {"success": False, "error": f"invalid 'at' datetime: {kwargs['at']}"}
        try:
            a = await engine.create(
                name=kwargs.get("name", "") or (kwargs.get("prompt", "")[:30]),
                prompt=kwargs.get("prompt", ""),
                schedule_type=kwargs.get("schedule_type", "daily"),
                at=at,
                interval_seconds=kwargs.get("interval_seconds"),
                hour=kwargs.get("hour"),
                minute=kwargs.get("minute"),
                weekdays=kwargs.get("weekdays"),
                enabled=bool(kwargs.get("enabled", True)),
                notify=bool(kwargs.get("notify", False)),
            )
        except ValueError as exc:
            return {"success": False, "error": str(exc)}
        return {
            "success": True,
            "id": a.id,
            "name": a.name,
            "schedule_type": a.schedule_type,
            "next_run": datetime.fromtimestamp(a.next_run).isoformat() if a.next_run else None,
            "message": f"自动化已创建：{a.name}",
        }

    @registry.register(
        name="automation_list",
        description="List all scheduled automations (id, name, schedule, next run, status).",
        parameters={"type": "object", "properties": {}},
        category="automation",
    )
    async def _automation_list(**kwargs):
        from entelechy.automation.engine import get_engine

        engine = get_engine()
        items = await engine.list_all()
        return {
            "count": len(items),
            "automations": [
                {
                    "id": a.id,
                    "name": a.name,
                    "schedule_type": a.schedule_type,
                    "enabled": a.enabled,
                    "next_run": datetime.fromtimestamp(a.next_run).isoformat() if a.next_run else None,
                    "last_status": a.last_status,
                }
                for a in items
            ],
        }

    @registry.register(
        name="automation_delete",
        description="Delete a scheduled automation by id.",
        parameters={
            "type": "object",
            "properties": {"auto_id": {"type": "string", "description": "Automation id"}},
            "required": ["auto_id"],
        },
        category="automation",
    )
    async def _automation_delete(**kwargs):
        from entelechy.automation.engine import get_engine

        engine = get_engine()
        ok = await engine.delete(kwargs.get("auto_id", ""))
        return {"deleted": ok}

    @registry.register(
        name="automation_run",
        description="Run a scheduled automation immediately, regardless of its schedule.",
        parameters={
            "type": "object",
            "properties": {"auto_id": {"type": "string", "description": "Automation id"}},
            "required": ["auto_id"],
        },
        category="automation",
    )
    async def _automation_run(**kwargs):
        from entelechy.automation.engine import get_engine

        engine = get_engine()
        a = await engine.force_run(kwargs.get("auto_id", ""))
        if a is None:
            return {"success": False, "error": "automation not found"}
        last = a.runs[0] if a.runs else None
        return {
            "success": True,
            "id": a.id,
            "last_status": a.last_status,
            "last_output": last.output[:800] if last else "",
        }

    # ---------------------------------------------------------------------------
    # Enhanced Web Interaction (merged: 原 web_interact / web_form_submit /
    # web_wait_for_element / web_take_snapshot 四个 WebBridge 工具合并为一个入口)
    # ---------------------------------------------------------------------------

    @registry.register(
        name="browser_interact",
        description=(
            "Interact with the current web page: action=click|fill|scroll|wait|execute_js|"
            "snapshot|wait_for_element|submit_form. Prefers the desktop browser tab (WKWebView), "
            "then the Playwright engine, then WebBridge. Use snapshot to read the page, "
            "execute_js for custom DOM work, submit_form for multi-field forms."
        ),
        parameters={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "click", "fill", "scroll", "wait", "execute_js",
                        "snapshot", "wait_for_element", "submit_form",
                    ],
                    "description": "Action to perform",
                },
                "selector": {
                    "type": "string",
                    "description": "CSS selector for target element (click/fill/wait_for_element)",
                },
                "value": {
                    "type": "string",
                    "description": "Value for the action (text to fill, JS code, scroll pixels, wait seconds)",
                },
                "timeout": {
                    "type": "integer",
                    "default": 10,
                    "description": "Max wait seconds for wait_for_element",
                },
                "form_selector": {
                    "type": "string",
                    "description": "CSS selector for the form element (submit_form)",
                },
                "form_data": {
                    "type": "object",
                    "description": "Dict of field selector -> value (submit_form)",
                },
                "submit_selector": {
                    "type": "string",
                    "description": "CSS selector for submit button (submit_form, optional)",
                },
            },
            "required": ["action"],
        },
        category="browser",
    )
    async def _browser_interact(**kwargs):
        action = str(kwargs.get("action") or "").strip().lower()
        selector = kwargs.get("selector")
        value = kwargs.get("value")
        if action == "snapshot":
            return await web_take_snapshot()
        if action == "wait_for_element":
            if not selector:
                return {"success": False, "error": "Selector required for wait_for_element action"}
            return await web_wait_for_element(selector=selector, timeout=int(kwargs.get("timeout") or 10))
        if action == "submit_form":
            if not kwargs.get("form_selector") or not kwargs.get("form_data"):
                return {"success": False, "error": "form_selector and form_data required for submit_form action"}
            return await web_form_submit(
                form_selector=kwargs["form_selector"],
                form_data=kwargs["form_data"],
                submit_selector=kwargs.get("submit_selector"),
            )
        return await web_interact(action=action, selector=selector, value=value)

    # ---- Git tools ----

    @registry.register(
        name="git_status",
        description="Show working tree status: branch, staged/unstaged/untracked files.",
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Repository root path (defaults to cwd)",
                },
            },
        },
        category="git",
    )
    async def _git_status(**kwargs):
        return await git_status(**kwargs)

    @registry.register(
        name="git_diff",
        description="Show changes (unstaged by default, or staged with staged=true).",
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Repository root path",
                },
                "staged": {
                    "type": "boolean",
                    "default": False,
                    "description": "Show staged changes (--cached)",
                },
                "file": {
                    "type": "string",
                    "description": "Specific file to diff",
                },
            },
        },
        category="git",
    )
    async def _git_diff(**kwargs):
        return await git_diff(**kwargs)

    @registry.register(
        name="git_log",
        description="Show commit history.",
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Repository root path",
                },
                "n": {
                    "type": "integer",
                    "default": 10,
                    "description": "Number of commits to show",
                },
                "oneline": {
                    "type": "boolean",
                    "default": True,
                    "description": "Use --oneline format",
                },
            },
        },
        category="git",
    )
    async def _git_log(**kwargs):
        return await git_log(**kwargs)

    @registry.register(
        name="git_add",
        description="Stage files for commit.",
        parameters={
            "type": "object",
            "properties": {
                "files": {
                    "type": "array",
                    "items": {"type": "string"},
                    "default": ["."],
                    "description": "File paths to add (default: all)",
                },
                "path": {
                    "type": "string",
                    "description": "Repository root path",
                },
            },
        },
        requires_confirm=True,
        category="git",
    )
    async def _git_add(**kwargs):
        return await git_add(**kwargs)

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

    @registry.register(
        name="delegate_task",
        description=(
            "P1-4 native sub-agent: delegate a self-contained sub-task to an isolated sub-agent "
            "with its own context and optional tool allowlist. Only the structured conclusion "
            "is returned (findings / evidence or artifact paths / unresolved issues). Use for "
            "parallelizable research, independent verification or side tasks; sub-agents do not "
            "see the parent conversation."
        ),
        parameters={
            "type": "object",
            "properties": {
                "task": {"type": "string", "description": "Self-contained sub-task description with expected output"},
                "name": {"type": "string", "description": "Short role name, e.g. 'researcher' / 'reviewer'"},
                "tools": {"type": "array", "items": {"type": "string"}, "description": "Optional allowlist of tool names for the sub-agent (default: inherit parent tools)"},
                "max_iterations": {"type": "integer", "default": 8},
                "max_tool_calls": {"type": "integer", "default": 25},
                "handle_id": {
                    "type": "string",
                    "description": "Continue a previous sub-agent handle; task is the follow-up message",
                },
            },
            "required": ["task"],
        },
        category="agent",
    )
    async def _delegate_task(**kwargs):
        from entelechy.core.native_subagent import continue_subagent, run_subagent

        context = kwargs.get("context") or {}
        runner = context.get("_runner")
        if runner is None:
            return {"success": False, "error": "delegate_task 只能在原生 runner 运行上下文中调用"}
        handle_id = str(kwargs.get("handle_id") or "").strip()
        if handle_id:
            return await continue_subagent(
                runner, handle_id, str(kwargs.get("task") or "")
            )
        return await run_subagent(
            runner,
            task=str(kwargs.get("task") or ""),
            name=str(kwargs.get("name") or "subagent"),
            tools=kwargs.get("tools"),
            max_iterations=int(kwargs.get("max_iterations") or 8),
            max_tool_calls=int(kwargs.get("max_tool_calls") or 25),
            session_id=str(context.get("session_id") or ""),
        )

    @registry.register(
        name="spawn_job",
        description=(
            "P1-4 background job: start a native sub-agent job asynchronously so the main "
            "conversation can continue. Returns a job_id; poll results later with job_status."
        ),
        parameters={
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Short job title"},
                "prompt": {"type": "string", "description": "Self-contained job instructions"},
                "max_iterations": {"type": "integer", "default": 10},
                "max_tool_calls": {"type": "integer", "default": 30},
            },
            "required": ["prompt"],
        },
        category="agent",
    )
    async def _spawn_job(**kwargs):
        from entelechy.core.native_jobs import NativeJobManager

        context = kwargs.get("context") or {}
        runner = context.get("_runner")
        db_path = getattr(getattr(runner, "store", None), "db_path", None) if runner is not None else None
        if runner is None or not db_path:
            return {"success": False, "error": "spawn_job 需要原生 runner 运行上下文与 RunStore"}
        manager = NativeJobManager.for_db(db_path)
        job = manager.submit(
            parent_runner=runner,
            title=str(kwargs.get("title") or "后台作业"),
            prompt=str(kwargs.get("prompt") or ""),
            session_id=str(context.get("session_id") or ""),
            max_iterations=int(kwargs.get("max_iterations") or 10),
            max_tool_calls=int(kwargs.get("max_tool_calls") or 30),
        )
        return {
            "success": True,
            "result": f"后台作业已启动：{job.get('job_id')}（{job.get('title')}）。主对话可继续，稍后用 job_status 查询结果。",
            "job": job,
        }

    @registry.register(
        name="job_status",
        description=(
            "P1-4 background job status: get one job by job_id, or list recent jobs of the "
            "current session when job_id is omitted (status/result/error/iterations)."
        ),
        parameters={
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "Job id returned by spawn_job (omit to list)"},
                "limit": {"type": "integer", "default": 10},
            },
        },
        category="agent",
    )
    async def _job_status(**kwargs):
        from entelechy.core.native_jobs import NativeJobManager

        context = kwargs.get("context") or {}
        runner = context.get("_runner")
        db_path = getattr(getattr(runner, "store", None), "db_path", None) if runner is not None else None
        if not db_path:
            return {"success": False, "error": "job_status 需要原生 runner 运行上下文"}
        manager = NativeJobManager.for_db(db_path)
        job_id = str(kwargs.get("job_id") or "").strip()
        if job_id:
            job = manager.get(job_id)
            if job is None:
                return {"success": False, "error": f"作业不存在: {job_id}"}
            return {"success": True, "job": job}
        jobs = manager.list(
            session_id=str(context.get("session_id") or "") or None,
            limit=int(kwargs.get("limit") or 10),
        )
        return {"success": True, "jobs": jobs, "count": len(jobs)}

    @registry.register(
        name="task_board",
        description=(
            "P1-4 shared task board for parent/child agent collaboration (Kanban semantics). "
            "action=add(title, detail?) | list(status?) | claim(task_id, owner) | "
            "complete(task_id, detail?) | update(task_id, status/owner/detail/title)."
        ),
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["add", "list", "claim", "complete", "update"]},
                "task_id": {"type": "string"},
                "title": {"type": "string"},
                "detail": {"type": "string"},
                "status": {"type": "string", "enum": ["pending", "in_progress", "blocked", "done", "cancelled"]},
                "owner": {"type": "string"},
                "limit": {"type": "integer", "default": 30},
            },
            "required": ["action"],
        },
        category="agent",
    )
    async def _task_board(**kwargs):
        from entelechy.core.task_board import SharedTaskBoard

        context = kwargs.get("context") or {}
        runner = context.get("_runner")
        db_path = getattr(getattr(runner, "store", None), "db_path", None) if runner is not None else None
        if not db_path:
            return {"success": False, "error": "task_board 需要原生 runner 运行上下文"}
        board = SharedTaskBoard(db_path)
        action = str(kwargs.get("action") or "list").lower()
        session_id = str(kwargs.get("session_id") or context.get("session_id") or "")
        try:
            if action == "add":
                task = board.add(
                    title=str(kwargs.get("title") or ""),
                    session_id=session_id,
                    detail=str(kwargs.get("detail") or ""),
                    owner=str(kwargs.get("owner") or ""),
                    status=str(kwargs.get("status") or "pending"),
                )
                return {"success": True, "task": task}
            if action == "list":
                tasks = board.list(
                    session_id=session_id or None,
                    status=kwargs.get("status") or None,
                    limit=int(kwargs.get("limit") or 30),
                )
                return {"success": True, "tasks": tasks, "count": len(tasks)}
            task_id = str(kwargs.get("task_id") or "")
            if action == "claim":
                task = board.claim(task_id, str(kwargs.get("owner") or "agent"))
            elif action == "complete":
                task = board.complete(task_id, detail=kwargs.get("detail"))
            elif action == "update":
                task = board.update(
                    task_id,
                    status=kwargs.get("status") or None,
                    owner=kwargs.get("owner") or None,
                    detail=kwargs.get("detail") or None,
                    title=kwargs.get("title") or None,
                )
            else:
                return {"success": False, "error": f"不支持的 action: {action}"}
            if task is None:
                return {"success": False, "error": f"任务不存在: {task_id}"}
            return {"success": True, "task": task}
        except ValueError as exc:
            return {"success": False, "error": str(exc)}

    @registry.register(
        name="run_stata_analysis",
        description=(
            "Run Stata .do file for statistical analysis. Requires Stata installed. "
            "Use this for econometrics, regression analysis, or when user asks for Stata work. "
            "Pass the .do file content as 'do_file'."
        ),
        parameters={
            "type": "object",
            "properties": {
                "do_file": {"type": "string", "description": "Stata .do file content"},
                "data_file": {"type": "string", "description": "Optional path to .dta data file"},
                "filename": {"type": "string", "description": "Base name for output files"},
            },
            "required": ["do_file"],
        },
        category="analysis",
    )
    async def _run_stata_analysis(**kwargs):
        from entelechy.tools.document_gen import run_stata_analysis
        return await run_stata_analysis(
            do_file=kwargs.get("do_file", ""),
            data_file=kwargs.get("data_file", ""),
            filename=kwargs.get("filename", "stata_analysis"),
        )

    # ---------------------------------------------------------------------------
    # Parallel multi-agent & Deep research (P1-1 / P1-3)
    # ---------------------------------------------------------------------------

    @registry.register(
        name="parallel_solve",
        description=(
            "Dispatch a complex task to a team of specialist sub-agents that run IN PARALLEL "
            "(researcher / analyst / writer / critic), each in an isolated workspace, then merge "
            "their outputs into one coherent answer. Use this for tasks that benefit from multiple "
            "perspectives or heavy decomposition. Pass 'task' as the goal; optionally 'roles' as a "
            "list of {name, system, task} to customize the team."
        ),
        parameters={
            "type": "object",
            "properties": {
                "task": {"type": "string", "description": "The complex task or question to solve"},
                "roles": {
                    "type": "array",
                    "description": "Optional custom team: list of {name, system, task}",
                    "items": {"type": "object"},
                },
                "synthesize": {
                    "type": "boolean",
                    "default": True,
                    "description": "Whether to merge sub-agent outputs into a final answer",
                },
            },
            "required": ["task"],
        },
        category="agent",
        # Parallel sub-agent team: same long-budget treatment as deep_research.
        timeout=600.0,
    )
    async def _parallel_solve(**kwargs):
        from entelechy.config import AgentConfig
        from entelechy.swarm.parallel import ParallelSwarm

        task = kwargs.get("task") or kwargs.get("query") or ""
        roles = kwargs.get("roles")
        synthesize = kwargs.get("synthesize", True)
        # P1-4: when invoked from the native main loop, fan out through native
        # sub-agents (isolated runs in the same RunStore) instead of legacy ReActAgent.
        context = kwargs.get("context") or {}
        native_runner = context.get("_runner")
        if native_runner is not None:
            from entelechy.core.native_subagent import run_parallel_subagents

            native_res = await run_parallel_subagents(
                native_runner, task=task, roles=roles, synthesize=synthesize,
            )
            return {
                "success": native_res["success"],
                "synthesis": native_res["synthesis"],
                "sub_results": [
                    {"role": s["role"], "answer": s["answer"][:2000], "ok": s["ok"], "error": s["error"]}
                    for s in native_res["sub_results"]
                ],
                "duration": native_res["duration"],
                "engine": "native",
            }
        cfg = AgentConfig.load_default()
        swarm = ParallelSwarm(cfg)
        progress = (kwargs.get("context") or {}).get("progress_callback")
        try:
            res = await swarm.run(
                task, roles=roles, synthesize=synthesize,
                on_progress=progress if callable(progress) else None,
            )
        finally:
            await swarm.close()
        return {
            "success": True,
            "synthesis": res.synthesis,
            "sub_results": [
                {"role": s.role, "answer": s.answer[:2000], "ok": s.ok, "error": s.error}
                for s in res.sub_results
            ],
            "duration": res.duration,
        }

    @registry.register(
        name="deep_research",
        description=(
            "Run a deep-research flow on a topic: automatically plan 3-4 research sub-questions, "
            "spawn parallel researcher agents that search the web (including PDFs via web_fetch "
            "allow_pdf) and verify facts, then produce a structured, citation-bearing markdown "
            "report with a verified reference list, Word (.docx) version, and optionally a "
            "ready-to-edit PPTX deck (export_pptx=true). Result includes sources, source_count, "
            "citation_audit (verified/unverified citations) and download links. Use this for "
            "'research', '调研', '深度研究', '行业分析', or '写一篇带引用的报告/汇报材料' requests."
        ),
        parameters={
            "type": "object",
            "properties": {
                "topic": {"type": "string", "description": "The research topic or question"},
                "max_sources": {
                    "type": "integer",
                    "default": 8,
                    "description": "Max web sources per facet",
                },
                "facets": {
                    "type": "array",
                    "description": "Optional explicit research sub-questions (overrides auto-plan)",
                    "items": {"type": "string"},
                },
                "export_pptx": {
                    "type": "boolean",
                    "default": False,
                    "description": "Also generate a PPTX deck from the report and return its link",
                },
            },
            "required": ["topic"],
        },
        category="agent",
        # Deep research fans out to several researcher agents; the generic 60s
        # default cut it off mid-flight (P0-6). Give it its own long budget.
        timeout=600.0,
    )
    async def _deep_research(**kwargs):
        from entelechy.config import AgentConfig
        from entelechy.research.deep_research import run_deep_research

        cfg = AgentConfig.load_default()
        topic = kwargs.get("topic") or kwargs.get("query") or ""
        facets = kwargs.get("facets")
        max_sources = kwargs.get("max_sources", 8)
        export_pptx = bool(kwargs.get("export_pptx", False))
        extra = {"export_pptx": True} if export_pptx else {}
        progress = (kwargs.get("context") or {}).get("progress_callback")

        async def _on_progress(phase: str, detail: str, done: int = 0, total: int = 0) -> None:
            if callable(progress):
                try:
                    progress({"phase": phase, "detail": detail, "done": done, "total": total})
                except Exception:  # noqa: BLE001
                    pass

        return await run_deep_research(
            topic, cfg, max_sources=max_sources, facets=facets,
            on_progress=_on_progress if callable(progress) else None,
            **extra,
        )

    # ---------------------------------------------------------------------------
    # Proactive suggestions (P1-5)
    # ---------------------------------------------------------------------------

    @registry.register(
        name="suggest_next",
        description=(
            "Proactively surface the next-best actions for the user by reading the five-layer memory "
            "(recent sessions to resume, learned skills to try, recurring work to automate, a deep-research "
            "pass on the latest topic, plus a rotating daily tip). Returns a ranked list of suggestion cards. "
            "Call this when the user asks 'what should I do next', '有什么建议', '接下来做什么', or when you "
            "want to proactively recommend a follow-up."
        ),
        parameters={
            "type": "object",
            "properties": {
                "limit": {
                    "type": "integer",
                    "default": 6,
                    "description": "Max number of suggestions to return",
                },
            },
            "required": [],
        },
        category="memory",
    )
    async def _suggest_next(**kwargs):
        from entelechy.api_server import _api_state
        from entelechy.suggestions.engine import SuggestionEngine

        engine: SuggestionEngine | None = _api_state.get("suggestion_engine")
        if engine is None:
            return {"success": False, "suggestions": []}
        sugs = await engine.gather(limit=kwargs.get("limit", 6))
        return {
            "success": True,
            "count": len(sugs),
            "suggestions": [s.to_dict() for s in sugs],
        }

    # ---------------------------------------------------------------------------
    # Skill marketplace (P1-2): discover / search / install / run community skills
    # ---------------------------------------------------------------------------

    @registry.register(
        name="skill_list",
        description=(
            "List all locally available skills (built-in, user-installed, and project-level). "
            "Use this to see what capabilities are already on hand before deciding to install more."
        ),
        parameters={"type": "object", "properties": {}},
        category="skills",
    )
    async def _skill_list(**kwargs):
        return await skill_list()

    @registry.register(
        name="skill_search",
        description=(
            "Search the skill marketplace for a capability. Combines local skills with remote "
            "SkillHub results (when reachable) and gracefully falls back to local-only results "
            "when offline. Pass 'query' as a keyword or short phrase (e.g. 'pdf', 'ppt', '翻译'). "
            "Returns slugs you can install with skill_install."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search keywords / phrase"},
                "limit": {"type": "integer", "default": 20, "description": "Max remote results"},
            },
            "required": ["query"],
        },
        category="skills",
    )
    async def _skill_search(**kwargs):
        return await skill_search(
            query=kwargs.get("query", ""),
            limit=kwargs.get("limit", 20),
        )

    @registry.register(
        name="skill_install",
        description=(
            "Install a skill from the marketplace by slug (e.g. 'pdf-tools'). Requires the SkillHub "
            "CLI or a reachable download endpoint; returns a clear message when the environment is "
            "offline. After install, run it with skill_run."
        ),
        parameters={
            "type": "object",
            "properties": {
                "slug": {"type": "string", "description": "Skill slug to install"},
                "source": {"type": "string", "default": "skillhub", "description": "Marketplace source"},
            },
            "required": ["slug"],
        },
        category="skills",
    )
    async def _skill_install(**kwargs):
        return await skill_install(
            slug=kwargs.get("slug", ""),
            source=kwargs.get("source", "skillhub"),
        )

    @registry.register(
        name="skill_uninstall",
        description="Uninstall a previously installed skill by name.",
        parameters={
            "type": "object",
            "properties": {"name": {"type": "string", "description": "Installed skill name"}},
            "required": ["name"],
        },
        category="skills",
    )
    async def _skill_uninstall(**kwargs):
        return await skill_uninstall(kwargs.get("name", ""))

    @registry.register(
        name="skill_update",
        description="Update an installed skill to the latest available version.",
        parameters={
            "type": "object",
            "properties": {"name": {"type": "string", "description": "Installed skill name"}},
            "required": ["name"],
        },
        category="skills",
    )
    async def _skill_update(**kwargs):
        return await skill_update(kwargs.get("name", ""))

    @registry.register(
        name="skill_run",
        description=(
            "Run a skill by name. If the skill ships an executable (scripts/main.py or scripts/run.sh) "
            "it is executed in a sandboxed subprocess and the output is returned; otherwise the skill's "
            "SKILL.md instructions + references are returned so you can act on them directly. Use this to "
            "apply a known skill to the current task."
        ),
        parameters={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Skill name to run"},
                "args": {"type": "object", "description": "Optional arguments passed to the skill"},
            },
            "required": ["name"],
        },
        category="skills",
    )
    async def _skill_run(**kwargs):
        return await skill_run(name=kwargs.get("name", ""), args=kwargs.get("args"))

    # ---- browser_close (companion to the browser tools registered above) ----
    @registry.register(
        name="browser_close",
        description="Close the current browser session and release resources.",
        parameters={"type": "object", "properties": {}},
        category="browser",
    )
    async def _browser_close(**kwargs):
        return await browser_close()

    # ---- P2-1: code agent (worktree + test-gated implementation + PR) ----
    @registry.register(
        name="code_session_create",
        description=(
            "Create an isolated git worktree on a throwaway branch (entelechy/<id>) for a coding task. "
            "All subsequent edits live in the worktree and never touch the user's working tree or main "
            "branch. Returns the session id, branch and worktree path."
        ),
        parameters={
            "type": "object",
            "properties": {
                "repo_path": {"type": "string", "description": "Git repository root path"},
                "task": {"type": "string", "description": "What to implement"},
                "base_branch": {"type": "string", "description": "Base branch to branch from (default main)", "default": "main"},
                "name": {"type": "string", "description": "Optional session id override"},
            },
            "required": ["repo_path", "task"],
        },
        category="code",
    )
    async def _code_session_create(**kwargs):
        return await code_session_create(
            repo_path=kwargs.get("repo_path", ""),
            task=kwargs.get("task", ""),
            base_branch=kwargs.get("base_branch", "main"),
            name=kwargs.get("name", ""),
        )

    @registry.register(
        name="code_session_run",
        description=(
            "Implement the task inside the worktree using the ReAct agent, then automatically run the "
            "project's test suite. Requires a configured LLM. Returns final status and test result."
        ),
        parameters={
            "type": "object",
            "properties": {"session_id": {"type": "string", "description": "Session id"}},
            "required": ["session_id"],
        },
        category="code",
    )
    async def _code_session_run(**kwargs):
        return await code_session_run(kwargs.get("session_id", ""))

    @registry.register(
        name="code_session_verify",
        description=(
            "Run the project's test suite (pytest/make/npm/cargo/unittest, auto-detected) against the "
            "worktree and report pass/fail. Use to gate a change before opening a PR."
        ),
        parameters={
            "type": "object",
            "properties": {"session_id": {"type": "string", "description": "Session id"}},
            "required": ["session_id"],
        },
        category="code",
    )
    async def _code_session_verify(**kwargs):
        return await code_session_verify(kwargs.get("session_id", ""))

    @registry.register(
        name="code_session_pr",
        description=(
            "Open a pull request for the worktree branch using the GitHub CLI (gh). If gh is missing or "
            "there is no remote, returns the exact commands to run manually. Never force-pushes main."
        ),
        parameters={
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Session id"},
                "title": {"type": "string", "description": "PR title"},
                "body": {"type": "string", "description": "PR description"},
            },
            "required": ["session_id"],
        },
        category="code",
    )
    async def _code_session_pr(**kwargs):
        return await code_session_pr(
            kwargs.get("session_id", ""), title=kwargs.get("title", ""), body=kwargs.get("body", "")
        )

    @registry.register(
        name="code_session_list",
        description="List all code sessions and their current status (created/implemented/verified/pr_open…).",
        parameters={"type": "object", "properties": {}},
        category="code",
    )
    async def _code_session_list(**kwargs):
        return await code_session_list()

    @registry.register(
        name="code_session_cleanup",
        description=(
            "Remove the worktree, delete the feature branch (and remote branch if pushed), and drop the "
            "session. Safe: only affects the session's own branch/worktree."
        ),
        parameters={
            "type": "object",
            "properties": {"session_id": {"type": "string", "description": "Session id"}},
            "required": ["session_id"],
        },
        category="code",
    )
    async def _code_session_cleanup(**kwargs):
        return await code_session_cleanup(kwargs.get("session_id", ""))

    # ---------------------------------------------------------------------------
    # Voice / Speech-to-Text Tools (P2-3)
    # ---------------------------------------------------------------------------

    @registry.register(
        name="voice_transcribe",
        description=(
            "Transcribe an audio file (wav/mp3/m4a/ogg/webm) into text using the local "
            "Whisper engine or the OpenAI cloud fallback. Use this when the user provides "
            "a voice memo / recording and wants it as text. Optionally pass a language hint."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Absolute path to the audio file to transcribe",
                },
                "language": {
                    "type": "string",
                    "description": "Optional ISO language hint, e.g. 'zh' or 'en' (empty = auto-detect)",
                },
            },
            "required": ["path"],
        },
        category="voice",
    )
    async def _voice_transcribe(**kwargs):
        return await voice_transcribe(kwargs.get("path", ""), kwargs.get("language", ""))

    # ---------------------------------------------------------------------------
    # Media generation Tools (P2-4): text-to-video + text-to-3D
    # ---------------------------------------------------------------------------

    @registry.register(
        name="video_generate",
        description=(
            "Generate a short video from a text prompt (optionally seeded by reference "
            "images). Fully offline: frames are rendered locally and encoded to MP4 via a "
            "static ffmpeg. Use for 'make a video / 生成视频 / 做个短片' requests. "
            "Returns a /generated/*.mp4 link."
        ),
        parameters={
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "string",
                    "description": "画面描述（中文/英文均可）",
                },
                "images": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选参考图片的本地路径列表，用于做缩放平移/交叉淡入幻灯片",
                },
                "duration": {
                    "type": "number",
                    "description": "视频时长（秒），默认 5",
                },
                "fps": {
                    "type": "integer",
                    "description": "帧率，默认 24",
                },
                "style": {
                    "type": "string",
                    "description": "风格：kenburns（默认）/ pan / static",
                },
            },
            "required": ["prompt"],
        },
        category="multimodal",
    )
    async def _video_generate(**kwargs):
        return await video_generate(
            prompt=kwargs.get("prompt", ""),
            images=kwargs.get("images"),
            duration=float(kwargs.get("duration", 5.0)),
            fps=int(kwargs.get("fps", 24)),
            style=kwargs.get("style", "kenburns"),
        )

    @registry.register(
        name="model3d_generate",
        description=(
            "Generate a 3D model from a text prompt. Offline path emits a real, openable "
            ".glb (a prompt-coloured cube); a cloud 3D service can be wired in for "
            "high-fidelity meshes. Use for 'make a 3D model / 生成 3D / 建个模型' requests. "
            "Returns a /generated/*.glb link."
        ),
        parameters={
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "string",
                    "description": "3D 模型描述",
                },
                "format": {
                    "type": "string",
                    "description": "输出格式，当前离线仅支持 glb",
                },
            },
            "required": ["prompt"],
        },
        category="multimodal",
    )
    async def _model3d_generate(**kwargs):
        return await model3d_generate(
            kwargs.get("prompt", ""), kwargs.get("format", "glb")
        )

    # ---------------------------------------------------------------------------
    # Remote access bridge Tools (P2-2): pair / mode / QR / push-inbox
    # ---------------------------------------------------------------------------

    @registry.register(
        name="remote_status",
        description="Show remote-access status (mode, pairing, url, pending task count).",
        parameters={"type": "object", "properties": {}},
        category="remote",
    )
    async def _remote_status(**kwargs):
        return await remote_status()

    @registry.register(
        name="remote_pair",
        description="Pair a new remote device — mints a device token + short pairing code for the phone.",
        parameters={"type": "object", "properties": {}},
        category="remote",
    )
    async def _remote_pair(**kwargs):
        return await remote_pair()

    @registry.register(
        name="remote_set_mode",
        description="Switch remote mode: off | lan | relay. LAN=scan QR on same WiFi; relay=cloud relay URL. Requires device_token.",
        parameters={
            "type": "object",
            "properties": {
                "mode": {"type": "string", "description": "off | lan | relay"},
                "relay_url": {"type": "string", "description": "中继服务器 URL（relay 模式必填）"},
                "token": {"type": "string", "description": "配对设备 token"},
            },
            "required": ["mode"],
        },
        category="remote",
    )
    async def _remote_set_mode(**kwargs):
        return await remote_set_mode(
            mode=kwargs.get("mode", "off"),
            relay_url=kwargs.get("relay_url", ""),
            token=kwargs.get("token", ""),
        )

    @registry.register(
        name="remote_qr",
        description="Generate a QR code (data URI) for the current remote URL — scan it from a phone to open the UI.",
        parameters={"type": "object", "properties": {}},
        category="remote",
    )
    async def _remote_qr(**kwargs):
        return await remote_qr()

    @registry.register(
        name="remote_push",
        description="Push a task into the inbox (simulates a phone sending a command to this desktop).",
        parameters={
            "type": "object",
            "properties": {
                "task": {"type": "string", "description": "要下发的任务/指令"},
                "token": {"type": "string", "description": "配对设备 token"},
                "from_device": {"type": "string", "description": "来源，默认 phone"},
            },
            "required": ["task"],
        },
        category="remote",
    )
    async def _remote_push(**kwargs):
        return await remote_push(
            task=kwargs.get("task", ""),
            token=kwargs.get("token", ""),
            from_device=kwargs.get("from_device", "phone"),
        )

    @registry.register(
        name="remote_pull",
        description="Fetch queued remote tasks (phone → desktop). Set clear=true to drain the inbox.",
        parameters={
            "type": "object",
            "properties": {
                "token": {"type": "string", "description": "配对设备 token"},
                "clear": {"type": "boolean", "description": "拉取后清空收件箱"},
            },
        },
        category="remote",
    )
    async def _remote_pull(**kwargs):
        return await remote_pull(
            token=kwargs.get("token", ""), clear=bool(kwargs.get("clear", False))
        )

    @registry.register(
        name="remote_execute",
        description="Claim one queued phone task for controlled desktop execution; requires the paired device token.",
        parameters={
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "收件箱任务 ID"},
                "token": {"type": "string", "description": "配对设备 token"},
            },
            "required": ["task_id"],
        },
        category="remote",
    )
    async def _remote_execute(**kwargs):
        return await remote_execute(
            task_id=kwargs.get("task_id", ""), token=kwargs.get("token", "")
        )

    # ---------------------------------------------------------------------------
    # Message gateway (微信 / 飞书 / 企业微信 / 钉钉推送)
    # ---------------------------------------------------------------------------

    @registry.register(
        name="gateway_status",
        description="Show message-gateway binding status (which WeChat/Feishu/WeCom/DingTalk channels are bound).",
        parameters={"type": "object", "properties": {}},
        category="notify",
    )
    async def _gateway_status(**kwargs):
        return await gateway_status()

    @registry.register(
        name="gateway_send",
        description=(
            "Push a notification to the user's phone via the bound gateway "
            "(WeChat Server酱/PushPlus, WeCom group robot, Feishu bot or DingTalk). "
            "Use after finishing long tasks or when a monitored condition fires."
        ),
        parameters={
            "type": "object",
            "properties": {
                "message": {"type": "string", "description": "通知正文"},
                "title": {"type": "string", "description": "通知标题（默认 Entelechy 通知）"},
                "channel": {
                    "type": "string",
                    "description": "serverchan | pushplus | wecom | feishu | dingtalk；留空用默认通道",
                },
            },
            "required": ["message"],
        },
        category="notify",
    )
    async def _gateway_send(**kwargs):
        return await gateway_send(
            message=kwargs.get("message", ""),
            title=kwargs.get("title", "Entelechy 通知"),
            channel=kwargs.get("channel", ""),
        )

    @registry.register(
        name="screen_capture",
        description=(
            "Capture the macOS screen (main display, or a region) to a PNG and return its path "
            "plus a /generated screenshot_url. The image is scaled to logical points so image "
            "pixel coordinates match mouse_click / mouse_drag coordinates 1:1. Also returns "
            "display bounds/scale, frontmost app and cursor position. Requires Screen "
            "Recording permission; check computer_use_status first."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Save path for the PNG (default: generated dir, served at /generated/)",
                },
                "region": {
                    "type": "string",
                    "description": "Optional region 'WxH+X+Y' in logical points, e.g. 800x600+100+100",
                },
            },
        },
        requires_confirm=True,
        category="computer_use",
    )
    async def _screen_capture(**kwargs):
        return await screen_capture(
            path=kwargs.get("path"),
            region=kwargs.get("region"),
            context=kwargs.get("context"),
        )

    @registry.register(
        name="mouse_move",
        description="Move the macOS mouse pointer to screen coordinates (x, y).",
        parameters={
            "type": "object",
            "properties": {
                "x": {"type": "number", "description": "Screen x coordinate"},
                "y": {"type": "number", "description": "Screen y coordinate"},
            },
            "required": ["x", "y"],
        },
        requires_confirm=True,
        category="computer_use",
    )
    async def _mouse_move(**kwargs):
        return await mouse_move(x=float(kwargs["x"]), y=float(kwargs["y"]))

    @registry.register(
        name="mouse_click",
        description=(
            "Click at screen coordinates (x, y). button: left|right, "
            "clicks: 1 single / 2 double. For GUI automation without APIs."
        ),
        parameters={
            "type": "object",
            "properties": {
                "x": {"type": "number", "description": "Screen x coordinate"},
                "y": {"type": "number", "description": "Screen y coordinate"},
                "button": {
                    "type": "string", "enum": ["left", "right"], "default": "left",
                },
                "clicks": {"type": "integer", "default": 1, "minimum": 1, "maximum": 3},
            },
            "required": ["x", "y"],
        },
        requires_confirm=True,
        category="computer_use",
    )
    async def _mouse_click(**kwargs):
        return await mouse_click(
            x=float(kwargs["x"]),
            y=float(kwargs["y"]),
            clicks=int(kwargs.get("clicks", 1)),
            button=kwargs.get("button", "left"),
        )

    @registry.register(
        name="mouse_scroll",
        description="Scroll vertically (delta_y > 0 up, < 0 down) or horizontally (delta_x) at the current or given position.",
        parameters={
            "type": "object",
            "properties": {
                "delta_y": {"type": "integer", "description": "Vertical scroll amount (positive = up)"},
                "delta_x": {"type": "integer", "default": 0, "description": "Optional horizontal scroll amount"},
                "x": {"type": "number", "description": "Optional x to scroll at"},
                "y": {"type": "number", "description": "Optional y to scroll at"},
            },
            "required": ["delta_y"],
        },
        requires_confirm=True,
        category="computer_use",
    )
    async def _mouse_scroll(**kwargs):
        return await mouse_scroll(
            delta_y=int(kwargs["delta_y"]),
            x=kwargs.get("x"),
            y=kwargs.get("y"),
            delta_x=int(kwargs.get("delta_x") or 0),
        )

    @registry.register(
        name="mouse_drag",
        description=(
            "Press at (x1, y1), drag smoothly to (x2, y2) and release (logical screen points). "
            "Use for selecting text, moving windows, sliders or drag-and-drop."
        ),
        parameters={
            "type": "object",
            "properties": {
                "x1": {"type": "number", "description": "Start x coordinate"},
                "y1": {"type": "number", "description": "Start y coordinate"},
                "x2": {"type": "number", "description": "End x coordinate"},
                "y2": {"type": "number", "description": "End y coordinate"},
                "duration": {"type": "number", "default": 0.3, "description": "Drag duration in seconds"},
                "button": {"type": "string", "enum": ["left", "right"], "default": "left"},
            },
            "required": ["x1", "y1", "x2", "y2"],
        },
        requires_confirm=True,
        category="computer_use",
    )
    async def _mouse_drag(**kwargs):
        return await mouse_drag(
            x1=float(kwargs["x1"]),
            y1=float(kwargs["y1"]),
            x2=float(kwargs["x2"]),
            y2=float(kwargs["y2"]),
            duration=float(kwargs.get("duration") or 0.3),
            button=kwargs.get("button", "left"),
        )

    @registry.register(
        name="keyboard_type",
        description=(
            "Type a Unicode string into the currently focused field. method=auto (default) "
            "uses clipboard paste (pbcopy + cmd+v, restoring the clipboard) for long or "
            "non-ASCII text, and per-character Unicode events otherwise; method=type forces "
            "character typing, method=paste forces clipboard paste."
        ),
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Text to type"},
                "method": {
                    "type": "string",
                    "enum": ["auto", "type", "paste"],
                    "default": "auto",
                    "description": "Input method: auto | type | paste",
                },
            },
            "required": ["text"],
        },
        requires_confirm=True,
        category="computer_use",
    )
    async def _keyboard_type(**kwargs):
        return await keyboard_type(text=kwargs["text"], method=kwargs.get("method", "auto"))

    @registry.register(
        name="keyboard_hotkey",
        description=(
            "Send a hotkey, e.g. 'cmd+c', 'cmd+shift+p', 'ctrl+up'. "
            "Special keys: return/tab/space/delete/escape/up/down/left/right/f1-f12."
        ),
        parameters={
            "type": "object",
            "properties": {
                "spec": {"type": "string", "description": "Hotkey spec, e.g. cmd+c"},
            },
            "required": ["spec"],
        },
        requires_confirm=True,
        category="computer_use",
    )
    async def _keyboard_hotkey(**kwargs):
        return await keyboard_hotkey(spec=kwargs["spec"])

    @registry.register(
        name="app_activate",
        description="Bring an app to the foreground by display name (e.g. 'Safari').",
        parameters={
            "type": "object",
            "properties": {
                "app_name": {"type": "string", "description": "App display name"},
            },
            "required": ["app_name"],
        },
        requires_confirm=True,
        category="computer_use",
    )
    async def _app_activate(**kwargs):
        return await app_activate(app_name=kwargs["app_name"])

    @registry.register(
        name="window_list",
        description=(
            "List on-screen windows (front-to-back) with app name, title, pid and logical "
            "bounds. Read-only; works with Screen Recording permission (titles may be empty "
            "without it). Use it to find which app/window to operate or to get a pid for ui_inspect."
        ),
        parameters={
            "type": "object",
            "properties": {
                "app": {"type": "string", "description": "Optional app-name substring filter (e.g. 'Finder')"},
                "limit": {"type": "integer", "default": 20, "description": "Max windows to return (1-100)"},
                "include_all": {
                    "type": "boolean",
                    "default": False,
                    "description": "Include panels/menubar layers (default: normal windows only)",
                },
            },
        },
        category="computer_use",
    )
    async def _window_list(**kwargs):
        return await window_list(
            app=kwargs.get("app"),
            limit=int(kwargs.get("limit") or 20),
            include_all=bool(kwargs.get("include_all")),
        )

    @registry.register(
        name="ui_inspect",
        description=(
            "Read the macOS accessibility tree of the frontmost app (or a pid from "
            "window_list): returns indexed UI elements with role, title, value, description, "
            "logical-point bounds, enabled/focused. Prefer this over pure vision to locate "
            "buttons/fields, then call ui_action(index, ...) or mouse_click at bounds center. "
            "Requires Accessibility permission; pass query to filter."
        ),
        parameters={
            "type": "object",
            "properties": {
                "pid": {"type": "integer", "description": "Optional target app pid (default: frontmost app)"},
                "max_elements": {"type": "integer", "default": 80, "description": "Max elements (1-300)"},
                "max_depth": {"type": "integer", "default": 8, "description": "Max tree depth (1-12)"},
                "query": {"type": "string", "description": "Optional case-insensitive filter over role/title/value/description"},
            },
        },
        category="computer_use",
    )
    async def _ui_inspect(**kwargs):
        return await ui_inspect(
            pid=kwargs.get("pid"),
            max_elements=int(kwargs.get("max_elements") or 80),
            max_depth=int(kwargs.get("max_depth") or 8),
            query=kwargs.get("query"),
        )

    @registry.register(
        name="ui_action",
        description=(
            "Act on an element returned by the latest ui_inspect: action=press (AXPress) | "
            "focus | set_value (requires value). Uses the element index from ui_inspect."
        ),
        parameters={
            "type": "object",
            "properties": {
                "index": {"type": "integer", "description": "Element index from the latest ui_inspect"},
                "action": {
                    "type": "string",
                    "enum": ["press", "focus", "set_value"],
                    "default": "press",
                },
                "value": {"type": "string", "description": "Value for set_value"},
            },
            "required": ["index"],
        },
        requires_confirm=True,
        category="computer_use",
    )
    async def _ui_action(**kwargs):
        return await ui_action(
            index=int(kwargs["index"]),
            action=kwargs.get("action", "press"),
            value=kwargs.get("value"),
        )

    @registry.register(
        name="computer_use_status",
        description=(
            "Report computer-use capability: platform support, Screen Recording / "
            "Accessibility permissions, display sizes/scale, frontmost app and cursor. "
            "Call before using screen_capture / mouse / keyboard / window / ui tools. "
            "Pass prompt=true to trigger the macOS permission prompts that add this app to "
            "the Screen Recording / Accessibility lists in System Settings."
        ),
        parameters={
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "boolean",
                    "default": False,
                    "description": "Trigger macOS Screen Recording + Accessibility permission prompts",
                },
            },
        },
        category="computer_use",
    )
    async def _computer_use_status(**kwargs):
        return computer_use_status(prompt=bool(kwargs.get("prompt")))

    # ---------------------------------------------------------------------------
    # P2-1: MCP 连接器（服务器配置在能力中心 / ~/.config/entelechy/mcp_servers.json）
    # ---------------------------------------------------------------------------

    @registry.register(
        name="mcp_list_tools",
        description=(
            "List configured MCP connector servers and their tools. Call this before "
            "mcp_call_tool when the task needs an external service (Feishu/Notion/database/etc.)."
        ),
        parameters={
            "type": "object",
            "properties": {
                "server": {"type": "string", "description": "Optional server name filter"},
            },
        },
        category="mcp",
    )
    async def _mcp_list_tools(**kwargs):
        from entelechy.tools.mcp_runtime import get_runtime

        servers = await get_runtime().list_servers()
        server = str(kwargs.get("server") or "").strip()
        if server:
            servers = [s for s in servers if s["name"] == server]
        return {
            "success": True,
            "servers": [
                {
                    "name": s["name"],
                    "transport": s["transport"],
                    "connected": s["connected"],
                    "tool_count": s["tool_count"],
                }
                for s in servers
            ],
            "tools": [
                {"server": s["name"], "tool": t["name"], "description": t["description"]}
                for s in servers
                for t in s["tools"]
            ],
        }

    @registry.register(
        name="mcp_call_tool",
        description=(
            "Invoke a tool on a configured MCP connector server. Pass server, tool (name from "
            "mcp_list_tools) and arguments as a JSON object."
        ),
        parameters={
            "type": "object",
            "properties": {
                "server": {"type": "string", "description": "MCP server name"},
                "tool": {"type": "string", "description": "Tool name on that server"},
                "arguments": {"type": "object", "description": "Arguments object for the MCP tool"},
            },
            "required": ["server", "tool"],
        },
        category="mcp",
    )
    async def _mcp_call_tool(**kwargs):
        from entelechy.tools.mcp_runtime import get_runtime

        server = str(kwargs.get("server") or "").strip()
        tool = str(kwargs.get("tool") or "").strip()
        arguments = kwargs.get("arguments") or {}
        if not isinstance(arguments, dict):
            arguments = {}
        if not server or not tool:
            return {"success": False, "error": "server and tool are required"}
        try:
            result = await get_runtime().call_tool(server, tool, arguments)
            return {"success": True, "server": server, "tool": tool, "result": result}
        except Exception as exc:
            return {"success": False, "error": f"{type(exc).__name__}: {exc}"}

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

    registry._registering_builtins = False
    logger.info("All built-in tools registered (%d total)", len(registry.list_tools()))
