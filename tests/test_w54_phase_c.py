"""W54 / Phase C (v1.0): C1–C7 parity items.

C1 skill/MCP auto-loading, C2 layered memory + self-editing memory tools,
C3 sub-agent progress propagation, C4 markitdown/docling document parsing,
C5 duplicate-generation suppression + deliverable persistence, C6 metrics
events/SSE mapping, C7 task-based model routing.
"""
from __future__ import annotations

import asyncio
import json
import sys
import types
import uuid
from pathlib import Path

import pytest

from entelechy.config import AgentConfig
from entelechy.core.executor import ExecutionResult
from entelechy.core.model_gateway import ModelResponse
from entelechy.core.run_store import RunStore
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
from entelechy.models.llm_adapter import ToolCall
from entelechy.tools import register_builtin_tools
from entelechy.tools.registry import ToolRegistry


@pytest.fixture
def registry() -> ToolRegistry:
    cfg = AgentConfig()
    reg = ToolRegistry(cfg.tools)
    register_builtin_tools(reg)
    return reg


class _Gateway:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0
        self.messages_seen = []

    async def complete(self, messages, tools=None):
        self.messages_seen.append(list(messages))
        if tools is None:
            return ModelResponse(content="SUMMARY")
        resp = self.responses[min(self.calls, len(self.responses) - 1)]
        self.calls += 1
        if callable(resp):
            return await resp(messages, tools)
        return resp


class _DummyRegistry:
    def to_openai_functions(self, *args, **kwargs):
        return [{
            "type": "function",
            "function": {"name": "demo", "parameters": {"type": "object", "properties": {}}},
        }]


class _Executor:
    def __init__(self, handler=None):
        self.calls = []
        self.handler = handler
        self.registry = _DummyRegistry()

    async def execute_tool(self, tool_name, arguments, context=None):
        self.calls.append((tool_name, arguments))
        if self.handler is not None:
            out = self.handler(tool_name, arguments)
            if out is not None:
                return ExecutionResult(True, out, tool_name, None)
        return ExecutionResult(True, {"success": True, "tool": tool_name}, tool_name, None)


def _tc(name: str, args: dict | None = None, id_: str = "c1"):
    return ToolCall(id=id_, name=name, arguments=json.dumps(args or {}))


# --------------------------------------------------------------------------- C1


class TestCapabilityBootstrap:
    def test_match_skills_autoloads_workspace_skill(self, tmp_path):
        from entelechy.core.capability_bootstrap import build_capability_context

        skill_dir = tmp_path / ".entelechy" / "skills" / "weekly-report"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            "---\nname: weekly-report\ndescription: 生成团队周报的标准流程\ntriggers: 周报, 团队周报\n---\n"
            "# 周报技能\n步骤一：汇总本周完成项。\n步骤二：列出下周计划。\n",
            encoding="utf-8",
        )
        ctx = build_capability_context("请帮我生成一份团队周报", workspace=str(tmp_path))
        names = [s["name"] for s in ctx["skills"]]
        assert "weekly-report" in names
        assert "自动匹配到的技能" in ctx["text"]
        assert "步骤一" in ctx["text"]
        # Unrelated task should not inject it.
        unrelated = build_capability_context("计算 23 * 19", workspace=str(tmp_path))
        assert "weekly-report" not in [s["name"] for s in unrelated["skills"]]

    def test_match_mcp_tools_scores_only_mcp_sources(self):
        from entelechy.core.capability_bootstrap import match_mcp_tools

        specs = [
            types.SimpleNamespace(name="mcp_crm_search", description="查询 CRM 客户 数据", category="mcp", source="mcp"),
            types.SimpleNamespace(name="file_read", description="查询文件", category="filesystem", source="builtin"),
        ]
        fake_registry = types.SimpleNamespace(list_tools=lambda: specs)
        matches = match_mcp_tools("帮我查询 CRM 客户 的详细数据", registry=fake_registry)
        assert [m["name"] for m in matches] == ["mcp_crm_search"]

    def test_runner_injects_capability_context(self, tmp_path):
        gateway = _Gateway([ModelResponse(content="done")])
        runner = NativeAgentRunner(
            store=RunStore(tmp_path / "c1.db"),
            gateway=gateway,
            executor=_Executor(),
            policy=AgentRuntimePolicy(max_iterations=5, max_tool_calls=5, compress_at_tokens=0),
            context={"capability_context_text": "CAP_MARKER_技能信息"},
        )
        result = asyncio.run(runner.run("做个任务", session_id="s1"))
        assert result.status == "succeeded"
        first = "\n".join(str(getattr(m, "content", "")) for m in gateway.messages_seen[0])
        assert "CAP_MARKER_技能信息" in first


