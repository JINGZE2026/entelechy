"""ReAct agent core loop."""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass

from entelechy.config import AgentConfig
from entelechy.core.executor import Executor
from entelechy.core.planner import Planner
from entelechy.models.llm_adapter import LLMAdapter, Message
from entelechy.tools import register_builtin_tools
from entelechy.tools.registry import ToolRegistry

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

    def __init__(self, config: AgentConfig) -> None:
        self.config = config
        self.llm = LLMAdapter(config)
        self.registry = ToolRegistry(config.tools)
        register_builtin_tools(self.registry)
        self.planner = Planner(self.llm, config)
        self.executor = Executor(self.registry, config)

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
                    return AgentResult(
                        answer=action_content,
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

    async def close(self) -> None:
        await self.llm.close()

    async def __aenter__(self) -> ReActAgent:
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        await self.close()
