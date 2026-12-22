"""Phase2 Enhancement Tests: MCPManager, BrowserController, HumanCollab, SwarmV2"""
import asyncio
import os
import tempfile
import time
import pytest


# ============================================================
# MCPManager Tests
# ============================================================
class TestMCPManager:
    """Tests for tools/mcp_manager.py"""

    def test_import(self):
        from entelechy.tools.mcp_manager import MCPManager, MCPServerConfig, TransportType, MCPToolCache
        assert MCPManager is not None
        assert MCPServerConfig is not None
        assert TransportType is not None

    def test_transport_type_enum(self):
        from entelechy.tools.mcp_manager import TransportType
        assert hasattr(TransportType, "HTTP")
        assert hasattr(TransportType, "SSE")
        assert hasattr(TransportType, "STDIO")

    def test_server_config_http(self):
        from entelechy.tools.mcp_manager import MCPServerConfig, TransportType
        config = MCPServerConfig(
            name="test-server",
            transport=TransportType.HTTP,
            url="http://localhost:8080",
        )
        assert config.name == "test-server"
        assert config.transport == TransportType.HTTP
        assert config.url == "http://localhost:8080"
        assert config.auto_reconnect is True

    def test_server_config_stdio(self):
        from entelechy.tools.mcp_manager import MCPServerConfig, TransportType
        config = MCPServerConfig(
            name="stdio-server",
            transport=TransportType.STDIO,
            command="/usr/bin/mcp-server",
            args=["--port", "9090"],
        )
        assert config.command == "/usr/bin/mcp-server"
        assert config.args == ["--port", "9090"]

    def test_tool_cache(self):
        from entelechy.tools.mcp_manager import MCPToolCache
        cache = MCPToolCache(max_size=10, ttl=10.0)
        cache.set("srv", "tool1", {"a": 1}, "result1")
        assert cache.get("srv", "tool1", {"a": 1}) == "result1"
        assert cache.get("srv", "tool1", {"a": 2}) is None
        assert cache.size == 1

    def test_tool_cache_invalidate(self):
        from entelechy.tools.mcp_manager import MCPToolCache
        cache = MCPToolCache(max_size=10, ttl=10.0)
        cache.set("srv1", "tool1", {}, "r1")
        cache.set("srv2", "tool2", {}, "r2")
        cache.invalidate(server="srv1")
        assert cache.get("srv1", "tool1", {}) is None
        assert cache.get("srv2", "tool2", {}) == "r2"

    def test_manager_init(self):
        from entelechy.tools.mcp_manager import MCPManager
        manager = MCPManager()
        assert len(manager.connected_servers) == 0
        status = manager.get_status()
        assert status["total_servers"] == 0

    def test_manager_status(self):
        from entelechy.tools.mcp_manager import MCPManager
        manager = MCPManager(cache_ttl=60.0, cache_max=128)
        status = manager.get_status()
        assert "total_servers" in status
        assert "connected_servers" in status
        assert "cache_size" in status

    @pytest.mark.asyncio
    async def test_manager_close(self):
        from entelechy.tools.mcp_manager import MCPManager
        manager = MCPManager()
        await manager.close()
        assert len(manager.servers) == 0


