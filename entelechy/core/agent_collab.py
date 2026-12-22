"""P3-D2: Agent-to-Agent collaboration protocol.

Provides a standardized protocol for Entelechy agents to communicate,
discover capabilities, delegate tasks, and aggregate results with
other agents—both within the same Entelechy instance and across
external agent systems.

Design:
- A2AMessage: Standardized inter-agent message format
- CapabilityRegistry: Agent capability discovery and matching
- TaskDelegator: Task decomposition and delegation
- ResultAggregator: Result collection and merging
- CollaborationProtocol: Orchestrator that ties it all together
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Message types and format
# ---------------------------------------------------------------------------

class A2AMessageType(str, Enum):
    """Inter-agent message types."""
    DISCOVER = "discover"
    CAPABILITY_RESPONSE = "capability_response"
    DELEGATE = "delegate"
    DELEGATE_ACK = "delegate_ack"
    RESULT = "result"
    ERROR = "error"
    HEARTBEAT = "heartbeat"
    CANCEL = "cancel"
    BROADCAST = "broadcast"


class TaskStatus(str, Enum):
    """Status of a delegated task."""
    PENDING = "pending"
    ACCEPTED = "accepted"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class A2AMessage:
    """Standardized inter-agent message.

    Follows A2A protocol conventions:
    - sender/recipient are agent identifiers
    - conversation_id groups related messages
    - message_id is unique per message
    - timestamp is epoch seconds
    """
    sender: str
    recipient: str
    msg_type: A2AMessageType
    payload: dict[str, Any] = field(default_factory=dict)
    conversation_id: str = ""
    message_id: str = ""
    timestamp: float = 0.0
    reply_to: str = ""

    def __post_init__(self) -> None:
        if not self.message_id:
            self.message_id = str(uuid.uuid4())[:12]
        if not self.timestamp:
            self.timestamp = time.time()
        if not self.conversation_id:
            self.conversation_id = str(uuid.uuid4())[:8]

    def to_dict(self) -> dict[str, Any]:
        return {
            "sender": self.sender,
            "recipient": self.recipient,
            "msg_type": self.msg_type.value,
            "payload": self.payload,
            "conversation_id": self.conversation_id,
            "message_id": self.message_id,
            "timestamp": self.timestamp,
            "reply_to": self.reply_to,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> A2AMessage:
        return cls(
            sender=d["sender"],
            recipient=d["recipient"],
            msg_type=A2AMessageType(d["msg_type"]),
            payload=d.get("payload", {}),
            conversation_id=d.get("conversation_id", ""),
            message_id=d.get("message_id", ""),
            timestamp=d.get("timestamp", 0.0),
            reply_to=d.get("reply_to", ""),
        )

    def make_reply(self, msg_type: A2AMessageType, payload: dict[str, Any] | None = None) -> A2AMessage:
        """Create a reply message."""
        return A2AMessage(
            sender=self.recipient,
            recipient=self.sender,
            msg_type=msg_type,
            payload=payload or {},
            conversation_id=self.conversation_id,
            reply_to=self.message_id,
        )


# ---------------------------------------------------------------------------
# Capability registry
# ---------------------------------------------------------------------------

@dataclass
class AgentCapability:
    """Description of an agent's capability."""
    agent_id: str
    name: str
    description: str
    input_schema: dict[str, Any] = field(default_factory=dict)
    output_schema: dict[str, Any] = field(default_factory=dict)
    tags: list[str] = field(default_factory=list)
    cost_estimate: float = 0.0  # relative cost (0.0-1.0)
    reliability: float = 1.0    # success rate (0.0-1.0)

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
            "output_schema": self.output_schema,
            "tags": self.tags,
            "cost_estimate": self.cost_estimate,
            "reliability": self.reliability,
        }


