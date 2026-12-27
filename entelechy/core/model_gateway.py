"""Minimal unified model gateway for the canonical Runner (W04).

Not a full ModelRouter: wraps an ``LLMAdapter`` (or compatible object),
normalizes responses/tool calls, records attempts/usage, and converts provider
failures into one ``ModelCallError``.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from entelechy.models.llm_adapter import LLMResponse, Message, ToolCall


class ModelCallError(Exception):
    """Normalized model invocation failure."""

    def __init__(
        self,
        message: str,
        *,
        retryable: bool = False,
        raw: Any = None,
        truncated: bool = False,
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.raw = raw
        # A2: the provider cut the completion short (finish_reason=length).
        # The runner recovers by asking the model to chunk its output instead
        # of failing the whole run.
        self.truncated = truncated


@dataclass
class ModelResponse:
    """Normalized canonical model response."""

    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: dict[str, Any] = field(default_factory=dict)
    model: str | None = None
    finish_reason: str | None = None
    attempt: int = 1
    raw: Any = None
    truncated: bool = False
    # C6: trace annotation when a fallback model answered after primary failure.
    fallback_from: str | None = None
    fallback_model: str | None = None


@runtime_checkable
class ModelGateway(Protocol):
    async def complete(
        self,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> ModelResponse:
        ...


def normalize_tool_call(item: Any) -> ToolCall:
    """Convert a dict/object tool call into canonical ``ToolCall``."""
    if isinstance(item, ToolCall):
        return item
    if isinstance(item, dict):
        raw_args = item.get("arguments", item.get("parsed_arguments", {}))
        if isinstance(raw_args, dict):
            arguments = dict(raw_args)
            raw = json.dumps(arguments, ensure_ascii=False)
        else:
            raw = str(raw_args or "")
            try:
                parsed = json.loads(raw) if raw.strip() else {}
                arguments = parsed if isinstance(parsed, dict) else {}
            except json.JSONDecodeError:
                arguments = {}
        name = item.get("name") or item.get("tool") or ""
        call_id = item.get("id") or f"call_{uuid.uuid4().hex[:12]}"
        return ToolCall(id=str(call_id), name=str(name), arguments=raw, parsed_arguments=arguments)
    raw_args = getattr(item, "arguments", "") or ""
    if isinstance(raw_args, dict):
        parsed = dict(raw_args)
        raw = json.dumps(parsed, ensure_ascii=False)
    else:
        raw = str(raw_args)
        try:
            parsed = json.loads(raw) if raw.strip() else {}
            if not isinstance(parsed, dict):
                parsed = {}
        except json.JSONDecodeError:
            parsed = {}
    return ToolCall(
        id=str(getattr(item, "id", "") or f"call_{uuid.uuid4().hex[:12]}"),
        name=str(getattr(item, "name", "") or getattr(item, "tool", "")),
        arguments=raw,
        parsed_arguments=parsed,
    )


_TRUNCATION_REASONS = {"length", "max_tokens", "max_output_tokens"}


def is_truncated(finish_reason: Any) -> bool:
    """True when the provider stopped the completion because of the budget."""
    return str(finish_reason or "").strip().lower() in _TRUNCATION_REASONS


def normalize_response(resp: Any, *, attempt: int = 1) -> ModelResponse:
    if isinstance(resp, ModelResponse):
        if attempt != 1 and resp.attempt == 1:
            resp.attempt = attempt
        return resp
    if isinstance(resp, dict):
        finish_reason = resp.get("finish_reason")
        return ModelResponse(
            content=str(resp.get("content") or ""),
            tool_calls=[normalize_tool_call(tc) for tc in (resp.get("tool_calls") or [])],
            usage=dict(resp.get("usage") or {}),
            model=resp.get("model"),
            finish_reason=finish_reason,
            attempt=attempt,
            raw=resp,
            truncated=is_truncated(finish_reason),
        )
    if isinstance(resp, LLMResponse) or hasattr(resp, "content"):
        finish_reason = getattr(resp, "finish_reason", None)
        return ModelResponse(
            content=str(getattr(resp, "content", "") or ""),
            tool_calls=[normalize_tool_call(tc) for tc in (getattr(resp, "tool_calls", None) or [])],
            usage=dict(getattr(resp, "usage", None) or {}),
            model=getattr(resp, "model", None),
            finish_reason=finish_reason,
            attempt=attempt,
            raw=resp,
            truncated=is_truncated(finish_reason),
        )
    raise ModelCallError(f"Unsupported model response type: {type(resp).__name__}")


async def _emit_delta(on_delta: Any, text: str) -> None:
    """Forward one streaming text delta to an optional sync/async callback."""
    if not on_delta or not text:
        return
    try:
        maybe = on_delta(text)
        if asyncio.iscoroutine(maybe):
            await maybe
    except Exception:  # noqa: BLE001 - UI delta failures must never abort a run
        pass


class AdapterModelGateway:
    """Wrap an existing ``LLMAdapter`` as a minimal ModelGateway."""

    def __init__(self, adapter: Any) -> None:
        self.adapter = adapter
        self.calls = 0
        self.attempts = 0
        self.last_error: str | None = None
        self.usage_totals: dict[str, int] = {
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
        }

    async def complete(
        self,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        **kwargs: Any,
    ) -> ModelResponse:
        self.calls += 1
        cfg = getattr(self.adapter, "cfg", None)
        if temperature is None:
            temperature = float(getattr(cfg, "temperature", 0.7))
        if max_tokens is None:
            max_tokens = int(getattr(cfg, "max_tokens", 4096) or 4096)
        configured_effort = getattr(cfg, "reasoning_effort", None)

        # A2: writing a whole page/document in one tool call is the single
        # most common cause of finish_reason=length failures.  When the tool
        # set contains a file/document writer, start from a larger completion
        # budget instead of the (often 4096) configured default.
        base_max = max_tokens
        if _has_write_heavy_tool(tools):
            base_max = max(base_max, 8192)

        # Thinking-enabled models can burn the entire completion budget on
        # reasoning content and return an empty message with no tool calls
        # (finish_reason == "length").  Escalate the budget across attempts,
        # then surface a *truncated* error so the runner can ask the model to
        # chunk its output instead of failing the run outright.
        last_normalized: ModelResponse | None = None
        for attempt in range(3):
            self.attempts += 1
            call_kwargs = dict(kwargs)
            current_max = base_max if attempt == 0 else min(base_max * (2 ** attempt), 32768)
            if attempt >= 1 and not configured_effort:
                call_kwargs["reasoning_effort"] = "low"
            try:
                resp = await self.adapter.chat(
                    messages,
                    tools=tools,
                    temperature=temperature,
                    max_tokens=current_max,
                    **call_kwargs,
                )
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"
                retryable = isinstance(exc, (TimeoutError, ConnectionError))
                raise ModelCallError(self.last_error, retryable=retryable, raw=exc) from exc

            normalized = normalize_response(resp, attempt=self.attempts)
            usage = normalized.usage or {}
            input_tokens = int(usage.get("input_tokens", usage.get("prompt_tokens", 0)) or 0)
            output_tokens = int(usage.get("output_tokens", usage.get("completion_tokens", 0)) or 0)
            total_tokens = int(usage.get("total_tokens", input_tokens + output_tokens) or 0)
            self.usage_totals["input_tokens"] += input_tokens
            self.usage_totals["output_tokens"] += output_tokens
            self.usage_totals["total_tokens"] += total_tokens
            last_normalized = normalized

            # A truncated tool call carries unparseable JSON arguments; running
            # it would write half a file.  Treat it as a truncation failure.
            if normalized.truncated and _has_broken_tool_call(normalized):
                continue
            if normalized.tool_calls or (normalized.content or "").strip():
                return normalized

        finish_reason = getattr(last_normalized, "finish_reason", None)
        truncated = bool(getattr(last_normalized, "truncated", False))
        if truncated:
            self.last_error = (
                "模型输出被长度上限截断（finish_reason="
                f"{finish_reason or 'length'}）：单次输出过大，需分块生成"
            )
            raise ModelCallError(
                self.last_error, retryable=True, raw=last_normalized, truncated=True
            )
        self.last_error = (
            "模型返回空响应（finish_reason="
            f"{finish_reason or 'unknown'}）：未调用工具且没有最终答案"
        )
        raise ModelCallError(self.last_error, retryable=True, raw=last_normalized)

    async def complete_stream(
        self,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
        *,
        on_delta: Any | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        **kwargs: Any,
    ) -> ModelResponse:
        """Stream one completion, forwarding incremental text via ``on_delta``.

        Uses ``adapter.chat(stream_react=True)`` so text tokens arrive live and
        native tool calls are still delivered on the final chunk.  Falls back
        to the non-streaming ``complete`` path when the adapter cannot stream
        or produces an empty response (preserving thinking-model escalation).
        """
        self.calls += 1
        self.attempts += 1
        cfg = getattr(self.adapter, "cfg", None)
        if temperature is None:
            temperature = float(getattr(cfg, "temperature", 0.7))
        if max_tokens is None:
            max_tokens = int(getattr(cfg, "max_tokens", 4096) or 4096)
        base_max = max(max_tokens, 8192) if _has_write_heavy_tool(tools) else max_tokens
        try:
            stream = await self.adapter.chat(
                messages,
                stream_react=True,
                tools=tools,
                temperature=temperature,
                max_tokens=base_max,
                **kwargs,
            )
        except TypeError:
            # Adapter does not accept stream_react: degrade gracefully.
            return await self.complete(
                messages, tools=tools, temperature=temperature, max_tokens=max_tokens, **kwargs
            )
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            retryable = isinstance(exc, (TimeoutError, ConnectionError))
            raise ModelCallError(self.last_error, retryable=retryable, raw=exc) from exc

        # Some adapters ignore stream_react and return a full response object.
        if not hasattr(stream, "__aiter__"):
            return normalize_response(stream, attempt=self.attempts)

        content_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        finish_reason: str | None = None
        chunk_usage: dict[str, Any] = {}
        try:
            async for chunk in stream:
                text = getattr(chunk, "text", "") or ""
                if text:
                    content_parts.append(text)
                    await _emit_delta(on_delta, text)
                chunk_calls = getattr(chunk, "tool_calls", None)
                if chunk_calls:
                    tool_calls = [normalize_tool_call(item) for item in chunk_calls]
                chunk_finish = getattr(chunk, "finish_reason", None)
                if chunk_finish:
                    finish_reason = chunk_finish
                usage = getattr(chunk, "usage", None)
                if isinstance(usage, dict) and usage:
                    chunk_usage = dict(usage)
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            retryable = isinstance(exc, (TimeoutError, ConnectionError))
            raise ModelCallError(self.last_error, retryable=retryable, raw=exc) from exc

        content = "".join(content_parts)
        normalized = ModelResponse(
            content=content,
            tool_calls=tool_calls,
            usage=chunk_usage,
            model=getattr(cfg, "model", None),
            finish_reason=finish_reason,
            attempt=self.attempts,
            truncated=is_truncated(finish_reason),
        )
        if not normalized.tool_calls and not content.strip() and not normalized.truncated:
            # 空响应：回到非流式路径触发思考模型的预算升级重试。
            return await self.complete(
                messages, tools=tools, temperature=temperature, max_tokens=max_tokens, **kwargs
            )
        return normalized


def _as_gateway(obj: Any, name: str = "") -> Any:
    """Wrap an adapter as a gateway; pass through objects exposing complete()."""
    if obj is None:
        return None
    if hasattr(obj, "complete"):
        return obj
    if hasattr(obj, "chat"):
        gateway = AdapterModelGateway(obj)
        gateway.name = name or getattr(gateway, "name", "") or "fallback"
        return gateway
    if callable(obj):
        return obj
    raise TypeError(f"unsupported gateway object: {type(obj).__name__}")


class FallbackModelGateway:
    """C6: 主模型 + 备用链路网关。

    - ``complete``：主网关失败（任何非取消异常）时按顺序尝试备用网关，
      返回的 ``ModelResponse`` 标注 ``fallback_from`` / ``fallback_model``；
    - ``light_complete``：轻任务（意图规划、上下文摘要等无工具调用）优先走
      便宜模型 ``light``，失败自动回落到主链路。
    """

    def __init__(
        self,
        primary: Any,
        fallbacks: Any = (),
        *,
        light: Any | None = None,
        on_fallback: Any | None = None,
        primary_name: str = "primary",
        fallback_names: list[str] | None = None,
    ) -> None:
        self.primary = _as_gateway(primary, primary_name)
        self.primary_name = str(primary_name or "primary")
        self.fallbacks: list[tuple[str, Any]] = []
        names = list(fallback_names or [])
        for idx, item in enumerate(list(fallbacks or [])):
            name = names[idx] if idx < len(names) and names[idx] else f"fallback_{idx + 1}"
            self.fallbacks.append((name, _as_gateway(item, name)))
        self.light = _as_gateway(light, "light") if light is not None else None
        self.on_fallback = on_fallback
        self.fallback_count = 0
        self.light_calls = 0

    @property
    def adapter(self) -> Any:
        return getattr(self.primary, "adapter", None)

    async def _notify(self, payload: dict[str, Any]) -> None:
        if self.on_fallback is None:
            return
        try:
            import asyncio

            maybe = self.on_fallback(payload)
            if asyncio.iscoroutine(maybe):
                await maybe
        except Exception:  # noqa: BLE001
            pass

    async def complete(
        self,
        messages: list[Any],
        tools: list[dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> ModelResponse:
        try:
            resp = await self._call(self.primary, messages, tools, kwargs)
            return normalize_response(resp)
        except ModelCallError as exc:
            # 输出被长度截断不是模型故障：交给 Runner 的分块恢复逻辑处理。
            if getattr(exc, "truncated", False):
                raise
            primary_error = f"{type(exc).__name__}: {exc}"
        except Exception as exc:  # noqa: BLE001 - primary failure → fallback chain
            primary_error = f"{type(exc).__name__}: {exc}"
        last_error = primary_error
        for name, gateway in self.fallbacks:
            try:
                resp = await self._call(gateway, messages, tools, kwargs)
                normalized = normalize_response(resp)
                normalized.fallback_from = self.primary_name
                normalized.fallback_model = name
                if normalized.model is None:
                    normalized.model = name
                self.fallback_count += 1
                await self._notify({
                    "from": self.primary_name,
                    "to": name,
                    "error": primary_error[:300],
                })
                return normalized
            except Exception as exc:  # noqa: BLE001
                last_error = f"{name}: {type(exc).__name__}: {exc}"
                continue
        raise ModelCallError(
            f"主模型与备用模型均失败（{last_error}）",
            retryable=True,
        )

    async def complete_stream(
        self,
        messages: list[Any],
        tools: list[dict[str, Any]] | None = None,
        *,
        on_delta: Any | None = None,
        **kwargs: Any,
    ) -> ModelResponse:
        """Streaming completion with the same primary → fallback chain.

        一旦主模型已经输出过文本（``emitted.any``），不再切换备用模型，
        否则两段文本会拼接成重复内容；此时直接抛出错误交由 Runner 收尾。
        """
        emitted = {"any": False}

        async def tracked(text: str) -> None:
            if text:
                emitted["any"] = True
            await _emit_delta(on_delta, text)

        primary = self.primary
        if not hasattr(primary, "complete_stream"):
            return await self.complete(messages, tools=tools, **kwargs)
        try:
            return await primary.complete_stream(messages, tools=tools, on_delta=tracked, **kwargs)
        except ModelCallError as exc:
            if getattr(exc, "truncated", False) or emitted["any"]:
                raise
            primary_error = f"{type(exc).__name__}: {exc}"
        except Exception as exc:  # noqa: BLE001
            if emitted["any"]:
                raise
            primary_error = f"{type(exc).__name__}: {exc}"
        last_error = primary_error
        for name, gateway in self.fallbacks:
            try:
                if hasattr(gateway, "complete_stream"):
                    resp = await gateway.complete_stream(messages, tools=tools, on_delta=tracked, **kwargs)
                    normalized = normalize_response(resp)
                else:
                    resp = await self._call(gateway, messages, tools, kwargs)
                    normalized = normalize_response(resp)
                    if normalized.content:
                        await tracked(normalized.content)
                normalized.fallback_from = self.primary_name
                normalized.fallback_model = name
                if normalized.model is None:
                    normalized.model = name
                self.fallback_count += 1
                await self._notify({
                    "from": self.primary_name,
                    "to": name,
                    "error": primary_error[:300],
                })
                return normalized
            except Exception as exc:  # noqa: BLE001
                last_error = f"{name}: {type(exc).__name__}: {exc}"
                continue
        raise ModelCallError(
            f"主模型与备用模型均失败（{last_error}）",
            retryable=True,
        )

    async def light_complete(
        self,
        messages: list[Any],
        tools: list[dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> ModelResponse:
        """Lightweight task call (planning/summarization): cheap model preferred."""
        if self.light is not None:
            self.light_calls += 1
            try:
                return normalize_response(
                    await self._call(self.light, messages, tools, kwargs)
                )
            except Exception:  # noqa: BLE001 - fall through to main chain
                pass
        return await self.complete(messages, tools, **kwargs)

    @staticmethod
    async def _call(gateway: Any, messages: Any, tools: Any, kwargs: dict[str, Any]) -> Any:
        if hasattr(gateway, "complete"):
            return await gateway.complete(messages, tools, **kwargs)
        return await gateway(messages, tools)


_WRITE_HEAVY_TOOLS = {
    "file_write",
    "make_html",
    "make_docx",
    "make_pptx",
    "make_xlsx",
    "artifact_generate",
}


def _has_write_heavy_tool(tools: list[dict[str, Any]] | None) -> bool:
    """True when the exposed tool set can emit a large file in one call."""
    if not tools:
        return False
    for tool in tools:
        function = tool.get("function") if isinstance(tool, dict) else None
        name = (function or {}).get("name") if isinstance(function, dict) else None
        if not name and isinstance(tool, dict):
            name = tool.get("name")
        if str(name or "") in _WRITE_HEAVY_TOOLS:
            return True
    return False


def _has_broken_tool_call(response: ModelResponse) -> bool:
    """True when a truncated response carries unusable tool-call arguments."""
    for call in response.tool_calls or []:
        raw = str(getattr(call, "arguments", "") or "").strip()
        parsed = getattr(call, "parsed_arguments", None)
        if raw and not parsed:
            return True
    return False