# --------------------------------------------------------------------------- C2


class TestLayeredMemory:
    def test_layered_memory_combines_explicit_and_episodes(self, tmp_path):
        from entelechy.core.memory_bootstrap import build_layered_memory
        from entelechy.memory.episodic_store import EpisodicStore

        db = tmp_path / "mem.db"
        store = EpisodicStore(str(db))
        asyncio.run(store.add_episode(
            "quarterly sales report coffee chain",
            "Generated the quarterly sales report with 3 charts",
            [],
            success=True,
        ))
        layered = asyncio.run(build_layered_memory(
            "quarterly sales report coffee chain",
            explicit_text="用户偏好：正式语气",
            db_path=str(db),
        ))
        assert "显式记忆" in layered["text"]
        assert "用户偏好" in layered["text"]
        assert layered["episodes"] >= 1
        assert "情景记忆" in layered["text"]

    def test_memory_tools_remember_search_forget(self, tmp_path, monkeypatch):
        from entelechy.memory.explicit_memory import ExplicitMemoryStore
        from entelechy.tools import memory_tools

        store = ExplicitMemoryStore(str(tmp_path / "explicit.db"))
        monkeypatch.setattr(memory_tools, "_store", lambda: store)

        saved = asyncio.run(memory_tools.memory_remember(
            content="报告默认用中文正式语气", kind="preference", project="/tmp/ws"
        ))
        assert saved["success"] is True and saved["memory_id"].startswith("mem_")
        found = asyncio.run(memory_tools.memory_search(query="报告 中文", context={"workspace": "/tmp/ws"}))
        assert found["success"] and found["count"] >= 1
        forgotten = asyncio.run(memory_tools.memory_forget(memory_id=saved["memory_id"], context={"workspace": "/tmp/ws"}))
        assert forgotten["success"] is True
        after = asyncio.run(memory_tools.memory_search(query="报告 中文", context={"workspace": "/tmp/ws"}))
        assert after["count"] == 0

    def test_memory_tools_registered_in_core_profile(self, registry):
        names = {s.name for s in registry.list_tools()}
        assert {"memory_remember", "memory_search", "memory_forget"} <= names
        from entelechy.tools.profiles import filter_by_profile

        core = {s.name for s in filter_by_profile(registry.list_tools(), "core")}
        assert {"memory_remember", "memory_search", "memory_forget"} <= core


# --------------------------------------------------------------------------- C3


class TestSubagentProgress:
    def test_parallel_swarm_emits_per_role_progress(self, tmp_path):
        from entelechy.swarm.parallel import ParallelSwarm, SubResult
        from entelechy.swarm.parallel import SwarmResult

        swarm = ParallelSwarm.__new__(ParallelSwarm)
        swarm.run_dir = tmp_path / "swarm"
        swarm.run_dir.mkdir()

        async def fake_one(role, task):
            await asyncio.sleep(0)
            return SubResult(role=role["name"], answer="ok", ok=True)

        async def fake_synth(task, subs):
            return "SYNTHESIS"

        swarm._run_one = fake_one
        swarm._synthesize = fake_synth
        events = []

        def on_progress(payload):
            events.append(payload)

        roles = [
            {"name": "researcher", "system": "", "task": ""},
            {"name": "analyst", "system": "", "task": ""},
        ]
        result = asyncio.run(swarm.run("task", roles=roles, on_progress=on_progress))
        assert isinstance(result, SwarmResult) and result.synthesis == "SYNTHESIS"
        phases = [e["phase"] for e in events]
        assert phases.count("subagent_started") == 2
        assert phases.count("subagent_completed") == 2
        assert "synthesis" in phases
        completed = [e for e in events if e["phase"] == "subagent_completed"]
        assert sorted(e["done"] for e in completed) == [1, 2]
        assert all(e["total"] == 2 for e in completed)

    def test_runner_progress_callback_persists_tool_progress(self, tmp_path):
        store = RunStore(tmp_path / "p.db")
        gateway = _Gateway([ModelResponse(content="done")])
        runner = NativeAgentRunner(
            store=store, gateway=gateway, executor=_Executor(),
            policy=AgentRuntimePolicy(max_iterations=5, max_tool_calls=5, compress_at_tokens=0),
        )
        result = asyncio.run(runner.run("task", session_id="s1"))
        assert result.status == "succeeded"
        run_id = store.list_runs()[0]["run_id"]
        asyncio.run(runner._persist_tool_progress(run_id, "parallel_solve", {
            "phase": "subagent_completed", "role": "researcher",
            "detail": "子代理 researcher 完成（1/2）", "done": 1, "total": 2, "ok": True,
        }))
        events = [e for e in store.get_events(run_id, limit=1000) if e["type"] == "tool.progress"]
        assert events, "tool.progress event not persisted"
        payload = events[-1]["payload"]
        if isinstance(payload, str):
            payload = json.loads(payload)
        assert payload["tool"] == "parallel_solve" and payload["done"] == 1

    def test_legacy_adapter_maps_tool_progress_and_metrics(self):
        from entelechy.core.run_events import LegacyEventAdapter

        adapter = LegacyEventAdapter()
        phase_events = adapter.feed({
            "type": "tool.progress", "run_id": "r1", "seq": 1,
            "payload": {"tool": "deep_research", "detail": "完成子问题 1/3", "done": 1, "total": 3},
        })
        assert phase_events and phase_events[0]["type"] == "phase"
        assert phase_events[0]["phase"] == "delegating"
        assert phase_events[0]["done"] == 1 and phase_events[0]["total"] == 3

        metric_events = adapter.feed({
            "type": "run.progress", "run_id": "r1", "seq": 2,
            "payload": {"iteration": 3, "input_tokens": 100, "output_tokens": 20,
                        "total_tokens": 120, "cost_usd": 0.01, "elapsed_s": 12.5},
        })
        assert metric_events and metric_events[0]["type"] == "metrics"
        assert metric_events[0]["total_tokens"] == 120
        assert metric_events[0]["cost_usd"] == 0.01

        comp = adapter.feed({
            "type": "run.context_compressed", "run_id": "r1", "seq": 3,
            "payload": {"count": 1, "original_messages": 20, "compressed_messages": 6,
                        "original_tokens": 9000, "compressed_tokens": 2500},
        })
        assert comp and comp[0]["type"] == "metrics" and comp[0]["event"] == "context_compressed"


