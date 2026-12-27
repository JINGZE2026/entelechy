"""Unified LLM adapter supporting OpenAI, Anthropic, and local models."""
from __future__ import annotations

import json
import logging
import os
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx

logger = logging.getLogger(__name__)


# ----------------------------------------------------------------------
# Gateway error sanitisation — single source of truth
# ----------------------------------------------------------------------
# Several OpenAI-compatible gateways mislabel plain (or already-decoded) bodies
# as ``Content-Encoding: gzip``. Any consumer that trusts that header ends up
# raising ``zlib.error: Error -3 while decompressing data: incorrect header
# check``. Those low-level strings must never reach the UI, so every error
# boundary funnels text through this helper instead of duplicating the match in
# each handler (the previous scattergun approach left gaps that leaked raw
# ``Error -3`` output to end users).
_GZIP_ERROR_MARKERS = (
    "incorrect header check",
    "decompressing data",
    "while decompressing",
    "zlib.error",
    "decodingerror",
)

GATEWAY_COMPRESSION_MESSAGE = (
    "模型网关返回了无效的压缩响应（已请求禁用 gzip）。"
    "请重试；若仍失败，请在设置中切换模型，或检查网关/代理的 Content-Encoding 配置。"
)


def friendly_gateway_error(exc: BaseException | str | None) -> str:
    """Return a user-facing error message, hiding low-level compression failures.

    Accepts an exception or a raw string. Non-compression errors pass through
    unchanged so genuine failures keep their diagnostic value.
    """
    raw = str(exc) if exc is not None else ""
    if not raw:
        return "未知错误"
    lowered = raw.lower()
    if any(marker in lowered for marker in _GZIP_ERROR_MARKERS):
        return GATEWAY_COMPRESSION_MESSAGE
    return raw


async def _safe_sse_lines(response: httpx.Response):
    """Yield SSE lines without trusting a broken Content-Encoding header.

    A few local gateways label plain SSE as gzip. `aiter_lines()` then raises
    before callers can handle the response. Reading raw bytes lets us detect
    the gzip magic header and gracefully treat mislabeled bodies as plain UTF-8.
    """
    raw = bytearray()
    header_probe = bytearray()
    # Tri-state: None = not enough bytes yet to decide.
    encoded: bool | None = None
    claims_gzip = response.headers.get("content-encoding", "").lower() == "gzip"
    async for chunk in response.aiter_raw():
        # The first flush can legitimately be shorter than the 2-byte gzip
        # magic number, so buffer until there are enough bytes to decide.
        # Deciding on a short chunk would misclassify a real gzip body as
        # plain text and corrupt the stream.
        if encoded is None:
            header_probe.extend(chunk)
            if len(header_probe) >= 2:
                encoded = claims_gzip and bytes(header_probe[:2]) == b"\x1f\x8b"
        raw.extend(chunk)
        if encoded is False:
            while b"\n" in raw:
                line, _, rest = raw.partition(b"\n")
                raw = bytearray(rest)
                yield line.decode("utf-8", "replace").rstrip("\r")
    if encoded:
        import gzip
        try:
            raw = bytearray(gzip.decompress(bytes(raw)))
        except Exception:
            return
    if raw:
        for line in bytes(raw).splitlines():
            yield line.decode("utf-8", "replace").rstrip("\r")


# ----------------------------------------------------------------------
# Cost accounting hook (real-time usage tracking)
# ----------------------------------------------------------------------
# Every LLM call — streaming or not, OpenAI- or Anthropic-flavoured — records
# its token usage into the global CostTracker exactly once. The tracker backs
# the /cost endpoint and the right-hand Inspector (费用 tab + 概览 token stat).
# Recording is strictly best-effort: a failure here must never break the reply.

def _fatal_provider_error(exc: BaseException) -> RuntimeError | None:
    """Map non-retryable auth/billing errors to a clear, immediate failure."""
    response = getattr(exc, "response", None)
    code = getattr(response, "status_code", None)
    if code == 402:
        return RuntimeError("模型额度不足（HTTP 402 Payment Required）：请充值 DeepSeek 余额或切换 API Key/模型")
    if code == 401:
        return RuntimeError("模型鉴权失败（HTTP 401 Unauthorized）：请检查 API Key 是否有效")
    if code == 403:
        return RuntimeError("模型访问被拒绝（HTTP 403 Forbidden）：请检查账号/模型权限")
    return None


def _record_cost(model: str, usage: dict | None, call_type: str = "chat") -> None:
    """Record token usage into the global CostTracker. Never raises."""
    if not usage:
        return
    try:
        from entelechy.core.cost_tracker import get_cost_tracker

        get_cost_tracker().record_from_usage(model, usage, call_type=call_type)
    except Exception:  # pragma: no cover - defensive
        logger.debug("cost recording skipped", exc_info=True)


def _anthropic_usage_to_openai(usage: dict | None) -> dict | None:
    """Convert Anthropic ``{input_tokens, output_tokens}`` to OpenAI-style."""
    if not usage:
        return None
    return {
        "prompt_tokens": usage.get("input_tokens", 0),
        "completion_tokens": usage.get("output_tokens", 0),
    }


