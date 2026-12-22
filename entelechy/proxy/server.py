"""托管 LLM 代理 HTTP 服务。

端点（与 OpenAI 兼容路径对齐，`base_url` 指向 `http://host:port/v1`）：

- `POST /v1/devices/register`  设备登记，发放试用额度与设备令牌
- `GET  /v1/quota`             查询剩余额度
- `POST /v1/chat/completions`  转发补全（流式/非流式）
- `GET  /v1/models`            可用模型列表
- `GET  /health`               健康检查

设计要点：
- 上游 Key 只存在于服务端，客户端拿到的是短令牌；
- 每个请求都过配额与限流，用量在响应结束后落库；
- 流式响应边转发边解析 `usage`，不缓冲整个回答。
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import deque
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from entelechy import __version__

from .quota import QuotaExceededError, QuotaSnapshot, QuotaStore
from .settings import ProxySettings, load_settings
from .tokens import (
    DeviceTokenError,
    TokenClaims,
    issue_token,
    load_device_secret,
    verify_token,
)

MAX_MESSAGES = 200
MAX_UPSTREAM_ERROR_CHARS = 200


# ---------------------------------------------------------------------------
# 辅助
# ---------------------------------------------------------------------------


def _error(status: int, code: str, message: str, **extra: Any) -> JSONResponse:
    payload = {"error": {"code": code, "message": message}}
    payload["error"].update(extra)
    return JSONResponse(status_code=status, content=payload)


def _bearer(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        return None
    token = header[7:].strip()
    return token or None


def _quota_headers(snapshot: QuotaSnapshot) -> dict[str, str]:
    return {
        "X-Entelechy-Tier": snapshot.tier,
        "X-Entelechy-Tokens-Remaining": str(snapshot.token_remaining),
        "X-Entelechy-Requests-Remaining": str(snapshot.request_remaining),
    }


def _usage_total(payload: Any) -> int:
    if not isinstance(payload, dict):
        return 0
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        return 0
    try:
        return int(usage.get("total_tokens") or 0)
    except (TypeError, ValueError):
        return 0


def _estimate_prompt_tokens(messages: list[dict]) -> int:
    total = 0
    for msg in messages:
        content = msg.get("content") if isinstance(msg, dict) else None
        if isinstance(content, str):
            total += max(1, len(content) // 4)
        elif isinstance(content, list):
            total += max(1, len(json.dumps(content, ensure_ascii=False)) // 4)
        else:
            total += 1
        if isinstance(msg, dict) and msg.get("tool_calls"):
            total += max(1, len(json.dumps(msg["tool_calls"], ensure_ascii=False)) // 4)
    return max(1, total)


def _upstream_error_message(response: httpx.Response, raw: bytes) -> str:
    """提取上游错误的可读信息，绝不复述请求头/Key。"""

    text = ""
    try:
        data = json.loads(raw)
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict):
            text = str(err.get("message") or err.get("code") or "")
        elif isinstance(err, str):
            text = err
        elif isinstance(data, dict):
            text = str(data.get("message") or "")
    except (ValueError, TypeError):
        text = raw.decode("utf-8", errors="replace")

    text = " ".join(text.split())
    if not text:
        text = f"上游返回 HTTP {response.status_code}"
    return text[:MAX_UPSTREAM_ERROR_CHARS]


class _RateLimiter:
    """极简滑动窗口，按 key（IP 或设备 ID）限流。"""

    def __init__(self, limit: int, window_seconds: float):
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = {}

    def allow(self, key: str, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        bucket = self._hits.setdefault(key, deque())
        while bucket and now - bucket[0] >= self.window:
            bucket.popleft()
        if len(bucket) >= self.limit:
            return False
        bucket.append(now)
        if len(self._hits) > 4096:
            # 防止长期运行后 key 无限增长。
            for stale in [k for k, v in self._hits.items() if not v][:2048]:
                self._hits.pop(stale, None)
        return True


class RegisterRequest(BaseModel):
    device_id: str = Field(..., min_length=8, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    app_version: str | None = Field(None, max_length=40)
    platform: str | None = Field(None, max_length=40)


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------


def create_proxy_app(
    settings: ProxySettings | None = None,
    *,
    upstream_transport: httpx.BaseTransport | None = None,
) -> FastAPI:
    """构造代理应用。`upstream_transport` 仅用于测试注入 MockTransport。"""

    resolved = settings or load_settings()
    secret = load_device_secret(resolved.device_secret or None)
    quota = QuotaStore(resolved.db_path)
    register_limiter = _RateLimiter(resolved.register_per_hour, 3600)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.client = httpx.AsyncClient(
            timeout=httpx.Timeout(300.0, connect=10.0),
            headers={
                # 避免上游把 SSE 标成 gzip，导致客户端解压失败。
                "Accept-Encoding": "identity",
                "Content-Type": "application/json",
            },
            transport=upstream_transport,
        )
        app.state.semaphores = {}
        try:
            yield
        finally:
            await app.state.client.aclose()

    app = FastAPI(
        title="Entelechy 托管模型代理",
        version=__version__,
        lifespan=lifespan,
    )
    app.state.settings = resolved
    app.state.quota = quota
    app.state.secret = secret
    app.state.register_limiter = register_limiter
    app.state.device_limiter = _RateLimiter(resolved.requests_per_minute, 60)

    async def require_device(request: Request) -> TokenClaims:
        token = _bearer(request)
        if not token:
            raise HTTPException(status_code=401, detail="缺少设备令牌")
        try:
            return verify_token(token, secret)
        except DeviceTokenError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc

    def allowed_models() -> set[str]:
        return {"entelechy-auto", resolved.upstream_model}

    # ---- 基础 -----------------------------------------------------------

    @app.get("/health")
    async def health():
        return {
            "ok": True,
            "version": __version__,
            "upstream_configured": resolved.upstream_configured,
            "upstream_model": resolved.upstream_model,
            "trial_days": resolved.trial_days,
            "trial_tokens": resolved.trial_tokens,
            "trial_requests": resolved.trial_requests,
        }

    @app.get("/v1/models")
    async def models():
        return {
            "object": "list",
            "data": [
                {"id": "entelechy-auto", "object": "model", "owned_by": "entelechy"},
                {"id": resolved.upstream_model, "object": "model", "owned_by": "entelechy"},
            ],
        }

    # ---- 设备与配额 -----------------------------------------------------

    @app.post("/v1/devices/register")
    async def register_device(payload: RegisterRequest, request: Request):
        client_ip = request.client.host if request.client else "unknown"
        if not register_limiter.allow(client_ip):
            return _error(429, "too_many_registrations", "登记过于频繁，请稍后再试")

        try:
            snapshot = quota.register(
                payload.device_id,
                trial_days=resolved.trial_days,
                trial_tokens=resolved.trial_tokens,
                trial_requests=resolved.trial_requests,
            )
        except QuotaExceededError as exc:
            return _error(403, exc.code, exc.message, quota=exc.snapshot.to_dict() if exc.snapshot else None)

        token = issue_token(
            device_id=snapshot.device_id,
            expires_at=int(snapshot.expires_at),
            secret=secret,
            tier=snapshot.tier,
        )
        return {
            "ok": True,
            "token": token,
            "expires_at": int(snapshot.expires_at),
            "quota": snapshot.to_dict(),
        }

    @app.get("/v1/quota")
    async def get_quota(claims: TokenClaims = Depends(require_device)):  # noqa: B008
        snapshot = quota.get(claims.device_id)
        if snapshot is None:
            return _error(404, "not_registered", "设备未登记")
        return {"ok": True, "quota": snapshot.to_dict()}

    # ---- 补全转发 -------------------------------------------------------

    @app.post("/v1/chat/completions")
    async def chat_completions(request: Request, claims: TokenClaims = Depends(require_device)):  # noqa: B008
        if not resolved.upstream_configured:
            return _error(503, "upstream_not_configured", "托管服务未配置上游模型")

        try:
            snapshot = quota.check(claims.device_id)
        except QuotaExceededError as exc:
            return _error(429, exc.code, exc.message, quota=exc.snapshot.to_dict() if exc.snapshot else None)

        if not app.state.device_limiter.allow(claims.device_id):
            return _error(429, "rate_limited", "请求过于频繁，请稍后再试", quota=snapshot.to_dict())

        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > resolved.max_body_bytes:
            return _error(413, "body_too_large", "请求体过大")

        try:
            body = await request.json()
        except (ValueError, json.JSONDecodeError):
            return _error(400, "invalid_json", "请求体不是合法 JSON")
        if not isinstance(body, dict):
            return _error(400, "invalid_body", "请求体必须是 JSON 对象")

        messages = body.get("messages")
        if not isinstance(messages, list) or not messages:
            return _error(400, "invalid_messages", "messages 不能为空")
        if len(messages) > MAX_MESSAGES:
            return _error(400, "too_many_messages", f"messages 最多 {MAX_MESSAGES} 条")

        if body.get("n") not in (None, 1):
            return _error(400, "unsupported_param", "托管服务不支持 n>1")

        model = body.get("model") or "entelechy-auto"
        if model not in allowed_models():
            return _error(400, "model_not_allowed", f"不支持的模型：{model}")

        payload = _sanitize_payload(body, resolved, model)
        prompt_tokens = _estimate_prompt_tokens(payload["messages"])

        sem = app.state.semaphores.setdefault(
            claims.device_id, asyncio.Semaphore(resolved.max_concurrency)
        )
        try:
            await asyncio.wait_for(sem.acquire(), timeout=20)
        except asyncio.TimeoutError:
            return _error(429, "too_many_concurrent", "并发请求过多，请稍后再试")

        try:
            if payload.get("stream"):
                return await _proxy_stream(
                    app,
                    payload,
                    claims,
                    snapshot,
                    prompt_tokens,
                )
            return await _proxy_once(app, payload, claims, snapshot, prompt_tokens)
        finally:
            sem.release()

    async def _proxy_once(
        app: FastAPI,
        payload: dict,
        claims: TokenClaims,
        snapshot: QuotaSnapshot,
        prompt_tokens: int,
    ):
        client: httpx.AsyncClient = app.state.client
        url = f"{resolved.upstream_base_url}/chat/completions"
        try:
            response = await client.post(
                url,
                json=payload,
                headers={"Authorization": f"Bearer {resolved.upstream_api_key}"},
            )
        except httpx.HTTPError as exc:
            quota.record(claims.device_id, 0)
            return _error(502, "upstream_unreachable", f"上游连接失败：{type(exc).__name__}")

        if response.status_code >= 400:
            quota.record(claims.device_id, 0)
            message = _upstream_error_message(response, response.content)
            return _error(502, "upstream_error", message, upstream_status=response.status_code)

        try:
            data = response.json()
        except ValueError:
            quota.record(claims.device_id, 0)
            return _error(502, "upstream_bad_response", "上游返回了无法解析的响应")

        tokens = _usage_total(data) or (prompt_tokens + len(json.dumps(data, ensure_ascii=False)) // 4)
        quota.record(claims.device_id, tokens)

        headers = _quota_headers(snapshot)
        headers["X-Entelechy-Tokens-Charged"] = str(tokens)
        return JSONResponse(data, headers=headers)

    async def _proxy_stream(
        app: FastAPI,
        payload: dict,
        claims: TokenClaims,
        snapshot: QuotaSnapshot,
        prompt_tokens: int,
    ):
        client: httpx.AsyncClient = app.state.client
        url = f"{resolved.upstream_base_url}/chat/completions"
        request = client.build_request(
            "POST",
            url,
            json=payload,
            headers={"Authorization": f"Bearer {resolved.upstream_api_key}"},
        )
        try:
            response = await client.send(request, stream=True)
        except httpx.HTTPError as exc:
            quota.record(claims.device_id, 0)
            return _error(502, "upstream_unreachable", f"上游连接失败：{type(exc).__name__}")

        if response.status_code >= 400:
            raw = await response.aread()
            await response.aclose()
            quota.record(claims.device_id, 0)
            message = _upstream_error_message(response, raw)
            return _error(502, "upstream_error", message, upstream_status=response.status_code)

        async def relay():
            output_bytes = 0
            usage_tokens = 0
            buffer = b""
            try:
                async for chunk in response.aiter_bytes():
                    output_bytes += len(chunk)
                    # 只保留一小段用于解析 usage，绝不缓存整条回答。
                    if len(buffer) < 200_000:
                        buffer += chunk
                        while b"\n" in buffer:
                            line, _, buffer = buffer.partition(b"\n")
                            if not line.startswith(b"data:"):
                                continue
                            try:
                                event = json.loads(line[5:].strip())
                            except (ValueError, TypeError):
                                continue
                            if isinstance(event, dict):
                                candidate = _usage_total(event)
                                if candidate:
                                    usage_tokens = candidate
                    else:
                        buffer = b""
                    yield chunk
            finally:
                await response.aclose()
                tokens = usage_tokens or (prompt_tokens + output_bytes // 4)
                quota.record(claims.device_id, max(1, tokens))

        headers = _quota_headers(snapshot)
        headers["Cache-Control"] = "no-cache"
        headers["X-Accel-Buffering"] = "no"
        return StreamingResponse(
            relay(),
            media_type="text/event-stream",
            headers=headers,
        )

    return app


def _sanitize_payload(body: dict, settings: ProxySettings, model: str) -> dict:
    """只放行补全所需字段，避免把任意参数/额外字段透传给上游。"""

    allowed = {
        "messages",
        "temperature",
        "top_p",
        "max_tokens",
        "max_completion_tokens",
        "stop",
        "stream",
        "tools",
        "tool_choice",
        "presence_penalty",
        "frequency_penalty",
        "response_format",
        "seed",
    }
    payload = {key: value for key, value in body.items() if key in allowed}
    payload["model"] = settings.upstream_model if model == "entelechy-auto" else model
    payload["messages"] = body["messages"]

    requested = payload.get("max_tokens") or payload.get("max_completion_tokens")
    try:
        requested_int = int(requested) if requested is not None else settings.max_tokens_cap
    except (TypeError, ValueError):
        requested_int = settings.max_tokens_cap
    payload["max_tokens"] = max(1, min(requested_int, settings.max_tokens_cap))
    payload.pop("max_completion_tokens", None)

    if payload.get("stream"):
        payload["stream_options"] = {"include_usage": True}
    else:
        payload.pop("stream", None)

    return payload
