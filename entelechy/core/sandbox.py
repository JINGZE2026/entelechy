"""Process-isolated execution sandbox for safe code and command execution.

Supports two isolation levels:
1. Docker container (full isolation - recommended)
2. Subprocess with restrictions (fallback when Docker unavailable)

Features:
- Network isolation (default deny with whitelist)
- Filesystem isolation (workspace-only writes)
- Resource limits (memory, CPU, timeout)
- Output capture and sanitization
- Automatic cleanup on exit
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import shlex
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class SandboxLevel(Enum):
    """Sandbox isolation level."""
    DOCKER = "docker"           # Full Docker container isolation
    SUBPROCESS = "subprocess"   # Subprocess with OS-level restrictions
    NONE = "none"               # No isolation (for trusted code only)


class NetworkPolicy(Enum):
    """Network access policy."""
    DENY_ALL = "deny_all"               # No network access (default)
    WHITELIST = "whitelist"             # Only whitelisted domains
    ALLOW_ALL = "allow_all"             # Full network access (dangerous)


@dataclass
class SandboxConfig:
    """Sandbox configuration."""
    level: SandboxLevel = SandboxLevel.DOCKER
    network: NetworkPolicy = NetworkPolicy.DENY_ALL
    allowed_domains: list[str] = field(default_factory=lambda: [
        "pypi.org", "files.pythonhosted.org", "npmjs.org", "registry.npmjs.org",
    ])
    memory_limit: str = "512m"
    cpu_limit: float = 1.0
    timeout: int = 30
    max_output_bytes: int = 1024 * 1024  # 1MB
    writable_paths: list[str] = field(default_factory=list)
    extra_read_paths: list[str] = field(default_factory=list)
    workspace_read_only: bool = False
    docker_image: str = "python:3.12-slim"
    auto_detect: bool = True  # Auto-detect best available isolation


@dataclass
class SandboxResult:
    """Result from sandbox execution."""
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool = False
    files_created: list[str] = field(default_factory=list)
    files_modified: list[str] = field(default_factory=list)
    execution_time: float = 0.0
    sandbox_level: SandboxLevel = SandboxLevel.NONE
    # P0-3: isolation integrity report (backend/integrity/network/writable roots)
    isolation: dict[str, Any] = field(default_factory=dict)

    @property
    def success(self) -> bool:
        return self.exit_code == 0 and not self.timed_out

    @property
    def output(self) -> str:
        return self.stdout + self.stderr


class Sandbox:
    """Process-isolated execution environment.

    Automatically selects the best available isolation level:
    Docker > Subprocess > None (with appropriate warnings).

    Usage:
        sandbox = Sandbox(SandboxConfig())
        result = await sandbox.execute("python -c 'print(1+1)'")
        result = await sandbox.execute_python("import os; print(os.getcwd())")
    """

    def __init__(self, config: SandboxConfig | None = None) -> None:
        self.config = config or SandboxConfig()
        self._docker_available: bool | None = None
        self._effective_level: SandboxLevel = self.config.level

        if self.config.auto_detect:
            self._detect_isolation_level()

    def _detect_isolation_level(self) -> None:
        """Detect the best available isolation level."""
        if self.config.level == SandboxLevel.NONE:
            self._effective_level = SandboxLevel.NONE
            return

        if self._check_docker():
            self._effective_level = SandboxLevel.DOCKER
            self._docker_available = True
            logger.info("Sandbox: Docker available, using container isolation")
        else:
            self._docker_available = False
            self._effective_level = SandboxLevel.SUBPROCESS
            logger.debug(
                "Sandbox: Docker not available, falling back to subprocess isolation. "
                "For full isolation, install Docker: https://docs.docker.com/get-docker/"
            )

    def _check_docker(self) -> bool:
        """Check if Docker is available and running."""
        try:
            result = subprocess.run(
                ["docker", "info"],
                capture_output=True,
                timeout=5,
            )
            return result.returncode == 0
        except (FileNotFoundError, subprocess.TimeoutExpired, PermissionError, OSError):
            return False

    @property
    def effective_level(self) -> SandboxLevel:
        return self._effective_level

    def isolation_report(self, workspace: str | None = None) -> dict[str, Any]:
        """P0-3: report OS isolation integrity (full / partial / none)."""
        ws = workspace or (self.config.writable_paths[0] if self.config.writable_paths else os.getcwd())
        network_mode = "allow" if self.config.network == NetworkPolicy.ALLOW_ALL else "deny"
        if self.config.network == NetworkPolicy.WHITELIST:
            network_mode = "deny_whitelist_fail_closed"
        if self._effective_level == SandboxLevel.DOCKER:
            return {
                "backend": "docker",
                "integrity": "full",
                "level": "docker",
                "network": network_mode,
                "workspace": str(Path(ws).expanduser().resolve()),
                "writable_roots": [str(Path(ws).expanduser().resolve()), "/tmp"],
                "degraded": False,
                "reason": "",
            }
        if self._effective_level == SandboxLevel.NONE:
            return {
                "backend": "none",
                "integrity": "none",
                "level": "none",
                "network": "allow",
                "workspace": str(Path(ws).expanduser().resolve()),
                "writable_roots": [],
                "degraded": True,
                "reason": "sandbox explicitly disabled (ENTELECHY_SANDBOX_LEVEL=none)",
            }
        from entelechy.core.sandbox_backend import resolve_sandbox_backend

        info = resolve_sandbox_backend(
            workspace=ws,
            allow_network=self.config.network == NetworkPolicy.ALLOW_ALL,
        )
        info = dict(info)
        info["level"] = "subprocess"
        if self.config.network == NetworkPolicy.WHITELIST:
            info["network"] = "deny_whitelist_fail_closed"
        return info

    async def execute(
        self,
        command: str,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        timeout: int | None = None,
    ) -> SandboxResult:
        """Execute a command in the sandbox.

        Args:
            command: Shell command to execute.
            cwd: Working directory (mounted into sandbox).
            env: Environment variables.
            timeout: Execution timeout in seconds.
        """
        timeout = timeout or self.config.timeout
        cwd = cwd or os.getcwd()

        if self._effective_level == SandboxLevel.DOCKER:
            return await self._execute_docker(command, cwd, env, timeout)
        elif self._effective_level == SandboxLevel.SUBPROCESS:
            return await self._execute_subprocess(command, cwd, env, timeout)
        else:
            return await self._execute_raw(command, cwd, env, timeout)

    async def execute_python(
        self,
        code: str,
        cwd: str | None = None,
        timeout: int | None = None,
        python_cmd: str | None = None,
    ) -> SandboxResult:
        """Execute Python code in the sandbox.

        Args:
            code: Python code to execute.
            cwd: Working directory.
            timeout: Execution timeout in seconds.
            python_cmd: Python interpreter to use in subprocess mode (e.g.
                ``sys.executable`` so the project venv's data-science packages
                are available). Docker mode always uses the image's python.
        """
        timeout = timeout or self.config.timeout
        cwd = cwd or os.getcwd()

        # Write code to temp file
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".py", prefix="sandbox_", delete=False
        ) as f:
            f.write(code)
            temp_path = f.name

        try:
            if self._effective_level == SandboxLevel.DOCKER:
                # Docker mode: python lives inside the image
                python_cmd = "python3"
            elif not python_cmd:
                # Detect available python command (python3 preferred, fallback to python)
                python_cmd = "python3"
                try:
                    subprocess.run([python_cmd, "--version"], capture_output=True, check=True)
                except (FileNotFoundError, subprocess.CalledProcessError):
                    python_cmd = "python"

            result = await self.execute(
                f"{shlex.quote(python_cmd)} {os.path.basename(temp_path)}",
                cwd=os.path.dirname(temp_path),
                timeout=timeout,
            )
            return result
        finally:
            with contextlib.suppress(OSError):
                os.unlink(temp_path)

    async def _execute_docker(
        self,
        command: str,
        cwd: str,
        env: dict[str, str] | None,
        timeout: int,
    ) -> SandboxResult:
        """Execute command in a Docker container."""
        start_time = time.time()
        workspace = Path(cwd).resolve()

        # Build docker run command
        docker_args = [
            "docker", "run", "--rm",
            "--name", f"entelechy_sandbox_{int(time.time()*1000)}",
            "-v", f"{workspace}:/workspace:{'ro' if self.config.workspace_read_only else 'rw'}",
            "-w", "/workspace",
            "--memory", self.config.memory_limit,
            "--cpus", str(self.config.cpu_limit),
            "--pids-limit", "100",
            "--read-only",
            "--tmpfs", "/tmp:size=100m",
        ]

        # Network policy
        if self.config.network == NetworkPolicy.DENY_ALL:
            docker_args.append("--network=none")
        elif self.config.network == NetworkPolicy.WHITELIST:
            # P0-3 fail-closed: Docker has no native domain allowlist, so
            # whitelist mode denies network entirely instead of allowing all.
            docker_args.append("--network=none")

        # Environment variables
        if env:
            for k, v in env.items():
                docker_args.extend(["-e", f"{k}={v}"])

        # Explicit scratch mounts only. The workspace bind mount above is the
        # source of truth; mounting tmpfs over /workspace would hide the code.
        for wp in self.config.writable_paths:
            if wp.startswith("/tmp/"):
                docker_args.extend(["--tmpfs", f"{wp}:size=50m"])

        docker_args.extend([self.config.docker_image, "sh", "-c", command])

        try:
            proc = await asyncio.create_subprocess_exec(
                *docker_args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                stdout, stderr = await asyncio.wait_for(
                    proc.communicate(), timeout=timeout
                )
                timed_out = False
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                stdout, stderr = b"", b"Execution timed out"
                timed_out = True

            return SandboxResult(
                exit_code=proc.returncode if proc.returncode is not None else -1,
                stdout=self._sanitize_output(stdout.decode("utf-8", errors="replace")),
                stderr=self._sanitize_output(stderr.decode("utf-8", errors="replace")),
                timed_out=timed_out,
                execution_time=time.time() - start_time,
                sandbox_level=SandboxLevel.DOCKER,
                isolation=self.isolation_report(workspace=str(workspace)),
            )
        except Exception as exc:
            logger.error("Docker execution failed: %s", exc)
            # Fallback to subprocess
            logger.warning("Falling back to subprocess isolation")
            return await self._execute_subprocess(command, cwd, env, timeout)

    async def _execute_subprocess(
        self,
        command: str,
        cwd: str,
        env: dict[str, str] | None,
        timeout: int,
    ) -> SandboxResult:
        """Execute command in a restricted subprocess (fallback isolation)."""
        start_time = time.time()

        # Build restricted environment
        # Persist matplotlib's font cache across sandbox runs. Without a stable
        # MPLCONFIGDIR each run rebuilds the font cache (~12-30s) inside the
        # temporary HOME and gets killed by short code_execute timeouts.
        mpl_cache = os.path.join(os.path.expanduser("~"), ".entelechy", "mplconfig")
        try:
            os.makedirs(mpl_cache, exist_ok=True)
        except Exception:
            mpl_cache = os.path.join(tempfile.gettempdir(), "entelechy-mplconfig")
        restricted_env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(Path(cwd).resolve()),
            "TMPDIR": tempfile.gettempdir(),
            "LANG": os.environ.get("LANG", "C.UTF-8"),
            "TERM": "dumb",
            "NO_COLOR": "1",
            "MPLBACKEND": "Agg",
            "MPLCONFIGDIR": os.environ.get("MPLCONFIGDIR") or mpl_cache,
        }
        if env:
            restricted_env.update(env)

        # Note: subprocess isolation is a soft boundary (OS user-level only).
        # P0-3: prefer an OS-level backend (Seatbelt on macOS / bwrap on Linux)
        # when available; the isolation report tells callers whether it is full
        # or only a partial restricted subprocess.
        from entelechy.core.sandbox_backend import wrap_command

        allow_network = self.config.network == NetworkPolicy.ALLOW_ALL
        wrap_argv, isolation = wrap_command(
            command, cwd, allow_network=allow_network,
            extra_read_paths=self.config.extra_read_paths,
        )
        isolation = dict(isolation or {})
        isolation["level"] = "subprocess"
        if self.config.network == NetworkPolicy.WHITELIST:
            isolation["network"] = "deny_whitelist_fail_closed"
        if wrap_argv is None:
            # Never silently run an unconfined subprocess when a confining
            # SandboxLevel was requested.  SandboxLevel.NONE is the explicit
            # opt-out path (_execute_raw).
            return SandboxResult(
                exit_code=-1,
                stdout="",
                stderr=(
                    f"Sandbox unavailable ({isolation.get('reason') or 'no backend'}); "
                    "command blocked (fail-closed)"
                ),
                timed_out=False,
                execution_time=time.time() - start_time,
                sandbox_level=SandboxLevel.SUBPROCESS,
                isolation=isolation,
            )
        if wrap_argv is not None:
            restricted_env["MPLCONFIGDIR"] = os.path.join(
                tempfile.gettempdir(), "entelechy-mplconfig"
            )

        try:
            if wrap_argv is not None:
                proc = await asyncio.create_subprocess_exec(
                    *wrap_argv,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    cwd=cwd,
                    env=restricted_env,
                    start_new_session=True,
                )
            else:
                proc = await asyncio.create_subprocess_shell(
                    command,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    cwd=cwd,
                    env=restricted_env,
                    start_new_session=True,
                )
            try:
                stdout, stderr = await asyncio.wait_for(
                    proc.communicate(), timeout=timeout
                )
                timed_out = False
            except asyncio.TimeoutError:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError, OSError):
                    proc.kill()
                await proc.wait()
                stdout, stderr = b"", b"Execution timed out"
                timed_out = True

            return SandboxResult(
                exit_code=proc.returncode if proc.returncode is not None else -1,
                stdout=self._sanitize_output(stdout.decode("utf-8", errors="replace")),
                stderr=self._sanitize_output(stderr.decode("utf-8", errors="replace")),
                timed_out=timed_out,
                execution_time=time.time() - start_time,
                sandbox_level=SandboxLevel.SUBPROCESS,
                isolation=isolation,
            )
        except Exception as exc:
            return SandboxResult(
                exit_code=-1,
                stdout="",
                stderr=str(exc),
                execution_time=time.time() - start_time,
                sandbox_level=SandboxLevel.SUBPROCESS,
                isolation=isolation,
            )

    async def _execute_raw(
        self,
        command: str,
        cwd: str,
        env: dict[str, str] | None,
        timeout: int,
    ) -> SandboxResult:
        """Execute command without isolation (for trusted code only)."""
        start_time = time.time()
        logger.warning("Executing without sandbox isolation: %s", command[:100])

        try:
            proc = await asyncio.create_subprocess_shell(
                command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=cwd,
                env=env or None,
                start_new_session=True,
            )
            try:
                stdout, stderr = await asyncio.wait_for(
                    proc.communicate(), timeout=timeout
                )
                timed_out = False
            except asyncio.TimeoutError:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError, OSError):
                    proc.kill()
                await proc.wait()
                stdout, stderr = b"", b"Execution timed out"
                timed_out = True

            return SandboxResult(
                exit_code=proc.returncode if proc.returncode is not None else -1,
                stdout=self._sanitize_output(stdout.decode("utf-8", errors="replace")),
                stderr=self._sanitize_output(stderr.decode("utf-8", errors="replace")),
                timed_out=timed_out,
                execution_time=time.time() - start_time,
                sandbox_level=SandboxLevel.NONE,
                isolation=self.isolation_report(workspace=cwd),
            )
        except Exception as exc:
            return SandboxResult(
                exit_code=-1,
                stdout="",
                stderr=str(exc),
                execution_time=time.time() - start_time,
                sandbox_level=SandboxLevel.NONE,
                isolation=self.isolation_report(workspace=cwd),
            )

    def _sanitize_output(self, output: str) -> str:
        """Remove sensitive information from output."""
        # Remove absolute paths that could leak host info (use str.replace, not regex)
        import getpass
        username = getpass.getuser()
        output = output.replace(f"/Users/{username}/", "/home/user/")
        output = output.replace(f"/home/{username}/", "/home/user/")
        output = output.replace(f"C:\\Users\\{username}\\", "C:\\Users\\user\\")

        # Truncate if too large
        if len(output) > self.config.max_output_bytes:
            half = self.config.max_output_bytes // 2
            output = output[:half] + "\n... [truncated] ...\n" + output[-half:]

        return output

    def probe(self, workspace: str | None = None) -> dict[str, Any]:
        """Actually apply a minimal confinement profile and report the result."""
        report = dict(self.isolation_report(workspace))
        backend = str(report.get("backend") or "")
        if backend not in {"seatbelt", "bwrap"}:
            return report
        import shutil

        binary = shutil.which("sandbox-exec" if backend == "seatbelt" else "bwrap")
        if not binary:
            report.update({
                "available": False, "degraded": True, "integrity": "none",
                "reason": f"{backend} executable not found",
            })
            return report
        if backend == "seatbelt":
            from entelechy.core.seatbelt import get_seatbelt_status

            status = get_seatbelt_status()
            if not status.available:
                report.update({
                    "available": False, "degraded": True, "integrity": "none",
                    "reason": status.reason[:300],
                })
            return report

        argv = [binary, "--ro-bind", "/", "/", "--unshare-net", "/bin/true"]
        try:
            proc = subprocess.run(
                argv, capture_output=True, text=True, timeout=3, check=False,
            )
            if proc.returncode != 0:
                report.update({
                    "available": False, "degraded": True, "integrity": "none",
                    "reason": (proc.stderr or "sandbox probe failed").strip()[:300],
                })
        except Exception as exc:  # noqa: BLE001
            report.update({
                "available": False, "degraded": True, "integrity": "none",
                "reason": f"sandbox probe failed: {type(exc).__name__}: {exc}",
            })
        return report

    def confine(
        self,
        argv: list[str] | tuple[str, ...],
        workspace: str | None = None,
        *,
        allow_network: bool = False,
    ) -> tuple[list[str] | None, dict[str, Any]]:
        """Return confined argv + isolation info for an explicit argv call."""
        from entelechy.core.sandbox_backend import wrap_command

        command = shlex.join([str(arg) for arg in argv])
        return wrap_command(
            command,
            workspace or os.getcwd(),
            allow_network=allow_network,
            extra_read_paths=self.config.extra_read_paths,
        )

    async def health_check(self) -> dict[str, Any]:
        """Check sandbox health and configuration."""
        try:
            docker_ok = self._docker_available or self._check_docker()
        except (PermissionError, OSError):
            docker_ok = False
        return {
            "docker_available": docker_ok,
            "effective_level": self._effective_level.value,
            "network_policy": self.config.network.value,
            "memory_limit": self.config.memory_limit,
            "cpu_limit": self.config.cpu_limit,
            "timeout": self.config.timeout,
            "isolation": self.isolation_report(),
        }