# --------------------------------------------------------------------------- C4


class TestDocumentParsingUpgrade:
    def test_markitdown_preferred_when_available(self, tmp_path, monkeypatch):
        from entelechy.tools.file_processor import FileProcessor

        pdf = tmp_path / "sample.pdf"
        pdf.write_bytes(b"%PDF-1.4 fake")

        class FakeMarkItDown:
            def convert(self, path):
                return types.SimpleNamespace(text_content="# MarkItDown 解析结果\n\n| A | B |\n|---|---|\n| 1 | 2 |")

        monkeypatch.setitem(sys.modules, "markitdown", types.SimpleNamespace(MarkItDown=FakeMarkItDown))
        monkeypatch.delenv("ENTELECHY_DOC_PARSER", raising=False)
        content = asyncio.run(FileProcessor(uploads_dir=str(tmp_path / "u")).process_document(str(pdf)))
        assert "MarkItDown 解析结果" in content.text
        assert content.metadata.get("parser") == "markitdown"
        assert content.metadata.get("markdown") is True

    def test_docling_fallback_when_markitdown_missing(self, tmp_path, monkeypatch):
        from entelechy.tools.file_processor import FileProcessor

        pdf = tmp_path / "sample2.pdf"
        pdf.write_bytes(b"%PDF-1.4 fake")
        monkeypatch.setitem(sys.modules, "markitdown", None)

        class FakeDoc:
            def export_to_markdown(self):
                return "# Docling 版面恢复\n- 表格已恢复"

        class FakeConverter:
            def convert(self, path):
                return types.SimpleNamespace(document=FakeDoc())

        monkeypatch.setitem(sys.modules, "docling", types.SimpleNamespace())
        monkeypatch.setitem(sys.modules, "docling.document_converter", types.SimpleNamespace(DocumentConverter=FakeConverter))
        content = asyncio.run(FileProcessor(uploads_dir=str(tmp_path / "u")).process_document(str(pdf)))
        assert "Docling 版面恢复" in content.text
        assert content.metadata.get("parser") == "docling"

    def test_builtin_parser_when_disabled(self, tmp_path, monkeypatch):
        from docx import Document

        from entelechy.tools.file_processor import FileProcessor

        doc = Document()
        doc.add_paragraph("内置解析器内容")
        path = tmp_path / "builtin.docx"
        doc.save(path)
        monkeypatch.setenv("ENTELECHY_DOC_PARSER", "builtin")
        content = asyncio.run(FileProcessor(uploads_dir=str(tmp_path / "u")).process_document(str(path)))
        assert "内置解析器内容" in content.text
        assert content.metadata.get("parser") != "markitdown"


# --------------------------------------------------------------------------- C5


