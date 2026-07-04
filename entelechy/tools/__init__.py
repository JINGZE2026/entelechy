"""Tool package initialization — registers all built-in tools."""
from __future__ import annotations

import logging

from entelechy.tools.browser import (
    browser_click,
    browser_extract,
    browser_fill,
    browser_navigate,
    browser_screenshot,
)
from entelechy.tools.code_execute import code_execute
from entelechy.tools.file_tools import file_list, file_read, file_write
from entelechy.tools.registry import ToolRegistry
from entelechy.tools.web_search import web_search

logger = logging.getLogger(__name__)


def register_builtin_tools(registry: ToolRegistry) -> None:
    """Register all built-in tools to the given registry."""

    @registry.register(
        name="browser_navigate",
        description="Navigate to a URL. Falls back to static fetch if WebBridge is unavailable.",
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
        description="Click an element on the page by CSS selector. Requires WebBridge.",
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
        description="Fill an input field by CSS selector. Requires WebBridge.",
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
        description="Take a screenshot of the page or a specific element. Requires WebBridge.",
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
        description="Extract structured text, links, and metadata from the current page.",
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
        description="Search the web for information using DuckDuckGo.",
        parameters={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search query string",
                },
                "max_results": {
                    "type": "integer",
                    "default": 5,
                    "description": "Maximum number of results",
                },
            },
            "required": ["query"],
        },
        category="information",
    )
    async def _web_search(**kwargs):
        return await web_search(**kwargs)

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
        description="Write or overwrite a file within the workspace.",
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
                    "default": 10.0,
                    "description": "Execution timeout in seconds",
                },
            },
            "required": ["code"],
        },
        requires_confirm=True,
        category="execution",
    )
    async def _code_execute(**kwargs):
        return await code_execute(**kwargs)

    logger.info("All built-in tools registered (%d total)", len(registry.list_tools()))
