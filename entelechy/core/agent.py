"""ReAct agent core loop."""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass

from entelechy.config import AgentConfig
from entelechy.core.executor import Executor
from entelechy.core.planner import Planner
from entelechy.core.subagent import SubAgent
from entelechy.core.subagent import SubAgentResult
from entelechy.evolution.anti_pattern import AntiPatternLibrary
from entelechy.harness import HarnessRegistry
from entelechy.models.llm_adapter import LLMAdapter, Message
from entelechy.tools import register_builtin_tools
from entelechy.tools.registry import ToolRegistry, ToolSpec

logger = logging.getLogger(__name__)


@dataclass
class AgentResult:
    """Final result of a ReAct agent run."""

    answer: str
    iterations: int
    tool_calls: list[dict]
    trace: list[dict]  # Full trajectory for skill extraction


class ReActAgent:
    """Self-evolving agent using the ReAct loop (Thought → Action → Observation)."""

    SYSTEM_PROMPT_TEMPLATE = (
        "You are an intelligent agent that solves tasks by thinking step by step and using tools.\n"
        "Available tools:\n{tools}\n\n"
        "{{SKILLS_CONTEXT}}\n"
        "{{MEMORY_CONTEXT}}\n\n"
        "Respond in the following format:\n"
        "Thought: <your reasoning about what to do next>\n"
        "Action: ```json\n"
        '{{"tool": "<tool_name>", "arguments": {{...}}}}\n'
        "```\n\n"
        "When you have the final answer, respond with:\n"
        "Thought: <your reasoning>\n"
        "Finish: <your final answer>\n\n"
        "Current task: {task}\n"
    )

    def __init__(
        self,
        config: AgentConfig,
        tool_registry: ToolRegistry | None = None,
        memory=None,
        anti_pattern_lib: AntiPatternLibrary | None = None,
        harness: HarnessRegistry | None = None,
    ) -> None:
        self.config = config
        self.llm = LLMAdapter(config)
        if tool_registry is not None:
            self.registry = tool_registry
        else:
            self.registry = ToolRegistry(config.tools)
            register_builtin_tools(self.registry)
        self.planner = Planner(self.llm, config)
        self.executor = Executor(self.registry, config)
        self.memory = memory
        self.anti_pattern_lib = anti_pattern_lib
        self.harness = harness

    async def run(self, user_input: str) -> AgentResult:
        """Run the ReAct loop on *user_input* and return the final answer."""
        trace: list[dict] = []
        tool_calls: list[dict] = []
        iterations = 0
        max_iter = self.config.max_react_iterations

        tools_desc = self.registry.get_tool_schemas_json()
        # Placeholder slots for future memory / evolution modules
        skills_context = "Skills context: (none yet)"  # {{SKILLS_CONTEXT}} slot
        memory_context = "Memory context: (none yet)"  # {{MEMORY_CONTEXT}} slot

        system_prompt = self.SYSTEM_PROMPT_TEMPLATE.format(
            tools=tools_desc,
            skills_context=skills_context,
            memory_context=memory_context,
            task=user_input,
        )

        messages: list[Message] = [
            Message(role="system", content=system_prompt),
            Message(role="user", content=f"Task: {user_input}"),
        ]

        try:
            while iterations < max_iter:
                iterations += 1
                logger.debug("ReAct iteration %d/%d", iterations, max_iter)

                resp = await self.llm.chat(messages, temperature=0.7, max_tokens=2048)
                llm_content = resp.content.strip()

                thought, action_type, action_content = self._parse_response(llm_content)
                trace.append({
                    "iteration": iterations,
                    "raw_response": llm_content,
                    "thought": thought,
                    "action_type": action_type,
                    "action_content": action_content,
                })

                if action_type == "finish":
                    messages.append(Message(role="assistant", content=llm_content))
                    final_answer = action_content

                    if self.memory and hasattr(self.memory, "meta_cognitive"):
                        confidence_estimate = self.memory.meta_cognitive.extract_confidence(final_answer)
                        try:
                            episode_id = await self.memory.add_episode(
                                user_input, final_answer, trace, success=True
                            )
                            await self.memory.track_uncertainty(
                                user_input, final_answer, confidence_estimate, episode_id
                            )
                        except Exception as exc:
                            logger.warning("Failed to track uncertainty: %s", exc)

                    return AgentResult(
                        answer=final_answer,
                        iterations=iterations,
                        tool_calls=tool_calls,
                        trace=trace,
                    )

                if action_type == "action":
                    tool_name, _ = self._parse_tool_call(action_content)
                    tool_calls.append({
                        "tool": tool_name,
                        "arguments": _,
                        "iteration": iterations,
                    })

                    # 1. Anti-pattern check (negative immunity)
                    if self.anti_pattern_lib:
                        match = await self.anti_pattern_lib.check_before_action(action_content, {"task": user_input})
                        if match:
                            observation = (
                                f"Anti-pattern detected! {match.pattern}. "
                                f"Instead: {match.correct_approach}"
                            )
                            trace[-1]["anti_pattern_blocked"] = match.pattern_id
                            messages.append(Message(role="assistant", content=llm_content))
                            messages.append(Message(role="user", content=observation))
                            continue

                    # 2. Harness constraint check (behavioral boundaries)
                    if self.harness is not None:
                        harness_result = await self.harness.check_all(
                            action_content,
                            {"task": user_input, "tool": tool_name or "", "arguments": _},
                        )
                        if not harness_result.passed:
                            self.harness.log_audit(
                                "tool_violation",
                                {"result": "denied", "violations": [v.constraint for v in harness_result.violations]},
                            )
                            observation = f"Harness violation: {harness_result.violations[0].message}"
                            trace[-1]["observation"] = observation
                            messages.append(Message(role="assistant", content=llm_content))
                            messages.append(Message(role="user", content=observation))
                            continue

                    exec_result = await self.executor.execute_step(
                        action_content,
                        context={"task": user_input},
                    )
                    if exec_result.success:
                        observation = (
                            f"Observation: {json.dumps(exec_result.output, ensure_ascii=False)}"
                        )
                    else:
                        observation = f"Error: {exec_result.error}"

                    trace[-1]["observation"] = observation
                    messages.append(Message(role="assistant", content=llm_content))
                    messages.append(Message(role="user", content=observation))
                    continue

                # Unknown / unparseable format – treat as implicit finish
                messages.append(Message(role="assistant", content=llm_content))
                return AgentResult(
                    answer=llm_content,
                    iterations=iterations,
                    tool_calls=tool_calls,
                    trace=trace,
                )

            # Max iterations exceeded
            return AgentResult(
                answer="Maximum iterations reached without a final answer.",
                iterations=iterations,
                tool_calls=tool_calls,
                trace=trace,
            )
        except Exception as exc:
            logger.exception("ReAct loop failed: %s", exc)
            return AgentResult(
                answer=f"Agent error: {exc}",
                iterations=iterations,
                tool_calls=tool_calls,
                trace=trace,
            )

    def _parse_response(self, content: str) -> tuple[str, str, str]:
        """Extract Thought, Action-type and payload from LLM output."""
        thought = ""
        action_type = "unknown"
        action_content = content

        thought_match = re.search(
            r"Thought:\s*(.*?)(?=\n(?:Action|Finish):)",
            content,
            re.DOTALL | re.IGNORECASE,
        )
        if thought_match:
            thought = thought_match.group(1).strip()

        action_match = re.search(r"Action:\s*(.*)", content, re.DOTALL | re.IGNORECASE)
        if action_match:
            action_type = "action"
            action_content = action_match.group(1).strip()
            action_content = re.sub(r"```(?:json)?\s*", "", action_content)
            action_content = action_content.replace("```", "").strip()
            return thought, action_type, action_content

        finish_match = re.search(r"Finish:\s*(.*)", content, re.DOTALL | re.IGNORECASE)
        if finish_match:
            action_type = "finish"
            action_content = finish_match.group(1).strip()
            return thought, action_type, action_content

        return thought, action_type, action_content

    def _parse_tool_call(self, content: str) -> tuple[str | None, dict]:
        """Parse {"tool": "...", "arguments": {...}} from raw text."""
        start = content.find("{")
        end = content.rfind("}")
        if start != -1 and end != -1 and end > start:
            try:
                data = json.loads(content[start : end + 1])
                return data.get("tool"), data.get("arguments", {})
            except json.JSONDecodeError:
                pass
        return None, {}

    async def create_subagent(self, name: str, task: str, tools: list[str]) -> SubAgent:
        """Create a contained sub-agent with restricted tools."""
        subagent = SubAgent(name, task, tools, self, self.config)
        self._register_subagent_tool(subagent)
        return subagent

    async def delegate(self, subagent: SubAgent, sub_task: str) -> SubAgentResult:
        """Delegate a sub-task to a sub-agent and integrate result."""
        return await subagent.run(sub_task)

    def _register_subagent_tool(self, subagent: SubAgent) -> None:
        """Register a sub-agent as a callable tool in the parent registry."""

        async def _handler(sub_task: str, context=None):
            return await subagent.run(sub_task)

        spec = ToolSpec(
            name=f"subagent_{subagent.name}",
            description=f"Delegate sub-tasks to sub-agent '{subagent.name}': {subagent.task_description}",
            parameters={
                "type": "object",
                "properties": {
                    "sub_task": {
                        "type": "string",
                        "description": "The sub-task to delegate to this sub-agent",
                    },
                },
                "required": ["sub_task"],
            },
            handler=_handler,
            category="subagent",
        )
        self.registry.register_spec(spec)

    async def close(self) -> None:
        await self.llm.close()

    async def __aenter__(self) -> ReActAgent:
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        await self.close()