class CapabilityRegistry:
    """Registry for agent capabilities with discovery and matching.

    Agents register their capabilities; other agents can discover
    and find the best match for a given task.
    """

    def __init__(self) -> None:
        self._capabilities: dict[str, list[AgentCapability]] = {}  # agent_id → caps
        self._by_tag: dict[str, list[str]] = {}  # tag → [agent_id, ...]

    def register(self, capability: AgentCapability) -> None:
        """Register a capability for an agent."""
        self._capabilities.setdefault(capability.agent_id, []).append(capability)
        for tag in capability.tags:
            self._by_tag.setdefault(tag, []).append(capability.agent_id)

    def unregister_agent(self, agent_id: str) -> None:
        """Remove all capabilities for an agent."""
        if agent_id in self._capabilities:
            for cap in self._capabilities[agent_id]:
                for tag in cap.tags:
                    if tag in self._by_tag:
                        self._by_tag[tag] = [
                            a for a in self._by_tag[tag] if a != agent_id
                        ]
            del self._capabilities[agent_id]

    def get_capabilities(self, agent_id: str) -> list[AgentCapability]:
        """Get all capabilities for an agent."""
        return self._capabilities.get(agent_id, [])

    def find_by_tag(self, tag: str) -> list[AgentCapability]:
        """Find capabilities matching a tag."""
        agent_ids = set(self._by_tag.get(tag, []))
        result = []
        for aid in agent_ids:
            result.extend(self._capabilities.get(aid, []))
        return result

    def find_best_match(self, task_description: str, tags: list[str] | None = None,
                        max_cost: float = 1.0) -> list[tuple[AgentCapability, float]]:
        """Find best matching capabilities for a task.

        Returns list of (capability, score) tuples sorted by score descending.
        Score is based on tag overlap and reliability.
        """
        candidates: list[AgentCapability] = []
        if tags:
            for tag in tags:
                candidates.extend(self.find_by_tag(tag))
        else:
            for caps in self._capabilities.values():
                candidates.extend(caps)

        # Deduplicate
        seen: set[str] = set()
        unique: list[AgentCapability] = []
        for cap in candidates:
            key = f"{cap.agent_id}:{cap.name}"
            if key not in seen:
                seen.add(key)
                unique.append(cap)

        # Score
        scored: list[tuple[AgentCapability, float]] = []
        task_lower = task_description.lower()
        task_words = set(task_lower.split())

        for cap in unique:
            if cap.cost_estimate > max_cost:
                continue
            # Tag overlap score
            tag_score = 0.0
            if tags:
                cap_tags = set(cap.tags)
                tag_score = len(cap_tags & set(tags)) / max(len(tags), 1)

            # Text similarity (word overlap)
            cap_words = set(cap.description.lower().split()) | set(cap.name.lower().split())
            text_score = len(task_words & cap_words) / max(len(task_words), 1)

            score = tag_score * 0.6 + text_score * 0.25 + cap.reliability * 0.15
            scored.append((cap, score))

        scored.sort(key=lambda x: x[1], reverse=True)
        return scored

    def list_agents(self) -> list[str]:
        """List all registered agent IDs."""
        return list(self._capabilities.keys())

    @property
    def capability_count(self) -> int:
        """Total number of registered capabilities."""
        return sum(len(caps) for caps in self._capabilities.values())


# ---------------------------------------------------------------------------
# Task delegator
# ---------------------------------------------------------------------------

@dataclass
class DelegatedTask:
    """A task delegated to another agent."""
    task_id: str
    description: str
    delegate_to: str
    status: TaskStatus = TaskStatus.PENDING
    input_data: dict[str, Any] = field(default_factory=dict)
    result: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    created_at: float = 0.0
    completed_at: float = 0.0

    def __post_init__(self) -> None:
        if not self.created_at:
            self.created_at = time.time()
        if not self.task_id:
            self.task_id = str(uuid.uuid4())[:12]

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "description": self.description,
            "delegate_to": self.delegate_to,
            "status": self.status.value,
            "input_data": self.input_data,
            "result": self.result,
            "error": self.error,
            "created_at": self.created_at,
            "completed_at": self.completed_at,
        }


