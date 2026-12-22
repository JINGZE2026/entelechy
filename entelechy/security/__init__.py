"""Security package for Entelechy framework.

Modules:
- credential_guard: Detect and redact leaked API keys/tokens
- network_filter: Domain-level network access control
- resource_limiter: Process-level resource limits (CPU/memory/processes)
- docker_hardening: Docker container security hardening
- user_isolation: Multi-user authentication, quota, and isolation
"""
from entelechy.security.credential_guard import (
    CredentialGuard,
    CredentialMatch,
    CredentialSeverity,
    ScanResult,
    get_credential_guard,
    scan_for_credentials,
    redact_credentials,
)
from entelechy.security.network_filter import (
    DomainCategory,
    FilterResult,
    NetworkFilter,
    NetworkPolicy,
    get_network_filter,
)
from entelechy.security.resource_limiter import (
    LimitEnforcement,
    ResourceLimiter,
    ResourceLimits,
    ResourceUsage,
)
from entelechy.security.docker_hardening import (
    DockerHardening,
    DockerSecurityConfig,
)
from entelechy.security.user_isolation import (
    UserIdentity,
    UserIsolationManager,
    UserQuota,
    UserRole,
)

__all__ = [
    # Credential Guard
    "CredentialGuard", "CredentialMatch", "CredentialSeverity", "ScanResult",
    "get_credential_guard", "scan_for_credentials", "redact_credentials",
    # Network Filter
    "DomainCategory", "FilterResult", "NetworkFilter", "NetworkPolicy",
    "get_network_filter",
    # Resource Limiter
    "LimitEnforcement", "ResourceLimiter", "ResourceLimits", "ResourceUsage",
    # Docker Hardening
    "DockerHardening", "DockerSecurityConfig",
    # User Isolation
    "UserIdentity", "UserIsolationManager", "UserQuota", "UserRole",
]
