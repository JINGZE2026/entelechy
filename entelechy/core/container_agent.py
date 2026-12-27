"""Container-level multi-agent isolation.

Provides process-level and container-level isolation for agent instances,
ensuring each agent runs in its own environment with separate filesystem,
memory, and resource limits.

Isolation levels:
1. CONTAINER - Docker container (full isolation, recommended)
2. PROCESS - Subprocess with restricted environment (fallback)
3. THREAD - Thread-based with shared process (development only)

Architecture:
- ContainerAgentPool: Manages lifecycle of isolated agent containers
- ContainerAgent: Represents a single isolated agent instance
- ContainerMessageBridge: Bridges SwarmV2 message bus across containers
- ContainerConfig: Configuration for container isolation

Integration with existing modules:
- Reuses Sandbox for low-level Docker/subprocess execution
- Bridges SwarmV2 AgentMessageBus for cross-container communication
- Compatible with SubAgent API (drop-in enhancement)
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class IsolationLevel(str, Enum):
    """Agent isolation level."""
    CONTAINER = "container"   # Full Docker container isolation
    PROCESS = "process"       # Subprocess with restricted environment
    THREAD = "thread"         # Shared process, thread-based (dev only)


class AgentStatus(str, Enum):
    """Status of an isolated agent."""
    PENDING = "pending"       # Created but not started
    STARTING = "starting"     # Container/subprocess is launching
    RUNNING = "running"       # Agent is active and processing
    IDLE = "idle"             # Agent is alive but waiting for tasks
    STOPPING = "stopping"     # Graceful shutdown in progress
    STOPPED = "stopped"       # Agent has been stopped
    FAILED = "failed"         # Agent failed and cannot recover
    CRASHED = "crashed"       # Container/process crashed unexpectedly


@dataclass
class ContainerConfig:
    """Configuration for container-level agent isolation.

    Attributes:
        isolation_level: Isolation level (container/process/thread).
        docker_image: Docker image to use for container isolation.
        memory_limit: Memory limit per agent container.
        cpu_limit: CPU limit per agent container.
        workspace_root: Root directory for agent workspaces.
        idle_timeout: Seconds before an idle agent is auto-stopped.
        max_agents: Maximum number of concurrent agents.
        max_restarts: Max restart attempts for a crashed agent.
        startup_timeout: Seconds to wait for agent startup.
        message_poll_interval: Seconds between message polls in process mode.
        enable_network: Whether agents have network access.
        allowed_domains: Domains allowed if network is enabled.
        persist_state: Whether to persist agent state across restarts.
        state_dir: Directory for persisted agent state.
    """
    isolation_level: IsolationLevel = IsolationLevel.CONTAINER
    docker_image: str = field(
        default_factory=lambda: os.environ.get(
            "ENTELECHY_AGENT_IMAGE", "entelechy-agent:latest"
        )
    )
    memory_limit: str = "256m"
    cpu_limit: float = 0.5
    workspace_root: str = ""
    idle_timeout: int = 300          # 5 minutes
    max_agents: int = 10
    max_restarts: int = 3
    startup_timeout: int = 30
    message_poll_interval: float = 0.5
    enable_network: bool = False
    allowed_domains: list[str] = field(default_factory=lambda: [
        "pypi.org", "files.pythonhosted.org",
    ])
    persist_state: bool = True
    state_dir: str = ""

    def __post_init__(self) -> None:
        if not self.workspace_root:
            self.workspace_root = str(
                Path(tempfile.gettempdir()) / "entelechy_agents"
            )
        if not self.state_dir:
            from entelechy.config import get_data_paths

            self.state_dir = str(get_data_paths().config_dir / "agent_state")


@dataclass
class AgentResourceUsage:
    """Resource usage metrics for an isolated agent."""
    memory_mb: float = 0.0
    cpu_percent: float = 0.0
    disk_mb: float = 0.0
    network_rx_bytes: int = 0
    network_tx_bytes: int = 0
    uptime_seconds: float = 0.0
    tasks_completed: int = 0


@dataclass
class ContainerAgentInfo:
    """Information about an isolated agent instance."""
    agent_id: str
    name: str
    roles: list[str]
    capabilities: list[str]
    status: AgentStatus = AgentStatus.PENDING
    isolation_level: IsolationLevel = IsolationLevel.CONTAINER
    container_id: str = ""
    pid: int = 0
    workspace_path: str = ""
    created_at: float = field(default_factory=time.time)
    started_at: float = 0.0
    last_activity: float = 0.0
    restart_count: int = 0
    resource_usage: AgentResourceUsage = field(default_factory=AgentResourceUsage)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def uptime(self) -> float:
        if self.started_at > 0 and self.status in (AgentStatus.RUNNING, AgentStatus.IDLE):
            return time.time() - self.started_at
        return 0.0


# ---------------------------------------------------------------------------
# Message bridge for cross-container communication
# ---------------------------------------------------------------------------

class ContainerMessageBridge:
    """Bridges SwarmV2 AgentMessageBus across container boundaries.

    In container/process mode, agents cannot directly access the in-process
    message bus. This bridge uses a shared directory (filesystem-based message
    queue) to relay messages between containers and the host process.

    Protocol:
    - Messages are written as JSON files in a shared directory.
    - Each agent has an inbox directory.
    - The bridge polls inbox directories and relays to the in-process bus.
    - Outgoing messages from the bus are written to target agent inboxes.
    """

    def __init__(self, bridge_dir: str | None = None) -> None:
        self._bridge_dir = bridge_dir or str(
            Path(tempfile.gettempdir()) / "entelechy_bridge"
        )
        self._running = False
        self._poll_task: asyncio.Task | None = None
        self._host_bus: Any = None  # SwarmV2 AgentMessageBus reference
        self._result_waiters: dict[str, asyncio.Future] = {}
        self._pending_results: dict[str, dict] = {}

    @property
    def bridge_dir(self) -> str:
        return self._bridge_dir

    def setup(self) -> None:
        """Create bridge directory structure."""
        Path(self._bridge_dir).mkdir(parents=True, exist_ok=True)
        Path(self._bridge_dir, "outbox").mkdir(exist_ok=True)

    def register_agent_inbox(self, agent_id: str) -> str:
        """Create an inbox directory for an agent. Returns inbox path."""
        inbox = Path(self._bridge_dir) / "inbox" / agent_id
        inbox.mkdir(parents=True, exist_ok=True)
        return str(inbox)

    def remove_agent_inbox(self, agent_id: str) -> None:
        """Remove an agent's inbox directory."""
        import shutil
        inbox = Path(self._bridge_dir) / "inbox" / agent_id
        if inbox.exists():
            shutil.rmtree(inbox, ignore_errors=True)

    async def send_to_agent(self, agent_id: str, message: dict) -> bool:
        """Write a message to an agent's inbox (host -> container)."""
        inbox = Path(self._bridge_dir) / "inbox" / agent_id
        if not inbox.exists():
            logger.warning("No inbox for agent %s", agent_id)
            return False
        msg_file = inbox / f"msg_{uuid.uuid4().hex[:8]}_{int(time.time()*1000)}.json"
        try:
            msg_file.write_text(json.dumps(message, default=str, ensure_ascii=False))
            return True
        except OSError as exc:
            logger.error("Failed to write message to %s: %s", agent_id, exc)
            return False

    def read_agent_outbox(self, agent_id: str) -> list[dict]:
        """Read and consume messages from an agent's outbox (container -> host)."""
        outbox = Path(self._bridge_dir) / "outbox" / agent_id
        if not outbox.exists():
            return []
        messages = []
        for msg_file in sorted(outbox.glob("*.json")):
            try:
                data = json.loads(msg_file.read_text(encoding="utf-8"))
                messages.append(data)
                msg_file.unlink(missing_ok=True)
            except (json.JSONDecodeError, OSError) as exc:
                logger.warning("Failed to read outbox message %s: %s", msg_file, exc)
        return messages

    def link_host_bus(self, bus: Any) -> None:
        """Link to the in-process SwarmV2 AgentMessageBus."""
        self._host_bus = bus

    async def start_polling(self) -> None:
        """Start polling agent outboxes and relaying to host bus."""
        if self._running:
            return
        self._running = True
        self._poll_task = asyncio.create_task(self._poll_loop())
        logger.info("ContainerMessageBridge polling started")

    async def stop_polling(self) -> None:
        """Stop the polling loop."""
        self._running = False
        if self._poll_task and not self._poll_task.done():
            self._poll_task.cancel()
            try:
                await self._poll_task
            except asyncio.CancelledError:
                pass
        logger.info("ContainerMessageBridge polling stopped")

    async def _poll_loop(self) -> None:
        """Internal polling loop."""
        while self._running:
            try:
                outbox_dir = Path(self._bridge_dir) / "outbox"
                if outbox_dir.exists():
                    for agent_dir in outbox_dir.iterdir():
                        if agent_dir.is_dir():
                            msgs = self.read_agent_outbox(agent_dir.name)
                            for msg in msgs:
                                await self._relay_to_bus(msg)
            except Exception as exc:
                logger.debug("Bridge poll error: %s", exc)
            await asyncio.sleep(0.5)

    async def _relay_to_bus(self, message: dict) -> None:
        """Relay a message from container outbox to the in-process bus."""
        correlation_id = str(message.get("metadata", {}).get("correlation_id", ""))
        if correlation_id:
            waiter = self._result_waiters.pop(correlation_id, None)
            if waiter is not None and not waiter.done():
                waiter.set_result(message)
            else:
                self._pending_results[correlation_id] = message
        if not self._host_bus:
            return
        try:
            from entelechy.swarm.swarm_v2 import AgentMessage, MessageType
            agent_msg = AgentMessage(
                sender=message.get("sender", ""),
                recipient=message.get("recipient", ""),
                msg_type=MessageType(message.get("msg_type", "task")),
                content=message.get("content"),
                metadata=message.get("metadata", {}),
            )
            await self._host_bus.send(agent_msg)
        except Exception as exc:
            logger.warning("Failed to relay message to bus: %s", exc)

    async def wait_for_result(self, correlation_id: str, timeout: float = 180.0) -> dict:
        """Wait for one correlated result without racing the bridge poller."""
        pending = self._pending_results.pop(correlation_id, None)
        if pending is not None:
            return pending
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        self._result_waiters[correlation_id] = future
        try:
            return await asyncio.wait_for(future, timeout=timeout)
        finally:
            self._result_waiters.pop(correlation_id, None)

    def cleanup(self) -> None:
        """Clean up bridge directory."""
        import shutil
        bridge_path = Path(self._bridge_dir)
        if bridge_path.exists():
            shutil.rmtree(bridge_path, ignore_errors=True)


