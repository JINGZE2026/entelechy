"""Human-in-the-Loop Collaboration - Approval nodes, feedback, and interrupts.

Provides structured human-AI collaboration patterns:
- ApprovalNode: Gate that requires human sign-off before proceeding
- FeedbackLoop: Iterative human feedback for refinement
- InterruptHandle: Pause/resume agent execution for human intervention
- ConfirmationMode: Different levels of human confirmation required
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
from typing import Any, Callable, Coroutine

logger = logging.getLogger(__name__)


class ConfirmationMode(str, Enum):
    """Level of human confirmation required."""
    AUTO = "auto"              # No confirmation needed
    NOTIFY = "notify"          # Notify human but proceed
    CONFIRM = "confirm"        # Require explicit approval
    CONFIRM_WITH_REASON = "confirm_with_reason"  # Require approval + reason


class ApprovalStatus(str, Enum):
    """Status of an approval request."""
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class InterruptReason(str, Enum):
    """Reason for agent interrupt."""
    HUMAN_REQUEST = "human_request"
    APPROVAL_NEEDED = "approval_needed"
    FEEDBACK_NEEDED = "feedback_needed"
    ERROR_RECOVERY = "error_recovery"
    SAFETY_CHECK = "safety_check"


@dataclass
class ApprovalRequest:
    """A request for human approval."""
    request_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    title: str = ""
    description: str = ""
    action_summary: str = ""
    risk_level: str = "medium"  # low, medium, high, critical
    mode: ConfirmationMode = ConfirmationMode.CONFIRM
    status: ApprovalStatus = ApprovalStatus.PENDING
    created_at: float = field(default_factory=time.time)
    expires_at: float = 0.0
    approver: str = ""
    rejection_reason: str = ""
    context: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.expires_at == 0.0:
            self.expires_at = self.created_at + 3600  # 1 hour default

    @property
    def is_expired(self) -> bool:
        return time.time() > self.expires_at and self.status == ApprovalStatus.PENDING


@dataclass
class ApprovalResponse:
    """Response to an approval request."""
    request_id: str
    approved: bool
    reason: str = ""
    modified_action: dict[str, Any] = field(default_factory=dict)
    responder: str = ""


@dataclass
class FeedbackEntry:
    """A single feedback entry in a feedback loop."""
    iteration: int
    feedback: str
    rating: float | None = None  # 0.0 to 1.0
    suggestions: list[str] = field(default_factory=list)
    timestamp: float = field(default_factory=time.time)


@dataclass
class FeedbackResult:
    """Result of a feedback loop."""
    entries: list[FeedbackEntry] = field(default_factory=list)
    final_output: Any = None
    total_iterations: int = 0
    converged: bool = False
    final_rating: float | None = None


@dataclass
class InterruptEvent:
    """An event that interrupts agent execution."""
    event_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    reason: InterruptReason = InterruptReason.HUMAN_REQUEST
    message: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    resume_data: dict[str, Any] = field(default_factory=dict)


# Type aliases
ApprovalHandler = Callable[[ApprovalRequest], Coroutine[Any, Any, ApprovalResponse]]
FeedbackProvider = Callable[[Any, int], Coroutine[Any, Any, FeedbackEntry]]


class ApprovalNode:
    """A gate that requires human approval before proceeding.

    Usage:
        node = ApprovalNode(mode=ConfirmationMode.CONFIRM)
        # Register handler (e.g., CLI prompt, web UI, Slack message)
        node.set_handler(my_handler)
        # Request approval
        response = await node.request_approval(
            title="Deploy to production",
            action_summary="Deploy v2.1.0 to prod cluster",
            risk_level="high",
        )
        if response.approved:
            proceed()
    """

    def __init__(
        self,
        mode: ConfirmationMode = ConfirmationMode.CONFIRM,
        default_timeout: float = 3600.0,
        auto_approve_low_risk: bool = False,
    ) -> None:
        self._mode = mode
        self._timeout = default_timeout
        self._auto_approve_low = auto_approve_low_risk
        self._handler: ApprovalHandler | None = None
        self._pending: dict[str, ApprovalRequest] = {}
        self._history: list[ApprovalRequest] = []
        self._lock = asyncio.Lock()

    def set_handler(self, handler: ApprovalHandler) -> None:
        """Set the approval handler function."""
        self._handler = handler

    async def request_approval(
        self,
        title: str,
        action_summary: str = "",
        description: str = "",
        risk_level: str = "medium",
        mode: ConfirmationMode | None = None,
        context: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> ApprovalResponse:
        """Request human approval for an action.

        Returns ApprovalResponse with approved=True/False.
        """
        effective_mode = mode or self._mode

        # Auto-approve if mode is AUTO or low risk with auto_approve_low
        if effective_mode == ConfirmationMode.AUTO:
            return ApprovalResponse(request_id="", approved=True)
        if self._auto_approve_low and risk_level == "low":
            return ApprovalResponse(request_id="", approved=True)

        # Notify mode: just log, proceed
        if effective_mode == ConfirmationMode.NOTIFY:
            logger.info("Approval notify: %s (risk=%s)", title, risk_level)
            return ApprovalResponse(request_id="", approved=True)

        # Create request
        request = ApprovalRequest(
            title=title,
            description=description,
            action_summary=action_summary,
            risk_level=risk_level,
            mode=effective_mode,
            expires_at=time.time() + (timeout or self._timeout),
            context=context or {},
        )

        async with self._lock:
            self._pending[request.request_id] = request

        # Call handler
        if self._handler:
            try:
                response = await self._handler(request)
                request.status = (
                    ApprovalStatus.APPROVED if response.approved
                    else ApprovalStatus.REJECTED
                )
                request.rejection_reason = response.reason
                async with self._lock:
                    self._pending.pop(request.request_id, None)
                    self._history.append(request)
                return response
            except Exception as e:
                logger.error("Approval handler error: %s", e)
                request.status = ApprovalStatus.CANCELLED
                async with self._lock:
                    self._pending.pop(request.request_id, None)
                    self._history.append(request)
                return ApprovalResponse(
                    request_id=request.request_id,
                    approved=False,
                    reason=f"Handler error: {e}",
                )
        else:
            # No handler: default to approve with warning
            logger.warning("No approval handler set, auto-approving: %s", title)
            request.status = ApprovalStatus.APPROVED
            async with self._lock:
                self._pending.pop(request.request_id, None)
                self._history.append(request)
            return ApprovalResponse(request_id=request.request_id, approved=True)

    async def cancel(self, request_id: str) -> None:
        """Cancel a pending approval request."""
        async with self._lock:
            req = self._pending.pop(request_id, None)
            if req:
                req.status = ApprovalStatus.CANCELLED
                self._history.append(req)

    async def check_expired(self) -> list[str]:
        """Check and expire timed-out requests. Returns expired IDs."""
        expired = []
        async with self._lock:
            for rid, req in list(self._pending.items()):
                if req.is_expired:
                    req.status = ApprovalStatus.EXPIRED
                    self._history.append(req)
                    del self._pending[rid]
                    expired.append(rid)
        return expired

    @property
    def pending_count(self) -> int:
        return len(self._pending)

    @property
    def history(self) -> list[ApprovalRequest]:
        return list(self._history)


class FeedbackLoop:
    """Iterative human feedback for output refinement.

    Usage:
        loop = FeedbackLoop(max_iterations=5, convergence_threshold=0.9)
        loop.set_provider(my_feedback_provider)
        result = await loop.run(initial_output, generate_fn)
    """

    def __init__(
        self,
        max_iterations: int = 5,
        convergence_threshold: float = 0.9,
        min_iterations: int = 1,
    ) -> None:
        self._max_iterations = max_iterations
        self._min_iterations = min_iterations
        self._threshold = convergence_threshold
        self._provider: FeedbackProvider | None = None
        self._results: list[FeedbackResult] = []

    def set_provider(self, provider: FeedbackProvider) -> None:
        """Set the feedback provider function."""
        self._provider = provider

    async def run(
        self,
        initial_output: Any,
        generate_fn: Callable[[Any, FeedbackEntry], Coroutine[Any, Any, Any]],
    ) -> FeedbackResult:
        """Run the feedback loop.

        Args:
            initial_output: The initial output to refine.
            generate_fn: Async function(current_output, feedback) -> new_output

        Returns:
            FeedbackResult with all entries and final output.
        """
        result = FeedbackResult()
        current_output = initial_output

        for i in range(self._max_iterations):
            # Get feedback
            if self._provider:
                try:
                    entry = await self._provider(current_output, i)
                except Exception as e:
                    logger.error("Feedback provider error at iteration %d: %s", i, e)
                    break
            else:
                # No provider: cannot iterate
                result.final_output = current_output
                result.total_iterations = i
                break

            result.entries.append(entry)

            # Check convergence
            if (
                entry.rating is not None
                and entry.rating >= self._threshold
                and i >= self._min_iterations - 1
            ):
                result.converged = True
                result.final_output = current_output
                result.final_rating = entry.rating
                result.total_iterations = i + 1
                break

            # Regenerate with feedback
            try:
                current_output = await generate_fn(current_output, entry)
            except Exception as e:
                logger.error("Generate function error at iteration %d: %s", i, e)
                result.final_output = current_output
                result.total_iterations = i + 1
                break
        else:
            # Max iterations reached
            result.final_output = current_output
            result.total_iterations = self._max_iterations
            if result.entries:
                result.final_rating = result.entries[-1].rating

        self._results.append(result)
        return result

    @property
    def results(self) -> list[FeedbackResult]:
        return list(self._results)


class InterruptHandle:
    """Pause/resume agent execution for human intervention.

    Provides a clean way to interrupt a running agent, inject human
    input, and resume from the interruption point.
    """

    def __init__(self) -> None:
        self._events: list[InterruptEvent] = []
        self._paused: bool = False
        self._pause_condition: asyncio.Event = asyncio.Event()
        self._pause_condition.set()  # Not paused initially
        self._interrupt_queue: asyncio.Queue[InterruptEvent] = asyncio.Queue()
        self._resume_data: dict[str, Any] = {}

    async def interrupt(
        self,
        reason: InterruptReason = InterruptReason.HUMAN_REQUEST,
        message: str = "",
        data: dict[str, Any] | None = None,
    ) -> InterruptEvent:
        """Interrupt the agent execution."""
        event = InterruptEvent(
            reason=reason, message=message, data=data or {},
        )
        self._events.append(event)
        self._paused = True
        self._pause_condition.clear()
        await self._interrupt_queue.put(event)
        logger.info("Agent interrupted: %s (%s)", message, reason.value)
        return event

    async def resume(
        self,
        resume_data: dict[str, Any] | None = None,
    ) -> InterruptEvent | None:
        """Resume agent execution with optional data injection."""
        self._paused = False
        self._resume_data = resume_data or {}
        self._pause_condition.set()
        # Get the last interrupt event
        event = self._events[-1] if self._events else None
        if event:
            event.resume_data = self._resume_data
        logger.info("Agent resumed")
        return event

    async def wait_if_paused(self) -> None:
        """Wait if the agent is paused. Returns when resumed."""
        await self._pause_condition.wait()

    async def get_interrupt(self) -> InterruptEvent:
        """Get the next interrupt event from the queue."""
        return await self._interrupt_queue.get()

    @property
    def is_paused(self) -> bool:
        return self._paused

    @property
    def resume_data(self) -> dict[str, Any]:
        return dict(self._resume_data)

    @property
    def interrupt_history(self) -> list[InterruptEvent]:
        return list(self._events)


class HumanCollabManager:
    """Unified manager for all human-collaboration patterns.

    Combines ApprovalNode, FeedbackLoop, and InterruptHandle
    into a single interface.
    """

    def __init__(
        self,
        approval_mode: ConfirmationMode = ConfirmationMode.CONFIRM,
        auto_approve_low_risk: bool = False,
        feedback_max_iterations: int = 5,
    ) -> None:
        self.approval = ApprovalNode(
            mode=approval_mode,
            auto_approve_low_risk=auto_approve_low_risk,
        )
        self.interrupt = InterruptHandle()
        self._feedback_loops: dict[str, FeedbackLoop] = {}

    def create_feedback_loop(
        self,
        name: str,
        max_iterations: int = 5,
        convergence_threshold: float = 0.9,
    ) -> FeedbackLoop:
        """Create a named feedback loop."""
        loop = FeedbackLoop(
            max_iterations=max_iterations,
            convergence_threshold=convergence_threshold,
        )
        self._feedback_loops[name] = loop
        return loop

    def get_feedback_loop(self, name: str) -> FeedbackLoop | None:
        """Get a named feedback loop."""
        return self._feedback_loops.get(name)

    def get_status(self) -> dict[str, Any]:
        """Get collaboration status summary."""
        return {
            "pending_approvals": self.approval.pending_count,
            "approval_history": len(self.approval.history),
            "is_paused": self.interrupt.is_paused,
            "interrupt_count": len(self.interrupt.interrupt_history),
            "feedback_loops": len(self._feedback_loops),
        }

    async def close(self) -> None:
        """Cleanup all resources."""
        # Cancel pending approvals
        for req_id in list(self.approval._pending.keys()):
            await self.approval.cancel(req_id)
        # Resume if paused
        if self.interrupt.is_paused:
            await self.interrupt.resume()
