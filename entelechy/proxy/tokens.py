"""设备令牌：签发与校验。

令牌是自包含的（无状态），格式：

    v1.<base64url(payload)>.<base64url(hmac_sha256(payload))>

payload 只放最小信息：设备 ID、到期时间、档位。服务端不需要查库就能判断
"这张票是不是我签的、有没有过期"，配额仍以 SQLite 为准。
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import json
import os
import secrets
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from entelechy.config import get_config_dir

if TYPE_CHECKING:
    from pathlib import Path

TOKEN_VERSION = "v1"
_MAX_TOKEN_LEN = 4096


class DeviceTokenError(Exception):
    """令牌无效、被篡改或已过期。"""


@dataclass(frozen=True)
class TokenClaims:
    device_id: str
    expires_at: int
    tier: str


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64d(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def load_device_secret(explicit: str | None = None) -> str:
    """解析 HMAC 密钥。

    优先级：显式参数 > 环境变量 > 本地密钥文件（首次自动生成，0600）。
    本地文件只用于单机开发/自托管；生产必须用环境变量注入。
    """

    if explicit:
        return explicit

    env = os.getenv("ENTELECHY_PROXY_DEVICE_SECRET")
    if env:
        return env

    path: Path = get_config_dir() / "proxy_device_secret"
    if path.is_file():
        value = path.read_text(encoding="utf-8").strip()
        if value:
            return value

    path.parent.mkdir(parents=True, exist_ok=True)
    value = secrets.token_hex(32)
    path.write_text(value + "\n", encoding="utf-8")
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)
    return value


def _sign(payload_b64: str, secret: str) -> str:
    digest = hmac.new(
        secret.encode("utf-8"),
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).digest()
    return _b64e(digest)


def issue_token(
    device_id: str,
    expires_at: int,
    secret: str,
    tier: str = "trial",
) -> str:
    """签发设备令牌。"""

    if not device_id:
        raise ValueError("device_id is required")
    payload = {
        "d": device_id,
        "e": int(expires_at),
        "t": tier,
        "iat": int(time.time()),
    }
    payload_b64 = _b64e(
        json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    )
    return f"{TOKEN_VERSION}.{payload_b64}.{_sign(payload_b64, secret)}"


def verify_token(token: str, secret: str, now: int | None = None) -> TokenClaims:
    """校验签名与有效期，返回 claims。任何异常都归一为 DeviceTokenError。"""

    if not token or len(token) > _MAX_TOKEN_LEN:
        raise DeviceTokenError("令牌为空或过长")

    parts = token.split(".")
    if len(parts) != 3 or parts[0] != TOKEN_VERSION:
        raise DeviceTokenError("令牌格式不正确")

    payload_b64, signature = parts[1], parts[2]
    expected = _sign(payload_b64, secret)
    if not hmac.compare_digest(signature, expected):
        raise DeviceTokenError("令牌签名无效")

    try:
        payload = json.loads(_b64d(payload_b64).decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise DeviceTokenError("令牌内容无法解析") from exc

    device_id = payload.get("d")
    expires_at = payload.get("e")
    tier = payload.get("t") or "trial"
    if not isinstance(device_id, str) or not device_id:
        raise DeviceTokenError("令牌缺少设备标识")
    if not isinstance(expires_at, int):
        raise DeviceTokenError("令牌缺少有效期")

    current = int(time.time()) if now is None else int(now)
    if expires_at <= current:
        raise DeviceTokenError("令牌已过期")

    return TokenClaims(device_id=device_id, expires_at=expires_at, tier=str(tier))