# ---------------------------------------------------------------------------
# Container Agent - Single isolated agent instance
# ---------------------------------------------------------------------------

class ContainerAgent:
    """A single agent running in an isolated container or subprocess.

    Manages the lifecycle of one agent: start, stop, restart, health check,
    and message passing via the ContainerMessageBridge.
    """

    def __init__(
        self,
        info: ContainerAgentInfo,
        config: ContainerConfig,
        bridge: ContainerMessageBridge,
    ) -> None:
        self.info = info
        self.config = config
        self.bridge = bridge
        self._process: asyncio.subprocess.Process | None = None
        self._docker_container_id: str = ""
        self._watchdog_task: asyncio.Task | None = None
        self._thread_task: asyncio.Task | None = None

    @property
    def agent_id(self) -> str:
        return self.info.agent_id

    @property
    def status(self) -> AgentStatus:
        return self.info.status

    async def start(self, agent_config: dict | None = None) -> bool:
        """Start the isolated agent.

        Args:
            agent_config: Configuration dict passed to the agent process.

        Returns:
            True if started successfully.
        """
        if self.info.status in (AgentStatus.RUNNING, AgentStatus.IDLE):
            logger.warning("Agent %s already running", self.agent_id)
            return True

        self.info.status = AgentStatus.STARTING

        # Setup workspace
        workspace = Path(self.config.workspace_root) / self.agent_id
        workspace.mkdir(parents=True, exist_ok=True)
        self.info.workspace_path = str(workspace)

        # Register message inbox
        self.bridge.register_agent_inbox(self.agent_id)

        # Create outbox directory for this agent
        outbox = Path(self.bridge.bridge_dir) / "outbox" / self.agent_id
        outbox.mkdir(parents=True, exist_ok=True)

        # Prepare agent bootstrap config
        container_mode = self.config.isolation_level == IsolationLevel.CONTAINER
        bootstrap_config = {
            "agent_id": self.agent_id,
            "agent_name": self.info.name,
            "roles": self.info.roles,
            "capabilities": self.info.capabilities,
            "workspace": "/agent_workspace" if container_mode else str(workspace),
            "bridge_dir": self.bridge.bridge_dir,
            "inbox_path": (
                f"/bridge/inbox/{self.agent_id}" if container_mode
                else str(Path(self.bridge.bridge_dir) / "inbox" / self.agent_id)
            ),
            "outbox_path": f"/bridge/outbox/{self.agent_id}" if container_mode else str(outbox),
            **(agent_config or {}),
        }

        if self.config.isolation_level == IsolationLevel.CONTAINER:
            success = await self._start_container(bootstrap_config)
        elif self.config.isolation_level == IsolationLevel.PROCESS:
            success = await self._start_subprocess(bootstrap_config)
        else:
            success = await self._start_thread(bootstrap_config)

        if success:
            self.info.status = AgentStatus.RUNNING
            self.info.started_at = time.time()
            self.info.last_activity = time.time()
            # Start watchdog
            self._watchdog_task = asyncio.create_task(self._watchdog())
            logger.info(
                "Agent %s started (isolation=%s)",
                self.agent_id, self.config.isolation_level.value,
            )
        else:
            self.info.status = AgentStatus.FAILED
            logger.error("Agent %s failed to start", self.agent_id)

        return success

    async def stop(self, timeout: float = 10.0) -> bool:
        """Stop the isolated agent gracefully.

        Args:
            timeout: Seconds to wait for graceful shutdown before force-killing.

        Returns:
            True if stopped successfully.
        """
        if self.info.status in (AgentStatus.STOPPED, AgentStatus.FAILED, AgentStatus.CRASHED):
            return True

        self.info.status = AgentStatus.STOPPING

        # Cancel watchdog
        if self._watchdog_task and not self._watchdog_task.done():
            self._watchdog_task.cancel()

        if self.config.isolation_level == IsolationLevel.CONTAINER and self._docker_container_id:
            success = await self._stop_container(timeout)
        elif self._process:
            success = await self._stop_subprocess(timeout)
        elif self._thread_task:
            self._thread_task.cancel()
            try:
                await self._thread_task
            except asyncio.CancelledError:
                pass
            self._thread_task = None
            success = True
        else:
            success = True

        # Cleanup inbox
        self.bridge.remove_agent_inbox(self.agent_id)

        self.info.status = AgentStatus.STOPPED
        logger.info("Agent %s stopped", self.agent_id)
        return success

    async def restart(self, agent_config: dict | None = None) -> bool:
        """Restart the agent (stop + start)."""
        await self.stop()
        self.info.restart_count += 1
        if self.info.restart_count > self.config.max_restarts:
            logger.error(
                "Agent %s exceeded max restarts (%d)",
                self.agent_id, self.config.max_restarts,
            )
            self.info.status = AgentStatus.FAILED
            return False
        return await self.start(agent_config)

    async def send_message(self, content: Any, msg_type: str = "task",
                           metadata: dict | None = None) -> bool:
        """Send a message to this agent via the bridge."""
        message = {
            "sender": "host",
            "recipient": self.agent_id,
            "msg_type": msg_type,
            "content": content,
            "metadata": metadata or {},
            "timestamp": time.time(),
        }
        result = await self.bridge.send_to_agent(self.agent_id, message)
        if result:
            self.info.last_activity = time.time()
        return result

    async def health_check(self) -> dict[str, Any]:
        """Check agent health and resource usage."""
        health = {
            "agent_id": self.agent_id,
            "status": self.info.status.value,
            "uptime": self.info.uptime,
            "restart_count": self.info.restart_count,
            "isolation_level": self.config.isolation_level.value,
        }

        # Check if process/container is alive
        if self.config.isolation_level == IsolationLevel.CONTAINER and self._docker_container_id:
            health["container_running"] = await self._check_container_alive()
        elif self._process:
            health["process_alive"] = self._process.returncode is None

        # Collect resource usage
        usage = await self._collect_resource_usage()
        self.info.resource_usage = usage
        health["resources"] = {
            "memory_mb": usage.memory_mb,
            "cpu_percent": usage.cpu_percent,
            "disk_mb": usage.disk_mb,
            "tasks_completed": usage.tasks_completed,
        }

        return health

    # --- Internal methods ---

    async def _start_container(self, bootstrap_config: dict) -> bool:
        """Start agent in a Docker container."""
        # Write bootstrap config to workspace
        config_path = Path(self.info.workspace_path) / "bootstrap.json"
        config_path.write_text(json.dumps(bootstrap_config, indent=2, ensure_ascii=False))

        # Write agent runner script
        runner_path = Path(self.info.workspace_path) / "agent_runner.py"
        runner_path.write_text(self._generate_runner_script())

        docker_args = [
            "docker", "run", "-d",
            "--name", f"entelechy_agent_{self.agent_id}",
            "-v", f"{self.info.workspace_path}:/agent_workspace",
            "-v", f"{self.bridge.bridge_dir}:/bridge:shared",
            "-w", "/agent_workspace",
            "--memory", self.config.memory_limit,
            "--cpus", str(self.config.cpu_limit),
            "--pids-limit", "50",
        ]

        if not self.config.enable_network:
            docker_args.append("--network=none")

        docker_args.extend([
            self.config.docker_image,
            "python3", "agent_runner.py",
        ])

        try:
            proc = await asyncio.create_subprocess_exec(
                *docker_args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=self.config.startup_timeout)

            if proc.returncode == 0:
                self._docker_container_id = stdout.decode().strip()[:12]
                self.info.container_id = self._docker_container_id
                return True
            else:
                logger.error(
                    "Docker start failed for agent %s: %s",
                    self.agent_id, stderr.decode()[:200],
                )
                return False
        except asyncio.TimeoutError:
            logger.error("Docker start timeout for agent %s", self.agent_id)
            return False
        except Exception as exc:
            logger.error("Docker start error for agent %s: %s", self.agent_id, exc)
            return False

    async def _start_subprocess(self, bootstrap_config: dict) -> bool:
        """Start agent in a subprocess with restricted environment."""
        # Write bootstrap config
        config_path = Path(self.info.workspace_path) / "bootstrap.json"
        config_path.write_text(json.dumps(bootstrap_config, indent=2, ensure_ascii=False))

        # Write agent runner script
        runner_path = Path(self.info.workspace_path) / "agent_runner.py"
        runner_path.write_text(self._generate_runner_script())

        # Restricted environment
        restricted_env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": self.info.workspace_path,
            # Import roots contain the package directory, not the package
            # itself.  Keeping this explicit also avoids inheriting the host's
            # broader Python environment.
            "PYTHONPATH": str(Path(__file__).resolve().parents[2]),
        }

        try:
            self._process = await asyncio.create_subprocess_exec(
                "python3", str(runner_path),
                # The long-lived runner communicates through the bridge, not
                # stdio. DEVNULL avoids unread pipe buffers and transport leaks
                # when event loops shut down after stopping an agent.
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                cwd=self.info.workspace_path,
                env=restricted_env,
            )
            # Brief wait to confirm process didn't immediately fail
            await asyncio.sleep(0.5)
            if self._process.returncode is not None:
                logger.error(
                    "Subprocess agent %s exited immediately with code %s",
                    self.agent_id, self._process.returncode,
                )
                return False
            self.info.pid = self._process.pid
            return True
        except Exception as exc:
            logger.error("Subprocess start error for agent %s: %s", self.agent_id, exc)
            return False

    async def _start_thread(self, bootstrap_config: dict) -> bool:
        """Start agent in a thread (development mode, no real isolation)."""
        logger.warning(
            "Agent %s using THREAD isolation - no real isolation provided!",
            self.agent_id,
        )
        self._thread_task = asyncio.create_task(
            self._thread_worker(bootstrap_config),
            name=f"container-agent-thread-{self.agent_id}",
        )
        self.info.isolation_level = IsolationLevel.THREAD
        return True

    async def _thread_worker(self, bootstrap_config: dict) -> None:
        """Consume bridge messages in development mode using a real Agent."""
        inbox = Path(bootstrap_config["inbox_path"])
        outbox = Path(bootstrap_config["outbox_path"])
        while True:
            for msg_file in sorted(inbox.glob("*.json")):
                try:
                    message = json.loads(msg_file.read_text(encoding="utf-8"))
                    result = await self._process_task_message(message)
                    result_file = outbox / f"msg_{uuid.uuid4().hex}.json"
                    result_file.write_text(json.dumps(result, ensure_ascii=False, default=str))
                    self.info.resource_usage.tasks_completed += 1
                    self.info.last_activity = time.time()
                except Exception as exc:
                    logger.exception("Thread agent %s failed a message: %s", self.agent_id, exc)
                finally:
                    msg_file.unlink(missing_ok=True)
            await asyncio.sleep(self.config.message_poll_interval)

    async def _process_task_message(self, message: dict) -> dict:
        """Execute one task through a fresh ReActAgent and return a bridge result."""
        from entelechy.config import AgentConfig
        from entelechy.legacy.compat import ReActAgent

        content = str(message.get("content", ""))
        role_context = ", ".join(self.info.roles) or "general specialist"
        prompt = f"You are isolated agent {self.info.name} ({role_context}).\n\nTask: {content}"
        agent = ReActAgent(AgentConfig.load_default())
        try:
            result = await agent.run_with_tools(prompt) if agent.use_native_tools else await agent.run(prompt)
            return {
                "sender": self.agent_id,
                "recipient": message.get("sender", "host"),
                "msg_type": "result",
                "content": result.answer,
                "metadata": {
                    **message.get("metadata", {}),
                    "ok": True,
                    "iterations": result.iterations,
                    "tool_calls": result.tool_calls,
                },
                "timestamp": time.time(),
            }
        except Exception as exc:
            return {
                "sender": self.agent_id,
                "recipient": message.get("sender", "host"),
                "msg_type": "result",
                "content": "",
                "metadata": {**message.get("metadata", {}), "ok": False},
                "error": f"{type(exc).__name__}: {exc}",
                "timestamp": time.time(),
            }
        finally:
            await agent.close()

    async def _stop_container(self, timeout: float) -> bool:
        """Stop a Docker container."""
        if not self._docker_container_id:
            return True
        try:
            # Try graceful stop first
            proc = await asyncio.create_subprocess_exec(
                "docker", "stop", "-t", str(int(timeout)),
                self._docker_container_id,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout + 5)
            if proc.returncode != 0:
                # Force kill
                kill_proc = await asyncio.create_subprocess_exec(
                    "docker", "kill", self._docker_container_id,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                await kill_proc.wait()
            # Remove container
            rm_proc = await asyncio.create_subprocess_exec(
                "docker", "rm", "-f", self._docker_container_id,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            await rm_proc.wait()
            self._docker_container_id = ""
            return True
        except Exception as exc:
            logger.error("Failed to stop container %s: %s", self.agent_id, exc)
            return False

    async def _stop_subprocess(self, timeout: float) -> bool:
        """Stop a subprocess agent."""
        if not self._process or self._process.returncode is not None:
            return True
        try:
            self._process.terminate()
            try:
                await asyncio.wait_for(self._process.wait(), timeout=timeout)
            except asyncio.TimeoutError:
                self._process.kill()
                await self._process.wait()
            return True
        except Exception as exc:
            logger.error("Failed to stop subprocess %s: %s", self.agent_id, exc)
            return False

    async def _check_container_alive(self) -> bool:
        """Check if the Docker container is still running."""
        try:
            proc = await asyncio.create_subprocess_exec(
                "docker", "inspect", "-f", "{{.State.Running}}",
                self._docker_container_id,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=5)
            return "true" in stdout.decode().lower()
        except Exception:
            return False

    async def _collect_resource_usage(self) -> AgentResourceUsage:
        """Collect resource usage from the container or subprocess."""
        usage = AgentResourceUsage()

        if self.config.isolation_level == IsolationLevel.CONTAINER and self._docker_container_id:
            try:
                proc = await asyncio.create_subprocess_exec(
                    "docker", "stats", "--no-stream", "--format",
                    "{{.MemUsage}}|{{.CPUPerc}}|{{.NetIO}}",
                    self._docker_container_id,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=5)
                if proc.returncode == 0:
                    parts = stdout.decode().strip().split("|")
                    if len(parts) >= 2:
                        # Parse memory (e.g., "25.5MiB / 256MiB")
                        mem_str = parts[0].split("/")[0].strip()
                        if "MiB" in mem_str or "MB" in mem_str:
                            usage.memory_mb = float("".join(c for c in mem_str if c.isdigit() or c == "."))
                        # Parse CPU (e.g., "12.50%")
                        cpu_str = parts[1].strip().rstrip("%")
                        usage.cpu_percent = float(cpu_str) if cpu_str else 0.0
            except Exception:
                pass
        elif self._process and self._process.returncode is None:
            try:
                import resource as res_module
                # Get process resource usage (limited on some platforms)
                usage.memory_mb = 0.0  # Would need psutil for accurate measurement
            except ImportError:
                pass

        usage.uptime_seconds = self.info.uptime
        usage.tasks_completed = self.info.resource_usage.tasks_completed
        return usage

    async def _watchdog(self) -> None:
        """Watchdog loop: monitor agent health and auto-restart on crash."""
        while True:
            await asyncio.sleep(10)  # Check every 10 seconds
            if self.info.status not in (AgentStatus.RUNNING, AgentStatus.IDLE):
                break

            alive = False
            if self.config.isolation_level == IsolationLevel.CONTAINER:
                alive = await self._check_container_alive()
            elif self._process:
                alive = self._process.returncode is None
            else:
                alive = True  # Thread mode

            if not alive:
                logger.warning("Agent %s crashed! Attempting restart...", self.agent_id)
                self.info.status = AgentStatus.CRASHED
                if self.info.restart_count < self.config.max_restarts:
                    await self.restart()
                else:
                    self.info.status = AgentStatus.FAILED
                    break

            # Check idle timeout
            if self.info.status == AgentStatus.IDLE:
                idle_time = time.time() - self.info.last_activity
                if idle_time > self.config.idle_timeout:
                    logger.info(
                        "Agent %s idle for %ds, stopping",
                        self.agent_id, int(idle_time),
                    )
                    await self.stop()
                    break

    def _generate_runner_script(self) -> str:
        """Generate the agent runner script that executes inside the container."""
        return '''"""Auto-generated agent runner script for container isolation."""
import json
import os
import sys
import time
import asyncio
from pathlib import Path

# Load bootstrap configuration
bootstrap_path = Path("/agent_workspace/bootstrap.json")
if not bootstrap_path.exists():
    bootstrap_path = Path("bootstrap.json")

with open(bootstrap_path, "r", encoding="utf-8") as f:
    config = json.load(f)

agent_id = config["agent_id"]
agent_name = config.get("agent_name", agent_id)
workspace = config.get("workspace", ".")
inbox_path = config.get("inbox_path", "")
outbox_path = config.get("outbox_path", "")


async def process_message(message: dict) -> dict:
    """Process an incoming task through the real ReActAgent loop."""
    from entelechy.config import AgentConfig
    from entelechy.legacy.compat import ReActAgent

    content = str(message.get("content", ""))
    roles = ", ".join(config.get("roles", [])) or "general specialist"
    prompt = f"You are isolated agent {agent_name} ({roles}).\\n\\nTask: {content}"
    agent = ReActAgent(AgentConfig.load_default())
    started = time.time()
    try:
        result = await agent.run_with_tools(prompt) if agent.use_native_tools else await agent.run(prompt)
        return {
            "sender": agent_id,
            "recipient": message.get("sender", "host"),
            "msg_type": "result",
            "content": result.answer,
            "metadata": {
                **message.get("metadata", {}),
                "ok": True,
                "iterations": result.iterations,
                "tool_calls": result.tool_calls,
                "processing_time": time.time() - started,
            },
            "timestamp": time.time(),
        }
    except Exception as exc:
        return {
            "sender": agent_id,
            "recipient": message.get("sender", "host"),
            "msg_type": "result",
            "content": "",
            "metadata": {**message.get("metadata", {}), "ok": False},
            "error": f"{type(exc).__name__}: {exc}",
            "timestamp": time.time(),
        }
    finally:
        await agent.close()


async def poll_inbox():
    """Poll the inbox directory for new messages."""
    inbox = Path(inbox_path) if inbox_path else Path("inbox")
    outbox = Path(outbox_path) if outbox_path else Path("outbox")

    print(f"[{agent_name}] Starting agent runner, inbox={inbox}, outbox={outbox}")

    while True:
        try:
            if inbox.exists():
                for msg_file in sorted(inbox.glob("*.json")):
                    try:
                        message = json.loads(msg_file.read_text(encoding="utf-8"))
                        result = await process_message(message)
                        # Write result to outbox
                        if outbox.exists():
                            result_file = outbox / f"msg_{int(time.time()*1000)}.json"
                            result_file.write_text(
                                json.dumps(result, default=str, ensure_ascii=False)
                            )
                        msg_file.unlink(missing_ok=True)
                    except Exception as exc:
                        print(f"[{agent_name}] Error processing message: {exc}")
                        try:
                            msg_file.unlink(missing_ok=True)
                        except OSError:
                            pass
        except Exception as exc:
            print(f"[{agent_name}] Poll error: {exc}")

        await asyncio.sleep(0.5)


if __name__ == "__main__":
    asyncio.run(poll_inbox())
'''


# ---------------------------------------------------------------------------
# Container Agent Pool - Manages multiple isolated agents
# ---------------------------------------------------------------------------

class ContainerAgentPool:
    """Manages a pool of isolated agent instances.

    Provides lifecycle management (create, start, stop, restart),
    resource monitoring, and integration with SwarmV2 message bus.

    Usage:
        config = ContainerConfig(isolation_level=IsolationLevel.PROCESS)
        pool = ContainerAgentPool(config)
        await pool.initialize()

        agent_info = await pool.create_agent(
            name="researcher",
            roles=["research"],
            capabilities=["web_search"],
        )
        await pool.start_agent(agent_info.agent_id)

        # Send a task
        await pool.send_to_agent(agent_info.agent_id, "Search for X")

        # Stop and cleanup
        await pool.shutdown()
    """

    def __init__(
        self,
        config: ContainerConfig | None = None,
        swarm: Any = None,  # Optional SwarmV2 instance
    ) -> None:
        self.config = config or ContainerConfig()
        self._swarm = swarm
        self._agents: dict[str, ContainerAgent] = {}
        self._bridge = ContainerMessageBridge()
        self._initialized = False
        self._docker_available: bool | None = None

    async def initialize(self) -> None:
        """Initialize the pool: check Docker availability, setup bridge."""
        if self._initialized:
            return

        # Check Docker availability if container mode requested
        if self.config.isolation_level == IsolationLevel.CONTAINER:
            self._docker_available = self._check_docker()
            if not self._docker_available:
                logger.warning(
                    "Docker not available, falling back to PROCESS isolation. "
                    "For full container isolation, install Docker."
                )
                self.config.isolation_level = IsolationLevel.PROCESS

        # Setup message bridge
        self._bridge.setup()

        # Link to SwarmV2 if available
        if self._swarm:
            try:
                self._bridge.link_host_bus(self._swarm.message_bus)
            except Exception as exc:
                logger.warning("Failed to link SwarmV2 bus: %s", exc)

        # Start bridge polling
        await self._bridge.start_polling()

        # Ensure workspace root exists
        Path(self.config.workspace_root).mkdir(parents=True, exist_ok=True)

        # Ensure state dir exists
        if self.config.persist_state:
            Path(self.config.state_dir).mkdir(parents=True, exist_ok=True)

        self._initialized = True
        logger.info(
            "ContainerAgentPool initialized (isolation=%s, max_agents=%d)",
            self.config.isolation_level.value, self.config.max_agents,
        )

    async def shutdown(self) -> None:
        """Shutdown all agents and cleanup resources."""
        # Stop all agents
        for agent_id in list(self._agents.keys()):
            try:
                await self.stop_agent(agent_id)
            except Exception as exc:
                logger.warning("Error stopping agent %s during shutdown: %s", agent_id, exc)

        # Stop bridge polling
        await self._bridge.stop_polling()

        # Cleanup bridge directory
        self._bridge.cleanup()

        self._initialized = False
        logger.info("ContainerAgentPool shut down")

    async def create_agent(
        self,
        name: str,
        roles: list[str] | None = None,
        capabilities: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ContainerAgentInfo:
        """Create a new isolated agent (not started yet).

        Args:
            name: Human-readable agent name.
            roles: Agent roles for team matching.
            capabilities: Agent capabilities.
            metadata: Additional metadata.

        Returns:
            ContainerAgentInfo for the created agent.

        Raises:
            ValueError: If max_agents limit reached.
        """
        if len(self._agents) >= self.config.max_agents:
            raise ValueError(
                f"Max agents limit ({self.config.max_agents}) reached. "
                f"Stop an existing agent before creating a new one."
            )

        agent_id = uuid.uuid4().hex[:12]
        info = ContainerAgentInfo(
            agent_id=agent_id,
            name=name,
            roles=roles or [],
            capabilities=capabilities or [],
            isolation_level=self.config.isolation_level,
            metadata=metadata or {},
        )

        agent = ContainerAgent(info, self.config, self._bridge)
        self._agents[agent_id] = agent

        # Register with SwarmV2 if available
        if self._swarm:
            try:
                await self._swarm.register_agent(
                    name=name,
                    roles=roles or [],
                    capabilities=capabilities or [],
                )
            except Exception as exc:
                logger.warning("Failed to register with SwarmV2: %s", exc)

        # Persist state
        if self.config.persist_state:
            self._save_agent_state(info)

        logger.info("Created agent %s (name=%s)", agent_id, name)
        return info

    async def start_agent(self, agent_id: str, agent_config: dict | None = None) -> bool:
        """Start an agent by ID."""
        agent = self._agents.get(agent_id)
        if not agent:
            logger.error("Agent %s not found", agent_id)
            return False
        return await agent.start(agent_config)

    async def stop_agent(self, agent_id: str) -> bool:
        """Stop an agent by ID."""
        agent = self._agents.get(agent_id)
        if not agent:
            logger.error("Agent %s not found", agent_id)
            return False
        return await agent.stop()

    async def restart_agent(self, agent_id: str) -> bool:
        """Restart an agent by ID."""
        agent = self._agents.get(agent_id)
        if not agent:
            logger.error("Agent %s not found", agent_id)
            return False
        return await agent.restart()

    async def remove_agent(self, agent_id: str) -> bool:
        """Remove an agent (must be stopped first)."""
        agent = self._agents.get(agent_id)
        if not agent:
            return False

        if agent.status not in (AgentStatus.STOPPED, AgentStatus.FAILED, AgentStatus.CRASHED):
            await agent.stop()

        # Unregister from SwarmV2
        if self._swarm:
            try:
                await self._swarm.unregister_agent(agent.info.name)
            except Exception:
                pass

        # Cleanup workspace
        if agent.info.workspace_path:
            import shutil
            workspace = Path(agent.info.workspace_path)
            if workspace.exists():
                shutil.rmtree(workspace, ignore_errors=True)

        # Remove state file
        if self.config.persist_state:
            state_file = Path(self.config.state_dir) / f"{agent_id}.json"
            state_file.unlink(missing_ok=True)

        del self._agents[agent_id]
        logger.info("Removed agent %s", agent_id)
        return True

    async def send_to_agent(self, agent_id: str, content: Any,
                            msg_type: str = "task",
                            metadata: dict | None = None) -> bool:
        """Send a message to a specific agent."""
        agent = self._agents.get(agent_id)
        if not agent:
            logger.error("Agent %s not found", agent_id)
            return False
        if agent.status not in (AgentStatus.RUNNING, AgentStatus.IDLE):
            logger.error("Agent %s not running (status=%s)", agent_id, agent.status.value)
            return False
        return await agent.send_message(content, msg_type, metadata)

    async def run_task(
        self,
        agent_id: str,
        content: Any,
        *,
        timeout: float = 180.0,
        metadata: dict | None = None,
    ) -> dict[str, Any]:
        """Send a task and await its correlated result."""
        correlation_id = uuid.uuid4().hex
        task_metadata = {**(metadata or {}), "correlation_id": correlation_id}
        wait_task = asyncio.create_task(
            self._bridge.wait_for_result(correlation_id, timeout=timeout)
        )
        delivered = await self.send_to_agent(
            agent_id, content, msg_type="task", metadata=task_metadata
        )
        if not delivered:
            wait_task.cancel()
            try:
                await wait_task
            except asyncio.CancelledError:
                pass
            return {
                "sender": agent_id,
                "recipient": "host",
                "msg_type": "result",
                "content": "",
                "metadata": task_metadata | {"ok": False},
                "error": "agent is not available",
            }
        try:
            return await wait_task
        except asyncio.TimeoutError:
            return {
                "sender": agent_id,
                "recipient": "host",
                "msg_type": "result",
                "content": "",
                "metadata": task_metadata | {"ok": False},
                "error": f"task timed out after {timeout:.1f}s",
            }

    async def broadcast(self, content: Any, msg_type: str = "broadcast",
                        exclude: list[str] | None = None) -> int:
        """Broadcast a message to all running agents.

        Returns the number of agents the message was delivered to.
        """
        exclude = exclude or []
        delivered = 0
        for agent_id, agent in self._agents.items():
            if agent_id in exclude:
                continue
            if agent.status in (AgentStatus.RUNNING, AgentStatus.IDLE):
                if await agent.send_message(content, msg_type):
                    delivered += 1
        return delivered

    def get_agent(self, agent_id: str) -> ContainerAgent | None:
        """Get an agent by ID."""
        return self._agents.get(agent_id)

    def get_agent_info(self, agent_id: str) -> ContainerAgentInfo | None:
        """Get agent info by ID."""
        agent = self._agents.get(agent_id)
        return agent.info if agent else None

    def list_agents(self, status: AgentStatus | None = None) -> list[ContainerAgentInfo]:
        """List all agents, optionally filtered by status."""
        agents = list(self._agents.values())
        if status:
            agents = [a for a in agents if a.info.status == status]
        return [a.info for a in agents]

    async def health_check_all(self) -> dict[str, dict[str, Any]]:
        """Health check all agents. Returns agent_id -> health dict."""
        results = {}
        for agent_id, agent in self._agents.items():
            try:
                results[agent_id] = await agent.health_check()
            except Exception as exc:
                results[agent_id] = {"status": "error", "error": str(exc)}
        return results

    def get_pool_status(self) -> dict[str, Any]:
        """Get overall pool status."""
        agents = list(self._agents.values())
        status_counts: dict[str, int] = {}
        for agent in agents:
            s = agent.info.status.value
            status_counts[s] = status_counts.get(s, 0) + 1

        return {
            "initialized": self._initialized,
            "isolation_level": self.config.isolation_level.value,
            "docker_available": self._docker_available,
            "total_agents": len(agents),
            "max_agents": self.config.max_agents,
            "status_counts": status_counts,
            "bridge_active": self._bridge._running,
        }

    # --- State persistence ---

    def _save_agent_state(self, info: ContainerAgentInfo) -> None:
        """Save agent state to disk."""
        if not self.config.persist_state:
            return
        state_file = Path(self.config.state_dir) / f"{info.agent_id}.json"
        try:
            data = {
                "agent_id": info.agent_id,
                "name": info.name,
                "roles": info.roles,
                "capabilities": info.capabilities,
                "isolation_level": info.isolation_level.value,
                "restart_count": info.restart_count,
                "metadata": info.metadata,
            }
            state_file.write_text(json.dumps(data, indent=2, ensure_ascii=False))
        except OSError as exc:
            logger.warning("Failed to save state for agent %s: %s", info.agent_id, exc)

    def _load_agent_states(self) -> list[ContainerAgentInfo]:
        """Load persisted agent states from disk."""
        states = []
        state_dir = Path(self.config.state_dir)
        if not state_dir.exists():
            return states
        for state_file in state_dir.glob("*.json"):
            try:
                data = json.loads(state_file.read_text(encoding="utf-8"))
                info = ContainerAgentInfo(
                    agent_id=data["agent_id"],
                    name=data["name"],
                    roles=data.get("roles", []),
                    capabilities=data.get("capabilities", []),
                    isolation_level=IsolationLevel(data.get("isolation_level", "process")),
                    restart_count=data.get("restart_count", 0),
                    metadata=data.get("metadata", {}),
                    status=AgentStatus.STOPPED,
                )
                states.append(info)
            except Exception as exc:
                logger.warning("Failed to load state from %s: %s", state_file, exc)
        return states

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