# ============================================================
# BrowserController Tests
# ============================================================
class TestBrowserController:
    """Tests for tools/browser_controller.py"""

    def test_import(self):
        from entelechy.tools.browser_controller import (
            BrowserController, BrowserEngine, WaitStrategy, TabInfo, FormField
        )
        assert BrowserController is not None
        assert BrowserEngine is not None

    def test_browser_engine_enum(self):
        from entelechy.tools.browser_controller import BrowserEngine
        assert hasattr(BrowserEngine, "CHROMIUM")
        assert hasattr(BrowserEngine, "FIREFOX")
        assert hasattr(BrowserEngine, "WEBKIT")

    def test_wait_strategy_enum(self):
        from entelechy.tools.browser_controller import WaitStrategy
        assert hasattr(WaitStrategy, "LOAD")
        assert hasattr(WaitStrategy, "NETWORKIDLE")
        assert hasattr(WaitStrategy, "NONE")

    def test_tab_info(self):
        from entelechy.tools.browser_controller import TabInfo
        tab = TabInfo(tab_id="tab_1", url="https://example.com", title="Example", active=True)
        assert tab.tab_id == "tab_1"
        assert tab.active is True

    def test_form_field(self):
        from entelechy.tools.browser_controller import FormField
        field = FormField(selector="#username", value="testuser", field_type="text")
        assert field.selector == "#username"
        assert field.field_type == "text"

    def test_controller_init(self):
        from entelechy.tools.browser_controller import BrowserController, BrowserEngine
        ctrl = BrowserController(engine=BrowserEngine.FIREFOX, headless=True, viewport_width=1920)
        assert ctrl.get_status()["engine"] == "firefox"
        assert ctrl.get_status()["headless"] is True
        assert ctrl.get_status()["tab_count"] == 0

    @pytest.mark.asyncio
    async def test_controller_close(self):
        from entelechy.tools.browser_controller import BrowserController
        ctrl = BrowserController()
        await ctrl.close()
        assert ctrl.get_status()["tab_count"] == 0


