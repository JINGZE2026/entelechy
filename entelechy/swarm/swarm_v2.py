"""Swarm V2 - Enhanced multi-agent collaboration.

Extends the basic SwarmOrchestrator with:
- AgentMessageBus: Pub/sub messaging between agents
- SharedWorkspace: Shared state with conflict resolution
- ConsensusProtocol: Voting and agreement protocols
- DynamicTeamFormation: Auto-assemble teams based on task requirements
- InterAgentChannel: Direct agent-to-agent communication
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)


class MessageType(str, Enum):
    """Types of inter-agent messages."""
    TASK = "task"              # Task assignment
    RESULT = "result"          # Task result
    QUERY = "query"            # Information request
    RESPONSE = "response"      # Information response
    BROADCAST = "broadcast"    # Broadcast to all
    COORDINATION = "coordination"  # Coordination signal
    VOTE = "vote"              # Vote in consensus
    HANDOFF = "handoff"        # Hand off work to another agent


@dataclass
class AgentMessage:
    """A message between agents."""
    msg_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    sender: str = ""
    recipient: str = ""  # Empty = broadcast
    msg_type: MessageType = MessageType.TASK
    content: Any = None
    metadata: dict[str, Any] = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)
    reply_to: str = ""  # ID of message this replies to
    priority: int = 0  # Higher = more important


@dataclass
class SharedStateEntry:
    """An entry in the shared workspace."""
    key: str
    value: Any
    owner: str
    version: int = 1
    updated_at: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class Vote:
    """A single vote in a consensus protocol."""
    voter: str
    choice: str
    reason: str = ""
    timestamp: float = field(default_factory=time.time)


@dataclass
class ConsensusResult:
    """Result of a consensus round."""
    topic: str
    votes: list[Vote] = field(default_factory=list)
    consensus_reached: bool = False
    winning_choice: str = ""
    agreement_ratio: float = 0.0
    required_ratio: float = 0.6


@dataclass
class TeamSpec:
    """Specification for a dynamic team."""
    task_description: str
    required_roles: list[str] = field(default_factory=list)
    max_members: int = 5
    priority: int = 0
    constraints: dict[str, Any] = field(default_factory=dict)


@dataclass
class AgentProfile:
    """Profile of an agent for team matching."""
    name: str
    roles: list[str] = field(default_factory=list)
    capabilities: list[str] = field(default_factory=list)
    load: float = 0.0  # 0.0 = idle, 1.0 = fully loaded
    quality_score: float = 0.8  # Historical quality rating


class AgentMessageBus:
    """Pub/sub message bus for inter-agent communication.

    Supports:
    - Direct messages (agent A -> agent B)
    - Broadcast messages (agent A -> all)
    - Topic-based subscriptions
    - Message queuing with priority
    - Async message consumption
    """

    def __init__(self, max_queue_size: int = 1000) -> None:
        self._queues: dict[str, asyncio.Queue[AgentMessage]] = {}
        self._subscriptions: dict[str, set[str]] = {}  # topic -> set of agent names
        self._history: list[AgentMessage] = []
        self._max_history = 10000
        self._max_queue_size = max_queue_size
        self._lock = asyncio.Lock()

    async def register_agent(self, agent_name: str) -> None:
        """Register an agent on the bus."""
        async with self._lock:
            if agent_name not in self._queues:
                self._queues[agent_name] = asyncio.Queue(maxsize=self._max_queue_size)

    async def unregister_agent(self, agent_name: str) -> None:
        """Remove an agent from the bus."""
        async with self._lock:
            self._queues.pop(agent_name, None)
            # Remove from all subscriptions
            for subscribers in self._subscriptions.values():
                subscribers.discard(agent_name)

    async def subscribe(self, agent_name: str, topic: str) -> None:
        """Subscribe an agent to a topic."""
        async with self._lock:
            if topic not in self._subscriptions:
                self._subscriptions[topic] = set()
            self._subscriptions[topic].add(agent_name)

    async def send(self, message: AgentMessage) -> bool:
        """Send a message. Returns True if delivered to at least one recipient."""
        delivered = False
        async with self._lock:
            self._history.append(message)
            if len(self._history) > self._max_history:
                self._history = self._history[-self._max_history:]

        if message.recipient:
            # Direct message
            queue = self._queues.get(message.recipient)
            if queue:
                try:
                    queue.put_nowait(message)
                    delivered = True
                except asyncio.QueueFull:
                    logger.warning("Queue full for '%s', dropping message", message.recipient)
        else:
            # Broadcast to topic subscribers or all
            recipients = set()
            topic = message.metadata.get("topic")
            if topic and topic in self._subscriptions:
                recipients = self._subscriptions[topic] - {message.sender}
            else:
                recipients = set(self._queues.keys()) - {message.sender}

            for name in recipients:
                queue = self._queues.get(name)
                if queue:
                    try:
                        queue.put_nowait(message)
                        delivered = True
                    except asyncio.QueueFull:
                        logger.warning("Queue full for '%s'", name)
        return delivered

    async def receive(self, agent_name: str, timeout: float = 5.0) -> AgentMessage | None:
        """Receive the next message for an agent. Returns None on timeout."""
        queue = self._queues.get(agent_name)
        if not queue:
            return None
        try:
            return await asyncio.wait_for(queue.get(), timeout=timeout)
        except asyncio.TimeoutError:
            return None

    @property
    def registered_agents(self) -> list[str]:
        return list(self._queues.keys())

    @property
    def message_count(self) -> int:
        return len(self._history)

    def get_history(
        self,
        agent: str | None = None,
        msg_type: MessageType | None = None,
        limit: int = 100,
    ) -> list[AgentMessage]:
        """Get message history, optionally filtered."""
        msgs = self._history
        if agent:
            msgs = [m for m in msgs if m.sender == agent or m.recipient == agent]
        if msg_type:
            msgs = [m for m in msgs if m.msg_type == msg_type]
        return msgs[-limit:]


class SharedWorkspace:
    """Shared state store with version control and conflict resolution.

    Agents can read/write shared state entries. Writes create new
    versions. Last-writer-wins by default, with optional merge hooks.
    """

    def __init__(self, persist_path: str | None = None) -> None:
        self._store: dict[str, SharedStateEntry] = {}
        self._persist_path = persist_path
        self._lock = asyncio.Lock()
        self._merge_hooks: dict[str, Callable[[Any, Any], Any]] = {}

    def set_merge_hook(self, key_prefix: str, hook: Callable[[Any, Any], Any]) -> None:
        """Set a custom merge hook for keys matching a prefix.

        The hook receives (old_value, new_value) and returns the merged value.
        """
        self._merge_hooks[key_prefix] = hook

    async def write(self, key: str, value: Any, owner: str, metadata: dict | None = None) -> int:
        """Write a value. Returns the new version number."""
        async with self._lock:
            existing = self._store.get(key)
            if existing:
                # Check for merge hook
                merged = value
                for prefix, hook in self._merge_hooks.items():
                    if key.startswith(prefix):
                        merged = hook(existing.value, value)
                        break
                entry = SharedStateEntry(
                    key=key, value=merged, owner=owner,
                    version=existing.version + 1,
                    metadata=metadata or {},
                )
            else:
                entry = SharedStateEntry(
                    key=key, value=value, owner=owner,
                    metadata=metadata or {},
                )
            self._store[key] = entry
            # Persist
            if self._persist_path:
                await self._persist()
            return entry.version

    async def read(self, key: str) -> Any | None:
        """Read a value by key."""
        async with self._lock:
            entry = self._store.get(key)
            return entry.value if entry else None

    async def read_entry(self, key: str) -> SharedStateEntry | None:
        """Read the full entry including metadata and version."""
        async with self._lock:
            return self._store.get(key)

    async def delete(self, key: str, owner: str) -> bool:
        """Delete a key. Only the owner can delete."""
        async with self._lock:
            entry = self._store.get(key)
            if entry and entry.owner == owner:
                del self._store[key]
                return True
            return False

    async def list_keys(self, prefix: str = "") -> list[str]:
        """List all keys, optionally filtered by prefix."""
        async with self._lock:
            if prefix:
                return [k for k in self._store if k.startswith(prefix)]
            return list(self._store.keys())

    async def snapshot(self) -> dict[str, Any]:
        """Get a snapshot of all shared state."""
        async with self._lock:
            return {k: {"value": e.value, "owner": e.owner, "version": e.version}
                    for k, e in self._store.items()}

    async def _persist(self) -> None:
        """Persist state to disk."""
        if not self._persist_path:
            return
        try:
            data = {k: {"value": e.value, "owner": e.owner, "version": e.version,
                        "updated_at": e.updated_at, "metadata": e.metadata}
                    for k, e in self._store.items()}
            Path(self._persist_path).write_text(json.dumps(data, default=str, indent=2))
        except Exception as e:
            logger.warning("Persist failed: %s", e)

    @property
    def size(self) -> int:
        return len(self._store)


class ConsensusProtocol:
    """Voting-based consensus protocol for multi-agent agreement.

    Supports:
    - Simple majority voting
    - Super-majority (configurable threshold)
    - Weighted voting
    - Time-limited voting rounds
    """

    def __init__(
        self,
        required_ratio: float = 0.6,
        vote_timeout: float = 60.0,
        min_voters: int = 2,
    ) -> None:
        self._required_ratio = required_ratio
        self._vote_timeout = vote_timeout
        self._min_voters = min_voters
        self._active_rounds: dict[str, dict] = {}  # topic -> round data
        self._results: list[ConsensusResult] = []

    async def start_round(
        self,
        topic: str,
        choices: list[str],
        voters: list[str],
        description: str = "",
    ) -> str:
        """Start a consensus voting round. Returns topic ID."""
        round_id = uuid.uuid4().hex[:12]
        self._active_rounds[topic] = {
            "round_id": round_id,
            "choices": choices,
            "voters": voters,
            "description": description,
            "votes": [],
            "started_at": time.time(),
            "weights": {v: 1.0 for v in voters},
        }
        logger.info("Consensus round started: %s (%d voters)", topic, len(voters))
        return round_id

    async def cast_vote(self, topic: str, voter: str, choice: str, reason: str = "") -> bool:
        """Cast a vote in a consensus round."""
        round_data = self._active_rounds.get(topic)
        if not round_data:
            logger.warning("No active round for topic: %s", topic)
            return False
        if voter not in round_data["voters"]:
            logger.warning("'%s' is not a voter for topic '%s'", voter, topic)
            return False
        if choice not in round_data["choices"]:
            logger.warning("Invalid choice '%s' for topic '%s'", choice, topic)
            return False

        vote = Vote(voter=voter, choice=choice, reason=reason)
        round_data["votes"].append(vote)
        return True

    async def check_consensus(self, topic: str) -> ConsensusResult:
        """Check if consensus has been reached for a topic."""
        round_data = self._active_rounds.get(topic)
        if not round_data:
            return ConsensusResult(topic=topic)

        votes = round_data["votes"]
        if not votes:
            return ConsensusResult(topic=topic, required_ratio=self._required_ratio)

        # Count weighted votes per choice
        weights = round_data["weights"]
        choice_weights: dict[str, float] = {}
        total_weight = 0.0
        for vote in votes:
            w = weights.get(vote.voter, 1.0)
            choice_weights[vote.choice] = choice_weights.get(vote.choice, 0.0) + w
            total_weight += w

        # Find winning choice
        winning_choice = max(choice_weights, key=choice_weights.get)
        agreement_ratio = choice_weights[winning_choice] / total_weight if total_weight > 0 else 0

        # Check if all voters have voted
        all_voted = len(votes) >= len(round_data["voters"])
        consensus = agreement_ratio >= self._required_ratio and len(votes) >= self._min_voters

        result = ConsensusResult(
            topic=topic,
            votes=list(votes),
            consensus_reached=consensus,
            winning_choice=winning_choice,
            agreement_ratio=agreement_ratio,
            required_ratio=self._required_ratio,
        )

        # Finalize if consensus reached or all voted
        if consensus or all_voted:
            self._results.append(result)
            self._active_rounds.pop(topic, None)

        return result

    @property
    def active_rounds(self) -> list[str]:
        return list(self._active_rounds.keys())

    @property
    def results(self) -> list[ConsensusResult]:
        return list(self._results)


class DynamicTeamFormation:
    """Automatically assemble agent teams based on task requirements.

    Matches task needs against agent profiles, considering:
    - Role requirements
    - Current agent load
    - Quality scores
    - Constraints (e.g., max team size)
    """

    def __init__(self) -> None:
        self._agents: dict[str, AgentProfile] = {}

    def register_agent(self, profile: AgentProfile) -> None:
        """Register an agent profile."""
        self._agents[profile.name] = profile

    def unregister_agent(self, name: str) -> None:
        """Remove an agent profile."""
        self._agents.pop(name, None)

    def update_load(self, name: str, load: float) -> None:
        """Update an agent's current load."""
        if name in self._agents:
            self._agents[name].load = max(0.0, min(1.0, load))

    def form_team(self, spec: TeamSpec) -> list[AgentProfile]:
        """Form a team for a task specification.

        Returns a list of selected agent profiles, ordered by relevance.
        """
        candidates = list(self._agents.values())
        selected: list[AgentProfile] = []

        # Sort by: role match > quality > low load
        def score(agent: AgentProfile) -> tuple:
            role_matches = len(set(agent.roles) & set(spec.required_roles))
            effective_quality = agent.quality_score * (1.0 - agent.load * 0.5)
            return (-role_matches, -effective_quality, agent.load)

        candidates.sort(key=score)

        # Select agents to cover all required roles
        covered_roles: set[str] = set()
        for agent in candidates:
            if len(selected) >= spec.max_members:
                break
            # Always add if they cover an uncovered role
            new_roles = set(agent.roles) & set(spec.required_roles) - covered_roles
            if new_roles or (len(selected) < 2 and agent.load < 0.8):
                selected.append(agent)
                covered_roles.update(agent.roles)

        # Check if all required roles are covered
        uncovered = set(spec.required_roles) - covered_roles
        if uncovered:
            logger.warning(
                "Team for '%s' has uncovered roles: %s",
                spec.task_description[:50], uncovered,
            )

        return selected

    def suggest_team(self, task_description: str, required_roles: list[str]) -> dict[str, Any]:
        """Suggest a team without forming it. Returns analysis."""
        spec = TeamSpec(
            task_description=task_description,
            required_roles=required_roles,
        )
        team = self.form_team(spec)
        covered = set()
        for a in team:
            covered.update(a.roles)
        return {
            "suggested_members": [a.name for a in team],
            "covered_roles": list(covered),
            "uncovered_roles": list(set(required_roles) - covered),
            "total_load": sum(a.load for a in team) / len(team) if team else 0,
            "avg_quality": sum(a.quality_score for a in team) / len(team) if team else 0,
        }

    @property
    def available_agents(self) -> list[AgentProfile]:
        return list(self._agents.values())

    def get_status(self) -> dict[str, Any]:
        return {
            "registered_agents": len(self._agents),
            "idle_agents": sum(1 for a in self._agents.values() if a.load < 0.3),
            "busy_agents": sum(1 for a in self._agents.values() if a.load >= 0.7),
        }


