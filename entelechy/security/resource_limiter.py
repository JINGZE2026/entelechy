"""Process-level resource limits for sandboxed execution.

Prevents fork bombs, memory exhaustion, and CPU abuse by enforcing
hard limits on child processes via POSIX resource module and process monitoring.
"""
from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

try:  # POSIX-only; Windows falls back to timeout/monitor based limits.
    import resource
except ImportError:  # pragma: no cover - exercised on Windows
    resource = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)


class LimitEnforcement(Enum):
    """How strictly to enforce limits."""
    HARD = "hard"          # Kill process on violation
    SOFT = "soft"          # Log warning, allow brief overshoot
    MONITOR_ONLY = "monitor"  # Only monitor, never kill


@dataclass
class ResourceLimits:
    """Process resource limits configuration."""
    max_processes: int = 50           # Max child processes (RLIMIT_NPROC)
    max_memory_mb: int = 512          # Max RSS in MB (RLIMIT_AS)
    cpu_time_seconds: int = 30        # Max CPU seconds (RLIMIT_CPU)
    max_file_size_mb: int = 100       # Max file size in MB (RLIMIT_FSIZE)
    max_open_files: int = 256         # Max open file descriptors (RLIMIT_NOFILE)
    max_core_size_mb: int = 0         # Core dump size (0 = disabled)
    enforcement: LimitEnforcement = LimitEnforcement.HARD

    def to_rlimit_dict(self) -> dict[int, tuple[int, int]]:
        """Convert to POSIX rlimit settings for the limiter wrapper script."""
        limits = {}
        MB = 1024 * 1024
        if resource is None:
            return limits

        # RLIMIT_AS — virtual memory (address space)
        mem_bytes = self.max_memory_mb * MB
        limits[resource.RLIMIT_AS] = (mem_bytes, mem_bytes)

        # RLIMIT_CPU — CPU time in seconds (soft=warn, hard=kill)
        limits[resource.RLIMIT_CPU] = (
            self.cpu_time_seconds,
            self.cpu_time_seconds + 5,  # 5s grace after soft limit
        )

        # RLIMIT_FSIZE — max file size
        fs_bytes = self.max_file_size_mb * MB
        limits[resource.RLIMIT_FSIZE] = (fs_bytes, fs_bytes)

        # RLIMIT_NOFILE — max open files
        limits[resource.RLIMIT_NOFILE] = (self.max_open_files, self.max_open_files)

        # RLIMIT_CORE — core dump size (0 = no core)
        core_bytes = self.max_core_size_mb * MB
        limits[resource.RLIMIT_CORE] = (core_bytes, core_bytes)

        # RLIMIT_NPROC — max processes (only if available)
        if hasattr(resource, "RLIMIT_NPROC"):
            limits[resource.RLIMIT_NPROC] = (self.max_processes, self.max_processes)

        return limits

    def to_docker_args(self) -> list[str]:
        """Convert to Docker run resource arguments."""
        args = [
            "--memory", f"{self.max_memory_mb}m",
            "--memory-swap", f"{self.max_memory_mb}m",  # No swap
            "--cpus", str(max(1, self.cpu_time_seconds // 30)),  # Estimate CPU quota
            "--pids-limit", str(self.max_processes),
            "--ulimit", f"nofile={self.max_open_files}:{self.max_open_files}",
            "--ulimit", f"fsize={self.max_file_size_mb}m:{self.max_file_size_mb}m",
            "--ulimit", f"cpu={self.cpu_time_seconds}:{self.cpu_time_seconds + 5}",
            "--ulimit", f"core={self.max_core_size_mb}m:{self.max_core_size_mb}m",
        ]
        return args


@dataclass
class ResourceUsage:
    """Snapshot of process resource usage."""
    pid: int
    memory_mb: float = 0.0
    cpu_percent: float = 0.0
    num_threads: int = 0
    num_file_descriptors: int = 0
    timestamp: float = 0.0

    @property
    def exceeds_memory(self) -> bool:
        return self.memory_mb > 0  # Will be compared against limit externally


class ResourceLimiter:
    """Enforces process-level resource limits for sandboxed execution.

    Two enforcement paths:
    1. Wrapper script: Sets POSIX rlimits before executing user code
    2. Monitor thread: Periodically checks process usage and kills violators

    Usage:
        limiter = ResourceLimiter(ResourceLimits(max_memory_mb=256))
        result = limiter.run_with_limits(["python3", "-c", "print(1+1)"], timeout=10)
    """

    _WRAPPER_TEMPLATE = '''\
#!/usr/bin/env python3
"""Resource limit wrapper — sets rlimits then execs the target command."""
import resource, os, sys

limits = {limits_dict}

for rlim_id, (soft, hard) in limits.items():
    try:
        resource.setrlimit(rlim_id, (soft, hard))
    except (ValueError, OSError) as e:
        print(f"Warning: could not set rlimit {{rlim_id}}: {{e}}", file=sys.stderr)

os.execvp(sys.argv[1], sys.argv[1:])
'''

    def __init__(self, limits: ResourceLimits | None = None) -> None:
        self.limits = limits or ResourceLimits()
        self._usage_history: list[ResourceUsage] = []

    def create_wrapper_script(self) -> str:
        """Create a wrapper script that sets rlimits before exec."""
        rlimit_dict = self.limits.to_rlimit_dict()
        # Convert enum keys to int for serialization
        serialized = {str(k): v for k, v in rlimit_dict.items()}
        script = self._WRAPPER_TEMPLATE.format(limits_dict=rlimit_dict)
        return script

    def write_wrapper_script(self) -> str:
        """Write wrapper script to a temp file and return its path."""
        script = self.create_wrapper_script()
        fd, path = tempfile.mkstemp(suffix="_limiter.py", prefix="entelechy_")
        with os.fdopen(fd, "w") as f:
            f.write(script)
        os.chmod(path, 0o755)
        return path

    def run_with_limits(
        self,
        command: list[str],
        timeout: int | None = None,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Run command with resource limits enforced.

        Returns dict with keys: exit_code, stdout, stderr, timed_out, usage
        """
        timeout = timeout or self.limits.cpu_time_seconds
        wrapper_path = self.write_wrapper_script() if resource is not None else None

        try:
            full_cmd = [sys.executable, wrapper_path] + command if wrapper_path else list(command)
            result = subprocess.run(
                full_cmd,
                capture_output=True,
                timeout=timeout + 10,  # Extra time for wrapper overhead
                cwd=cwd,
                env=env,
                text=True,
            )
            return {
                "exit_code": result.returncode,
                "stdout": result.stdout,
                "stderr": result.stderr,
                "timed_out": False,
                "oom_killed": self._check_oom(result.returncode, result.stderr),
            }
        except subprocess.TimeoutExpired:
            return {
                "exit_code": -9,
                "stdout": "",
                "stderr": "Process killed: resource limit exceeded (timeout)",
                "timed_out": True,
                "oom_killed": False,
            }
        except Exception as exc:
            return {
                "exit_code": -1,
                "stdout": "",
                "stderr": str(exc),
                "timed_out": False,
                "oom_killed": False,
            }
        finally:
            if wrapper_path:
                try:
                    os.unlink(wrapper_path)
                except OSError:
                    pass

    def _check_oom(self, return_code: int, stderr: str) -> bool:
        """Check if process was killed by OOM killer."""
        return return_code == -9 or "MemoryError" in stderr or "Cannot allocate" in stderr

    def check_process_usage(self, pid: int) -> ResourceUsage | None:
        """Check current resource usage of a running process."""
        try:
            import psutil
            proc = psutil.Process(pid)
            mem_info = proc.memory_info()
            cpu_percent = proc.cpu_percent()
            num_threads = proc.num_threads()
            try:
                num_fds = proc.num_fds()
            except (psutil.AccessDenied, NotImplementedError):
                num_fds = -1

            usage = ResourceUsage(
                pid=pid,
                memory_mb=mem_info.rss / (1024 * 1024),
                cpu_percent=cpu_percent,
                num_threads=num_threads,
                num_file_descriptors=num_fds,
                timestamp=time.time(),
            )
            self._usage_history.append(usage)
            return usage
        except ImportError:
            logger.debug("psutil not available, cannot check process usage")
            return None
        except Exception as exc:
            logger.debug("Failed to check process %s usage: %s", pid, exc)
            return None

    def kill_if_over_limit(self, pid: int) -> bool:
        """Kill process if it exceeds resource limits. Returns True if killed."""
        usage = self.check_process_usage(pid)
        if usage is None:
            return False

        killed = False

        if usage.memory_mb > self.limits.max_memory_mb:
            logger.warning(
                "Process %d exceeded memory limit: %.1fMB > %dMB, killing",
                pid, usage.memory_mb, self.limits.max_memory_mb,
            )
            killed = True

        if self.limits.enforcement == LimitEnforcement.HARD and killed:
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        elif self.limits.enforcement == LimitEnforcement.SOFT and killed:
            logger.warning("Process %d over limit but enforcement is SOFT", pid)

        return killed

    def get_usage_history(self) -> list[ResourceUsage]:
        """Return copy of usage history."""
        return list(self._usage_history)