"""P1-5: ACP (Agent Client Protocol) 最小服务端 + 轻量 SDK 入口。

协议形态参考 DeepSeek Harness / Hermes 的 ACP 接入：JSON-RPC 2.0 over stdio，
支持 ``initialize`` / ``session/new`` / ``session/prompt`` / ``session/cancel``。
真正的 Agent 执行通过注入的 ``runner_fn`` 完成（默认走 HTTP API 的 SDK），
因此 ACP 只是薄适配层，不复制内核逻辑。

用法::

    server = ACPServer(runner_fn=my_async_runner)
    await server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})

    # 或作为独立进程：python -m entelechy.protocol.acp_server --url http://127.0.0.1:18755
"""
from __future__ import annotations

import asyncio
import json
import logging
import sys
import uuid
from typing import Any, Awaitable, Callable

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = 1

RunnerFn = Callable[..., Awaitable[Any]]


class ACPServer:
    """Minimal JSON-RPC 2.0 ACP server."""

    def __init__(
        self,
        runner_fn: RunnerFn,
        *,
        agent_name: str = "entelechy",
        agent_version: str | None = None,
    ) -> None:
        if agent_version is None:
            try:
                from entelechy import __version__ as agent_version  # type: ignore[no-redef]
            except Exception:  # noqa: BLE001
                agent_version = "0.0.0"
        self.runner_fn = runner_fn
        self.agent_name = agent_name
        self.agent_version = agent_version
        self.sessions: dict[str, dict[str, Any]] = {}

    def capabilities(self) -> dict[str, Any]:
        return {
            "protocolVersion": PROTOCOL_VERSION,
            "agentInfo": {"name": self.agent_name, "version": self.agent_version},
            "capabilities": {
                "promptCapabilities": {"image": False, "audio": False, "embeddedContext": True},
                "loadSession": False,
            },
        }

    @staticmethod
    def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}

    @staticmethod
    def _result(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    async def handle_request(self, request: dict[str, Any]) -> dict[str, Any] | None:
        if not isinstance(request, dict):
            return self._error(None, -32600, "Invalid Request")
        method = str(request.get("method") or "")
        request_id = request.get("id")
        params = request.get("params") if isinstance(request.get("params"), dict) else {}

        if method == "initialize":
            return self._result(request_id, self.capabilities())
        if method == "session/new":
            session_id = "acp_" + uuid.uuid4().hex[:12]
            self.sessions[session_id] = {
                "cwd": str(params.get("cwd") or ""),
                "created_at": __import__("time").time(),
            }
            return self._result(request_id, {"sessionId": session_id})
        if method == "session/cancel":
            session_id = str(params.get("sessionId") or "")
            return self._result(request_id, {"sessionId": session_id, "cancelled": True})
        if method == "session/prompt":
            session_id = str(params.get("sessionId") or "")
            if session_id and session_id not in self.sessions:
                return self._error(request_id, -32002, f"Unknown session: {session_id}")
            prompt_blocks = params.get("prompt")
            if isinstance(prompt_blocks, list):
                text = "\n".join(
                    str(b.get("text") or "")
                    for b in prompt_blocks
                    if isinstance(b, dict) and b.get("type") in {"text", "input_text"}
                ).strip()
            else:
                text = str(prompt_blocks or "").strip()
            if not text:
                return self._error(request_id, -32602, "prompt text is empty")
            try:
                raw = await self.runner_fn(text, session_id or "acp_default")
            except Exception as exc:  # noqa: BLE001
                logger.exception("ACP session/prompt failed")
                return self._error(request_id, -32000, f"agent error: {exc}")
            if isinstance(raw, dict):
                answer = str(raw.get("answer") or raw.get("result") or "")
                extra = {k: v for k, v in raw.items() if k not in {"answer", "result"}}
            else:
                answer = str(raw or "")
                extra = {}
            result: dict[str, Any] = {"stopReason": "end_turn", "answer": answer}
            if extra:
                result["metadata"] = extra
            return self._result(request_id, result)
        if request_id is None:
            return None  # notification: ignore unknown notifications
        return self._error(request_id, -32601, f"Method not found: {method}")

    async def serve_stdio(self, reader: Any = None, writer: Any = None) -> None:
        reader = reader or sys.stdin
        writer = writer or sys.stdout
        while True:
            line = await asyncio.to_thread(reader.readline)
            if not line:
                break
            line = line.strip()
            if not line:
                continue
            try:
                request = json.loads(line)
            except json.JSONDecodeError:
                response: dict[str, Any] | None = self._error(None, -32700, "Parse error")
            else:
                response = await self.handle_request(request)
            if response is not None:
                writer.write(json.dumps(response, ensure_ascii=False) + "\n")
                writer.flush()


async def _default_runner(text: str, session_id: str, base_url: str = "http://127.0.0.1:18755") -> Any:
    """Run through the local HTTP API (native /task path)."""
    from entelechy.sdk import EntelechyClient

    client = EntelechyClient(base_url=base_url)
    return await asyncio.to_thread(client.run_task, text, session_id=session_id)


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Entelechy ACP stdio server")
    parser.add_argument("--url", default="http://127.0.0.1:18755", help="Entelechy API base URL")
    args = parser.parse_args(argv)

    async def _runner(text: str, session_id: str) -> Any:
        return await _default_runner(text, session_id, base_url=args.url)

    server = ACPServer(runner_fn=_runner)
    asyncio.run(server.serve_stdio())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