class SwarmV2:
    """Enhanced multi-agent collaboration system.

    Integrates message bus, shared workspace, consensus, and
    dynamic team formation into a unified swarm controller.
    """

    def __init__(
        self,
        workspace_persist_path: str | None = None,
        consensus_ratio: float = 0.6,
    ) -> None:
        self.message_bus = AgentMessageBus()
        self.workspace = SharedWorkspace(persist_path=workspace_persist_path)
        self.consensus = ConsensusProtocol(required_ratio=consensus_ratio)
        self.team_formation = DynamicTeamFormation()

    async def register_agent(
        self,
        name: str,
        roles: list[str] | None = None,
        capabilities: list[str] | None = None,
    ) -> None:
        """Register an agent in the swarm."""
        await self.message_bus.register_agent(name)
        profile = AgentProfile(
            name=name,
            roles=roles or [],
            capabilities=capabilities or [],
        )
        self.team_formation.register_agent(profile)

    async def unregister_agent(self, name: str) -> None:
        """Remove an agent from the swarm."""
        await self.message_bus.unregister_agent(name)
        self.team_formation.unregister_agent(name)

    def get_status(self) -> dict[str, Any]:
        """Get comprehensive swarm status."""
        return {
            "agents": self.message_bus.registered_agents,
            "messages": self.message_bus.message_count,
            "workspace_size": self.workspace.size,
            "active_consensus": self.consensus.active_rounds,
            "team_status": self.team_formation.get_status(),
        }

    async def close(self) -> None:
        """Cleanup all resources."""
        for agent in self.message_bus.registered_agents:
            await self.message_bus.unregister_agent(agent)
