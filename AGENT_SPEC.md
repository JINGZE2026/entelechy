# Entelechy Coordination Spec

## User Goal
Build a self-evolving AI Agent system called "Entelechy" with dual-engine architecture: Memory + Skill Evolution, featuring autonomous memory and skill evolution.

## Architecture Overview

```
entelechy/
├── core/         # ReAct loop, planner, executor
├── memory/       # Working, episodic, skill memory
├── evolution/    # Skill extraction, optimization, reflection
├── tools/        # Plugin tool registry (Phase 1 DONE)
├── models/       # LLM adapter (Phase 1 DONE)
├── config.py     # Pydantic config (Phase 1 DONE)
├── main.py       # CLI entry
└── skills/       # Auto-generated skill docs
```

## Shared Contracts (Phase 1 Established)

### Config (`entelechy.config.AgentConfig`)
- All configs are Pydantic BaseModels with validation
- `from_env()` loads defaults; `from_file(path)` loads JSON

### LLM Adapter (`entelechy.models.llm_adapter.LLMAdapter`)
- Constructor: `LLMAdapter(config: AgentConfig)`
- `await adapter.chat(messages: list[Message], stream=False, **overrides) -> LLMResponse`
- `await adapter.judge(prompt, scoring_criteria, **overrides) -> dict`
- Supports OpenAI-compatible API via httpx
- Always `await adapter.close()` or use async context manager

### Tool Registry (`entelechy.tools.registry.ToolRegistry`)
- Constructor: `ToolRegistry(tool_config: ToolConfig)`
- `@registry.register(name, description, parameters, ...)` decorator
- `await registry.execute(name, arguments, context, user_confirmed) -> dict`
- Returns `{"success": bool, "result": Any, "error": str|None}`
- `register_builtin_tools(registry)` registers all built-ins

## Task Slices

| Phase | Owner | Files | Depends On |
|-------|-------|-------|-----------|
| Phase 1 | Main Agent | config, llm_adapter, tools/* | None (DONE) |
| Phase 2 | Subagent A | core/agent.py, core/planner.py, core/executor.py, main.py (basic CLI) | Phase 1 |
| Phase 3 | Subagent B | memory/working_memory.py, memory/episodic_store.py, memory/skill_memory.py | Phase 1 |
| Phase 4 | Subagent C | evolution/skill_extractor.py, evolution/reflection_engine.py | Phase 2, 3 |
| Phase 5 | Main Agent | evolution/skill_optimizer.py, eval/guardrails.py, evolution/scheduler.py | Phase 4 |
| Phase 6 | Subagent D | main.py (rich TUI), core/agent.py (display hooks) | Phase 2-5 |

## Interface Rules

- **Memory** modules must NOT import `core` (avoid circular deps).
- **Evolution** modules can import `memory` and `models` but not `core`.
- **Core** imports `memory`, `tools`, `models`, `evolution`.
- All async functions must handle exceptions gracefully.
- Use `logger = logging.getLogger(__name__)` everywhere.
