"""Reasoning engine with multiple thinking modes.

Modes:
- CHAT: Direct response for simple questions
- REACT: Thought-Action-Observation loop (existing)
- DEEP_THINK: Multi-step reasoning with self-verification
- PLAN_EXECUTE: Plan first, then execute steps sequentially
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from ..models.llm_adapter import LLMAdapter, LLMResponse, Message

logger = logging.getLogger(__name__)


class ThinkMode(str, Enum):
    """Agent thinking mode."""
    CHAT = "chat"              # Direct response, no tool use
    REACT = "react"            # Standard ReAct loop (default)
    DEEP_THINK = "deep_think"  # Multi-step reasoning + verification
    PLAN_EXECUTE = "plan_exec" # Plan first, then execute


@dataclass
class ThinkStep:
    """A single reasoning step."""
    step_num: int
    thought: str
    action: str | None = None       # Action name (if any)
    action_input: dict | None = None
    observation: str | None = None
    is_final: bool = False


@dataclass
class ReasoningResult:
    """Result from a reasoning session."""
    mode: ThinkMode
    steps: list[ThinkStep] = field(default_factory=list)
    final_answer: str = ""
    confidence: float = 0.0    # 0.0 - 1.0
    total_tokens: int = 0
    plan: str | None = None    # For PLAN_EXECUTE mode


class ReasoningEngine:
    """Engine for multi-mode reasoning.

    This module provides the reasoning logic that the main Agent loop
    delegates to based on the current ThinkMode.

    Usage:
        engine = ReasoningEngine(llm_adapter)
        result = await engine.think(messages, mode=ThinkMode.DEEP_THINK)
    """

    # Prompts for different modes
    DEEP_THINK_SYSTEM = """You are a deep reasoning engine. Think step by step.

For each step:
1. State your current understanding
2. Identify what you need to figure out next
3. Apply reasoning (logical deduction, calculation, etc.)
4. If uncertain, verify your reasoning from a different angle

After all steps, provide your final answer with a confidence level (0-100%).

Format each step as:
Step N: [thought]
Verification: [how you checked this step]

Final Answer: [your answer]
Confidence: [0-100]%
"""

    PLAN_SYSTEM = """You are a planning engine. Given a task, create a step-by-step execution plan.

For each step, specify:
- What to do (action)
- Why this step is needed
- Expected outcome

Format:
PLAN:
1. [Step description] -> [expected outcome]
2. [Step description] -> [expected outcome]
...

After creating the plan, say READY_TO_EXECUTE.
"""

    VERIFY_SYSTEM = """You are a verification engine. Given a reasoning chain and a final answer,
check for logical errors, incorrect assumptions, or missed edge cases.