def _sanitize_no_proxy_env() -> None:
    """Strip bare IPv6 loopback entries from NO_PROXY-style variables.

    httpx <= 0.28 cannot parse a bare ``::1`` entry in ``no_proxy`` / ``NO_PROXY``
    and raises ``InvalidURL: Invalid port: ':1'``. Bracketed ``[::1]`` is also
    unsupported by many proxy parsers, so the safest common denominator is to
    keep only hostnames and IPv4 addresses.
    """
    for key in ("no_proxy", "NO_PROXY"):
        value = os.environ.get(key, "")
        if not value:
            continue
        entries = [e.strip() for e in value.split(",")]
        cleaned = [e for e in entries if e and e != "::1" and e != "[::1]"]
        new_value = ",".join(cleaned)
        if new_value != value:
            os.environ[key] = new_value
            logger.debug("Sanitized %s: %r -> %r", key, value, new_value)


# Run once at import time so all httpx clients created later are safe.
_sanitize_no_proxy_env()


@dataclass
class ToolCall:
    """A single tool call from the LLM response."""

    id: str  # Unique call ID for matching tool results
    name: str  # Tool name
    arguments: str  # Raw JSON string of arguments
    parsed_arguments: dict = field(default_factory=dict)  # Parsed arguments dict

    def __post_init__(self):
        if self.arguments and not self.parsed_arguments:
            try:
                self.parsed_arguments = json.loads(self.arguments)
            except json.JSONDecodeError:
                self.parsed_arguments = {}


@dataclass
class Message:
    """A chat message.

    ``content`` is normally a string.  Multimodal user messages (W10 image
    attachments) may use a list of content blocks such as
    ``[{"type": "text", ...}, {"type": "image_url", ...}]``; conversation
    history and memory keep the original clean text instead.
    """

    role: Literal["system", "user", "assistant", "tool"]
    content: str | list[dict[str, Any]]
    name: str | None = None  # For tool messages
    tool_calls: list[ToolCall] | None = None  # For assistant messages with tool calls
    tool_call_id: str | None = None  # For tool result messages