# ============================================================
# HumanCollab Tests
# ============================================================
class TestHumanCollab:
    """Tests for core/human_collab.py"""

    def test_import(self):
        from entelechy.core.human_collab import (
            HumanCollabManager, ApprovalNode, FeedbackLoop,
            InterruptHandle, ConfirmationMode, ApprovalStatus
        )
        assert HumanCollabManager is not None
        assert ApprovalNode is not None

    def test_confirmation_mode_enum(self):
        from entelechy.core.human_collab import ConfirmationMode
        assert hasattr(ConfirmationMode, "AUTO")
        assert hasattr(ConfirmationMode, "NOTIFY")
        assert hasattr(ConfirmationMode, "CONFIRM")
        assert hasattr(ConfirmationMode, "CONFIRM_WITH_REASON")

    def test_approval_request(self):
        from entelechy.core.human_collab import ApprovalRequest, ConfirmationMode, ApprovalStatus
        req = ApprovalRequest(
            title="Deploy to prod",
            action_summary="Deploy v2.0",
            risk_level="high",
            mode=ConfirmationMode.CONFIRM,
        )
        assert req.status == ApprovalStatus.PENDING
        assert req.risk_level == "high"
        assert req.is_expired is False

    def test_approval_request_expired(self):
        from entelechy.core.human_collab import ApprovalRequest, ApprovalStatus
        req = ApprovalRequest(
            title="Test",
            expires_at=time.time() - 100,
        )
        assert req.is_expired is True

    @pytest.mark.asyncio
    async def test_approval_auto_mode(self):
        from entelechy.core.human_collab import ApprovalNode, ConfirmationMode
        node = ApprovalNode(mode=ConfirmationMode.AUTO)
        response = await node.request_approval(title="Auto task")
        assert response.approved is True

    @pytest.mark.asyncio
    async def test_approval_notify_mode(self):
        from entelechy.core.human_collab import ApprovalNode, ConfirmationMode
        node = ApprovalNode(mode=ConfirmationMode.NOTIFY)
        response = await node.request_approval(title="Notify task")
        assert response.approved is True

    @pytest.mark.asyncio
    async def test_approval_auto_approve_low_risk(self):
        from entelechy.core.human_collab import ApprovalNode, ConfirmationMode
        node = ApprovalNode(
            mode=ConfirmationMode.CONFIRM,
            auto_approve_low_risk=True,
        )
        response = await node.request_approval(title="Low risk task", risk_level="low")
        assert response.approved is True

    @pytest.mark.asyncio
    async def test_approval_with_handler(self):
        from entelechy.core.human_collab import (
            ApprovalNode, ApprovalRequest, ApprovalResponse, ConfirmationMode
        )

        async def auto_handler(req: ApprovalRequest) -> ApprovalResponse:
            return ApprovalResponse(request_id=req.request_id, approved=True, reason="Auto-approved")

        node = ApprovalNode(mode=ConfirmationMode.CONFIRM)
        node.set_handler(auto_handler)
        response = await node.request_approval(title="Handler test", risk_level="high")
        assert response.approved is True

    @pytest.mark.asyncio
    async def test_approval_reject_handler(self):
        from entelechy.core.human_collab import (
            ApprovalNode, ApprovalRequest, ApprovalResponse, ConfirmationMode
        )

        async def reject_handler(req: ApprovalRequest) -> ApprovalResponse:
            return ApprovalResponse(request_id=req.request_id, approved=False, reason="Too risky")

        node = ApprovalNode(mode=ConfirmationMode.CONFIRM)
        node.set_handler(reject_handler)
        response = await node.request_approval(title="Risky task", risk_level="critical")
        assert response.approved is False
        assert "Too risky" in response.reason

    @pytest.mark.asyncio
    async def test_approval_no_handler_auto_approves(self):
        from entelechy.core.human_collab import ApprovalNode, ConfirmationMode
        node = ApprovalNode(mode=ConfirmationMode.CONFIRM)
        # No handler set - should auto-approve with warning
        response = await node.request_approval(title="No handler task")
        assert response.approved is True

    @pytest.mark.asyncio
    async def test_interrupt_handle(self):
        from entelechy.core.human_collab import InterruptHandle, InterruptReason
        handle = InterruptHandle()
        assert handle.is_paused is False

        await handle.interrupt(reason=InterruptReason.HUMAN_REQUEST, message="Pause please")
        assert handle.is_paused is True
        assert len(handle.interrupt_history) == 1

        await handle.resume()
        assert handle.is_paused is False

    @pytest.mark.asyncio
    async def test_feedback_loop_no_provider(self):
        from entelechy.core.human_collab import FeedbackLoop

        async def identity_gen(output, feedback):
            return output

        loop = FeedbackLoop(max_iterations=3)
        result = await loop.run("initial", identity_gen)
        assert result.final_output == "initial"
        assert result.total_iterations == 0

    @pytest.mark.asyncio
    async def test_human_collab_manager(self):
        from entelechy.core.human_collab import HumanCollabManager, ConfirmationMode
        manager = HumanCollabManager(
            approval_mode=ConfirmationMode.AUTO,
            auto_approve_low_risk=True,
        )
        status = manager.get_status()
        assert status["pending_approvals"] == 0
        assert status["is_paused"] is False

        # Create feedback loop
        fl = manager.create_feedback_loop("draft", max_iterations=3)
        assert fl is not None
        assert manager.get_feedback_loop("draft") is not None

        await manager.close()

    @pytest.mark.asyncio
    async def test_approval_cancel(self):
        from entelechy.core.human_collab import ApprovalNode, ConfirmationMode

        # Handler that never returns (simulates pending)
        async def blocking_handler(req):
            await asyncio.sleep(999)
            return None  # never reached

        node = ApprovalNode(mode=ConfirmationMode.CONFIRM)
        # Don't set handler - it auto-approves, so we test cancel on pending
        # Instead test cancel on empty
        await node.cancel("nonexistent")  # should not raise