If you find errors, explain them. If the reasoning is sound, say VERIFIED.
"""

    def __init__(self, adapter: LLMAdapter, max_think_steps: int = 8) -> None:
        self.adapter = adapter
        self.max_think_steps = max_think_steps

    async def think(
        self,
        messages: list[Message],
        mode: ThinkMode = ThinkMode.REACT,
        tools: list[dict] | None = None,
        **kwargs,
    ) -> ReasoningResult:
        """Execute reasoning in the specified mode.

        For CHAT mode: single LLM call, no tool use.
        For REACT mode: returns a signal for the caller to run the ReAct loop.
        For DEEP_THINK: multi-step reasoning with self-verification.
        For PLAN_EXECUTE: generate a plan, then signal caller to execute steps.
        """
        if mode == ThinkMode.CHAT:
            return await self._chat_mode(messages, **kwargs)
        elif mode == ThinkMode.REACT:
            # ReAct is handled by the main Agent loop
            return ReasoningResult(mode=mode, final_answer="", confidence=0.5)
        elif mode == ThinkMode.DEEP_THINK:
            return await self._deep_think_mode(messages, **kwargs)
        elif mode == ThinkMode.PLAN_EXECUTE:
            return await self._plan_execute_mode(messages, **kwargs)
        else:
            return await self._chat_mode(messages, **kwargs)

    async def _chat_mode(
        self,
        messages: list[Message],
        **kwargs,
    ) -> ReasoningResult:
        """Simple chat mode: single LLM call."""
        resp = await self.adapter.chat(messages, stream=False, **kwargs)
        tokens = 0
        if resp.usage:
            tokens = resp.usage.get("prompt_tokens", 0) + resp.usage.get("completion_tokens", 0)
        return ReasoningResult(
            mode=ThinkMode.CHAT,
            steps=[ThinkStep(step_num=1, thought=resp.content, is_final=True)],
            final_answer=resp.content,
            confidence=0.7,  # Default confidence for direct answers
            total_tokens=tokens,
        )

    async def _deep_think_mode(
        self,
        messages: list[Message],
        **kwargs,
    ) -> ReasoningResult:
        """Deep thinking mode: multi-step reasoning with verification.

        Strategy:
        1. First pass: generate step-by-step reasoning
        2. Second pass: verify the reasoning chain
        3. If verification fails, do a correction pass
        """
        # Step 1: Deep reasoning pass
        think_messages = [Message(role="system", content=self.DEEP_THINK_SYSTEM)]
        think_messages.extend(messages)

        resp = await self.adapter.chat(
            think_messages,
            temperature=0.3,  # Lower temperature for reasoning
            max_tokens=4096,
            **kwargs,
        )

        reasoning_text = resp.content
        tokens = 0
        if resp.usage:
            tokens = resp.usage.get("prompt_tokens", 0) + resp.usage.get("completion_tokens", 0)

        # Parse steps from reasoning text
        steps = self._parse_think_steps(reasoning_text)

        # Step 2: Verification pass
        verify_messages = [
            Message(role="system", content=self.VERIFY_SYSTEM),
            Message(role="user", content=f"Reasoning chain:\n{reasoning_text}\n\nVerify the above reasoning."),
        ]

        try:
            verify_resp = await self.adapter.chat(
                verify_messages,
                temperature=0.0,
                max_tokens=1024,
                **kwargs,
            )
            verify_text = verify_resp.content
            if verify_resp.usage:
                tokens += verify_resp.usage.get("prompt_tokens", 0) + verify_resp.usage.get("completion_tokens", 0)

            # Parse confidence from the reasoning or verification
            confidence = self._extract_confidence(reasoning_text, verify_text)
            is_verified = "VERIFIED" in verify_text.upper() or "correct" in verify_text.lower()

            # Step 3: If not verified, do a correction pass
            if not is_verified and confidence < 0.7:
                correction_messages = [
                    Message(role="system", content=self.DEEP_THINK_SYSTEM),
                    Message(role="user", content=str(messages[-1].content) if messages else ""),
                    Message(role="assistant", content=reasoning_text),
                    Message(role="user", content=f"Verification found issues:\n{verify_text}\n\nPlease correct and re-reason."),
                ]
                correction_resp = await self.adapter.chat(
                    correction_messages,
                    temperature=0.2,
                    max_tokens=4096,
                    **kwargs,
                )
                reasoning_text = correction_resp.content
                if correction_resp.usage:
                    tokens += correction_resp.usage.get("prompt_tokens", 0) + correction_resp.usage.get("completion_tokens", 0)
                steps = self._parse_think_steps(reasoning_text)
                confidence = min(confidence + 0.1, 1.0)  # Slight boost after correction

        except Exception as exc:
            logger.warning("Verification pass failed: %s", exc)
            confidence = 0.5  # Default if verification fails

        # Extract final answer
        final_answer = self._extract_final_answer(reasoning_text)

        return ReasoningResult(
            mode=ThinkMode.DEEP_THINK,
            steps=steps,
            final_answer=final_answer,
            confidence=confidence,
            total_tokens=tokens,
        )

    async def _plan_execute_mode(
        self,
        messages: list[Message],
        **kwargs,
    ) -> ReasoningResult:
        """Plan-then-Execute mode: generate plan first."""
        plan_messages = [Message(role="system", content=self.PLAN_SYSTEM)]
        plan_messages.extend(messages)

        resp = await self.adapter.chat(
            plan_messages,
            temperature=0.3,
            max_tokens=2048,
            **kwargs,
        )

        plan_text = resp.content
        tokens = 0
        if resp.usage:
            tokens = resp.usage.get("prompt_tokens", 0) + resp.usage.get("completion_tokens", 0)

        # Parse plan steps
        steps = self._parse_plan_steps(plan_text)

        return ReasoningResult(
            mode=ThinkMode.PLAN_EXECUTE,
            steps=steps,
            final_answer="",
            confidence=0.6,
            total_tokens=tokens,
            plan=plan_text,
        )

    # -- Parsing helpers --

    @staticmethod
    def _parse_think_steps(text: str) -> list[ThinkStep]:
        """Parse reasoning steps from text."""
        steps = []
        lines = text.split("\n")
        current_thought = ""
        step_num = 0
        for line in lines:
            stripped = line.strip()
            if stripped.lower().startswith("step ") and ":" in stripped:
                if current_thought:
                    step_num += 1
                    steps.append(ThinkStep(
                        step_num=step_num,
                        thought=current_thought.strip(),
                    ))
                # Start new step
                after_colon = stripped.split(":", 1)[1].strip()
                current_thought = after_colon
            elif stripped.lower().startswith(("verification:", "verify:")):
                if current_thought:
                    step_num += 1
                    steps.append(ThinkStep(
                        step_num=step_num,
                        thought=current_thought.strip(),
                    ))
                    current_thought = ""
            elif stripped.lower().startswith("final answer:"):
                if current_thought:
                    step_num += 1
                    steps.append(ThinkStep(
                        step_num=step_num,
                        thought=current_thought.strip(),
                    ))
                    current_thought = ""
                after_colon = stripped.split(":", 1)[1].strip()
                steps.append(ThinkStep(
                    step_num=step_num + 1,
                    thought=after_colon,
                    is_final=True,
                ))
            else:
                current_thought += " " + stripped
        # Catch remaining
        if current_thought.strip() and not steps:
            steps.append(ThinkStep(step_num=1, thought=current_thought.strip(), is_final=True))
        return steps

    @staticmethod
    def _parse_plan_steps(text: str) -> list[ThinkStep]:
        """Parse plan steps from text."""
        steps = []
        lines = text.split("\n")
        for i, line in enumerate(lines, 1):
            stripped = line.strip()
            # Match numbered steps: "1. Do something -> outcome"
            if stripped and len(stripped) > 2:
                # Remove leading number + dot
                content = stripped
                for ch in stripped:
                    if ch.isdigit() or ch in ".: ":
                        content = content[1:]
                    else:
                        break
                content = content.strip()
                if content:
                    steps.append(ThinkStep(
                        step_num=i,
                        thought=content,
                        action="plan_step",
                    ))
        return steps

    @staticmethod
    def _extract_confidence(reasoning_text: str, verify_text: str = "") -> float:
        """Extract confidence score from text."""
        import re
        # Look for "Confidence: 85%" or "confidence: 0.85"
        for text in [reasoning_text, verify_text]:
            match = re.search(r'confidence[:\s]+(\d+)', text, re.IGNORECASE)
            if match:
                val = int(match.group(1))
                if val > 1:  # Percentage format
                    return min(val / 100.0, 1.0)
                return min(val, 1.0)
        return 0.6  # Default

    @staticmethod
    def _extract_final_answer(text: str) -> str:
        """Extract the final answer from reasoning text."""
        lines = text.split("\n")
        for line in lines:
            if line.strip().lower().startswith("final answer:"):
                return line.split(":", 1)[1].strip()
        # Return last non-empty line as fallback
        for line in reversed(lines):
            if line.strip():
                return line.strip()
        return text[:500]

    # -- Auto mode selection --

    @staticmethod
    def suggest_mode(
        user_message: str,
        has_tools: bool = True,
        complexity_score: float | None = None,
    ) -> ThinkMode:
        """Suggest the best thinking mode for a given user message.

        Heuristics:
        - Short/simple questions -> CHAT
        - Questions requiring tools -> REACT
        - Math/logic/proof/reasoning keywords -> DEEP_THINK
        - Multi-step task / "first do X then Y" -> PLAN_EXECUTE
        """
        msg_lower = user_message.lower()

        # Check for deep thinking triggers
        deep_keywords = [
            "prove", "证明", "derive", "推导", "reason about",
            "think step by step", "逐步推理", "分析原因",
            "为什么", "why does", "explain why", "解释为什么",
            "mathematical", "数学", "logical", "逻辑推理",
        ]
        if any(kw in msg_lower for kw in deep_keywords):
            return ThinkMode.DEEP_THINK

        # Check for plan triggers
        plan_keywords = [
            "first", "then", "首先", "然后", "step by step",
            "按照以下步骤", "plan", "计划", "schedule",
            "workflow", "工作流", "pipeline",
        ]
        if any(kw in msg_lower for kw in plan_keywords):
            return ThinkMode.PLAN_EXECUTE

        # Complexity-based
        if complexity_score is not None:
            if complexity_score > 0.8:
                return ThinkMode.DEEP_THINK
            elif complexity_score > 0.5:
                return ThinkMode.PLAN_EXECUTE

        # Short messages -> direct chat
        if len(user_message) < 50 and not has_tools:
            return ThinkMode.CHAT

        # Default to ReAct if tools are available
        if has_tools:
            return ThinkMode.REACT

        return ThinkMode.CHAT
