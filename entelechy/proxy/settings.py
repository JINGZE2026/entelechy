"""托管代理的服务端配置。

所有配置来自环境变量，便于容器化部署；不在代码里固化任何供应商 Key。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from entelechy.config import get_config_dir


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    raw = os.getenv(name)
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return max(minimum, value)


def _env_float(name: str, default: float, minimum: float = 1.0) -> float:
    raw = os.getenv(name)
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return max(minimum, value)


@dataclass(frozen=True)
class ProxySettings:
    """服务端运行参数。"""

    upstream_base_url: str
    upstream_api_key: str
    upstream_model: str
    device_secret: str
    db_path: Path
    trial_days: int = 7
    trial_tokens: int = 1_000_000
    trial_requests: int = 20
    max_tokens_cap: int = 8192
    max_body_bytes: int = 5_000_000
    requests_per_minute: int = 60
    max_concurrency: int = 2
    register_per_hour: int = 10
    host: str = "127.0.0.1"
    port: int = 8787

    @property
    def upstream_configured(self) -> bool:
        return bool(self.upstream_api_key and self.upstream_base_url)

    def __post_init__(self) -> None:
        # dataclass(frozen=True) 仍允许在 __post_init__ 里规范化值。
        object.__setattr__(self, "upstream_base_url", self.upstream_base_url.rstrip("/"))


def load_settings() -> ProxySettings:
    """从环境变量构造配置。

    | 变量 | 默认 | 说明 |
    |---|---|---|
    | `ENTELECHY_PROXY_UPSTREAM_BASE_URL` | `https://api.openai.com/v1` | 上游 OpenAI 兼容地址 |
    | `ENTELECHY_PROXY_UPSTREAM_API_KEY` | 空 | 平台侧上游 Key；为空时服务返回 503 |
    | `ENTELECHY_PROXY_UPSTREAM_MODEL` | `gpt-5.5` | 客户端请求 `entelechy-auto` 时映射到的模型 |
    | `ENTELECHY_PROXY_DEVICE_SECRET` | 自动生成本地文件 | 设备令牌 HMAC 密钥 |
    | `ENTELECHY_PROXY_DB` | `~/.config/entelechy/proxy_quota.sqlite3` | 配额库 |
    | `ENTELECHY_PROXY_TRIAL_DAYS` | 7 | 试用天数 |
    | `ENTELECHY_PROXY_TRIAL_TOKENS` | 1000000 | 试用 token 上限 |
    | `ENTELECHY_PROXY_TRIAL_REQUESTS` | 20 | 试用请求上限 |
    | `ENTELECHY_PROXY_HOST` / `PORT` | 127.0.0.1 / 8787 | 监听地址 |
    """

    db = os.getenv("ENTELECHY_PROXY_DB")
    db_path = Path(db).expanduser() if db else get_config_dir() / "proxy_quota.sqlite3"

    return ProxySettings(
        upstream_base_url=os.getenv(
            "ENTELECHY_PROXY_UPSTREAM_BASE_URL", "https://api.openai.com/v1"
        ),
        upstream_api_key=os.getenv("ENTELECHY_PROXY_UPSTREAM_API_KEY", ""),
        upstream_model=os.getenv("ENTELECHY_PROXY_UPSTREAM_MODEL", "gpt-5.5"),
        device_secret=os.getenv("ENTELECHY_PROXY_DEVICE_SECRET", ""),
        db_path=db_path,
        trial_days=_env_int("ENTELECHY_PROXY_TRIAL_DAYS", 7, minimum=0),
        trial_tokens=_env_int("ENTELECHY_PROXY_TRIAL_TOKENS", 1_000_000, minimum=1),
        trial_requests=_env_int("ENTELECHY_PROXY_TRIAL_REQUESTS", 20, minimum=1),
        max_tokens_cap=_env_int("ENTELECHY_PROXY_MAX_TOKENS", 8192, minimum=1),
        max_body_bytes=_env_int("ENTELECHY_PROXY_MAX_BODY_BYTES", 5_000_000, minimum=1024),
        requests_per_minute=_env_int("ENTELECHY_PROXY_RPM", 60, minimum=1),
        max_concurrency=_env_int("ENTELECHY_PROXY_CONCURRENCY", 2, minimum=1),
        register_per_hour=_env_int("ENTELECHY_PROXY_REGISTER_PER_HOUR", 10, minimum=1),
        host=os.getenv("ENTELECHY_PROXY_HOST", "127.0.0.1"),
        port=_env_int("ENTELECHY_PROXY_PORT", 8787, minimum=1),
    )