class TaskDelegator:
    """Manages task delegation to other agents.

    Handles task creation, tracking, and result collection.
    """

    def __init__(self, agent_id: str) -> None:
        self.agent_id = agent_id
        self._tasks: dict[str, DelegatedTask] = {}

    def delegate(self, description: str, delegate_to: str,
                 input_data: dict[str, Any] | None = None) -> DelegatedTask:
        """Create a delegated task."""
        task = DelegatedTask(
            task_id=str(uuid.uuid4())[:12],
            description=description,
            delegate_to=delegate_to,
            input_data=input_data or {},
        )
        self._tasks[task.task_id] = task

        # Create delegation message
        msg = A2AMessage(
            sender=self.agent_id,
            recipient=delegate_to,
            msg_type=A2AMessageType.DELEGATE,
            payload={
                "task_id": task.task_id,
                "description": description,
                "input_data": task.input_data,
            },
        )
        task._delegation_msg = msg  # type: ignore[attr-defined]
        return task

    def accept_task(self, task_id: str) -> DelegatedTask:
        """Mark a delegated task as accepted."""
        task = self._tasks[task_id]
        task.status = TaskStatus.ACCEPTED
        return task

    def start_task(self, task_id: str) -> DelegatedTask:
        """Mark a task as in progress."""
        task = self._tasks[task_id]
        task.status = TaskStatus.IN_PROGRESS
        return task

    def complete_task(self, task_id: str, result: dict[str, Any]) -> DelegatedTask:
        """Mark a task as completed with result."""
        task = self._tasks[task_id]
        task.status = TaskStatus.COMPLETED
        task.result = result
        task.completed_at = time.time()
        return task

    def fail_task(self, task_id: str, error: str) -> DelegatedTask:
        """Mark a task as failed."""
        task = self._tasks[task_id]
        task.status = TaskStatus.FAILED
        task.error = error
        task.completed_at = time.time()
        return task

    def cancel_task(self, task_id: str) -> DelegatedTask:
        """Cancel a task."""
        task = self._tasks[task_id]
        task.status = TaskStatus.CANCELLED
        task.completed_at = time.time()
        return task

    def get_task(self, task_id: str) -> DelegatedTask | None:
        """Get a task by ID."""
        return self._tasks.get(task_id)

    def list_tasks(self, status: TaskStatus | None = None) -> list[DelegatedTask]:
        """List tasks, optionally filtered by status."""
        tasks = list(self._tasks.values())
        if status:
            tasks = [t for t in tasks if t.status == status]
        return tasks

    @property
    def pending_count(self) -> int:
        return sum(1 for t in self._tasks.values() if t.status == TaskStatus.PENDING)

    @property
    def completed_count(self) -> int:
        return sum(1 for t in self._tasks.values() if t.status == TaskStatus.COMPLETED)


# ---------------------------------------------------------------------------
# Result aggregator
# ---------------------------------------------------------------------------

class AggregationStrategy(str, Enum):
    """Strategies for aggregating results from multiple agents."""
    FIRST = "first"           # Use first completed result
    MAJORITY = "majority"     # Use majority vote
    BEST_SCORE = "best_score" # Use highest scoring result
    MERGE = "merge"           # Merge all results


class ResultAggregator:
    """Aggregate results from multiple delegated tasks.

    Collects results as they come in and applies an aggregation
    strategy when all tasks are complete.
    """

    def __init__(self, strategy: AggregationStrategy = AggregationStrategy.MERGE) -> None:
        self.strategy = strategy
        self._results: dict[str, dict[str, Any]] = {}  # task_id → result
        self._scores: dict[str, float] = {}  # task_id → score

    def add_result(self, task_id: str, result: dict[str, Any], score: float = 1.0) -> None:
        """Add a result from a delegated task."""
        self._results[task_id] = result
        self._scores[task_id] = score

    def aggregate(self) -> dict[str, Any]:
        """Aggregate all collected results."""
        if not self._results:
            return {"status": "no_results"}

        if self.strategy == AggregationStrategy.FIRST:
            first_id = next(iter(self._results))
            return self._results[first_id]

        if self.strategy == AggregationStrategy.BEST_SCORE:
            best_id = max(self._scores, key=lambda k: self._scores[k])
            return self._results[best_id]

        if self.strategy == AggregationStrategy.MAJORITY:
            # Group by result similarity (JSON representation)
            groups: dict[str, list[str]] = {}
            for tid, result in self._results.items():
                key = json.dumps(result, sort_keys=True, default=str)
                groups.setdefault(key, []).append(tid)
            majority_key = max(groups, key=lambda k: len(groups[k]))
            return self._results[groups[majority_key][0]]

        # MERGE: combine all results
        merged: dict[str, Any] = {
            "status": "aggregated",
            "count": len(self._results),
            "results": dict(self._results),
            "scores": dict(self._scores),
        }
        return merged

    @property
    def result_count(self) -> int:
        return len(self._results)


