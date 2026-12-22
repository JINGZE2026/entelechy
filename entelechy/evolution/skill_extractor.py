"""Skill extractor: automatically extract reusable skills from successful trajectories."""
from __future__ import annotations

import json
import logging
import re

from entelechy.config import EvolutionConfig
from entelechy.core.result import AgentResult
from entelechy.evolution.promotion_gate import SkillCandidate
from entelechy.memory.skill_memory import SkillMemory, SkillRecord
from entelechy.models.llm_adapter import LLMAdapter, Message

logger = logging.getLogger(__name__)


EXTRACTION_PROMPT_TEMPLATE = """You are an expert skill documentation writer.

Given a successful task trajectory, generate a concise SKILL.md document that captures the reusable procedure.

## User Request
{query}

## Trajectory
{trajectory}

## Instructions
Return one JSON object only.  It must contain: name, content, preconditions,
plan, tools, validators, permissions and fallback.  ``content`` must be a
human-readable SKILL.md; the other fields are the executable release contract.
Use arrays for every plural field.  Do not propose a permission not present in
the trajectory.  Give a safe, explicit fallback action."""


class SkillExtractor:
    """Extracts reusable skills from successful agent trajectories."""

    def __init__(
        self,
        llm_adapter: LLMAdapter,
        skill_memory: SkillMemory,
        config: EvolutionConfig,
    ) -> None:
        self.llm_adapter = llm_adapter
        self.skill_memory = skill_memory
        self.config = config

    async def should_extract(self, agent_result: AgentResult) -> bool:
        """Return True if the task is complex enough and successful."""
        # Check for errors in trace
        if self._has_errors(agent_result):
            return False

        # Use LLM-as-Judge for complexity scoring
        trajectory_text = self._format_trajectory(agent_result)
        scoring_criteria = (
            "Evaluate the complexity of this task trajectory on a scale of 1-10. "
            "Consider: number of steps, tool variety, reasoning depth, and domain knowledge required."
        )
        try:
            judge_result = await self.llm_adapter.judge(
                prompt=f"Task: {trajectory_text}",
                scoring_criteria=scoring_criteria,
            )
            score = judge_result.get("score", 0.0)
            normalized = score / 10.0
            logger.debug(
                "Skill extraction complexity score: %.2f (threshold: %.2f)",
                normalized,
                self.config.complexity_threshold,
            )
            return normalized > self.config.complexity_threshold
        except Exception as exc:
            logger.exception("Complexity judging failed: %s", exc)
            return False

    async def extract(
        self, agent_result: AgentResult, original_query: str
    ) -> SkillCandidate | SkillRecord | None:
        """Extract a skill proposal; publication is delegated to PromotionGate."""
        try:
            skill_name = self._generate_skill_name(original_query, agent_result.trace)
            trajectory_text = self._format_trajectory(agent_result)

            prompt = EXTRACTION_PROMPT_TEMPLATE.format(
                query=original_query,
                trajectory=trajectory_text,
            )

            messages = [
                Message(role="system", content="You are a skill documentation writer."),
                Message(role="user", content=prompt),
            ]
            cfg = getattr(self.llm_adapter, "cfg", None)
            max_tokens = getattr(cfg, "max_tokens", 2048)
            resp = await self.llm_adapter.chat(
                messages, temperature=0.3,
                max_tokens=max_tokens,
            )
            raw = self._clean_response(resp.content)
            try:
                data = self._parse_json_object(raw)
            except json.JSONDecodeError:
                # Older/local models often return the requested SKILL.md rather
                # than the newer JSON release contract. Keep that integration
                # working while the JSON protocol remains the secure default.
                return self._extract_legacy_markdown(raw, agent_result, original_query, skill_name)
            if not isinstance(data, dict):
                raise ValueError("skill extraction response must be a JSON object")
            data["name"] = self._generate_skill_name(str(data.get("name") or skill_name), agent_result.trace)
            data["content"] = str(data.get("content") or raw)
            tool_names = self._tool_names(agent_result)
            data["preconditions"] = self._as_list(data.get("preconditions")) or [
                "task input and required context are available"
            ]
            data["plan"] = self._as_list(data.get("plan")) or [
                "follow the documented procedure", "verify the resulting output"
            ]
            data["tools"] = self._as_list(data.get("tools")) or tool_names
            data["validators"] = self._as_list(data.get("validators")) or [
                "verify output against the task requirements"
            ]
            data["permissions"] = self._as_list(data.get("permissions")) or [
                "read:provided_context"
            ]
            data["fallback"] = str(data.get("fallback") or "stop and request human review")
            data["source_task_id"] = str(data.get("source_task_id") or "") or None
            data["evidence_ids"] = list(data.get("evidence_ids") or [])
            candidate = SkillCandidate.from_dict(data)
            logger.info("Extracted isolated skill candidate '%s' from query: %s", candidate.name, original_query)
            return candidate
        except Exception as exc:
            logger.exception("Skill extraction failed: %s", exc)
            return None

    @staticmethod
    def _clean_response(content: str) -> str:
        """Remove an optional Markdown code fence without damaging content."""
        text = (content or "").strip()
        match = re.fullmatch(r"```(?:json|markdown|md)?\s*([\s\S]*?)\s*```", text, re.IGNORECASE)
        return match.group(1).strip() if match else text

    @staticmethod
    def _parse_json_object(text: str) -> dict:
        """Parse JSON even when a model adds a short prose wrapper."""
        try:
            value = json.loads(text)
            if isinstance(value, dict):
                return value
        except json.JSONDecodeError:
            pass
        start = text.find("{")
        if start < 0:
            raise json.JSONDecodeError("no JSON object", text, 0)
        depth = 0
        in_string = False
        escaped = False
        for index in range(start, len(text)):
            char = text[index]
            if escaped:
                escaped = False
                continue
            if char == "\\" and in_string:
                escaped = True
                continue
            if char == '"':
                in_string = not in_string
                continue
            if in_string:
                continue
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    value = json.loads(text[start : index + 1])
                    if isinstance(value, dict):
                        return value
                    break
        raise json.JSONDecodeError("no JSON object", text, start)

    @staticmethod
    def _as_list(value) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [value.strip()] if value.strip() else []
        if isinstance(value, (list, tuple, set)):
            return [str(item).strip() for item in value if str(item).strip()]
        return [str(value).strip()] if str(value).strip() else []

    @classmethod
    def _tool_names(cls, agent_result: AgentResult) -> list[str]:
        names: list[str] = []
        for call in agent_result.tool_calls or []:
            if isinstance(call, dict):
                name = call.get("tool") or call.get("name")
            else:
                name = getattr(call, "tool", None) or getattr(call, "name", None)
            if name and str(name) not in names:
                names.append(str(name))
        return names

    def _extract_legacy_markdown(
        self,
        content: str,
        agent_result: AgentResult,
        original_query: str,
        skill_name: str,
    ) -> SkillCandidate:
        """Route legacy Markdown responses into the isolated candidate area.

        Older/local models sometimes return raw SKILL.md instead of the JSON
        release contract.  This path must never bypass the promotion gate by
        writing directly into active SkillMemory.
        """
        content = content.strip()
        if not content:
            raise ValueError("empty skill extraction response")
        name = self._generate_skill_name(skill_name, agent_result.trace)
        return SkillCandidate(
            name=name,
            content=content,
            preconditions=["task input and required context are available"],
            plan=["follow the documented procedure", "verify the resulting output"],
            tools=self._tool_names(agent_result),
            validators=["verify output against the task requirements"],
            permissions=["read:provided_context"],
            fallback="stop and request human review",
            source_task_id=None,
            evidence_ids=[],
        )

    def _generate_skill_name(self, query: str, trace: list[dict]) -> str:
        """Generate a kebab-case skill name from the query."""
        # Take first ~8 words to keep name reasonable
        words = query.split()[:8]
        slug = "-".join(words)
        # Lowercase, replace non-alphanumeric with hyphens, collapse multiple hyphens
        slug = slug.lower()
        slug = re.sub(r"[^a-z0-9\-]+", "-", slug)
        slug = re.sub(r"-+", "-", slug)
        slug = slug.strip("-")
        if not slug:
            slug = "extracted-skill"
        return slug

    def _has_errors(self, agent_result: AgentResult) -> bool:
        """Check if any trace entry contains an error observation."""
        for entry in agent_result.trace:
            obs = entry.get("observation", "")
            if isinstance(obs, str) and obs.startswith("Error:"):
                return True
        if "error" in agent_result.answer.lower() or "failed" in agent_result.answer.lower():
            return True
        return False

    def _format_trajectory(self, agent_result: AgentResult) -> str:
        """Format the agent trace into a readable string."""
        lines: list[str] = []
        lines.append(f"Answer: {agent_result.answer}")
        lines.append(f"Iterations: {agent_result.iterations}")
        lines.append(f"Tool calls: {json.dumps(agent_result.tool_calls, ensure_ascii=False)}")
        lines.append("")
        for entry in agent_result.trace:
            lines.append(f"--- Iteration {entry.get('iteration', '?')} ---")
            lines.append(f"Thought: {entry.get('thought', '')}")
            lines.append(f"Action Type: {entry.get('action_type', '')}")
            lines.append(f"Action Content: {entry.get('action_content', '')}")
            if "observation" in entry:
                lines.append(f"Observation: {entry['observation']}")
            lines.append("")
        return "\n".join(lines)
