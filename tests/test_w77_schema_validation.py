"""W77 / P2-10 工具 schema 校验覆盖。"""
from __future__ import annotations

import pytest

from entelechy.config import AgentConfig
from entelechy.core.executor import Executor
from entelechy.tools.registry import ToolRegistry
from entelechy.tools.schema_validation import (
    format_validation_errors,
    validate_arguments,
)


def test_validate_arguments_types_required_enum_and_nested():
    schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "minLength": 1},
            "limit": {"type": "integer", "minimum": 1, "maximum": 10},
            "mode": {"type": "string", "enum": ["read", "write"]},
            "tags": {"type": "array", "items": {"type": "string"}},
            "options": {
                "type": "object",
                "properties": {"deep": {"type": "boolean"}},
                "additionalProperties": False,
            },
        },
        "required": ["path"],
    }
    assert validate_arguments(schema, {"path": "a.md"}) == []
    assert validate_arguments(schema, {"path": "a.md", "limit": 3, "mode": "read", "tags": ["x"], "options": {"deep": True}}) == []

    errors = validate_arguments(schema, {})
    assert any("path" in e and "required" in e for e in errors)
    errors = validate_arguments(schema, {"path": "a", "limit": True})
    assert any("limit" in e and "expected integer" in e for e in errors)
    errors = validate_arguments(schema, {"path": "a", "limit": 0})
    assert any("limit" in e and "minimum" in e for e in errors)
    errors = validate_arguments(schema, {"path": "a", "mode": "delete"})
    assert any("mode" in e and "must be one of" in e for e in errors)
    errors = validate_arguments(schema, {"path": "a", "tags": ["ok", 3]})
    assert any("tags[1]" in e for e in errors)
    errors = validate_arguments(schema, {"path": "a", "options": {"unknown": 1}})
    assert any("options.unknown" in e and "unexpected" in e for e in errors)
    errors = validate_arguments(schema, {"path": ""})
    assert any("minLength" in e for e in errors)
    assert validate_arguments(schema, "not-an-object")
    assert validate_arguments({}, {"anything": 1}) == []


def test_format_validation_errors_truncates():
    message = format_validation_errors("demo", [f"e{i}" for i in range(8)], limit=3)
    assert "demo" in message and "e0" in message and "+5 more" in message


@pytest.mark.asyncio
async def test_executor_rejects_invalid_arguments_before_handler():
    cfg = AgentConfig()
    registry = ToolRegistry(cfg.tools)
    calls = []

    @registry.register(
        name="p2_echo",
        description="echo",
        parameters={
            "type": "object",
            "properties": {"text": {"type": "string"}, "count": {"type": "integer"}},
            "required": ["text"],
        },
        source="custom",
    )
    async def _echo(text: str, count: int = 1, context=None):
        calls.append((text, count))
        return {"echo": text, "count": count}

    executor = Executor(registry, cfg)
    missing = await executor.execute_tool("p2_echo", {})
    assert missing.success is False and "required field missing" in (missing.error or "")
    wrong = await executor.execute_tool("p2_echo", {"text": "hi", "count": "many"})
    assert wrong.success is False and "expected integer" in (wrong.error or "")
    assert calls == []
    ok = await executor.execute_tool("p2_echo", {"text": "hi", "count": 2})
    assert ok.success is True and ok.output == {"echo": "hi", "count": 2}
    assert calls == [("hi", 2)]