# ---------------------------------------------------------------------------
# Collaboration protocol orchestrator
# ---------------------------------------------------------------------------

class CollaborationProtocol:
    """Orchestrator for inter-agent collaboration.

    Ties together capability discovery, task delegation, and
    result aggregation into a cohesive collaboration flow.

    Usage:
        proto = CollaborationProtocol(agent_id="agent_1")
        proto.registry.register(capability)
        matches = proto.find_agents(task_desc, tags)
        task = proto.delegate_task(task_desc, agent_id)
        proto.submit_result(task_id, result)
        result = proto.aggregate_results()
    """

    def __init__(self, agent_id: str,
                 aggregation_strategy: AggregationStrategy = AggregationStrategy.MERGE) -> None:
        self.agent_id = agent_id
        self.registry = CapabilityRegistry()
        self.delegator = TaskDelegator(agent_id)
        self.aggregator = ResultAggregator(aggregation_strategy)
        self._message_log: list[A2AMessage] = []

    def find_agents(self, task_description: str, tags: list[str] | None = None,
                    max_cost: float = 1.0) -> list[tuple[AgentCapability, float]]:
        """Find best matching agents for a task."""
        return self.registry.find_best_match(task_description, tags, max_cost)

    def delegate_task(self, description: str, delegate_to: str,
                      input_data: dict[str, Any] | None = None) -> DelegatedTask:
        """Delegate a task to another agent."""
        task = self.delegator.delegate(description, delegate_to, input_data)
        # Log the delegation message
        if hasattr(task, "_delegation_msg"):
            self._message_log.append(task._delegation_msg)  # type: ignore[attr-defined]
        return task

    def submit_result(self, task_id: str, result: dict[str, Any], score: float = 1.0) -> None:
        """Submit a result for a delegated task."""
        self.delegator.complete_task(task_id, result)
        self.aggregator.add_result(task_id, result, score)

    def aggregate_results(self) -> dict[str, Any]:
        """Aggregate all collected results."""
        return self.aggregator.aggregate()

    def discover_capabilities(self, agent_id: str) -> list[AgentCapability]:
        """Discover capabilities of a specific agent."""
        return self.registry.get_capabilities(agent_id)

    def broadcast_discovery(self) -> A2AMessage:
        """Create a broadcast discovery message."""
        msg = A2AMessage(
            sender=self.agent_id,
            recipient="*",
            msg_type=A2AMessageType.DISCOVER,
            payload={"request": "capabilities"},
        )
        self._message_log.append(msg)
        return msg

    def get_message_log(self) -> list[A2AMessage]:
        """Get the message log."""
        return list(self._message_log)

    def get_status(self) -> dict[str, Any]:
        """Get collaboration status summary."""
        return {
            "agent_id": self.agent_id,
            "registered_agents": len(self.registry.list_agents()),
            "total_capabilities": self.registry.capability_count,
            "delegated_tasks": len(self.delegator.list_tasks()),
            "pending_tasks": self.delegator.pending_count,
            "completed_tasks": self.delegator.completed_count,
            "collected_results": self.aggregator.result_count,
            "messages_sent": len(self._message_log),
        }
