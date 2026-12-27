"""Tests for container-level multi-agent isolation (P2).

Covers:
- ContainerConfig defaults and validation
- IsolationLevel and AgentStatus enums
- ContainerAgentInfo properties
- ContainerMessageBridge filesystem-based message passing
- ContainerAgent subprocess lifecycle (start/stop/health_check)
- ContainerAgentPool lifecycle management
- ContainerAgentPool agent CRUD operations
- ContainerAgentPool broadcast messaging
- Pool status and health check
- State persistence and recovery
- Integration with SwarmV2
- Watchdog auto-restart
- Resource usage collection
"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from entelechy.core.container_agent import (
    AgentResourceUsage,
    AgentStatus,
    ContainerAgent,
    ContainerAgentInfo,
    ContainerAgentPool,
    ContainerConfig,
    ContainerMessageBridge,
    IsolationLevel,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def tmp_dir():
    """Create a temporary directory for test workspaces."""
    with tempfile.TemporaryDirectory(prefix="test_container_") as d:
        yield d


@pytest.fixture
def container_config(tmp_dir):
    """ContainerConfig using PROCESS isolation (no Docker needed for tests)."""
    return ContainerConfig(
        isolation_level=IsolationLevel.PROCESS,
        workspace_root=str(Path(tmp_dir) / "workspaces"),
        state_dir=str(Path(tmp_dir) / "state"),
        idle_timeout=60,
        max_agents=5,
        max_restarts=2,
        startup_timeout=10,
        persist_state=True,
    )


@pytest.fixture
def thread_config(tmp_dir):
    """ContainerConfig using THREAD isolation (simplest for unit tests)."""
    return ContainerConfig(
        isolation_level=IsolationLevel.THREAD,
        workspace_root=str(Path(tmp_dir) / "workspaces"),
        state_dir=str(Path(tmp_dir) / "state"),
        max_agents=3,
    )


@pytest.fixture
def bridge(tmp_dir):
    """ContainerMessageBridge with temp directory."""
    b = ContainerMessageBridge(bridge_dir=str(Path(tmp_dir) / "bridge"))
    b.setup()
    yield b
    b.cleanup()


@pytest.fixture
async def pool(container_config):
    """Initialized ContainerAgentPool."""
    p = ContainerAgentPool(container_config)
    await p.initialize()
    yield p
    await p.shutdown()


@pytest.fixture
async def thread_pool(thread_config):
    """Initialized ContainerAgentPool with THREAD isolation."""
    p = ContainerAgentPool(thread_config)
    await p.initialize()
    yield p
    await p.shutdown()


# ---------------------------------------------------------------------------
# Enum tests
# ---------------------------------------------------------------------------

class TestEnums:
    def test_isolation_levels(self):
        assert IsolationLevel.CONTAINER.value == "container"
        assert IsolationLevel.PROCESS.value == "process"
        assert IsolationLevel.THREAD.value == "thread"

    def test_agent_statuses(self):
        assert AgentStatus.PENDING.value == "pending"
        assert AgentStatus.RUNNING.value == "running"
        assert AgentStatus.STOPPED.value == "stopped"
        assert AgentStatus.FAILED.value == "failed"
        assert AgentStatus.CRASHED.value == "crashed"
        assert AgentStatus.IDLE.value == "idle"
        assert AgentStatus.STARTING.value == "starting"
        assert AgentStatus.STOPPING.value == "stopping"


# ---------------------------------------------------------------------------
# ContainerConfig tests
# ---------------------------------------------------------------------------

class TestContainerConfig:
    def test_defaults(self):
        config = ContainerConfig()
        assert config.isolation_level == IsolationLevel.CONTAINER
        assert config.memory_limit == "256m"
        assert config.cpu_limit == 0.5
        assert config.idle_timeout == 300
        assert config.max_agents == 10
        assert config.max_restarts == 3
        assert config.enable_network is False
        assert config.persist_state is True

    def test_custom_values(self, tmp_dir):
        config = ContainerConfig(
            isolation_level=IsolationLevel.PROCESS,
            workspace_root=tmp_dir,
            memory_limit="512m",
            max_agents=3,
        )
        assert config.isolation_level == IsolationLevel.PROCESS
        assert config.workspace_root == tmp_dir
        assert config.memory_limit == "512m"
        assert config.max_agents == 3

    def test_auto_paths(self):
        config = ContainerConfig()
        assert config.workspace_root  # Should have a default
        assert config.state_dir  # Should have a default


# ---------------------------------------------------------------------------
# ContainerAgentInfo tests
# ---------------------------------------------------------------------------

class TestContainerAgentInfo:
    def test_basic_info(self):
        info = ContainerAgentInfo(
            agent_id="test123",
            name="test_agent",
            roles=["research"],
            capabilities=["web_search"],
        )
        assert info.agent_id == "test123"
        assert info.name == "test_agent"
        assert info.status == AgentStatus.PENDING
        assert info.restart_count == 0

    def test_uptime_not_started(self):
        info = ContainerAgentInfo(
            agent_id="test123",
            name="test_agent",
            roles=[],
            capabilities=[],
        )
        assert info.uptime == 0.0

    def test_uptime_running(self):
        info = ContainerAgentInfo(
            agent_id="test123",
            name="test_agent",
            roles=[],
            capabilities=[],
            status=AgentStatus.RUNNING,
            started_at=time.time() - 100,
        )
        assert info.uptime >= 99  # Should be close to 100


# ---------------------------------------------------------------------------
# ContainerMessageBridge tests
# ---------------------------------------------------------------------------

class TestContainerMessageBridge:
    def test_setup_creates_dirs(self, tmp_dir):
        bridge = ContainerMessageBridge(bridge_dir=str(Path(tmp_dir) / "bridge"))
        bridge.setup()
        assert Path(bridge.bridge_dir).exists()
        assert Path(bridge.bridge_dir, "outbox").exists()
        bridge.cleanup()

    def test_register_agent_inbox(self, bridge):
        inbox_path = bridge.register_agent_inbox("agent_1")
        assert Path(inbox_path).exists()
        assert Path(inbox_path).is_dir()

    def test_remove_agent_inbox(self, bridge):
        bridge.register_agent_inbox("agent_1")
        bridge.remove_agent_inbox("agent_1")
        assert not Path(bridge.bridge_dir, "inbox", "agent_1").exists()

    @pytest.mark.asyncio
    async def test_send_to_agent(self, bridge):
        bridge.register_agent_inbox("agent_1")
        message = {"type": "task", "content": "hello"}
        result = await bridge.send_to_agent("agent_1", message)
        assert result is True

        # Verify message was written
        inbox = Path(bridge.bridge_dir, "inbox", "agent_1")
        msg_files = list(inbox.glob("*.json"))
        assert len(msg_files) == 1
        data = json.loads(msg_files[0].read_text())
        assert data["content"] == "hello"

    @pytest.mark.asyncio
    async def test_send_to_nonexistent_agent(self, bridge):
        result = await bridge.send_to_agent("nonexistent", {"type": "task"})
        assert result is False

    def test_read_agent_outbox(self, bridge):
        # Create outbox and write a test message
        outbox = Path(bridge.bridge_dir, "outbox", "agent_1")
        outbox.mkdir(parents=True, exist_ok=True)
        msg_file = outbox / "msg_test.json"
        msg_file.write_text(json.dumps({"result": "done"}))

        messages = bridge.read_agent_outbox("agent_1")
        assert len(messages) == 1
        assert messages[0]["result"] == "done"

        # Message should be consumed
        messages2 = bridge.read_agent_outbox("agent_1")
        assert len(messages2) == 0

    def test_read_empty_outbox(self, bridge):
        messages = bridge.read_agent_outbox("nonexistent")
        assert messages == []

    def test_cleanup(self, tmp_dir):
        bridge = ContainerMessageBridge(bridge_dir=str(Path(tmp_dir) / "bridge2"))
        bridge.setup()
        assert Path(bridge.bridge_dir).exists()
        bridge.cleanup()
        assert not Path(bridge.bridge_dir).exists()


# ---------------------------------------------------------------------------
# ContainerAgent tests (THREAD mode - no real subprocess needed)
# ---------------------------------------------------------------------------

class TestContainerAgentThreadMode:
    @pytest.mark.asyncio
    async def test_start_thread_mode(self, thread_config, bridge):
        info = ContainerAgentInfo(
            agent_id="test_thread",
            name="thread_agent",
            roles=["test"],
            capabilities=["test"],
        )
        agent = ContainerAgent(info, thread_config, bridge)
        result = await agent.start()
        assert result is True
        assert info.status == AgentStatus.RUNNING
        assert info.started_at > 0

    @pytest.mark.asyncio
    async def test_stop_thread_mode(self, thread_config, bridge):
        info = ContainerAgentInfo(
            agent_id="test_thread",
            name="thread_agent",
            roles=["test"],
            capabilities=["test"],
        )
        agent = ContainerAgent(info, thread_config, bridge)
        await agent.start()
        result = await agent.stop()
        assert result is True
        assert info.status == AgentStatus.STOPPED

    @pytest.mark.asyncio
    async def test_send_message(self, thread_config, bridge):
        info = ContainerAgentInfo(
            agent_id="test_thread",
            name="thread_agent",
            roles=[],
            capabilities=[],
        )
        agent = ContainerAgent(info, thread_config, bridge)
        await agent.start()

        result = await agent.send_message("test task", msg_type="task")
        assert result is True
        assert info.last_activity > 0

        await agent.stop()

    @pytest.mark.asyncio
    async def test_health_check(self, thread_config, bridge):
        info = ContainerAgentInfo(
            agent_id="test_thread",
            name="thread_agent",
            roles=[],
            capabilities=[],
        )
        agent = ContainerAgent(info, thread_config, bridge)
        await agent.start()

        health = await agent.health_check()
        assert health["agent_id"] == "test_thread"
        assert health["status"] == "running"
        assert "resources" in health

        await agent.stop()

    @pytest.mark.asyncio
    async def test_restart(self, thread_config, bridge):
        info = ContainerAgentInfo(
            agent_id="test_thread",
            name="thread_agent",
            roles=[],
            capabilities=[],
        )
        agent = ContainerAgent(info, thread_config, bridge)
        await agent.start()
        result = await agent.restart()
        assert result is True
        assert info.restart_count == 1

    @pytest.mark.asyncio
    async def test_restart_exceeds_max(self, thread_config, bridge):
        thread_config.max_restarts = 1
        info = ContainerAgentInfo(
            agent_id="test_thread",
            name="thread_agent",
            roles=[],
            capabilities=[],
            restart_count=1,  # Already at max
        )
        agent = ContainerAgent(info, thread_config, bridge)
        await agent.start()
        await agent.stop()
        result = await agent.restart()
        assert result is False
        assert info.status == AgentStatus.FAILED

    @pytest.mark.asyncio
    async def test_double_start(self, thread_config, bridge):
        info = ContainerAgentInfo(
            agent_id="test_thread",
            name="thread_agent",
            roles=[],
            capabilities=[],
        )
        agent = ContainerAgent(info, thread_config, bridge)
        await agent.start()
        result = await agent.start()  # Already running
        assert result is True  # Should return True for already running
        await agent.stop()

    @pytest.mark.asyncio
    async def test_stop_already_stopped(self, thread_config, bridge):
        info = ContainerAgentInfo(
            agent_id="test_thread",
            name="thread_agent",
            roles=[],
            capabilities=[],
            status=AgentStatus.STOPPED,
        )
        agent = ContainerAgent(info, thread_config, bridge)
        result = await agent.stop()
        assert result is True


# ---------------------------------------------------------------------------
# ContainerAgentPool tests
# ---------------------------------------------------------------------------

class TestContainerAgentPool:
    @pytest.mark.asyncio
    async def test_initialize(self, container_config):
        pool = ContainerAgentPool(container_config)
        await pool.initialize()
        assert pool._initialized is True
        status = pool.get_pool_status()
        assert status["initialized"] is True
        assert status["isolation_level"] == "process"
        await pool.shutdown()

    @pytest.mark.asyncio
    async def test_shutdown(self, container_config):
        pool = ContainerAgentPool(container_config)
        await pool.initialize()
        await pool.shutdown()
        assert pool._initialized is False

    @pytest.mark.asyncio
    async def test_create_agent(self, pool):
        info = await pool.create_agent(
            name="test_agent",
            roles=["research"],
            capabilities=["web_search"],
        )
        assert info.agent_id
        assert info.name == "test_agent"
        assert "research" in info.roles
        assert info.status == AgentStatus.PENDING

    @pytest.mark.asyncio
    async def test_create_agent_limit(self, thread_config):
        thread_config.max_agents = 2
        pool = ContainerAgentPool(thread_config)
        await pool.initialize()

        await pool.create_agent("agent_1")
        await pool.create_agent("agent_2")
        with pytest.raises(ValueError, match="Max agents limit"):
            await pool.create_agent("agent_3")

        await pool.shutdown()

    @pytest.mark.asyncio
    async def test_start_agent(self, pool):
        info = await pool.create_agent("test_agent")
        result = await pool.start_agent(info.agent_id)
        assert result is True

        # Verify running
        agent = pool.get_agent(info.agent_id)
        assert agent.status == AgentStatus.RUNNING

    @pytest.mark.asyncio
    async def test_stop_agent(self, pool):
        info = await pool.create_agent("test_agent")
        await pool.start_agent(info.agent_id)
        result = await pool.stop_agent(info.agent_id)
        assert result is True

        agent = pool.get_agent(info.agent_id)
        assert agent.status == AgentStatus.STOPPED

    @pytest.mark.asyncio
    async def test_remove_agent(self, pool):
        info = await pool.create_agent("test_agent")
        await pool.start_agent(info.agent_id)
        result = await pool.remove_agent(info.agent_id)
        assert result is True
        assert pool.get_agent(info.agent_id) is None

    @pytest.mark.asyncio
    async def test_remove_nonexistent_agent(self, pool):
        result = await pool.remove_agent("nonexistent")
        assert result is False

    @pytest.mark.asyncio
    async def test_send_to_agent(self, pool):
        info = await pool.create_agent("test_agent")
        await pool.start_agent(info.agent_id)
        result = await pool.send_to_agent(info.agent_id, "hello task")
        assert result is True

    @pytest.mark.asyncio
    async def test_run_task_returns_correlated_real_result(self, thread_pool, monkeypatch):
        info = await thread_pool.create_agent("worker")
        agent = thread_pool.get_agent(info.agent_id)

        async def fake_process(message):
            return {
                "sender": info.agent_id,
                "recipient": "host",
                "msg_type": "result",
                "content": f"completed: {message['content']}",
                "metadata": {**message["metadata"], "ok": True},
            }

        monkeypatch.setattr(agent, "_process_task_message", fake_process)
        await thread_pool.start_agent(info.agent_id)
        result = await thread_pool.run_task(info.agent_id, "inspect repository", timeout=2)
        assert result["metadata"]["ok"] is True
        assert result["content"] == "completed: inspect repository"
        assert result["metadata"]["correlation_id"]

    @pytest.mark.asyncio
    async def test_run_task_unavailable_agent_fails(self, thread_pool):
        info = await thread_pool.create_agent("worker")
        result = await thread_pool.run_task(info.agent_id, "task", timeout=0.1)
        assert result["metadata"]["ok"] is False
        assert "not available" in result["error"]

    @pytest.mark.asyncio
    async def test_send_to_stopped_agent(self, pool):
        info = await pool.create_agent("test_agent")
        # Not started, should fail
        result = await pool.send_to_agent(info.agent_id, "hello task")
        assert result is False

    @pytest.mark.asyncio
    async def test_broadcast(self, pool):
        info1 = await pool.create_agent("agent_1")
        info2 = await pool.create_agent("agent_2")
        await pool.start_agent(info1.agent_id)
        await pool.start_agent(info2.agent_id)

        delivered = await pool.broadcast("broadcast message")
        assert delivered == 2

    @pytest.mark.asyncio
    async def test_broadcast_with_exclude(self, pool):
        info1 = await pool.create_agent("agent_1")
        info2 = await pool.create_agent("agent_2")
        await pool.start_agent(info1.agent_id)
        await pool.start_agent(info2.agent_id)

        delivered = await pool.broadcast("msg", exclude=[info1.agent_id])
        assert delivered == 1

    @pytest.mark.asyncio
    async def test_list_agents(self, pool):
        await pool.create_agent("agent_1")
        await pool.create_agent("agent_2")

        all_agents = pool.list_agents()
        assert len(all_agents) == 2

        pending_agents = pool.list_agents(status=AgentStatus.PENDING)
        assert len(pending_agents) == 2

    @pytest.mark.asyncio
    async def test_get_agent_info(self, pool):
        info = await pool.create_agent("test_agent")
        retrieved = pool.get_agent_info(info.agent_id)
        assert retrieved is not None
        assert retrieved.name == "test_agent"

    @pytest.mark.asyncio
    async def test_get_nonexistent_agent_info(self, pool):
        result = pool.get_agent_info("nonexistent")
        assert result is None

    @pytest.mark.asyncio
    async def test_pool_status(self, pool):
        await pool.create_agent("agent_1")
        status = pool.get_pool_status()
        assert status["total_agents"] == 1
        assert status["max_agents"] == 5
        assert status["isolation_level"] == "process"

    @pytest.mark.asyncio
    async def test_health_check_all(self, pool):
        info = await pool.create_agent("test_agent")
        await pool.start_agent(info.agent_id)

        results = await pool.health_check_all()
        assert info.agent_id in results
        assert results[info.agent_id]["status"] == "running"


# ---------------------------------------------------------------------------
# State persistence tests
# ---------------------------------------------------------------------------

class TestStatePersistence:
    @pytest.mark.asyncio
    async def test_save_and_load_state(self, container_config, tmp_dir):
        pool = ContainerAgentPool(container_config)
        await pool.initialize()

        info = await pool.create_agent(
            "persisted_agent",
            roles=["research"],
            capabilities=["web_search"],
        )

        # Check state file exists
        state_file = Path(container_config.state_dir) / f"{info.agent_id}.json"
        assert state_file.exists()

        data = json.loads(state_file.read_text())
        assert data["name"] == "persisted_agent"
        assert "research" in data["roles"]

        await pool.shutdown()

    @pytest.mark.asyncio
    async def test_load_agent_states(self, container_config, tmp_dir):
        pool = ContainerAgentPool(container_config)

        # Manually create a state file
        state_dir = Path(container_config.state_dir)
        state_dir.mkdir(parents=True, exist_ok=True)
        state_data = {
            "agent_id": "loaded_123",
            "name": "loaded_agent",
            "roles": ["test"],
            "capabilities": ["test"],
            "isolation_level": "process",
            "restart_count": 0,
            "metadata": {},
        }
        (state_dir / "loaded_123.json").write_text(
            json.dumps(state_data, ensure_ascii=False)
        )

        # Load states
        states = pool._load_agent_states()
        assert len(states) == 1
        assert states[0].name == "loaded_agent"
        assert states[0].status == AgentStatus.STOPPED  # Loaded agents are stopped


# ---------------------------------------------------------------------------
# SwarmV2 integration tests
# ---------------------------------------------------------------------------

class TestSwarmIntegration:
    @pytest.mark.asyncio
    async def test_swarm_registration(self, container_config):
        """Test that creating an agent in the pool registers it with SwarmV2."""
        mock_swarm = MagicMock()
        mock_swarm.register_agent = AsyncMock()
        mock_swarm.unregister_agent = AsyncMock()
        mock_swarm.message_bus = MagicMock()

        pool = ContainerAgentPool(container_config, swarm=mock_swarm)
        await pool.initialize()

        info = await pool.create_agent(
            "swarm_agent",
            roles=["research"],
            capabilities=["web_search"],
        )

        mock_swarm.register_agent.assert_called_once_with(
            name="swarm_agent",
            roles=["research"],
            capabilities=["web_search"],
        )

        await pool.shutdown()

    @pytest.mark.asyncio
    async def test_swarm_unregistration_on_remove(self, container_config):
        mock_swarm = MagicMock()
        mock_swarm.register_agent = AsyncMock()
        mock_swarm.unregister_agent = AsyncMock()
        mock_swarm.message_bus = MagicMock()

        pool = ContainerAgentPool(container_config, swarm=mock_swarm)
        await pool.initialize()

        info = await pool.create_agent("swarm_agent", roles=["test"])
        await pool.remove_agent(info.agent_id)

        mock_swarm.unregister_agent.assert_called_once_with("swarm_agent")

        await pool.shutdown()


# ---------------------------------------------------------------------------
# ContainerConfig Docker fallback test
# ---------------------------------------------------------------------------

class TestDockerFallback:
    @pytest.mark.asyncio
    async def test_fallback_to_process_without_docker(self):
        """When Docker is not available, pool should fallback to PROCESS."""
        config = ContainerConfig(
            isolation_level=IsolationLevel.CONTAINER,
            workspace_root="/tmp/test_no_docker",
            state_dir="/tmp/test_no_docker_state",
        )

        pool = ContainerAgentPool(config)

        # Mock _check_docker to return False
        pool._check_docker = MagicMock(return_value=False)

        await pool.initialize()

        # Should have fallen back to PROCESS
        assert pool.config.isolation_level == IsolationLevel.PROCESS
        assert pool._docker_available is False

        await pool.shutdown()


# ---------------------------------------------------------------------------
# ContainerAgent restart tracking tests
# ---------------------------------------------------------------------------

class TestRestartTracking:
    @pytest.mark.asyncio
    async def test_restart_count_increments(self, thread_config, bridge):
        info = ContainerAgentInfo(
            agent_id="restart_test",
            name="restart_agent",
            roles=[],
            capabilities=[],
        )
        agent = ContainerAgent(info, thread_config, bridge)
        await agent.start()

        assert info.restart_count == 0
        await agent.restart()
        assert info.restart_count == 1
        await agent.restart()
        assert info.restart_count == 2

        await agent.stop()

    @pytest.mark.asyncio
    async def test_max_restart_limit(self, thread_config, bridge):
        thread_config.max_restarts = 1
        info = ContainerAgentInfo(
            agent_id="max_restart",
            name="restart_agent",
            roles=[],
            capabilities=[],
            restart_count=1,  # At max
        )
        agent = ContainerAgent(info, thread_config, bridge)
        await agent.start()
        await agent.stop()

        result = await agent.restart()
        assert result is False
        assert info.status == AgentStatus.FAILED


# ---------------------------------------------------------------------------
# AgentResourceUsage tests
# ---------------------------------------------------------------------------

class TestAgentResourceUsage:
    def test_defaults(self):
        usage = AgentResourceUsage()
        assert usage.memory_mb == 0.0
        assert usage.cpu_percent == 0.0
        assert usage.disk_mb == 0.0
        assert usage.tasks_completed == 0

    def test_custom_values(self):
        usage = AgentResourceUsage(
            memory_mb=128.5,
            cpu_percent=45.2,
            tasks_completed=10,
        )
        assert usage.memory_mb == 128.5
        assert usage.cpu_percent == 45.2
        assert usage.tasks_completed == 10


# ---------------------------------------------------------------------------
# Runner script generation test
# ---------------------------------------------------------------------------

class TestRunnerScript:
    def test_generate_runner_script(self, thread_config, bridge):
        info = ContainerAgentInfo(
            agent_id="script_test",
            name="script_agent",
            roles=[],
            capabilities=[],
        )
        agent = ContainerAgent(info, thread_config, bridge)
        script = agent._generate_runner_script()
        # Script content contains bootstrap loading and message processing
        assert "process_message" in script
        assert "poll_inbox" in script
        assert "bootstrap" in script
        assert "agent_id" in script
        assert len(script) > 100  # Should be a substantial script


# ---------------------------------------------------------------------------
# Bridge polling integration test
# ---------------------------------------------------------------------------

class TestBridgePolling:
    @pytest.mark.asyncio
    async def test_start_stop_polling(self, tmp_dir):
        bridge = ContainerMessageBridge(bridge_dir=str(Path(tmp_dir) / "bridge_poll"))
        bridge.setup()

        await bridge.start_polling()
        assert bridge._running is True

        await bridge.stop_polling()
        assert bridge._running is False

        bridge.cleanup()

    @pytest.mark.asyncio
    async def test_relay_message_to_bus(self, tmp_dir):
        bridge = ContainerMessageBridge(bridge_dir=str(Path(tmp_dir) / "bridge_relay"))
        bridge.setup()

        # Mock host bus
        mock_bus = AsyncMock()
        bridge.link_host_bus(mock_bus)

        # Simulate a message relay
        message = {
            "sender": "agent_1",
            "recipient": "host",
            "msg_type": "result",
            "content": "task done",
            "metadata": {},
        }
        await bridge._relay_to_bus(message)
        mock_bus.send.assert_called_once()

        bridge.cleanup()


# ---------------------------------------------------------------------------
# Container-level isolation skip test (requires Docker)
# ---------------------------------------------------------------------------

class TestContainerIsolation:
    @pytest.mark.asyncio
    async def test_container_mode_requires_docker(self):
        """Container mode should fail gracefully without Docker."""
        config = ContainerConfig(
            isolation_level=IsolationLevel.CONTAINER,
            workspace_root="/tmp/test_container_mode",
            state_dir="/tmp/test_container_mode_state",
        )
        pool = ContainerAgentPool(config)
        pool._check_docker = MagicMock(return_value=False)
        await pool.initialize()

        # Should fallback to process mode
        assert pool.config.isolation_level == IsolationLevel.PROCESS

        await pool.shutdown()

    @pytest.mark.asyncio
    @pytest.mark.skipif(
        os.system("docker info > /dev/null 2>&1") != 0,
        reason="Docker not available"
    )
    async def test_container_start_with_docker(self):
        """Full container mode test (only runs if Docker + agent image exist)."""
        import subprocess

        image = subprocess.run(
            ["docker", "image", "inspect", "entelechy-agent:latest"],
            capture_output=True, text=True, check=False,
        )
        if image.returncode != 0:
            pytest.skip("entelechy-agent:latest image is not built locally")

        config = ContainerConfig(
            isolation_level=IsolationLevel.CONTAINER,
            workspace_root="/tmp/test_docker_agent",
            state_dir="/tmp/test_docker_agent_state",
        )
        pool = ContainerAgentPool(config)
        await pool.initialize()

        if pool.config.isolation_level == IsolationLevel.CONTAINER:
            info = await pool.create_agent("docker_agent", roles=["test"])
            result = await pool.start_agent(info.agent_id)
            assert result is True

            health = await pool.health_check_all()
            assert info.agent_id in health

            await pool.stop_agent(info.agent_id)
        else:
            pytest.skip("Docker not available, fell back to process mode")

        await pool.shutdown()
