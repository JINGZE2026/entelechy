"""Multi-user isolation for API server.

Provides per-user authentication, quota enforcement, and agent isolation
to prevent unauthorized access and resource abuse.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

logger = logging.getLogger(__name__)


class UserRole(Enum):
    """User role for access control."""
    ADMIN = "admin"
    USER = "user"
    GUEST = "guest"


@dataclass
class UserQuota:
    """Per-user resource quota."""
    max_agents: int = 5                    # Max concurrent agent instances
    max_requests_per_hour: int = 100       # Rate limit
    max_cost_per_day_usd: float = 10.0     # Daily LLM cost cap
    max_context_tokens: int = 100_000      # Max context window per session
    max_sessions: int = 10                 # Max concurrent sessions
    allowed_models: list[str] = field(default_factory=lambda: [
        "gpt-4o", "gpt-4o-mini", "claude-3-haiku", "deepseek-chat",
    ])
    allowed_tools: list[str] = field(default_factory=list)  # Empty = all


@dataclass
class UserIdentity:
    """Authenticated user identity."""
    user_id: str
    username: str
    role: UserRole = UserRole.USER
    api_key_hash: str = ""
    quota: UserQuota = field(default_factory=UserQuota)
    created_at: float = 0.0
    last_active: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.created_at:
            self.created_at = time.time()
        if not self.last_active:
            self.last_active = time.time()

    def touch(self) -> None:
        """Update last active timestamp."""
        self.last_active = time.time()


class UserIsolationManager:
    """Manages multi-user isolation, authentication, and quotas.

    Features:
    - API key based authentication with hashed keys
    - Per-user quota enforcement
    - Per-user agent instance tracking
    - Per-user rate limiting (delegates to existing RateLimiter)
    - User CRUD operations

    Usage:
        manager = UserIsolationManager()
        manager.create_user("u1", "alice", "sk-alice-key-123", UserRole.ADMIN)
        user = manager.authenticate("sk-alice-key-123")
        if user and manager.check_quota(user, "agent_count"):
            # Allow operation
    """

    def __init__(self) -> None:
        self._users: dict[str, UserIdentity] = {}          # user_id -> UserIdentity
        self._key_to_user: dict[str, str] = {}              # api_key_hash -> user_id
        self._user_agents: dict[str, set[str]] = {}         # user_id -> set of agent_ids
        self._user_sessions: dict[str, set[str]] = {}       # user_id -> set of session_ids
        self._user_cost_today: dict[str, float] = {}        # user_id -> today's cost
        self._user_requests_hour: dict[str, list[float]] = {}  # user_id -> timestamps

    @staticmethod
    def _hash_key(api_key: str) -> str:
        """Hash an API key for secure storage."""
        return hashlib.sha256(api_key.encode()).hexdigest()

    # ── User CRUD ──────────────────────────────────────────────

    def create_user(
        self,
        user_id: str,
        username: str,
        api_key: str,
        role: UserRole = UserRole.USER,
        quota: UserQuota | None = None,
    ) -> UserIdentity:
        """Create a new user."""
        if user_id in self._users:
            raise ValueError(f"User {user_id} already exists")

        key_hash = self._hash_key(api_key)
        user = UserIdentity(
            user_id=user_id,
            username=username,
            role=role,
            api_key_hash=key_hash,
            quota=quota or UserQuota(),
        )
        self._users[user_id] = user
        self._key_to_user[key_hash] = user_id
        self._user_agents[user_id] = set()
        self._user_sessions[user_id] = set()
        self._user_cost_today[user_id] = 0.0
        self._user_requests_hour[user_id] = []
        logger.info("Created user %s (%s) with role %s", user_id, username, role.value)
        return user

    def get_user(self, user_id: str) -> UserIdentity | None:
        """Get user by ID."""
        return self._users.get(user_id)

    def delete_user(self, user_id: str) -> bool:
        """Delete a user. Returns True if deleted."""
        user = self._users.pop(user_id, None)
        if user is None:
            return False
        # Remove key mapping
        if user.api_key_hash in self._key_to_user:
            del self._key_to_user[user.api_key_hash]
        # Cleanup tracking
        self._user_agents.pop(user_id, None)
        self._user_sessions.pop(user_id, None)
        self._user_cost_today.pop(user_id, None)
        self._user_requests_hour.pop(user_id, None)
        logger.info("Deleted user %s", user_id)
        return True

    def list_users(self) -> list[UserIdentity]:
        """List all users."""
        return list(self._users.values())

    def update_user_role(self, user_id: str, role: UserRole) -> bool:
        """Update user role."""
        user = self._users.get(user_id)
        if user is None:
            return False
        user.role = role
        return True

    def rotate_api_key(self, user_id: str, new_api_key: str) -> bool:
        """Rotate a user's API key."""
        user = self._users.get(user_id)
        if user is None:
            return False
        # Remove old key mapping
        if user.api_key_hash in self._key_to_user:
            del self._key_to_user[user.api_key_hash]
        # Set new key
        new_hash = self._hash_key(new_api_key)
        user.api_key_hash = new_hash
        self._key_to_user[new_hash] = user_id
        return True

    # ── Authentication ─────────────────────────────────────────

    def authenticate(self, api_key: str) -> UserIdentity | None:
        """Authenticate a user by API key. Returns UserIdentity or None."""
        key_hash = self._hash_key(api_key)
        user_id = self._key_to_user.get(key_hash)
        if user_id is None:
            return None
        user = self._users.get(user_id)
        if user is not None:
            user.touch()
        return user

    # ── Quota Enforcement ──────────────────────────────────────

    def check_quota(self, user: UserIdentity, resource: str, amount: float = 1) -> bool:
        """Check if user has quota remaining for a resource.

        Resources: agent_count, session_count, requests, cost, context_tokens
        """
        uid = user.user_id
        now = time.time()

        if resource == "agent_count":
            current = len(self._user_agents.get(uid, set()))
            return current + amount <= user.quota.max_agents

        elif resource == "session_count":
            current = len(self._user_sessions.get(uid, set()))
            return current + amount <= user.quota.max_sessions

        elif resource == "requests":
            # Sliding window: count requests in last hour
            timestamps = self._user_requests_hour.get(uid, [])
            # Prune old timestamps
            cutoff = now - 3600
            timestamps = [t for t in timestamps if t > cutoff]
            self._user_requests_hour[uid] = timestamps
            return len(timestamps) + amount <= user.quota.max_requests_per_hour

        elif resource == "cost":
            return self._user_cost_today.get(uid, 0.0) + amount <= user.quota.max_cost_per_day_usd

        elif resource == "context_tokens":
            return amount <= user.quota.max_context_tokens

        elif resource == "model":
            model_name = str(amount)
            if not user.quota.allowed_models:
                return True  # Empty list = all models allowed
            return any(m in model_name for m in user.quota.allowed_models)

        return True  # Unknown resource: allow by default

    def record_usage(self, user_id: str, resource: str, amount: float = 1) -> None:
        """Record resource usage for quota tracking."""
        now = time.time()
        if resource == "request":
            if user_id not in self._user_requests_hour:
                self._user_requests_hour[user_id] = []
            self._user_requests_hour[user_id].append(now)
        elif resource == "cost":
            self._user_cost_today[user_id] = self._user_cost_today.get(user_id, 0.0) + amount

    # ── Agent/Session Tracking ─────────────────────────────────

    def register_agent(self, user_id: str, agent_id: str) -> bool:
        """Register an agent instance for a user. Returns False if over quota."""
        user = self._users.get(user_id)
        if user is None:
            return False
        if not self.check_quota(user, "agent_count"):
            logger.warning("User %s exceeded agent quota (%d/%d)",
                           user_id, len(self._user_agents.get(user_id, set())),
                           user.quota.max_agents)
            return False
        if user_id not in self._user_agents:
            self._user_agents[user_id] = set()
        self._user_agents[user_id].add(agent_id)
        return True

    def unregister_agent(self, user_id: str, agent_id: str) -> None:
        """Unregister an agent instance."""
        if user_id in self._user_agents:
            self._user_agents[user_id].discard(agent_id)

    def register_session(self, user_id: str, session_id: str) -> bool:
        """Register a session for a user. Returns False if over quota."""
        user = self._users.get(user_id)
        if user is None:
            return False
        if not self.check_quota(user, "session_count"):
            return False
        if user_id not in self._user_sessions:
            self._user_sessions[user_id] = set()
        self._user_sessions[user_id].add(session_id)
        return True

    def unregister_session(self, user_id: str, session_id: str) -> None:
        """Unregister a session."""
        if user_id in self._user_sessions:
            self._user_sessions[user_id].discard(session_id)

    # ── Status ─────────────────────────────────────────────────

    def get_user_status(self, user_id: str) -> dict[str, Any]:
        """Get comprehensive status for a user."""
        user = self._users.get(user_id)
        if user is None:
            return {"error": "User not found"}

        now = time.time()
        # Prune request timestamps
        timestamps = self._user_requests_hour.get(user_id, [])
        timestamps = [t for t in timestamps if t > now - 3600]
        self._user_requests_hour[user_id] = timestamps

        return {
            "user_id": user_id,
            "username": user.username,
            "role": user.role.value,
            "active_agents": len(self._user_agents.get(user_id, set())),
            "active_sessions": len(self._user_sessions.get(user_id, set())),
            "requests_last_hour": len(timestamps),
            "cost_today_usd": round(self._user_cost_today.get(user_id, 0.0), 4),
            "quota": {
                "max_agents": user.quota.max_agents,
                "max_requests_per_hour": user.quota.max_requests_per_hour,
                "max_cost_per_day_usd": user.quota.max_cost_per_day_usd,
                "max_sessions": user.quota.max_sessions,
                "allowed_models": user.quota.allowed_models,
            },
            "last_active": user.last_active,
        }
