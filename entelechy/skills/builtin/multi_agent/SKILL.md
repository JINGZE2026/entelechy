# Multi-Agent Skill

## Level 1 -- Trigger Conditions

Use this skill when the user's request involves:
- Multiple agents collaborating on a task (多Agent协作, multi-agent, 团队协作)
- Delegating subtasks to specialized agents (委派, delegate, 分工)
- Reaching consensus among agents (共识, consensus, 投票)
- Sharing workspace between agents (共享工作区, shared workspace)
- Forming dynamic teams based on task (动态组队, form team, 角色匹配)
- Broadcasting messages to all agents (广播消息, broadcast, 通知所有Agent)
- Coordinating complex multi-step multi-agent workflows (协调, coordinate)
- Container-level agent isolation (容器隔离, container, 隔离, sandbox)
- Process-isolated agent execution (进程隔离, subprocess agent)
- Agent pool management (Agent池, pool, 资源管理)

**Keywords (Chinese):** 多Agent, 协作, 共识, 委派, 团队, 共享, 广播, 协调, 投票, 分工, 容器隔离, 进程隔离, Agent池
**Keywords (English):** multi-agent, collaborate, consensus, delegate, team, shared, broadcast, coordinate, vote, swarm, container, isolation, pool

## Level 2 -- Execution Steps

### Step 1: Check Isolation Mode
1. Determine if agents need isolation (container/process/thread)
2. For production: use `ContainerAgentPool` with `IsolationLevel.CONTAINER`
3. For development: use `IsolationLevel.PROCESS` (subprocess) or `THREAD`
4. If isolation not needed, fall back to in-process `SwarmV2`

```python
from entelechy.core.container_agent import ContainerConfig, IsolationLevel, ContainerAgentPool

config = ContainerConfig(isolation_level=IsolationLevel.PROCESS)
pool = ContainerAgentPool(config, swarm=swarm)
await pool.initialize()
```

### Step 2: Create and Start Agents
```python
# Create agents with roles and capabilities
info1 = await pool.create_agent("researcher", roles=["research"], capabilities=["web_search", "data_analysis"])
info2 = await pool.create_agent("writer", roles=["writing"], capabilities=["text_gen"])
info3 = await pool.create_agent("reviewer", roles=["review"], capabilities=["fact_check"])

# Start each agent
await pool.start_agent(info1.agent_id)
await pool.start_agent(info2.agent_id)
await pool.start_agent(info3.agent_id)
```

### Step 3: Send Tasks to Agents
```python
# Direct message to specific agent
await pool.send_to_agent(info1.agent_id, "Research topic X", msg_type="task")

# Broadcast to all running agents
delivered = await pool.broadcast("Status check", msg_type="broadcast")
```

### Step 4: Monitor Agent Health
```python
# Health check all agents
health = await pool.health_check_all()

# Pool status overview
status = pool.get_pool_status()
# status = {total_agents, status_counts, isolation_level, docker_available, ...}

# Individual agent health
agent = pool.get_agent(info1.agent_id)
health = await agent.health_check()
```

### Step 5: Dynamic Team Formation (via SwarmV2)
```python
# If using SwarmV2 alongside ContainerAgentPool
spec = TeamSpec(task_description="research paper", required_roles=["researcher", "writer"], max_members=3)
team = swarm.team_formation.form_team(spec)
```

### Step 6: Consensus (via SwarmV2)
```python
swarm.consensus.start_round(topic="approach", choices=["A", "B"], voters=["researcher", "writer"])
swarm.consensus.cast_vote(topic="approach", voter="researcher", choice="A", reason="faster")
result = swarm.consensus.check_consensus(topic="approach")
```

### Step 7: Cleanup
```python
# Stop specific agent
await pool.stop_agent(info1.agent_id)

# Remove agent from pool
await pool.remove_agent(info1.agent_id)

# Shutdown entire pool
await pool.shutdown()
```

## Level 3 -- Examples & Edge Cases

### Example 1: Container-Isolated Research Team
**User:** "三个隔离Agent分工写报告，每个跑在独立容器里"
**Execution:**
1. Create ContainerAgentPool with CONTAINER isolation
2. Create researcher, writer, reviewer agents
3. Start each in separate Docker containers
4. Send tasks via message bridge (filesystem-based IPC)
5. Collect results from outbox
6. Stop and cleanup

### Example 2: Process-Isolated Development Team
**User:** "开发模式跑多Agent，不需要Docker"
**Execution:**
1. Use PROCESS isolation (subprocess per agent)
2. Each agent has its own workspace and restricted env
3. Messages via filesystem bridge
4. Lower overhead than Docker, but less isolation

### Example 3: Mixed Isolation
**User:** "关键Agent用容器隔离，其他用进程隔离"
**Execution:**
1. Create one pool with CONTAINER level for critical agents
2. Create another pool with PROCESS level for non-critical agents
3. Both share the same SwarmV2 message bus
4. Use ContainerMessageBridge for cross-boundary communication

### Edge Case 1: Docker Not Available
**Handling:** Auto-fallback to PROCESS isolation with warning. All APIs remain the same.

### Edge Case 2: Agent Crashes
**Handling:** Watchdog detects crash within 10s, auto-restarts up to max_restarts times. If exceeded, marks agent as FAILED.

### Edge Case 3: Max Agents Reached
**Handling:** Raises ValueError with message. User must stop/remove existing agents or increase max_agents config.

### Edge Case 4: Idle Timeout
**Handling:** Agents idle for longer than idle_timeout (default 5min) are auto-stopped by watchdog to conserve resources.

### Edge Case 5: State Recovery After Restart
**Handling:** If persist_state=True, agent metadata is saved to state_dir. On pool restart, _load_agent_states() returns previously known agents (in STOPPED status, ready to be restarted).

## Tools Used
- `ContainerAgentPool.create_agent/start_agent/stop_agent/remove_agent()` - Agent lifecycle
- `ContainerAgentPool.send_to_agent/broadcast()` - Task distribution
- `ContainerAgentPool.health_check_all/get_pool_status()` - Monitoring
- `ContainerMessageBridge.send_to_agent/read_agent_outbox()` - Cross-container IPC
- `SwarmV2.register_agent/message_bus/workspace/consensus/team_formation` - In-process collaboration
- `ContainerConfig` - Isolation configuration

## Isolation Levels Comparison

| Feature | CONTAINER | PROCESS | THREAD |
|---------|-----------|---------|--------|
| Filesystem isolation | Full | Partial (workspace only) | None |
| Memory isolation | Full | OS-level | None |
| Network isolation | Yes (deny/whitelist) | Partial | None |
| Resource limits | Docker cgroups | OS limits | None |
| Startup time | ~2s | ~0.5s | ~0ms |
| Overhead | High | Medium | None |
| Security | Strong | Moderate | None |
| Requires Docker | Yes | No | No |
