"""C1: task-driven auto-loading of skills and MCP tools.

The runner used to inject only explicit memories; skills had to be discovered
by the model via ``skill_search`` and MCP tools were merely present in the
schema.  This module matches the task text against local skill definitions and
registered MCP tools, and produces a compact context block (bounded) so the
right know-how is available from the first model call.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_ASCII_WORD_RE = re.compile(r"[a-z0-9_]{2,}")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_CAPABILITY_TEXT_LIMIT = 3200


def _terms(text: str) -> set[str]:
    lowered = str(text or "").lower()
    terms = set(_ASCII_WORD_RE.findall(lowered))
    for run in _CJK_RUN_RE.findall(lowered):
        if len(run) <= 4:
            terms.add(run)
        for i in range(len(run) - 1):
            terms.add(run[i:i + 2])
    return terms


def _overlap_score(query_terms: set[str], text: str) -> float:
    hay_terms = _terms(text)
    if not query_terms or not hay_terms:
        return 0.0
    hits = query_terms & hay_terms
    if not hits:
        return 0.0
    # Longer matches are stronger evidence than single bigrams.
    return sum(1.0 + 0.25 * (len(t) - 2) for t in hits if len(t) >= 2)


def _skill_excerpt(path_text: str, limit: int = 700) -> str:
    if not path_text:
        return ""
    path = Path(path_text)
    candidates = [path / "SKILL.md", path] if path.is_dir() else [path]
    for cand in candidates:
        try:
            if cand.is_file():
                text = cand.read_text(encoding="utf-8", errors="replace").strip()
                return text[:limit]
        except OSError:
            continue
    return ""


def match_skills(task: str, *, workspace: str | None = None, limit: int = 2) -> list[dict[str, Any]]:
    """Return top local skills whose triggers/description match the task."""
    if not str(task or "").strip():
        return []
    try:
        from entelechy.skills.marketplace import SkillMarketplace

        items = SkillMarketplace(workspace=workspace).list_local()
    except Exception:  # noqa: BLE001
        logger.debug("skill marketplace discovery failed", exc_info=True)
        return []
    q_terms = _terms(task)
    if not q_terms:
        return []
    scored: list[tuple[float, Any]] = []
    for item in items:
        score = 0.0
        # Explicit trigger phrases are the strongest signal.
        for trigger in item.triggers or []:
            trig = str(trigger).strip().lower()
            if trig and len(trig) >= 2 and trig in str(task).lower():
                score += 5.0
        score += _overlap_score(q_terms, f"{item.name} {item.description} {' '.join(item.triggers or [])}")
        if score >= 3.0:
            scored.append((score, item))
    scored.sort(key=lambda pair: (-pair[0], pair[1].name))
    out: list[dict[str, Any]] = []
    for score, item in scored[: max(1, int(limit))]:
        out.append({
            "name": item.name,
            "description": item.description,
            "source": item.source,
            "category": getattr(item, "category", ""),
            "path": item.path,
            "score": round(score, 2),
            "excerpt": _skill_excerpt(item.path),
        })
    return out


def match_mcp_tools(task: str, *, registry: Any = None, limit: int = 4) -> list[dict[str, Any]]:
    """Match registered MCP-sourced tools against the task."""
    if registry is None or not str(task or "").strip():
        return []
    q_terms = _terms(task)
    if not q_terms:
        return []
    try:
        specs = list(registry.list_tools())
    except Exception:  # noqa: BLE001
        return []
    scored: list[tuple[float, Any]] = []
    for spec in specs:
        source = str(getattr(spec, "source", "") or "").lower()
        category = str(getattr(spec, "category", "") or "").lower()
        name = str(getattr(spec, "name", "") or "")
        if not (source == "mcp" or category == "mcp" or name.startswith("mcp_")):
            continue
        desc = str(getattr(spec, "description", "") or "")
        score = _overlap_score(q_terms, f"{name} {desc}")
        if score >= 2.0:
            scored.append((score, spec))
    scored.sort(key=lambda pair: (-pair[0], getattr(pair[1], "name", "")))
    return [
        {
            "name": getattr(spec, "name", ""),
            "description": str(getattr(spec, "description", "") or "")[:240],
            "category": str(getattr(spec, "category", "") or "mcp"),
            "score": round(score, 2),
        }
        for score, spec in scored[: max(1, int(limit))]
    ]


def build_capability_context(
    task: str, *, workspace: str | None = None, registry: Any = None
) -> dict[str, Any]:
    """Build the compact auto-loaded capability context for a run."""
    skills = match_skills(task, workspace=workspace)
    mcp_tools = match_mcp_tools(task, registry=registry)
    parts: list[str] = []
    if skills:
        lines = ["【自动匹配到的技能（按任务描述加载，优先遵循其方法/脚本）】"]
        for item in skills:
            line = f"- {item['name']}（{item['source']}）：{item['description'][:160]}"
            if item.get("excerpt"):
                excerpt = item["excerpt"].replace("\r", "")
                line += f"\n  SKILL 摘录：\n{excerpt}"
            line += f"\n  如需执行该技能，可调用 skill_run(name=\"{item['name']}\")。"
            lines.append(line)
        parts.append("\n".join(lines))
    if mcp_tools:
        lines = ["【相关 MCP 工具（已连接，可直接调用）】"]
        for tool in mcp_tools:
            lines.append(f"- {tool['name']}：{tool['description']}")
        parts.append("\n".join(lines))
    text = "\n\n".join(parts)
    if len(text) > _CAPABILITY_TEXT_LIMIT:
        text = text[:_CAPABILITY_TEXT_LIMIT] + "\n…（技能上下文已截断）"
    return {
        "skills": [
            {k: v for k, v in item.items() if k != "excerpt"} for item in skills
        ],
        "mcp_tools": mcp_tools,
        "text": text,
    }
