"""Harness v2: per-task tool packs, compact schemas, DeepSeek model support."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from entelechy.config import AgentConfig, PROVIDER_PRESETS
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
from entelechy.models.llm_adapter import LLMAdapter
from entelechy.tools import register_builtin_tools
from entelechy.tools.registry import ToolRegistry
from entelechy.tools.task_packs import (
    apply_v2_pack,
    compact_tool_schema,
    guidance_for,
    pack_schemas,
    resolve_task_pack,
)


@pytest.fixture()
def registry():
    r = ToolRegistry(AgentConfig().tools)
    register_builtin_tools(r)
    return r


def test_task_packs_are_compact_and_domain_specific(registry):
    budgets = {}
    for key in ("data", "ppt", "document", "paper", "research", "coding", "app", "general"):
        pack = resolve_task_pack(key, registry)
        budgets[key] = pack.schema_tokens
        assert 4 <= len(pack.names) <= 12
        assert pack.schema_tokens < 3000, (key, pack.schema_tokens)
        assert guidance_for(key)
    # v2 is a large reduction from the full catalog (~15k tokens)
    assert budgets["ppt"] < 2500
    assert budgets["data"] < 3000
    ppt_names = resolve_task_pack("ppt", registry).names
    assert "make_pptx" in ppt_names and "artifact_export" in ppt_names
    assert "screen_capture" not in ppt_names
    data_names = resolve_task_pack("data", registry).names
    assert {"analyze_spreadsheet", "run_python_analysis", "make_chart"} <= set(data_names)


def test_custom_runtime_tools_stay_visible_in_pack():
    from entelechy.tools.registry import ToolRegistry

    r = ToolRegistry(AgentConfig().tools)

    @r.register(name="custom_mcp_echo", description="Echo custom MCP tool " * 30, parameters={
        "type": "object", "properties": {"text": {"type": "string", "description": "text " * 60}},
    })
    async def _echo(text: str = ""):
        return {"echo": text}

    pack = resolve_task_pack("data", r)
    assert "custom_mcp_echo" in pack.names
    schema = [s for s in pack_schemas("data", r) if s["function"]["name"] == "custom_mcp_echo"][0]
    assert len(schema["function"]["description"]) <= 260
    assert schema["function"]["parameters"]["properties"]["text"]["type"] == "string"


def test_compact_schema_truncates_prose_but_keeps_types(registry):
    raw = registry.get("make_pptx").to_openai_function()
    compact = compact_tool_schema(registry.get("make_pptx"))
    assert len(compact["function"]["description"]) <= 260
    assert compact["function"]["parameters"]["required"] == raw["function"]["parameters"]["required"]
    assert set(compact["function"]["parameters"]["properties"]) == set(raw["function"]["parameters"]["properties"])


def test_apply_v2_pack_sets_context_and_guidance():
    ctx, prompt = apply_v2_pack("data", {"workspace": "/tmp/ws"}, "BASE PROMPT")
    assert ctx["v2_task_pack"] is True and ctx["task_type"] == "data"
    assert "BASE PROMPT" in prompt and "数据分析工作流" in prompt
    # idempotent guidance injection
    _, prompt2 = apply_v2_pack("data", ctx, prompt)
    assert prompt2.count("数据分析工作流") == 1


@pytest.mark.asyncio
async def test_runner_exposes_only_pack_schemas(registry):
    class _Executor:
        def __init__(self, r):
            self.registry = r

    policy = AgentRuntimePolicy(tool_profile="core")
    runner = NativeAgentRunner(
        store=SimpleNamespace(),
        gateway=lambda *a, **k: None,
        executor=_Executor(registry),
        policy=policy,
        tool_profile="core",
        context={"v2_task_pack": True, "task_type": "ppt"},
    )
    schemas = runner._tool_schemas()  # noqa: SLF001 - direct schema contract test
    names = {s["function"]["name"] for s in schemas}
    assert "make_pptx" in names
    assert "artifact_export" in names
    assert "screen_capture" not in names
    assert "mouse_click" not in names
    assert len(names) <= 8


def test_deepseek_flash_preset_and_context_window():
    preset = PROVIDER_PRESETS["deepseek"]
    assert "deepseek-flash" in preset["models"]
    assert LLMAdapter.window_for_model("deepseek-flash") >= 1_000_000
    assert LLMAdapter.window_for_model("deepseek-v4-flash") >= 1_000_000


@pytest.mark.asyncio
async def test_adapter_gateway_preserves_stream_usage():
    from entelechy.core.model_gateway import AdapterModelGateway
    from entelechy.models.llm_adapter import ReactStreamChunk

    class _Adapter:
        cfg = SimpleNamespace(temperature=0.2, max_tokens=1024, model="deepseek-flash")

        async def chat(self, *args, **kwargs):
            async def _gen():
                yield ReactStreamChunk(text="hello ")
                yield ReactStreamChunk(
                    text="", tool_calls=[], finish_reason="stop",
                    usage={"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150},
                )
            return _gen()

    gateway = AdapterModelGateway(_Adapter())
    resp = await gateway.complete_stream([], tools=None)
    assert resp.content == "hello "
    assert resp.usage["total_tokens"] == 150
    assert resp.model == "deepseek-flash"
