"""Entelechy 托管 LLM 代理（P0-1）。

把平台侧 API Key / 额度 / 限流收在服务端，客户端只拿短期设备令牌，
从而做到"安装即可用、无需自备 Key"。

模块只依赖 fastapi / httpx / 标准库，可独立部署，也可嵌进主 API 进程。
"""

from __future__ import annotations

from entelechy.proxy.quota import QuotaExceededError, QuotaSnapshot, QuotaStore
from entelechy.proxy.settings import ProxySettings, load_settings
from entelechy.proxy.tokens import (
    DeviceTokenError,
    TokenClaims,
    issue_token,
    verify_token,
)

__all__ = [
    "DeviceTokenError",
    "ProxySettings",
    "QuotaExceededError",
    "QuotaSnapshot",
    "QuotaStore",
    "TokenClaims",
    "issue_token",
    "load_settings",
    "verify_token",
]
