"""Streaming CLI gateway with token-by-token output.

Enhances CliGateway with:
- Token streaming from LLM responses
- Rich console output (markdown rendering, progress indicators)
- Streaming mode toggle
- Buffered output for slow terminals
"""
from __future__ import annotations

import asyncio
import io
import logging
import sys
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

from entelechy.gateway import GatewayHandler, IncomingMessage, OutgoingMessage

logger = logging.getLogger(__name__)


@dataclass
class StreamToken:
    """A single token in the stream."""
    text: str
    token_index: int
    is_final: bool = False
    model: str = ""
    latency_ms: float = 0.0


@dataclass
class StreamConfig:
    """Configuration for streaming output."""
    enabled: bool = True
    buffer_size: int = 1           # Tokens to buffer before printing (1 = instant)
    flush_interval: float = 0.05   # Max seconds between flushes
    show_latency: bool = False      # Show per-token latency
    show_model: bool = True         # Show which model is generating
    prefix: str = ""                # Prefix for each response (e.g. "🤖 ")
    newline_between_turns: bool = True
    max_line_width: int = 0         # 0 = auto-detect terminal width


class StreamingCliGateway(GatewayHandler):
    """CLI gateway with streaming token output.

    Usage:
        gateway = StreamingCliGateway(StreamConfig(enabled=True))
        # Inject user message
        await gateway.put_incoming("user1", "Hello!")

        # Stream response
        async for token in gateway.stream_response():
            print(token.text, end="", flush=True)
    """

    def __init__(self, config: StreamConfig | None = None) -> None:
        self.config = config or StreamConfig()
        self._inbox: asyncio.Queue[IncomingMessage] = asyncio.Queue()
        self._outbox: asyncio.Queue[OutgoingMessage] = asyncio.Queue()
        self._stream_queue: asyncio.Queue[StreamToken] = asyncio.Queue()
        self._name = "streaming_cli"
        self._token_index = 0
        self._stream_start_time: float = 0.0
        self._last_flush_time: float = 0.0
        self._buffer: list[str] = []

    def get_name(self) -> str:
        return self._name

    # ── Gateway Interface ─────────────────────────────────────

    async def send(self, message: OutgoingMessage) -> None:
        """Send message and optionally stream tokens."""
        await self._outbox.put(message)

        if self.config.enabled:
            # Break message into tokens and stream
            content = message.content or ""
            tokens = self._tokenize(content)
            for i, token_text in enumerate(tokens):
                is_final = (i == len(tokens) - 1)
                stream_token = StreamToken(
                    text=token_text,
                    token_index=self._token_index,
                    is_final=is_final,
                    model=getattr(message, "model", ""),
                    latency_ms=(time.time() - self._stream_start_time) * 1000
                    if self._stream_start_time > 0 else 0,
                )
                self._token_index += 1
                await self._stream_queue.put(stream_token)
        else:
            # Non-streaming: put entire content as single token
            await self._stream_queue.put(StreamToken(
                text=message.content or "",
                token_index=self._token_index,
                is_final=True,
            ))
            self._token_index += 1

    async def receive(self) -> IncomingMessage:
        """Wait for and return the next incoming message."""
        return await self._inbox.get()

    # ── Streaming API ─────────────────────────────────────────

    async def stream_response(self) -> AsyncIterator[StreamToken]:
        """Async iterator that yields tokens as they arrive."""
        while True:
            token = await self._stream_queue.get()
            yield token
            if token.is_final:
                break

    async def stream_to_stdout(self) -> str:
        """Stream response to stdout in real-time. Returns full response."""
        full_response = []
        self._stream_start_time = time.time()

        if self.config.prefix:
            sys.stdout.write(self.config.prefix)
            sys.stdout.flush()

        async for token in self.stream_response():
            full_response.append(token.text)

            if self.config.buffer_size <= 1:
                # Instant output
                sys.stdout.write(token.text)
                sys.stdout.flush()
            else:
                # Buffered output
                self._buffer.append(token.text)
                now = time.time()
                if (len(self._buffer) >= self.config.buffer_size or
                        now - self._last_flush_time > self.config.flush_interval):
                    sys.stdout.write("".join(self._buffer))
                    sys.stdout.flush()
                    self._buffer.clear()
                    self._last_flush_time = now

            if token.is_final:
                # Flush remaining buffer
                if self._buffer:
                    sys.stdout.write("".join(self._buffer))
                    sys.stdout.flush()
                    self._buffer.clear()

                if self.config.newline_between_turns:
                    sys.stdout.write("\n")
                sys.stdout.flush()

                # Show model info
                if self.config.show_model and token.model:
                    sys.stdout.write(f"  [{token.model}]\n")
                    sys.stdout.flush()

        return "".join(full_response)

    # ── Helper Methods ────────────────────────────────────────

    async def put_incoming(self, user_id: str, content: str) -> None:
        """Inject a user message."""
        msg = IncomingMessage(
            user_id=user_id,
            content=content,
            platform="cli",
            timestamp=str(time.time()),
            metadata={"source": "local"},
        )
        await self._inbox.put(msg)

    async def get_outgoing(self) -> OutgoingMessage:
        """Get the next outgoing message."""
        return await self._outbox.get()

    def get_outgoing_nowait(self) -> OutgoingMessage | None:
        """Non-blocking outgoing message retrieval."""
        if self._outbox.empty():
            return None
        try:
            return self._outbox.get_nowait()
        except asyncio.QueueEmpty:
            return None

    @staticmethod
    def _tokenize(text: str) -> list[str]:
        """Split text into streamable tokens.

        Strategy: split on word boundaries for English, character-by-character for CJK.
        This gives a natural streaming feel.
        """
        tokens = []
        current = []
        in_cjk = False

        for char in text:
            is_cjk = '\u4e00' <= char <= '\u9fff' or '\u3000' <= char <= '\u303f'

            if is_cjk != in_cjk and current:
                tokens.append("".join(current))
                current = []

            in_cjk = is_cjk

            if is_cjk:
                # CJK: each character is a token
                if current:
                    tokens.append("".join(current))
                    current = []
                tokens.append(char)
            elif char in (' ', '\n', '\t'):
                # Whitespace: flush current and add
                if current:
                    tokens.append("".join(current))
                    current = []
                tokens.append(char)
            else:
                current.append(char)

        if current:
            tokens.append("".join(current))

        return tokens if tokens else [text]

    def reset_stream(self) -> None:
        """Reset stream state for a new conversation turn."""
        self._token_index = 0
        self._stream_start_time = 0.0
        self._buffer.clear()