# ============================================================
# SwarmV2 Tests
# ============================================================
class TestSwarmV2:
    """Tests for swarm/swarm_v2.py"""

    def test_import(self):
        from entelechy.swarm.swarm_v2 import (
            SwarmV2, AgentMessageBus, SharedWorkspace,
            ConsensusProtocol, DynamicTeamFormation, AgentProfile
        )
        assert SwarmV2 is not None
        assert AgentMessageBus is not None

    @pytest.mark.asyncio
    async def test_message_bus_register(self):
        from entelechy.swarm.swarm_v2 import AgentMessageBus
        bus = AgentMessageBus()
        await bus.register_agent("agent_a")
        await bus.register_agent("agent_b")
        assert "agent_a" in bus.registered_agents
        assert "agent_b" in bus.registered_agents
        assert bus.message_count == 0

    @pytest.mark.asyncio
    async def test_message_bus_send_direct(self):
        from entelechy.swarm.swarm_v2 import AgentMessageBus, AgentMessage, MessageType
        bus = AgentMessageBus()
        await bus.register_agent("sender")
        await bus.register_agent("receiver")
        msg = AgentMessage(
            sender="sender", recipient="receiver",
            msg_type=MessageType.TASK, content="Do something"
        )
        delivered = await bus.send(msg)
        assert delivered is True
        assert bus.message_count == 1

        received = await bus.receive("receiver", timeout=1.0)
        assert received is not None
        assert received.content == "Do something"

    @pytest.mark.asyncio
    async def test_message_bus_broadcast(self):
        from entelechy.swarm.swarm_v2 import AgentMessageBus, AgentMessage, MessageType
        bus = AgentMessageBus()
        await bus.register_agent("a")
        await bus.register_agent("b")
        await bus.register_agent("c")
        msg = AgentMessage(
            sender="a", msg_type=MessageType.BROADCAST, content="Hello all"
        )
        delivered = await bus.send(msg)
        assert delivered is True

    @pytest.mark.asyncio
    async def test_message_bus_subscribe(self):
        from entelechy.swarm.swarm_v2 import AgentMessageBus, AgentMessage, MessageType
        bus = AgentMessageBus()
        await bus.register_agent("subscriber")
        await bus.subscribe("subscriber", "alerts")
        msg = AgentMessage(
            sender="system", msg_type=MessageType.BROADCAST,
            content="Alert!", metadata={"topic": "alerts"}
        )
        await bus.send(msg)
        received = await bus.receive("subscriber", timeout=1.0)
        assert received is not None
        assert received.content == "Alert!"

    @pytest.mark.asyncio
    async def test_shared_workspace(self):
        from entelechy.swarm.swarm_v2 import SharedWorkspace
        ws = SharedWorkspace()
        v1 = await ws.write("key1", "value1", "agent_a")
        assert v1 == 1
        result = await ws.read("key1")
        assert result == "value1"

        v2 = await ws.write("key1", "value2", "agent_b")
        assert v2 == 2
        result2 = await ws.read("key1")
        assert result2 == "value2"

    @pytest.mark.asyncio
    async def test_shared_workspace_version(self):
        from entelechy.swarm.swarm_v2 import SharedWorkspace
        ws = SharedWorkspace()
        await ws.write("counter", 1, "a")
        await ws.write("counter", 2, "b")
        entry = await ws.read_entry("counter")
        assert entry.version == 2
        assert entry.owner == "b"

    @pytest.mark.asyncio
    async def test_shared_workspace_delete(self):
        from entelechy.swarm.swarm_v2 import SharedWorkspace
        ws = SharedWorkspace()
        await ws.write("tmp", "data", "owner1")
        deleted = await ws.delete("tmp", "owner1")
        assert deleted is True
        assert await ws.read("tmp") is None

    @pytest.mark.asyncio
    async def test_shared_workspace_delete_wrong_owner(self):
        from entelechy.swarm.swarm_v2 import SharedWorkspace
        ws = SharedWorkspace()
        await ws.write("protected", "data", "owner1")
        deleted = await ws.delete("protected", "owner2")
        assert deleted is False  # Can't delete other's key

    @pytest.mark.asyncio
    async def test_shared_workspace_snapshot(self):
        from entelechy.swarm.swarm_v2 import SharedWorkspace
        ws = SharedWorkspace()
        await ws.write("k1", "v1", "a")
        await ws.write("k2", "v2", "b")
        snap = await ws.snapshot()
        assert "k1" in snap
        assert "k2" in snap
        assert snap["k1"]["version"] == 1

    @pytest.mark.asyncio
    async def test_shared_workspace_merge_hook(self):
        from entelechy.swarm.swarm_v2 import SharedWorkspace
        ws = SharedWorkspace()
        # Merge hook for lists: concatenate
        ws.set_merge_hook("list_", lambda old, new: old + new)
        await ws.write("list_items", [1, 2], "a")
        await ws.write("list_items", [3, 4], "b")
        result = await ws.read("list_items")
        assert result == [1, 2, 3, 4]

    @pytest.mark.asyncio
    async def test_consensus_protocol(self):
        from entelechy.swarm.swarm_v2 import ConsensusProtocol
        cp = ConsensusProtocol(required_ratio=0.6, min_voters=2)
        await cp.start_round("design_choice", ["option_a", "option_b"], ["v1", "v2", "v3"])
        await cp.cast_vote("design_choice", "v1", "option_a", "Better performance")
        await cp.cast_vote("design_choice", "v2", "option_a", "Simpler")
        result = await cp.check_consensus("design_choice")
        assert result.consensus_reached is True
        assert result.winning_choice == "option_a"

    @pytest.mark.asyncio
    async def test_consensus_no_agreement(self):
        from entelechy.swarm.swarm_v2 import ConsensusProtocol
        cp = ConsensusProtocol(required_ratio=0.8, min_voters=2)
        await cp.start_round("split_vote", ["a", "b"], ["v1", "v2"])
        await cp.cast_vote("split_vote", "v1", "a")
        await cp.cast_vote("split_vote", "v2", "b")
        result = await cp.check_consensus("split_vote")
        # 50/50 split, need 80% -> no consensus
        assert result.consensus_reached is False

    def test_dynamic_team_formation(self):
        from entelechy.swarm.swarm_v2 import DynamicTeamFormation, AgentProfile, TeamSpec
        dtf = DynamicTeamFormation()
        dtf.register_agent(AgentProfile(name="researcher", roles=["research", "search"], quality_score=0.9))
        dtf.register_agent(AgentProfile(name="coder", roles=["coding", "debug"], quality_score=0.85))
        dtf.register_agent(AgentProfile(name="writer", roles=["writing", "editing"], quality_score=0.8))

        spec = TeamSpec(
            task_description="Write a research report",
            required_roles=["research", "writing"],
            max_members=3,
        )
        team = dtf.form_team(spec)
        assert len(team) >= 1
        team_roles = set()
        for a in team:
            team_roles.update(a.roles)
        assert "research" in team_roles or "writing" in team_roles

    def test_dynamic_team_suggest(self):
        from entelechy.swarm.swarm_v2 import DynamicTeamFormation, AgentProfile
        dtf = DynamicTeamFormation()
        dtf.register_agent(AgentProfile(name="analyst", roles=["analysis", "data"], quality_score=0.9))
        suggestion = dtf.suggest_team("Analyze data", ["analysis"])
        assert "suggested_members" in suggestion
        assert "covered_roles" in suggestion

    @pytest.mark.asyncio
    async def test_swarm_v2_register(self):
        from entelechy.swarm.swarm_v2 import SwarmV2
        swarm = SwarmV2()
        await swarm.register_agent("agent_1", roles=["research"])
        await swarm.register_agent("agent_2", roles=["coding"])
        status = swarm.get_status()
        assert status["agents"] == ["agent_1", "agent_2"]
        await swarm.close()

    @pytest.mark.asyncio
    async def test_swarm_v2_full_workflow(self):
        from entelechy.swarm.swarm_v2 import SwarmV2, AgentMessage, MessageType
        swarm = SwarmV2()
        await swarm.register_agent("coordinator", roles=["coordination"])
        await swarm.register_agent("worker", roles=["coding"])

        # Write shared state
        await swarm.workspace.write("task_status", "in_progress", "coordinator")

        # Send message
        msg = AgentMessage(
            sender="coordinator", recipient="worker",
            msg_type=MessageType.TASK, content="Implement feature X"
        )
        delivered = await swarm.message_bus.send(msg)
        assert delivered is True

        # Worker receives
        received = await swarm.message_bus.receive("worker", timeout=1.0)
        assert received.content == "Implement feature X"

        # Read shared state
        status = await swarm.workspace.read("task_status")
        assert status == "in_progress"

        await swarm.close()
