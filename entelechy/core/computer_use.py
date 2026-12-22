"""P3-D3: Computer Use / GUI automation controller.

Provides screen interaction capabilities for Entelechy agents,
enabling them to perceive and interact with graphical user interfaces.

Design:
- ScreenCapture: Screenshot and accessibility tree capture
- GUIElement: Representation of a UI element
- ComputerUseController: Main controller with click/type/scroll/drag actions
- ActionRecord: Audit log of GUI actions for safety
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Element types and representation
# ---------------------------------------------------------------------------

class ElementType(str, Enum):
    """Types of GUI elements."""
    BUTTON = "button"
    INPUT = "input"
    TEXT = "text"
    LINK = "link"
    IMAGE = "image"
    CHECKBOX = "checkbox"
    RADIO = "radio"
    SELECT = "select"
    DIALOG = "dialog"
    TAB = "tab"
    MENU = "menu"
    MENU_ITEM = "menu_item"
    WINDOW = "window"
    TABLE = "table"
    CUSTOM = "custom"
    UNKNOWN = "unknown"


@dataclass
class BoundingBox:
    """Axis-aligned bounding box for an element."""
    x: int
    y: int
    width: int
    height: int

    @property
    def center(self) -> tuple[int, int]:
        return (self.x + self.width // 2, self.y + self.height // 2)

    @property
    def area(self) -> int:
        return self.width * self.height

    def contains(self, px: int, py: int) -> bool:
        return self.x <= px <= self.x + self.width and self.y <= py <= self.y + self.height

    def overlaps(self, other: BoundingBox) -> bool:
        return not (self.x + self.width < other.x or
                    other.x + other.width < self.x or
                    self.y + self.height < other.y or
                    other.y + other.height < self.y)

    def to_dict(self) -> dict[str, int]:
        return {"x": self.x, "y": self.y, "width": self.width, "height": self.height}

    @classmethod
    def from_dict(cls, d: dict[str, int]) -> BoundingBox:
        return cls(x=d["x"], y=d["y"], width=d["width"], height=d["height"])


@dataclass
class GUIElement:
    """Representation of a GUI element from accessibility tree or OCR."""
    element_id: str
    element_type: ElementType
    bbox: BoundingBox
    text: str = ""
    label: str = ""
    value: str = ""
    is_interactive: bool = False
    is_visible: bool = True
    is_enabled: bool = True
    attributes: dict[str, str] = field(default_factory=dict)
    children_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "element_id": self.element_id,
            "element_type": self.element_type.value,
            "bbox": self.bbox.to_dict(),
            "text": self.text,
            "label": self.label,
            "value": self.value,
            "is_interactive": self.is_interactive,
            "is_visible": self.is_visible,
            "is_enabled": self.is_enabled,
            "attributes": self.attributes,
            "children_ids": self.children_ids,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> GUIElement:
        return cls(
            element_id=d["element_id"],
            element_type=ElementType(d.get("element_type", "unknown")),
            bbox=BoundingBox.from_dict(d["bbox"]),
            text=d.get("text", ""),
            label=d.get("label", ""),
            value=d.get("value", ""),
            is_interactive=d.get("is_interactive", False),
            is_visible=d.get("is_visible", True),
            is_enabled=d.get("is_enabled", True),
            attributes=d.get("attributes", {}),
            children_ids=d.get("children_ids", []),
        )


# ---------------------------------------------------------------------------
# Screen capture
# ---------------------------------------------------------------------------

@dataclass
class ScreenState:
    """Snapshot of the current screen state."""
    timestamp: float
    width: int
    height: int
    elements: list[GUIElement] = field(default_factory=list)
    screenshot_hash: str = ""
    active_window: str = ""

    def find_element(self, text: str = "", element_type: ElementType | None = None,
                     element_id: str = "") -> GUIElement | None:
        """Find an element by text, type, or ID."""
        for elem in self.elements:
            if element_id and elem.element_id == element_id:
                return elem
            if text and text.lower() in (elem.text + elem.label).lower():
                if element_type is None or elem.element_type == element_type:
                    return elem
            if element_type and not text and elem.element_type == element_type:
                return elem
        return None

    def find_elements(self, element_type: ElementType | None = None,
                      text: str = "") -> list[GUIElement]:
        """Find all matching elements."""
        results = []
        for elem in self.elements:
            if element_type and elem.element_type != element_type:
                continue
            if text and text.lower() not in (elem.text + elem.label).lower():
                continue
            results.append(elem)
        return results

    def interactive_elements(self) -> list[GUIElement]:
        """Get all interactive elements."""
        return [e for e in self.elements if e.is_interactive and e.is_visible and e.is_enabled]

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "width": self.width,
            "height": self.height,
            "elements": [e.to_dict() for e in self.elements],
            "screenshot_hash": self.screenshot_hash,
            "active_window": self.active_window,
        }


class ScreenCapture:
    """Captures screen state and parses accessibility trees.

    In production, this would use platform-specific APIs
    (Accessibility API on macOS, UIAutomation on Windows).
    For now, it works with provided element trees.
    """

    def __init__(self) -> None:
        self._last_state: ScreenState | None = None

    def capture_from_elements(self, elements: list[GUIElement],
                              width: int = 1920, height: int = 1080,
                              active_window: str = "") -> ScreenState:
        """Create a ScreenState from a list of GUI elements."""
        state = ScreenState(
            timestamp=time.time(),
            width=width,
            height=height,
            elements=elements,
            active_window=active_window,
        )
        self._last_state = state
        return state

    def capture_from_accessibility_tree(self, tree: dict[str, Any]) -> ScreenState:
        """Parse an accessibility tree dict into a ScreenState."""
        elements = []
        for node in tree.get("nodes", []):
            bbox_data = node.get("bbox", {"x": 0, "y": 0, "width": 0, "height": 0})
            bbox = BoundingBox(**bbox_data)
            elem = GUIElement(
                element_id=node.get("id", ""),
                element_type=ElementType(node.get("type", "unknown")),
                bbox=bbox,
                text=node.get("text", ""),
                label=node.get("label", ""),
                value=node.get("value", ""),
                is_interactive=node.get("interactive", False),
                is_visible=node.get("visible", True),
                is_enabled=node.get("enabled", True),
                attributes=node.get("attributes", {}),
                children_ids=node.get("children", []),
            )
            elements.append(elem)

        state = ScreenState(
            timestamp=time.time(),
            width=tree.get("width", 1920),
            height=tree.get("height", 1080),
            elements=elements,
            active_window=tree.get("active_window", ""),
        )
        self._last_state = state
        return state

    @property
    def last_state(self) -> ScreenState | None:
        return self._last_state


# ---------------------------------------------------------------------------
# Action types
# ---------------------------------------------------------------------------

class ActionType(str, Enum):
    """Types of GUI actions."""
    CLICK = "click"
    DOUBLE_CLICK = "double_click"
    RIGHT_CLICK = "right_click"
    TYPE_TEXT = "type_text"
    PRESS_KEY = "press_key"
    SCROLL = "scroll"
    DRAG = "drag"
    HOVER = "hover"
    WAIT = "wait"
    SCREENSHOT = "screenshot"


@dataclass
class GUIAction:
    """A GUI action to be performed."""
    action_type: ActionType
    x: int = 0
    y: int = 0
    dx: int = 0  # for drag/scroll
    dy: int = 0
    text: str = ""
    key: str = ""
    element_id: str = ""
    duration: float = 0.0  # for wait/hover
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "action_type": self.action_type.value,
            "x": self.x,
            "y": self.y,
            "dx": self.dx,
            "dy": self.dy,
            "text": self.text,
            "key": self.key,
            "element_id": self.element_id,
            "duration": self.duration,
            "metadata": self.metadata,
        }


# ---------------------------------------------------------------------------
# Action record (audit log)
# ---------------------------------------------------------------------------

@dataclass
class ActionRecord:
    """Audit log entry for a GUI action."""
    action: GUIAction
    timestamp: float
    success: bool
    error: str = ""
    screenshot_before: str = ""  # hash
    screenshot_after: str = ""   # hash

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action.to_dict(),
            "timestamp": self.timestamp,
            "success": self.success,
            "error": self.error,
        }


# ---------------------------------------------------------------------------
# Computer Use Controller
# ---------------------------------------------------------------------------

class ComputerUseController:
    """Main controller for GUI automation.

    Provides high-level actions like click, type, scroll
    and maintains an audit log of all actions.

    In production, action execution would use pyautogui or
    platform-specific APIs. This implementation tracks actions
    and validates them against the current screen state.
    """

    def __init__(self, screen_capture: ScreenCapture | None = None,
                 max_actions: int = 1000,
                 require_confirmation: bool = False) -> None:
        self.screen = screen_capture or ScreenCapture()
        self.max_actions = max_actions
        self.require_confirmation = require_confirmation
        self._action_log: list[ActionRecord] = []
        self._action_count = 0

    def click(self, x: int, y: int, element_id: str = "") -> ActionRecord:
        """Click at coordinates or on an element."""
        action = GUIAction(
            action_type=ActionType.CLICK,
            x=x, y=y,
            element_id=element_id,
        )
        return self._execute_action(action)

    def double_click(self, x: int, y: int) -> ActionRecord:
        """Double-click at coordinates."""
        action = GUIAction(action_type=ActionType.DOUBLE_CLICK, x=x, y=y)
        return self._execute_action(action)

    def right_click(self, x: int, y: int) -> ActionRecord:
        """Right-click at coordinates."""
        action = GUIAction(action_type=ActionType.RIGHT_CLICK, x=x, y=y)
        return self._execute_action(action)

    def type_text(self, text: str, x: int = 0, y: int = 0,
                  element_id: str = "") -> ActionRecord:
        """Type text at coordinates or into an element."""
        action = GUIAction(
            action_type=ActionType.TYPE_TEXT,
            x=x, y=y,
            text=text,
            element_id=element_id,
        )
        return self._execute_action(action)

    def press_key(self, key: str) -> ActionRecord:
        """Press a keyboard key."""
        action = GUIAction(action_type=ActionType.PRESS_KEY, key=key)
        return self._execute_action(action)

    def scroll(self, x: int, y: int, dy: int, dx: int = 0) -> ActionRecord:
        """Scroll at coordinates."""
        action = GUIAction(
            action_type=ActionType.SCROLL,
            x=x, y=y, dx=dx, dy=dy,
        )
        return self._execute_action(action)

    def drag(self, x1: int, y1: int, x2: int, y2: int,
             duration: float = 0.5) -> ActionRecord:
        """Drag from (x1,y1) to (x2,y2)."""
        action = GUIAction(
            action_type=ActionType.DRAG,
            x=x1, y=y1, dx=x2 - x1, dy=y2 - y1,
            duration=duration,
        )
        return self._execute_action(action)

    def hover(self, x: int, y: int, duration: float = 0.5) -> ActionRecord:
        """Hover at coordinates."""
        action = GUIAction(
            action_type=ActionType.HOVER,
            x=x, y=y, duration=duration,
        )
        return self._execute_action(action)

    def wait(self, duration: float = 1.0) -> ActionRecord:
        """Wait for a duration."""
        action = GUIAction(action_type=ActionType.WAIT, duration=duration)
        return self._execute_action(action)

    def click_element(self, text: str = "", element_id: str = "",
                      element_type: ElementType | None = None) -> ActionRecord:
        """Click on an element identified by text, ID, or type.

        Resolves the element from the current screen state and
        clicks at its center.
        """
        state = self.screen.last_state
        if not state:
            return ActionRecord(
                action=GUIAction(action_type=ActionType.CLICK),
                timestamp=time.time(),
                success=False,
                error="No screen state available. Capture screen first.",
            )

        element = state.find_element(text=text, element_id=element_id,
                                     element_type=element_type)
        if not element:
            return ActionRecord(
                action=GUIAction(action_type=ActionType.CLICK, element_id=element_id),
                timestamp=time.time(),
                success=False,
                error=f"Element not found: text={text}, id={element_id}, type={element_type}",
            )

        cx, cy = element.bbox.center
        return self.click(cx, cy, element_id=element.element_id)

    def type_into_element(self, text: str, element_id: str = "",
                          element_text: str = "") -> ActionRecord:
        """Type text into an element identified by ID or text."""
        state = self.screen.last_state
        if not state:
            return ActionRecord(
                action=GUIAction(action_type=ActionType.TYPE_TEXT, text=text),
                timestamp=time.time(),
                success=False,
                error="No screen state available.",
            )

        element = state.find_element(element_id=element_id, text=element_text)
        if not element:
            return ActionRecord(
                action=GUIAction(action_type=ActionType.TYPE_TEXT, text=text),
                timestamp=time.time(),
                success=False,
                error="Target element not found.",
            )

        cx, cy = element.bbox.center
        return self.type_text(text, cx, cy, element_id=element.element_id)

    def _execute_action(self, action: GUIAction) -> ActionRecord:
        """Execute and log an action."""
        self._action_count += 1

        # Check action limit
        if self._action_count > self.max_actions:
            record = ActionRecord(
                action=action,
                timestamp=time.time(),
                success=False,
                error=f"Action limit ({self.max_actions}) exceeded",
            )
            self._action_log.append(record)
            return record

        # Validate action against screen state if available
        success = True
        error = ""

        if action.element_id and self.screen.last_state:
            elem = self.screen.last_state.find_element(element_id=action.element_id)
            if not elem:
                success = False
                error = f"Element {action.element_id} not found in current state"
            elif not elem.is_enabled:
                success = False
                error = f"Element {action.element_id} is disabled"

        record = ActionRecord(
            action=action,
            timestamp=time.time(),
            success=success,
            error=error,
        )
        self._action_log.append(record)
        return record

    def get_action_log(self, limit: int = 100) -> list[ActionRecord]:
        """Get recent action log entries."""
        return self._action_log[-limit:]

    @property
    def action_count(self) -> int:
        return self._action_count

    @property
    def success_count(self) -> int:
        return sum(1 for r in self._action_log if r.success)

    @property
    def failure_count(self) -> int:
        return sum(1 for r in self._action_log if not r.success)

    def get_stats(self) -> dict[str, Any]:
        """Get controller statistics."""
        return {
            "total_actions": self.action_count,
            "successful": self.success_count,
            "failed": self.failure_count,
            "success_rate": self.success_count / max(self.action_count, 1),
            "action_limit": self.max_actions,
        }

    def reset(self) -> None:
        """Reset the controller state."""
        self._action_log.clear()
        self._action_count = 0
