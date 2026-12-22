"""Message routing rule engine for Gateway dispatch.

Routes incoming messages to different handlers based on configurable
rules.  Rules are evaluated in priority order; the first matching rule
wins.  If no rule matches, the default dispatch (agent.run) applies.

Rule types:
  - **KeywordRule**: match substrings / regex in message content.
  - **PlatformRule**: match specific platforms.
  - **UserRule**: match specific user IDs.
  - **CommandRule**: match messages starting with ``/command``.
  - **CompositeRule**: combine rules with AND / OR logic.

Each rule specifies an **action**:
  - ``route_to``: gateway name to re-route the message.
  - ``handler``: async callable to handle instead of agent.
  - ``drop``: silently discard the message.
  - ``transform``: modify the message content before dispatch.
"""

from __future__ import annotations

import logging
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Coroutine

from . import IncomingMessage

logger = logging.getLogger(__name__)


class RouteAction(Enum):
    """What to do when a rule matches."""

    DISPATCH = "dispatch"  # normal agent dispatch (default)
    ROUTE_TO = "route_to"  # re-route to another gateway
    HANDLE = "handle"  # custom async handler
    DROP = "drop"  # silently discard
    TRANSFORM = "transform"  # modify content then dispatch


@dataclass
class RouteResult:
    """Result of rule evaluation."""

    action: RouteAction = RouteAction.DISPATCH
    target: str | None = None  # gateway name for ROUTE_TO
    handler: Callable | None = None  # async handler for HANDLE
    transformer: Callable[[str], str] | None = None  # content transformer
    rule_name: str | None = None  # which rule matched


class RoutingRule(ABC):
    """Base class for routing rules."""

    def __init__(
        self,
        name: str,
        action: RouteAction = RouteAction.DISPATCH,
        priority: int = 0,
        target: str | None = None,
        handler: Callable | None = None,
        transformer: Callable[[str], str] | None = None,
    ) -> None:
        self.name = name
        self.action = action
        self.priority = priority
        self.target = target
        self.handler = handler
        self.transformer = transformer

    @abstractmethod
    def match(self, gateway_name: str, message: IncomingMessage) -> bool:
        """Return True if this rule matches the message."""

    def evaluate(self, gateway_name: str, message: IncomingMessage) -> RouteResult | None:
        """Evaluate the rule and return a RouteResult if it matches."""
        if not self.match(gateway_name, message):
            return None
        return RouteResult(
            action=self.action,
            target=self.target,
            handler=self.handler,
            transformer=self.transformer,
            rule_name=self.name,
        )


# ------------------------------------------------------------------
# Built-in rule types
# ------------------------------------------------------------------


class KeywordRule(RoutingRule):
    """Match keywords (substrings or regex) in message content."""

    def __init__(
        self,
        name: str,
        keywords: list[str] | None = None,
        pattern: str | None = None,
        case_sensitive: bool = False,
        **kwargs: Any,
    ) -> None:
        super().__init__(name, **kwargs)
        self._keywords = [k.lower() for k in (keywords or [])] if not case_sensitive else (keywords or [])
        self._case_sensitive = case_sensitive
        self._regex = re.compile(pattern, 0 if case_sensitive else re.IGNORECASE) if pattern else None

    def match(self, gateway_name: str, message: IncomingMessage) -> bool:
        content = message.content if self._case_sensitive else message.content.lower()
        for kw in self._keywords:
            if kw in content:
                return True
        if self._regex and self._regex.search(message.content):
            return True
        return False


class PlatformRule(RoutingRule):
    """Match messages from specific platforms."""

    def __init__(self, name: str, platforms: set[str], **kwargs: Any) -> None:
        super().__init__(name, **kwargs)
        self._platforms = platforms

    def match(self, gateway_name: str, message: IncomingMessage) -> bool:
        return message.platform in self._platforms


class UserRule(RoutingRule):
    """Match messages from specific users."""

    def __init__(self, name: str, user_ids: set[str], **kwargs: Any) -> None:
        super().__init__(name, **kwargs)
        self._user_ids = user_ids

    def match(self, gateway_name: str, message: IncomingMessage) -> bool:
        return message.user_id in self._user_ids


class CommandRule(RoutingRule):
    """Match messages starting with a command prefix (e.g. ``/help``)."""

    def __init__(self, name: str, command: str, **kwargs: Any) -> None:
        super().__init__(name, **kwargs)
        self._command = command if command.startswith("/") else f"/{command}"

    def match(self, gateway_name: str, message: IncomingMessage) -> bool:
        return message.content.strip().startswith(self._command)


class CompositeRule(RoutingRule):
    """Combine multiple rules with AND / OR logic."""

    class Logic(Enum):
        AND = "and"
        OR = "or"

    def __init__(self, name: str, rules: list[RoutingRule], logic: Logic = Logic.AND, **kwargs: Any) -> None:
        super().__init__(name, **kwargs)
        self._rules = rules
        self._logic = logic

    def match(self, gateway_name: str, message: IncomingMessage) -> bool:
        results = [r.match(gateway_name, message) for r in self._rules]
        if self._logic == self.Logic.AND:
            return all(results)
        return any(results)


# ------------------------------------------------------------------
# Router engine
# ------------------------------------------------------------------


class MessageRouter:
    """Evaluate routing rules and determine dispatch behavior.

    Rules are sorted by priority (higher = evaluated first).  The first
    matching rule determines the action.  If no rule matches, the
    default action is ``RouteAction.DISPATCH`` (normal agent dispatch).
    """

    def __init__(self) -> None:
        self._rules: list[RoutingRule] = []

    def add_rule(self, rule: RoutingRule) -> None:
        """Add a routing rule."""
        self._rules.append(rule)
        self._rules.sort(key=lambda r: r.priority, reverse=True)

    def remove_rule(self, name: str) -> None:
        """Remove a rule by name."""
        self._rules = [r for r in self._rules if r.name != name]

    @property
    def rules(self) -> list[RoutingRule]:
        """Return rules sorted by priority."""
        return list(self._rules)

    def evaluate(
        self, gateway_name: str, message: IncomingMessage,
    ) -> RouteResult:
        """Evaluate all rules and return the first match.

        Returns a RouteResult with action=DISPATCH if no rule matches.
        """
        for rule in self._rules:
            result = rule.evaluate(gateway_name, message)
            if result is not None:
                logger.debug(
                    "Router: rule '%s' matched on %s (action=%s)",
                    rule.name, gateway_name, result.action.value,
                )
                return result
        return RouteResult(action=RouteAction.DISPATCH)
