"""DAG (Directed Acyclic Graph) task orchestration for Entelechy.

Enables complex multi-step task execution with dependency management.
Tasks that don't depend on each other can run in parallel.

Usage:
    from entelechy.core.dag import DAG, DAGNode

    dag = DAG()
    dag.add_node("fetch_data", handler=fetch_handler)
    dag.add_node("analyze", handler=analyze_handler, depends_on=["fetch_data"])
    dag.add_node("report", handler=report_handler, depends_on=["analyze"])
    dag.add_node("notify", handler=notify_handler, depends_on=["report"])

    results = await dag.execute()
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Awaitable, Callable

logger = logging.getLogger(__name__)

TaskHandler = Callable[..., Awaitable[Any]]


class NodeStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass
class DAGNode:
    """A single node in the DAG."""

    name: str
    handler: TaskHandler | None = None
    depends_on: list[str] = field(default_factory=list)
    arguments: dict[str, Any] = field(default_factory=dict)
    status: NodeStatus = NodeStatus.PENDING
    result: Any = None
    error: str | None = None

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "status": self.status.value,
            "depends_on": self.depends_on,
            "result": str(self.result)[:200] if self.result else None,
            "error": self.error,
        }


class DAGValidationError(Exception):
    """Raised when the DAG has structural problems (cycles, missing deps)."""


class DAG:
    """Directed Acyclic Graph task executor.

    Features:
    - Automatic topological ordering
    - Parallel execution of independent nodes
    - Cycle detection
    - Failure propagation (skip downstream of failed nodes)
    - Result passing between dependent nodes
    """

    def __init__(self) -> None:
        self._nodes: dict[str, DAGNode] = {}
        self._execution_order: list[str] = []

    def add_node(
        self,
        name: str,
        handler: TaskHandler | None = None,
        depends_on: list[str] | None = None,
        arguments: dict[str, Any] | None = None,
    ) -> DAGNode:
        """Add a node to the DAG.

        Args:
            name: Unique node name.
            handler: Async callable to execute.
            depends_on: List of node names this node depends on.
            arguments: Static arguments to pass to handler.

        Returns:
            The created DAGNode.
        """
        node = DAGNode(
            name=name,
            handler=handler,
            depends_on=depends_on or [],
            arguments=arguments or {},
        )
        self._nodes[name] = node
        self._execution_order.clear()  # Invalidate cache
        return node

    def validate(self) -> list[str]:
        """Validate the DAG structure. Returns list of error messages."""
        errors = []

        # Check for missing dependencies
        for name, node in self._nodes.items():
            for dep in node.depends_on:
                if dep not in self._nodes:
                    errors.append(f"Node '{name}' depends on unknown node '{dep}'")

        # Check for cycles
        if self._has_cycle():
            errors.append("DAG contains a cycle")

        return errors

    def _has_cycle(self) -> bool:
        """Detect cycles using DFS."""
        WHITE, GRAY, BLACK = 0, 1, 2
        colors = {name: WHITE for name in self._nodes}

        def dfs(name: str) -> bool:
            colors[name] = GRAY
            node = self._nodes[name]
            for dep in node.depends_on:
                if dep not in colors:
                    continue
                if colors[dep] == GRAY:
                    return True  # Cycle found
                if colors[dep] == WHITE and dfs(dep):
                    return True
            colors[name] = BLACK
            return False

        for name in self._nodes:
            if colors[name] == WHITE:
                if dfs(name):
                    return True
        return False

    def _topological_order(self) -> list[str]:
        """Return execution order (topological sort using Kahn's algorithm)."""
        if self._execution_order:
            return self._execution_order

        in_degree = {name: 0 for name in self._nodes}
        for name, node in self._nodes.items():
            for dep in node.depends_on:
                if dep in in_degree:
                    in_degree[name] += 1  # This is wrong — we need reverse

        # Recalculate: in_degree = number of dependencies
        in_degree = {}
        adjacency: dict[str, list[str]] = {name: [] for name in self._nodes}
        for name, node in self._nodes.items():
            in_degree[name] = len([d for d in node.depends_on if d in self._nodes])
            for dep in node.depends_on:
                if dep in self._nodes:
                    adjacency[dep].append(name)

        queue = [name for name, deg in in_degree.items() if deg == 0]
        order = []

        while queue:
            name = queue.pop(0)
            order.append(name)
            for dependent in adjacency[name]:
                in_degree[dependent] -= 1
                if in_degree[dependent] == 0:
                    queue.append(dependent)

        self._execution_order = order
        return order

    async def execute(self, context: dict[str, Any] | None = None) -> dict[str, DAGNode]:
        """Execute all nodes in the DAG.

        Nodes without dependencies run in parallel.
        Results from parent nodes are available to children via context.

        Args:
            context: Shared context dict passed to all handlers.

        Returns:
            Dict mapping node name → DAGNode with results.
        """
        errors = self.validate()
        if errors:
            raise DAGValidationError("; ".join(errors))

        # Preserve a caller-provided empty dict and expose a stable aggregate
        # view for handlers that need more than one upstream result.
        ctx = context if context is not None else {}
        dag_results = ctx.setdefault("dag_results", {})
        order = self._topological_order()

        # Group nodes by level (nodes at same level can run in parallel)
        levels = self._group_by_level(order)

        for level_nodes in levels:
            # Run all nodes at this level in parallel
            tasks = []
            for name in level_nodes:
                node = self._nodes[name]
                tasks.append(self._execute_node(node, ctx))
            await asyncio.gather(*tasks)

            # After each level, inject results into context for next level
            for name in level_nodes:
                node = self._nodes[name]
                if node.status == NodeStatus.SUCCESS:
                    ctx[f"dag_result_{name}"] = node.result
                    dag_results[name] = node.result
                elif node.status == NodeStatus.FAILED:
                    # Mark all downstream nodes as skipped
                    self._skip_downstream(name)

        return dict(self._nodes)

    async def _execute_node(self, node: DAGNode, context: dict[str, Any]) -> None:
        """Execute a single node."""
        if node.status == NodeStatus.SKIPPED:
            return

        # A skipped dependency is also terminally unavailable. Checking both
        # states propagates failures through arbitrarily deep DAG branches.
        for dep in node.depends_on:
            if dep in self._nodes and self._nodes[dep].status in {
                NodeStatus.FAILED,
                NodeStatus.SKIPPED,
            }:
                node.status = NodeStatus.SKIPPED
                node.error = f"Dependency '{dep}' unavailable ({self._nodes[dep].status.value})"
                logger.info("Skipped node '%s' — dependency '%s' unavailable", node.name, dep)
                return

        if node.handler is None:
            node.status = NodeStatus.SUCCESS
            return

        node.status = NodeStatus.RUNNING
        try:
            # Inject dependency results into arguments
            args = dict(node.arguments)
            for dep in node.depends_on:
                if dep in self._nodes and self._nodes[dep].result is not None:
                    args[f"parent_{dep}"] = self._nodes[dep].result

            node.result = await node.handler(**args, context=context)
            node.status = NodeStatus.SUCCESS
            logger.debug("DAG node '%s' completed", node.name)
        except Exception as exc:
            node.status = NodeStatus.FAILED
            node.error = str(exc)
            logger.warning("DAG node '%s' failed: %s", node.name, exc)

    def _skip_downstream(self, failed_name: str) -> None:
        """Mark all nodes that depend on the failed node as skipped."""
        for name, node in self._nodes.items():
            if failed_name in node.depends_on and node.status == NodeStatus.PENDING:
                node.status = NodeStatus.SKIPPED
                node.error = f"Upstream '{failed_name}' failed"

    def _group_by_level(self, order: list[str]) -> list[list[str]]:
        """Group nodes by execution level for parallel execution."""
        if not order:
            return []

        levels: list[list[str]] = []
        level_map: dict[str, int] = {}

        for name in order:
            node = self._nodes[name]
            if not node.depends_on:
                level_map[name] = 0
            else:
                dep_levels = [level_map.get(d, 0) for d in node.depends_on if d in level_map]
                level_map[name] = max(dep_levels) + 1 if dep_levels else 0

        max_level = max(level_map.values()) if level_map else 0
        for level in range(max_level + 1):
            nodes_at_level = [name for name, lvl in level_map.items() if lvl == level]
            levels.append(nodes_at_level)

        return levels

    def to_dict(self) -> dict:
        """Serialize the DAG structure."""
        return {
            "nodes": {name: node.to_dict() for name, node in self._nodes.items()},
            "execution_order": self._topological_order(),
        }