class TestDeliverablesAndDedup:
    def test_duplicate_generation_suppressed(self, tmp_path):
        args = {"title": "简报", "sections": [{"heading": "摘要", "body": "内容"}]}
        gateway = _Gateway([
            ModelResponse(content="", tool_calls=[_tc("make_docx", args, "c1")]),
            ModelResponse(content="", tool_calls=[_tc("make_docx", args, "c2")]),
            ModelResponse(content="已完成"),
        ])
        executor = _Executor(handler=lambda name, a: {
            "success": True, "filename": "brief.docx", "path": str(tmp_path / "brief.docx"),
        })
        runner = NativeAgentRunner(
            store=RunStore(tmp_path / "d.db"),
            gateway=gateway, executor=executor,
            policy=AgentRuntimePolicy(max_iterations=8, max_tool_calls=10, compress_at_tokens=0),
        )
        result = asyncio.run(runner.run("写报告", session_id="s1"))
        assert result.status == "succeeded"
        assert [c[0] for c in executor.calls].count("make_docx") == 1, "second identical call should be suppressed"
        last_call_msgs = "\n".join(str(getattr(m, "content", "")) for m in gateway.messages_seen[-1])
        assert "duplicate_suppressed" in last_call_msgs

    def test_run_result_and_done_event_carry_deliverables(self, tmp_path):
        from entelechy.core.run_events import LegacyEventAdapter

        store = RunStore(tmp_path / "deliv.db")
        gateway = _Gateway([ModelResponse(content="已完成，文件在 out.docx")])
        runner = NativeAgentRunner(
            store=store, gateway=gateway, executor=_Executor(),
            policy=AgentRuntimePolicy(max_iterations=5, max_tool_calls=5, compress_at_tokens=0),
        )
        out_file = tmp_path / "out.docx"
        out_file.write_bytes(b"docx")
        runner._autosave = lambda run_id: [str(out_file)]  # type: ignore[assignment]
        result = asyncio.run(runner.run("任务", session_id="s1"))
        assert result.status == "succeeded"
        run = store.list_runs()[0]
        res = run.get("result")
        if isinstance(res, str):
            res = json.loads(res)
        names = [d["name"] for d in res["deliverables"]]
        assert "out.docx" in names
        # Legacy SSE done event exposes deliverable names.
        finished = [e for e in store.get_events(run["run_id"], limit=1000) if e["type"] == "run.succeeded"]
        assert finished
        events = LegacyEventAdapter(store).feed(finished[-1])
        done = [e for e in events if e["type"] == "done"][-1]
        assert "out.docx" in done["deliverables"]

    def test_session_replay_projects_deliverables(self, tmp_path):
        from entelechy.core.run_store import RunStore
        from entelechy.core.session_replay import project_session_runs

        store = RunStore(tmp_path / "rep.db")
        run = store.create_run(session_id="sess1", kind="native_agent", spec={"task": "写报告"}, policy={})
        rid = run["run_id"]
        store.add_run_message(rid, "sess1", "user", "写报告")
        claimed = store.claim_run(rid, "w1", lease_seconds=60)
        fence = int(claimed["fence_token"])
        store.finish_run(
            rid, status="succeeded",
            result={"answer": "已完成", "deliverables": [{"name": "report.docx", "path": "/tmp/report.docx", "kind": "docx"}]},
            fence_token=fence, assistant_message={"content": "已完成"},
        )
        projected = project_session_runs(store, "sess1", limit=10)
        run_proj = projected["runs"][0]
        assert run_proj["deliverables"][0]["name"] == "report.docx"


# --------------------------------------------------------------------------- C7


class TestTaskModelRouting:
    def test_select_runner_gateway_routes_by_task(self, monkeypatch):
        from entelechy import api_server
        from entelechy.models.model_router import RoutingDecision, TaskType

        routed = []

        class FakeRouter:
            def route(self, messages, task_type=TaskType.CHAT, **kwargs):
                routed.append(task_type)
                profile = types.SimpleNamespace(name="specialist", adapter=object())
                return types.SimpleNamespace(profile=profile)

        default_llm = object()
        agent = types.SimpleNamespace(
            llm=default_llm,
            model_router=FakeRouter(),
            config=types.SimpleNamespace(routing=types.SimpleNamespace(enabled=True)),
        )
        gateway, name = api_server._select_runner_gateway(agent, "修复这个仓库的 bug 并跑 pytest")
        assert name == "specialist" and gateway is not default_llm
        assert routed[-1] == TaskType.CODE

        api_server._select_runner_gateway(agent, "帮我做一份人形机器人产业深度研究分析")
        assert routed[-1] == TaskType.REASONING

        # Routing disabled -> default model.
        disabled = types.SimpleNamespace(
            llm=default_llm, model_router=FakeRouter(),
            config=types.SimpleNamespace(routing=types.SimpleNamespace(enabled=False)),
        )
        gw, nm = api_server._select_runner_gateway(disabled, "修复 bug")
        assert gw is default_llm and nm == "default"