def message_text(content: Any) -> str:
    """Return the text portion of a string or multimodal content-block list."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text") or ""))
        return "\n".join(parts)
    if content is None:
        return ""
    return str(content)


@dataclass
class LLMResponse:
    """Standardized LLM response."""

    content: str
    usage: dict | None = None
    model: str | None = None
    finish_reason: str | None = None
    tool_calls: list[ToolCall] | None = None  # Native function calling tool calls


@dataclass
class ReactStreamChunk:
    """Structured chunk yielded by ``chat(stream_react=True)``.

    The ReAct loop consumes this to drive a Claude-Code-style typewriter:

    * ``text`` -- an incremental text token. Yielded live as it arrives so the
      client can render a real token-by-token typewriter (first token shows
      immediately instead of waiting for the whole answer). May be empty.
    * ``tool_calls`` -- populated (non-None) ONLY on the final chunk when the
      model decided to call tools; ``None`` on intermediate text chunks and on
      the final chunk of a pure-text answer.
    * ``finish_reason`` -- set on the final chunk ("stop" / "tool_calls" / ...).
    """

    text: str = ""
    tool_calls: list[ToolCall] | None = None
    usage: dict | None = None
    finish_reason: str | None = None


# C2: 真实 token 计量 — 优先 tiktoken（cl100k_base，可选依赖），
# 不可用时回退到原有 CJK/Latin 启发式。
_TIKTOKEN_ENCODER: Any = None
_TIKTOKEN_TRIED = False


def _tiktoken_encoder() -> Any:
    global _TIKTOKEN_ENCODER, _TIKTOKEN_TRIED
    if not _TIKTOKEN_TRIED:
        _TIKTOKEN_TRIED = True
        try:
            import tiktoken

            _TIKTOKEN_ENCODER = tiktoken.get_encoding("cl100k_base")
        except Exception:  # noqa: BLE001 - 可选依赖缺失/离线环境
            _TIKTOKEN_ENCODER = None
    return _TIKTOKEN_ENCODER


class LLMAdapter:
    """Unified adapter for multiple LLM providers via OpenAI-compatible API."""

    # Provider context window sizes (in tokens)
    CONTEXT_WINDOWS: dict[str, int] = {
        # OpenAI (GPT-5 series)
        "gpt-5.6-sol": 1_000_000,
        "gpt-5.5": 1_000_000,
        "gpt-5.4-mini": 400_000,    # verified: OpenAI docs 400K context (2026-07)
        "gpt-5.4-nano": 400_000,    # verified: OpenAI docs 400K context (2026-07)
        "gpt-4o": 128_000,          # legacy, kept for compat
        "gpt-4o-mini": 128_000,     # legacy, kept for compat
        "gpt-4-turbo": 128_000,     # legacy, kept for compat
        "gpt-4": 8_192,
        "gpt-3.5-turbo": 16_385,
        # Anthropic (Claude 5 family)
        "claude-opus-5": 1_000_000,
        "claude-sonnet-5": 1_000_000,
        "claude-fable-5": 1_000_000,
        "claude-haiku-4-5": 200_000,  # verified (Claude Haiku 4.5 = 200K context, 2026)
        # Kimi (Moonshot)
        "kimi-k3": 1_000_000,
        # DeepSeek (V4 / V4.1) — verified via GET /v1/models context_window
        "deepseek-flash": 1_048_576,
        "deepseek-chat": 128_000,
        "deepseek-v4-pro": 1_048_576,
        "deepseek-v4-flash": 1_048_576,
        # Qwen (3.5 / 3.6 / 3.7 / 3.8 series + long + coder)
        "qwen3.7-max": 1_000_000,
        "qwen3.7-plus": 1_000_000,
        "qwen3.7-flash": 1_000_000,
        "qwen3.8-max-preview": 1_000_000,
        "qwen3.6-flash": 1_000_000,
        "qwen3.6-plus": 1_000_000,
        "qwen3.5-plus": 1_000_000,
        "qwen3.5-flash": 1_000_000,
        "qwen-long": 10_000_000,   # ultra-long document context (10M)
        "qwen3-coder-plus": 1_000_000,
        "qwen3-coder-flash": 1_000_000,
        # GLM (5 / 5.2)
        "glm-5.2": 1_000_000,
        "glm-5": 200_000,
        # MiniMax
        "MiniMax-M3": 1_000_000,  # 1M context window
        "MiniMax-M2.7": 200_000,
        "MiniMax-M2.5": 200_000,
        # Doubao (Seed 2.0 / 2.1 + evolving)
        "doubao-seed-2-1-pro": 256_000,
        "doubao-seed-1-8": 128_000,
        "doubao-seed-1-5-pro": 128_000,
        "doubao-seed-evolving": 1_000_000,   # dynamic weekly-updated model, 1M context
        "doubao-seed-2.0-lite": 256_000,
        "doubao-seed-2.0-mini": 256_000,
        "doubao-seed-2.1-turbo": 256_000,
        # Tencent Hunyuan (Hy3)
        "hy3": 256_000,                  # verified: 256K context (2026-07)
        "hy3-preview": 256_000,
        # Agnes AI
        "agnes-3.0-flash": 512_000,     # per official docs (512K); verify
        "agnes-2.5-flash": 512_000,     # per official docs (512K); some sources cite 128K/1M — verify
        # Local
        "llama3": 8_192,
        "qwen2": 32_768,
        "mistral": 32_000,
        "phi4": 16_384,
    }
    # Default context window if model is not listed
    DEFAULT_CONTEXT_WINDOW = 8_192
    # Safety margin — never use more than this fraction of context window
    CONTEXT_SAFETY_MARGIN = 0.85

    def __init__(self, config) -> None:
        """Initialize adapter with AgentConfig.

        Prefer ``create_adapter(config)`` over direct instantiation so the
        correct provider-specific backend is selected (e.g. AnthropicAdapter
        for the native /v1/messages API).
        """
        self.cfg = config.llm
        self._client: httpx.AsyncClient | None = None

        # Historical note: Anthropic previously required a proxy because this
        # adapter only spoke the OpenAI /chat/completions format. That is now
        # handled by AnthropicAdapter (see create_adapter). If someone still
        # constructs LLMAdapter directly with provider="anthropic", warn them.
        if self.cfg.provider == "anthropic":
            logger.warning(
                "LLMAdapter was constructed directly with provider='anthropic'. "
                "Use create_adapter(config) instead to get AnthropicAdapter, which "
                "speaks the native /v1/messages API (x-api-key header, content "
                "blocks). Falling back to OpenAI-compatible format is likely to fail."
            )

    @classmethod
    def window_for_model(cls, model: str | None) -> int | None:
        """Known context window for a model name; None when unknown."""
        name = model or ""
        # Check exact match first
        if name in cls.CONTEXT_WINDOWS:
            return cls.CONTEXT_WINDOWS[name]
        # Check prefix match (e.g. "gpt-4o-2024-05-13" → "gpt-4o")
        for prefix, size in cls.CONTEXT_WINDOWS.items():
            if name.startswith(prefix):
                return size
        return None

    @property
    def context_window(self) -> int:
        """Return the context window size for the current model."""
        return self.window_for_model(self.cfg.model) or self.DEFAULT_CONTEXT_WINDOW

    @property
    def max_input_tokens(self) -> int:
        """Maximum tokens available for input (context window minus output budget)."""
        output_budget = self.cfg.max_tokens or 4096
        return int(self.context_window * self.CONTEXT_SAFETY_MARGIN) - output_budget

    @staticmethod
    def estimate_tokens(text: Any) -> int:
        """Token count estimate.

        Prefers tiktoken cl100k_base when available; falls back to the
        CJK/Latin heuristic otherwise.
        Accepts multimodal content-block lists by measuring their text blocks.
        """
        text = message_text(text)
        if not text:
            return 0
        encoder = _tiktoken_encoder()
        if encoder is not None:
            try:
                return len(encoder.encode(text, disallowed_special=())) + 1
            except Exception:  # noqa: BLE001
                pass
        # CJK characters are ~1.5 tokens each, Latin ~0.25 tokens each
        cjk = sum(1 for c in text if '\u4e00' <= c <= '\u9fff')
        latin = len(text) - cjk
        return int(cjk * 1.5 + latin * 0.25) + 1

    def trim_messages(self, messages: list[Message], max_tokens: int | None = None) -> list[Message]:
        """Trim messages to fit within token budget.

        Preserves system prompt + most recent messages, drops oldest
        user/assistant pairs first.
        """
        budget = max_tokens or self.max_input_tokens
        if not messages:
            return messages

        # Always keep system message
        system_msgs = [m for m in messages if m.role == "system"]
        non_system = [m for m in messages if m.role != "system"]

        # Calculate system message tokens
        system_tokens = sum(self.estimate_tokens(m.content or "") for m in system_msgs)
        remaining = budget - system_tokens

        if remaining <= 0:
            logger.warning("System prompt alone exceeds token budget (%d > %d)", system_tokens, budget)
            return system_msgs

        # Add messages from newest to oldest until budget exhausted
        kept = []
        used = 0
        for msg in reversed(non_system):
            msg_tokens = self.estimate_tokens(msg.content or "")
            if used + msg_tokens > remaining:
                break
            kept.append(msg)
            used += msg_tokens

        kept.reverse()
        result = system_msgs + kept

        if len(result) < len(messages):
            trimmed = len(messages) - len(result)
            logger.info("Trimmed %d messages to fit token budget (used %d/%d)", trimmed, system_tokens + used, budget)

        return result

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            # Some OpenAI-compatible gateways advertise ``Content-Encoding:
            # gzip`` while returning an uncompressed SSE body. httpx then
            # raises ``zlib.error: Error -3 ... incorrect header check``
            # before the stream reaches the agent. Requesting identity keeps
            # the wire format deterministic; SSE payloads are small and this
            # avoids a provider/proxy compression mismatch.
            headers: dict[str, str] = {"Accept-Encoding": "identity"}
            if self.cfg.api_key:
                if getattr(self.cfg, "provider", "") == "dots":
                    # Dots / askdiandian expects the api-key header (Bearer also
                    # accepted by some deployments but api-key is canonical).
                    headers["api-key"] = self.cfg.api_key
                else:
                    headers["Authorization"] = f"Bearer {self.cfg.api_key}"
            self._client = httpx.AsyncClient(
                base_url=self.cfg.base_url or "https://api.openai.com/v1",
                headers=headers,
                timeout=self.cfg.timeout,
            )
        return self._client

    async def chat(
        self,
        messages: list[Message],
        stream: bool = False,
        stream_react: bool = False,
        tools: list[dict] | None = None,
        **overrides,
    ) -> LLMResponse | AsyncIterator[str] | AsyncIterator[ReactStreamChunk]:
        """Send a chat completion request.

        Args:
            messages: List of Message objects.
            stream: Whether to stream the response as plain text tokens.
            stream_react: If True, stream as structured ``ReactStreamChunk``
                events (live text tokens + a final tool-calls signal). Used by
                the agent's streaming ReAct loop for real token-by-token output.
            tools: Optional list of OpenAI function-calling tool definitions.
            **overrides: Override model, temperature, max_tokens, etc.

        Returns:
            LLMResponse for non-streaming, AsyncIterator[str] for ``stream``,
            or AsyncIterator[ReactStreamChunk] for ``stream_react``.
        """
        model = overrides.get("model", self.cfg.model)
        temperature = overrides.get("temperature", self.cfg.temperature)
        max_tokens = overrides.get("max_tokens", self.cfg.max_tokens)

        # Build messages with tool_calls / tool result support
        raw_messages = []
        for m in messages:
            msg = {"role": m.role}
            if m.content is not None:
                msg["content"] = m.content
            if m.name:
                msg["name"] = m.name
            if m.tool_call_id:
                msg["tool_call_id"] = m.tool_call_id
            # Assistant message with native tool calls
            if m.role == "assistant" and m.tool_calls:
                msg["tool_calls"] = [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.name,
                            "arguments": tc.arguments,
                        },
                    }
                    for tc in m.tool_calls
                ]
            raw_messages.append(msg)

        payload = {
            "model": model,
            "messages": raw_messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": stream,
        }
        # Thinking-enabled backends (e.g. DeepSeek V4) default to a high
        # reasoning effort that can consume the whole completion budget on
        # reasoning_content, leaving content empty. Allow an explicit effort,
        # including per-call overrides used by the gateway's empty-response
        # retry path.
        reasoning_effort = overrides.get(
            "reasoning_effort", getattr(self.cfg, "reasoning_effort", None)
        )
        if reasoning_effort:
            payload["reasoning_effort"] = reasoning_effort
        # Add tools/functions if provided
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        # Clean None values
        payload = {k: v for k, v in payload.items() if v is not None}

        client = await self._get_client()
        retries = self.cfg.retries
        last_error: Exception | None = None

        for attempt in range(retries + 1):
            try:
                if stream_react:
                    return self._stream_chat_react(client, payload)
                if stream:
                    return self._stream_chat(client, payload)

                resp = await client.post("/chat/completions", json=payload)
                resp.raise_for_status()
                data = resp.json()
                choice = data["choices"][0]
                msg = choice["message"]

                # Parse native tool calls if present
                tool_calls = None
                if msg.get("tool_calls"):
                    tool_calls = []
                    for tc in msg["tool_calls"]:
                        fn = tc.get("function", {})
                        tool_calls.append(ToolCall(
                            id=tc.get("id", ""),
                            name=fn.get("name", ""),
                            arguments=fn.get("arguments", "{}"),
                        ))

                usage = data.get("usage")
                # Real-time cost accounting (non-streaming OpenAI-compatible path)
                _record_cost(model, usage, call_type="chat")

                return LLMResponse(
                    content=msg.get("content") or "",
                    usage=usage,
                    model=data.get("model"),
                    finish_reason=choice.get("finish_reason"),
                    tool_calls=tool_calls,
                )
            except Exception as exc:
                fatal = _fatal_provider_error(exc)
                if fatal is not None:
                    raise fatal from exc
                last_error = exc
                logger.warning("LLM request failed (attempt %d/%d): %s", attempt + 1, retries + 1, exc)
                if attempt < retries:
                    import asyncio
                    await asyncio.sleep(2 ** attempt)  # Exponential backoff

        raise RuntimeError(f"LLM request failed after {retries + 1} attempts: {last_error}")

    async def _stream_chat(
        self,
        client: httpx.AsyncClient,
        payload: dict,
    ) -> AsyncIterator[str]:
        """Stream chat completion chunks."""
        payload["stream"] = True
        # Ask OpenAI-compatible servers to attach a final usage chunk so we can
        # account for tokens even in streaming mode. Harmless if unsupported.
        payload.setdefault("stream_options", {"include_usage": True})
        retries = self.cfg.retries
        for attempt in range(retries + 1):
            usage = None
            yielded_any = False
            try:
                async with client.stream(
                    "POST", "/chat/completions", json=payload,
                    headers={"Accept-Encoding": "identity"},
                ) as response:
                    response.raise_for_status()
                    async for line in _safe_sse_lines(response):
                        if not line.startswith("data: "):
                            continue
                        data_str = line[6:]
                        if data_str.strip() == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_str)
                            # Usage typically arrives on the trailing chunk (empty choices).
                            if chunk.get("usage"):
                                usage = chunk["usage"]
                            delta = chunk["choices"][0]["delta"]
                            content = delta.get("content", "")
                            if content:
                                yielded_any = True
                                yield content
                        except (json.JSONDecodeError, KeyError, IndexError):
                            continue
                # Real-time cost accounting (streaming OpenAI-compatible path)
                _record_cost(payload.get("model", "unknown"), usage, call_type="chat")
                return
            except Exception as exc:
                if yielded_any:
                    raise  # already streamed tokens — don't retry, would duplicate content
                fatal = _fatal_provider_error(exc)
                if fatal is not None:
                    raise fatal from exc
                logger.warning("Stream request failed (attempt %d/%d): %s", attempt + 1, retries + 1, exc)
                if attempt < retries:
                    import asyncio
                    await asyncio.sleep(2 ** attempt)
                else:
                    raise

    async def _stream_chat_react(
        self,
        client: httpx.AsyncClient,
        payload: dict,
    ) -> AsyncIterator[ReactStreamChunk]:
        """Stream chat completion as structured ``ReactStreamChunk`` events.

        Yields live ``text`` tokens for typewriter rendering, and on the final
        chunk emits ``tool_calls`` (if the model decided to call tools) so the
        ReAct loop can branch without an extra request.
        """
        payload["stream"] = True
        # Capture token usage on the trailing chunk (see _stream_chat for rationale).
        payload.setdefault("stream_options", {"include_usage": True})
        retries = self.cfg.retries
        for attempt in range(retries + 1):
            tool_acc: dict[int, dict] = {}
            has_tools = False
            finish_reason: str | None = None
            usage = None
            yielded_any = False
            try:
                async with client.stream(
                    "POST", "/chat/completions", json=payload,
                    headers={"Accept-Encoding": "identity"},
                ) as response:
                    response.raise_for_status()
                    async for line in _safe_sse_lines(response):
                        if not line.startswith("data: "):
                            continue
                        data_str = line[6:]
                        if data_str.strip() == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_str)
                            if chunk.get("usage"):
                                usage = chunk["usage"]
                            choice = chunk["choices"][0]
                            delta = choice.get("delta", {})
                            finish_reason = choice.get("finish_reason") or finish_reason
                            content = delta.get("content")
                            if content:
                                yielded_any = True
                                yield ReactStreamChunk(text=content)
                            tcs = delta.get("tool_calls")
                            if tcs:
                                has_tools = True
                                for tc in tcs:
                                    idx = tc.get("index", 0)
                                    acc = tool_acc.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                                    fn = tc.get("function", {})
                                    if tc.get("id"):
                                        acc["id"] = tc["id"]
                                    if fn.get("name"):
                                        acc["name"] += fn["name"]
                                    if fn.get("arguments"):
                                        acc["arguments"] += fn["arguments"]
                        except (json.JSONDecodeError, KeyError, IndexError):
                            continue
                # Real-time cost accounting (streaming ReAct path)
                _record_cost(payload.get("model", "unknown"), usage, call_type="chat")
                if has_tools:
                    collected = [
                        ToolCall(id=acc["id"], name=acc["name"], arguments=acc["arguments"])
                        for _, acc in sorted(tool_acc.items())
                    ]
                    yield ReactStreamChunk(text="", tool_calls=collected, finish_reason=finish_reason, usage=usage)
                else:
                    yield ReactStreamChunk(text="", tool_calls=None, finish_reason=finish_reason, usage=usage)
                return
            except Exception as exc:
                if yielded_any:
                    raise  # already streamed tokens — don't retry, would duplicate content
                fatal = _fatal_provider_error(exc)
                if fatal is not None:
                    raise fatal from exc
                logger.warning("Stream ReAct request failed (attempt %d/%d): %s", attempt + 1, retries + 1, exc)
                if attempt < retries:
                    import asyncio
                    await asyncio.sleep(2 ** attempt)
                else:
                    raise

    async def judge(
        self,
        prompt: str,
        scoring_criteria: str | None = None,
        **overrides,
    ) -> dict:
        """LLM-as-Judge scoring.

        Args:
            prompt: The content to evaluate.
            scoring_criteria: Additional criteria text.
            **overrides: Model overrides.

        Returns:
            Dict with keys: score (float), reasoning (str).
        """
        system_msg = (
            "You are an expert evaluator. Score the provided content objectively.\n"
            "Respond ONLY in valid JSON format: {\"score\": <float 0-10>, \"reasoning\": \"...\"}\n"
            f"Criteria: {scoring_criteria or 'General quality and correctness.'}"
        )
        messages = [
            Message(role="system", content=system_msg),
            Message(role="user", content=prompt),
        ]
        resp = await self.chat(
            messages, temperature=0.0,
            max_tokens=getattr(self.cfg, "max_tokens", 512), **overrides,
        )
        try:
            result = json.loads(resp.content)
            return {
                "score": float(result.get("score", 5.0)),
                "reasoning": result.get("reasoning", ""),
            }
        except (json.JSONDecodeError, ValueError) as exc:
            logger.warning("Judge response parsing failed: %s", exc)
            return {"score": 5.0, "reasoning": f"Parse error: {exc}"}

    async def close(self) -> None:
        if self._client and not self._client.is_closed:
            await self._client.aclose()

    async def __aenter__(self) -> LLMAdapter:
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        await self.close()


class AnthropicAdapter(LLMAdapter):
    """Native adapter for the Anthropic Messages API (https://api.anthropic.com/v1/messages).

    Unlike the base LLMAdapter (which only speaks the OpenAI /chat/completions
    format), this adapter uses Anthropic's first-party protocol:

    - Auth via ``x-api-key`` + ``anthropic-version`` headers (not Bearer).
    - Endpoint ``POST /v1/messages``.
    - Messages use content blocks (``text`` / ``tool_use`` / ``tool_result``)
      instead of OpenAI's flat ``role``/``content`` + ``tool_calls``.
    - Tools use ``input_schema`` instead of ``parameters``.

    It satisfies the same public contract as LLMAdapter: ``chat()`` returns an
    LLMResponse (non-streaming) or an AsyncIterator[str] (streaming), and the
    returned LLMResponse.tool_calls are standard ToolCall objects, so the rest
    of Entelechy (ReAct loop, judge, etc.) is unchanged.
    """

    ANTHROPIC_VERSION = "2023-06-01"
    DEFAULT_BASE_URL = "https://api.anthropic.com"

    def __init__(self, config) -> None:
        self.cfg = config.llm
        self._client: httpx.AsyncClient | None = None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            headers = {
                "x-api-key": self.cfg.api_key or "",
                "anthropic-version": self.ANTHROPIC_VERSION,
                "content-type": "application/json",
                "Accept-Encoding": "identity",
            }
            self._client = httpx.AsyncClient(
                base_url=self.cfg.base_url or self.DEFAULT_BASE_URL,
                headers=headers,
                timeout=self.cfg.timeout,
            )
        return self._client

    # ------------------------------------------------------------------
    # Format conversion helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _convert_tools(tools: list[dict] | None) -> list[dict] | None:
        """Convert OpenAI-style tool defs to Anthropic ``tools`` format."""
        if not tools:
            return None
        converted = []
        for t in tools:
            fn = t.get("function", t)  # tolerate both wrapped and flat forms
            converted.append({
                "name": fn.get("name", ""),
                "description": fn.get("description", ""),
                "input_schema": fn.get("parameters", {"type": "object", "properties": {}}),
            })
        return converted

    @staticmethod
    def _to_anthropic(messages: list[Message]) -> tuple[str | None, list[dict]]:
        """Convert Entelechy Messages to (system_str, anthropic_messages).

        Mapping rules:
        - role == "system"         -> appended to the top-level ``system`` string
        - role == "tool"           -> user message with a ``tool_result`` block
        - assistant + tool_calls  -> assistant message with ``tool_use`` blocks
        - plain user/assistant     -> text content block
        """
        system_parts: list[str] = []
        ant_msgs: list[dict] = []
        for m in messages:
            if m.role == "system":
                if m.content:
                    system_parts.append(message_text(m.content))
                continue

            if m.role == "tool":
                ant_msgs.append({
                    "role": "user",
                    "content": [{
                        "type": "tool_result",
                        "tool_use_id": m.tool_call_id or "",
                        "content": m.content or "",
                    }],
                })
                continue

            content_blocks: list[dict] = []
            if m.role == "assistant" and m.tool_calls:
                for tc in m.tool_calls:
                    content_blocks.append({
                        "type": "tool_use",
                        "id": tc.id,
                        "name": tc.name,
                        "input": tc.parsed_arguments or {},
                    })
            if m.content:
                if isinstance(m.content, list):
                    for block in m.content:
                        if not isinstance(block, dict):
                            continue
                        block_type = block.get("type")
                        if block_type == "text":
                            content_blocks.append({"type": "text", "text": str(block.get("text") or "")})
                        elif block_type == "image_url":
                            url = ""
                            image_url = block.get("image_url")
                            if isinstance(image_url, dict):
                                url = str(image_url.get("url") or "")
                            elif isinstance(image_url, str):
                                url = image_url
                            if url.startswith("data:"):
                                header, _, data = url.partition(",")
                                media_type = header[5:].split(";")[0] or "image/png"
                                content_blocks.append({
                                    "type": "image",
                                    "source": {"type": "base64", "media_type": media_type, "data": data},
                                })
                            elif url:
                                content_blocks.append({"type": "image", "source": {"type": "url", "url": url}})
                else:
                    content_blocks.append({"type": "text", "text": message_text(m.content)})

            # Anthropic rejects empty content — guarantee at least one block.
            if not content_blocks:
                content_blocks.append({"type": "text", "text": ""})

            ant_msgs.append({"role": m.role, "content": content_blocks})

        # Anthropic requires the first message to be a user turn.
        if ant_msgs and ant_msgs[0]["role"] != "user":
            ant_msgs.insert(0, {"role": "user", "content": [{"type": "text", "text": "..."}]})

        system = "\n\n".join(system_parts) if system_parts else None
        return system, ant_msgs

    # ------------------------------------------------------------------
    # Core request
    # ------------------------------------------------------------------
    async def chat(
        self,
        messages: list[Message],
        stream: bool = False,
        stream_react: bool = False,
        tools: list[dict] | None = None,
        **overrides,
    ) -> LLMResponse | AsyncIterator[str] | AsyncIterator[ReactStreamChunk]:
        """Send a request to the Anthropic Messages API.

        Same signature/return contract as LLMAdapter.chat.
        """
        model = overrides.get("model", self.cfg.model)
        temperature = overrides.get("temperature", self.cfg.temperature)
        # max_tokens is REQUIRED by Anthropic (unlike OpenAI where it's optional).
        max_tokens = overrides.get("max_tokens", self.cfg.max_tokens) or 4096

        system, ant_msgs = self._to_anthropic(messages)
        ant_tools = self._convert_tools(tools)

        payload: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": ant_msgs,
            "temperature": temperature,
            "stream": stream,
        }
        if system:
            payload["system"] = system
        if ant_tools:
            payload["tools"] = ant_tools

        client = await self._get_client()
        retries = self.cfg.retries
        last_error: Exception | None = None

        for attempt in range(retries + 1):
            try:
                if stream_react:
                    return self._stream_messages_react(client, payload)
                if stream:
                    return self._stream_messages(client, payload)

                resp = await client.post("/v1/messages", json=payload)
                resp.raise_for_status()
                data = resp.json()

                content_blocks = data.get("content", [])
                text_parts: list[str] = []
                tool_calls: list[ToolCall] = []
                for block in content_blocks:
                    btype = block.get("type")
                    if btype == "text":
                        text_parts.append(block.get("text", ""))
                    elif btype == "tool_use":
                        tool_calls.append(ToolCall(
                            id=block.get("id", ""),
                            name=block.get("name", ""),
                            arguments=json.dumps(block.get("input", {}), ensure_ascii=False),
                        ))

                stop = data.get("stop_reason")
                finish_reason = "tool_calls" if stop == "tool_use" else (stop or "stop")

                usage = data.get("usage")
                # Real-time cost accounting (non-streaming Anthropic path)
                _record_cost(model, _anthropic_usage_to_openai(usage), call_type="chat")

                return LLMResponse(
                    content="".join(text_parts),
                    usage=usage,
                    model=data.get("model"),
                    finish_reason=finish_reason,
                    tool_calls=tool_calls or None,
                )
            except Exception as exc:
                fatal = _fatal_provider_error(exc)
                if fatal is not None:
                    raise fatal from exc
                last_error = exc
                logger.warning(
                    "Anthropic request failed (attempt %d/%d): %s",
                    attempt + 1, retries + 1, exc,
                )
                if attempt < retries:
                    import asyncio
                    await asyncio.sleep(2 ** attempt)  # Exponential backoff

        raise RuntimeError(f"Anthropic request failed after {retries + 1} attempts: {last_error}")

    async def _stream_messages(
        self,
        client: httpx.AsyncClient,
        payload: dict,
    ) -> AsyncIterator[str]:
        """Stream text deltas from the Anthropic Messages API (SSE)."""
        payload["stream"] = True
        usage = None
        async with client.stream(
            "POST", "/v1/messages", json=payload,
            headers={"Accept-Encoding": "identity"},
        ) as response:
            response.raise_for_status()
            async for line in _safe_sse_lines(response):
                if not line.startswith("data: "):
                    continue
                data_str = line[6:]
                if data_str.strip() == "[DONE]":
                    break
                try:
                    event = json.loads(data_str)
                except (json.JSONDecodeError, ValueError):
                    continue
                if event.get("type") == "content_block_delta":
                    delta = event.get("delta", {})
                    if delta.get("type") == "text_delta":
                        text = delta.get("text", "")
                        if text:
                            yield text
                elif event.get("type") == "message_delta":
                    # Final usage summary (input/output tokens) arrives here.
                    if event.get("usage"):
                        usage = event["usage"]
        # Real-time cost accounting (streaming Anthropic path)
        _record_cost(payload.get("model", "unknown"), _anthropic_usage_to_openai(usage), call_type="chat")

    async def _stream_messages_react(
        self,
        client: httpx.AsyncClient,
        payload: dict,
    ) -> AsyncIterator[ReactStreamChunk]:
        """Stream Anthropic Messages as structured ``ReactStreamChunk`` events."""
        payload["stream"] = True
        tool_acc: dict[int, dict] = {}
        has_tools = False
        finish_reason: str | None = None
        usage = None
        async with client.stream(
            "POST", "/v1/messages", json=payload,
            headers={"Accept-Encoding": "identity"},
        ) as response:
            response.raise_for_status()
            async for line in _safe_sse_lines(response):
                if not line.startswith("data: "):
                    continue
                data_str = line[6:]
                if data_str.strip() == "[DONE]":
                    break
                try:
                    event = json.loads(data_str)
                except (json.JSONDecodeError, ValueError):
                    continue
                etype = event.get("type")
                if etype == "content_block_delta":
                    delta = event.get("delta", {})
                    if delta.get("type") == "text_delta":
                        text = delta.get("text", "")
                        if text:
                            yield ReactStreamChunk(text=text)
                    elif delta.get("type") == "input_json_delta":
                        # Tool input arguments are streamed as partial JSON.
                        idx = event.get("index", 0)
                        acc = tool_acc.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                        acc["arguments"] += delta.get("partial_json", "")
                elif etype == "content_block_start":
                    block = event.get("content_block", {})
                    if block.get("type") == "tool_use":
                        idx = event.get("index", 0)
                        acc = tool_acc.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                        acc["id"] = block.get("id", "")
                        acc["name"] = block.get("name", "")
                        has_tools = True
                elif etype == "message_delta":
                    fd = event.get("delta", {})
                    if fd.get("stop_reason"):
                        finish_reason = fd["stop_reason"]
                    # Final usage summary (input/output tokens) arrives here.
                    if event.get("usage"):
                        usage = event["usage"]
        # Real-time cost accounting (streaming Anthropic ReAct path)
        _record_cost(payload.get("model", "unknown"), _anthropic_usage_to_openai(usage), call_type="chat")
        if has_tools:
            collected = [
                ToolCall(id=acc["id"], name=acc["name"], arguments=acc["arguments"])
                for _, acc in sorted(tool_acc.items())
            ]
            yield ReactStreamChunk(text="", tool_calls=collected, finish_reason=finish_reason)
        else:
            yield ReactStreamChunk(text="", tool_calls=None, finish_reason=finish_reason)


def create_adapter(config) -> LLMAdapter:
    """Return the appropriate LLM adapter for the configured provider.

    Use this instead of ``LLMAdapter(config)`` everywhere so that the
    provider-specific backend is selected automatically:

    - provider == "anthropic"  -> AnthropicAdapter (native /v1/messages)
    - everything else          -> LLMAdapter (OpenAI-compatible /chat/completions)
    """
    provider = getattr(getattr(config, "llm", None), "provider", None)
    if provider == "anthropic":
        return AnthropicAdapter(config)
    return LLMAdapter(config)
