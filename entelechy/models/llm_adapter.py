"""Unified LLM adapter supporting OpenAI, Anthropic, and local models."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import AsyncIterator, Literal

import httpx

logger = logging.getLogger(__name__)


@dataclass
class Message:
    """A chat message."""

    role: Literal["system", "user", "assistant", "tool"]
    content: str
    name: str | None = None  # For tool messages


@dataclass
class LLMResponse:
    """Standardized LLM response."""

    content: str
    usage: dict | None = None
    model: str | None = None
    finish_reason: str | None = None


class LLMAdapter:
    """Unified adapter for multiple LLM providers via OpenAI-compatible API."""

    def __init__(self, config) -> None:
        """Initialize adapter with AgentConfig."""
        self.cfg = config.llm
        self._client: httpx.AsyncClient | None = None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            headers: dict[str, str] = {}
            if self.cfg.api_key:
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
        **overrides,
    ) -> LLMResponse | AsyncIterator[str]:
        """Send a chat completion request.

        Args:
            messages: List of Message objects.
            stream: Whether to stream the response.
            **overrides: Override model, temperature, max_tokens, etc.

        Returns:
            LLMResponse for non-streaming, or AsyncIterator[str] for streaming.
        """
        model = overrides.get("model", self.cfg.model)
        temperature = overrides.get("temperature", self.cfg.temperature)
        max_tokens = overrides.get("max_tokens", self.cfg.max_tokens)

        payload = {
            "model": model,
            "messages": [
                {"role": m.role, "content": m.content, **({"name": m.name} if m.name else {})}
                for m in messages
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": stream,
        }
        # Clean None values
        payload = {k: v for k, v in payload.items() if v is not None}

        client = await self._get_client()
        retries = self.cfg.retries
        last_error: Exception | None = None

        for attempt in range(retries + 1):
            try:
                if stream:
                    return self._stream_chat(client, payload)

                resp = await client.post("/chat/completions", json=payload)
                resp.raise_for_status()
                data = resp.json()
                choice = data["choices"][0]
                return LLMResponse(
                    content=choice["message"]["content"],
                    usage=data.get("usage"),
                    model=data.get("model"),
                    finish_reason=choice.get("finish_reason"),
                )
            except Exception as exc:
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
        async with client.stream("POST", "/chat/completions", json=payload) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.startswith("data: "):
                    continue
                data_str = line[6:]
                if data_str.strip() == "[DONE]":
                    break
                try:
                    chunk = json.loads(data_str)
                    delta = chunk["choices"][0]["delta"]
                    content = delta.get("content", "")
                    if content:
                        yield content
                except (json.JSONDecodeError, KeyError, IndexError):
                    continue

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
        resp = await self.chat(messages, temperature=0.0, max_tokens=512, **overrides)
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
