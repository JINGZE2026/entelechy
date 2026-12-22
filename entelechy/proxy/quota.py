"""试用配额存储（SQLite）。

只做三件事：登记设备、检查额度、记录用量。并发量很低，用"每次开连接"
换取实现简单与线程安全；WAL 模式避免读写互斥。
"""

from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path


class QuotaExceededError(Exception):
    """额度不足/试用过期。"""

    def __init__(self, code: str, message: str, snapshot: QuotaSnapshot | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.snapshot = snapshot


@dataclass
class QuotaSnapshot:
    device_id: str
    tier: str
    created_at: float
    expires_at: float
    token_limit: int
    tokens_used: int
    request_limit: int
    requests_used: int

    @property
    def token_remaining(self) -> int:
        return max(0, self.token_limit - self.tokens_used)

    @property
    def request_remaining(self) -> int:
        return max(0, self.request_limit - self.requests_used)

    @property
    def active(self) -> bool:
        return self.expires_at > time.time() and self.token_remaining > 0 and self.request_remaining > 0

    def to_dict(self) -> dict:
        data = asdict(self)
        data.update(
            token_remaining=self.token_remaining,
            request_remaining=self.request_remaining,
            active=self.active,
        )
        return data


class QuotaStore:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    # ---- internals -----------------------------------------------------

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS devices (
                    device_id      TEXT PRIMARY KEY,
                    tier           TEXT NOT NULL DEFAULT 'trial',
                    created_at     REAL NOT NULL,
                    expires_at     REAL NOT NULL,
                    token_limit    INTEGER NOT NULL,
                    tokens_used    INTEGER NOT NULL DEFAULT 0,
                    request_limit  INTEGER NOT NULL,
                    requests_used  INTEGER NOT NULL DEFAULT 0,
                    last_seen_at   REAL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_devices_expires ON devices(expires_at)"
            )

    @staticmethod
    def _row_to_snapshot(row: sqlite3.Row) -> QuotaSnapshot:
        return QuotaSnapshot(
            device_id=row["device_id"],
            tier=row["tier"],
            created_at=float(row["created_at"]),
            expires_at=float(row["expires_at"]),
            token_limit=int(row["token_limit"]),
            tokens_used=int(row["tokens_used"]),
            request_limit=int(row["request_limit"]),
            requests_used=int(row["requests_used"]),
        )

    # ---- public --------------------------------------------------------

    def register(
        self,
        device_id: str,
        trial_days: int,
        trial_tokens: int,
        trial_requests: int,
        now: float | None = None,
    ) -> QuotaSnapshot:
        """登记设备并发放试用额度。已登记且未过期则原样返回（幂等）。"""

        now = time.time() if now is None else now
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM devices WHERE device_id = ?", (device_id,)
            ).fetchone()
            if row is not None:
                snapshot = self._row_to_snapshot(row)
                if snapshot.expires_at <= now:
                    raise QuotaExceededError(
                        "trial_expired",
                        "试用期已结束，请配置自己的模型 Key 或升级套餐",
                        snapshot,
                    )
                return snapshot

            expires_at = now + max(0, trial_days) * 86400
            conn.execute(
                """
                INSERT INTO devices
                    (device_id, tier, created_at, expires_at, token_limit, request_limit, last_seen_at)
                VALUES (?, 'trial', ?, ?, ?, ?, ?)
                """,
                (device_id, now, expires_at, trial_tokens, trial_requests, now),
            )
            conn.commit()
            return QuotaSnapshot(
                device_id=device_id,
                tier="trial",
                created_at=now,
                expires_at=expires_at,
                token_limit=trial_tokens,
                tokens_used=0,
                request_limit=trial_requests,
                requests_used=0,
            )

    def get(self, device_id: str) -> QuotaSnapshot | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM devices WHERE device_id = ?", (device_id,)
            ).fetchone()
        return self._row_to_snapshot(row) if row else None

    def check(self, device_id: str, now: float | None = None) -> QuotaSnapshot:
        """额度检查；不足时抛 QuotaExceededError。"""

        now = time.time() if now is None else now
        snapshot = self.get(device_id)
        if snapshot is None:
            raise QuotaExceededError("not_registered", "设备未登记，请先激活试用")
        if snapshot.expires_at <= now:
            raise QuotaExceededError("trial_expired", "试用期已结束", snapshot)
        if snapshot.request_remaining <= 0:
            raise QuotaExceededError("request_limit", "试用请求次数已用完", snapshot)
        if snapshot.token_remaining <= 0:
            raise QuotaExceededError("token_limit", "试用 token 额度已用完", snapshot)
        return snapshot

    def record(self, device_id: str, tokens: int, requests: int = 1) -> None:
        """记录一次调用的用量（失败也计数，避免无限重试白嫖）。"""

        tokens = max(0, int(tokens))
        requests = max(0, int(requests))
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE devices
                SET tokens_used = tokens_used + ?,
                    requests_used = requests_used + ?,
                    last_seen_at = ?
                WHERE device_id = ?
                """,
                (tokens, requests, time.time(), device_id),
            )
            conn.commit()
