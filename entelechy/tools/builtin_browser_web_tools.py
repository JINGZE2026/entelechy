"""Browser, web search/fetch and image generation tools.

Extracted from entelechy.tools.register_builtin_tools; call order preserves
the original tool registration order.
"""
from __future__ import annotations

from entelechy.tools.registry import ToolRegistry


def register_browser_web_tools(registry: ToolRegistry) -> None:
    from entelechy.tools import (
        browser_click,
        browser_extract,
        browser_fill,
        browser_navigate,
        browser_screenshot,
        web_search,
    )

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
