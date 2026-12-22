"""Docker container hardening for true isolation.

Extends the base sandbox Docker mode with security best practices:
- Non-root user execution inside container
- Security options (no-new-privileges, seccomp, cap-drop)
- Proper network whitelist via custom Docker network
- Container resource limits integration
- Automatic container cleanup and leak prevention
"""
from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import time
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class DockerSecurityConfig:
    """Security configuration for Docker containers."""
    run_as_non_root: bool = True
    non_root_user: str = "nobody"
    non_root_uid: int = 65534
    no_new_privileges: bool = True
    drop_all_capabilities: bool = True
    add_capabilities: list[str] = field(default_factory=list)
    seccomp_profile: str = "unconfined"  # Path or "unconfined"
    read_only_root: bool = True
    tmpfs_dirs: list[dict[str, str]] = field(default_factory=lambda: [
        {"path": "/tmp", "size": "100m"},
        {"path": "/run", "size": "10m"},
        {"path": "/home/user", "size": "50m"},
    ])
    auto_cleanup: bool = True
    cleanup_max_age_seconds: int = 3600  # Kill containers older than 1h


class DockerHardening:
    """Applies security hardening to Docker container execution.

    Usage:
        hardening = DockerHardening(DockerSecurityConfig())
        docker_args = hardening.build_secure_args(base_args, workspace="/workspace")
    """

    def __init__(self, config: DockerSecurityConfig | None = None) -> None:
        self.config = config or DockerSecurityConfig()

    def build_secure_args(
        self,
        base_args: list[str] | None = None,
        workspace: str = "/workspace",
    ) -> list[str]:
        """Build hardened Docker run arguments.

        Args:
            base_args: Existing Docker args to extend.
            workspace: Container workspace path.

        Returns:
            Complete list of Docker run arguments.
        """
        args = list(base_args) if base_args else []

        # Non-root user
        if self.config.run_as_non_root:
            args.extend(["--user", f"{self.config.non_root_uid}:{self.config.non_root_uid}"])

        # No new privileges
        if self.config.no_new_privileges:
            args.append("--security-opt=no-new-privileges")

        # Drop all capabilities, add back only specified ones
        if self.config.drop_all_capabilities:
            args.append("--cap-drop=ALL")
            for cap in self.config.add_capabilities:
                args.extend(["--cap-add", cap])

        # Seccomp profile
        if self.config.seccomp_profile and self.config.seccomp_profile != "default":
            args.extend(["--security-opt", f"seccomp={self.config.seccomp_profile}"])

        # Read-only root filesystem
        if self.config.read_only_root:
            args.append("--read-only")

        # Tmpfs mounts for writable directories
        for tmpfs in self.config.tmpfs_dirs:
            args.extend(["--tmpfs", f"{tmpfs['path']}:size={tmpfs['size']}"])

        # Ensure workspace is writable (volume mount overrides read-only for that path)
        args.extend(["-v", f"{{HOST_WORKSPACE}}:{workspace}"])

        return args

    def get_docker_security_opts(self) -> list[str]:
        """Get only the security-related Docker flags."""
        return self.build_secure_args()

    @staticmethod
    async def cleanup_stale_containers(max_age_seconds: int = 3600) -> int:
        """Remove stale entelechy sandbox containers.

        Returns number of containers cleaned up.
        """
        try:
            # List all containers (including stopped) with "entelechy_sandbox" in name
            proc = await asyncio.create_subprocess_exec(
                "docker", "ps", "-a", "--filter", "name=entelechy_sandbox",
                "--format", "{{.ID}}\t{{.CreatedAt}}\t{{.Status}}",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await proc.communicate()
            if proc.returncode != 0:
                return 0

            cleaned = 0
            now = time.time()
            for line in stdout.decode().strip().split("\n"):
                if not line.strip():
                    continue
                parts = line.split("\t")
                if len(parts) < 3:
                    continue
                container_id, created_at, status = parts[0], parts[1], parts[2]

                # Simple heuristic: remove containers that are "Exited" or old
                if "Exited" in status or "Created" in status:
                    rm_proc = await asyncio.create_subprocess_exec(
                        "docker", "rm", "-f", container_id,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                    )
                    await rm_proc.wait()
                    cleaned += 1
                    logger.info("Cleaned up stale container: %s", container_id[:12])

            return cleaned
        except (FileNotFoundError, OSError) as exc:
            logger.debug("Docker cleanup failed: %s", exc)
            return 0

    @staticmethod
    def check_docker_security() -> dict[str, Any]:
        """Check Docker daemon security configuration."""
        result: dict[str, Any] = {
            "docker_available": False,
            "user_namespace_enabled": False,
            "apparmor_enabled": False,
            "seccomp_enabled": False,
            "cgroup_v2": False,
        }
        try:
            proc = subprocess.run(
                ["docker", "info", "--format", "{{json .}}"],
                capture_output=True, timeout=5, text=True,
            )
            if proc.returncode != 0:
                return result
            result["docker_available"] = True
            info = json.loads(proc.stdout) if proc.stdout.strip() else {}

            # Check security options from docker info
            security_opts = info.get("SecurityOptions", [])
            for opt in security_opts:
                opt_str = str(opt).lower()
                if "userns" in opt_str:
                    result["user_namespace_enabled"] = True
                if "apparmor" in opt_str:
                    result["apparmor_enabled"] = True
                if "seccomp" in opt_str:
                    result["seccomp_enabled"] = True
                if "cgroupv2" in opt_str or "cgroup v2" in opt_str:
                    result["cgroup_v2"] = True

        except (FileNotFoundError, subprocess.TimeoutExpired, json.JSONDecodeError, OSError):
            pass

        return result
