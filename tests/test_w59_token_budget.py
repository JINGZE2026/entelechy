"""W59 / C2 长任务基座契约测试：token 计量、结果截断、动态压缩阈值。"""
from __future__ import annotations

import json

import pytest

from entelechy.config import AgentConfig
from entelechy.core.executor import ExecutionResult
from entelechy.core.model_gateway import ModelResponse
from entelechy.core.result_budget import budget_tool_result
from entelechy.core.run_store import RunStore
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
from entelechy.models import llm_adapter as llm_adapter_mod
from entelechy.models.llm_adapter import LLMAdapter, ToolCall
from entelechy.tools.registry import ToolSpec


class TestEstimateTokens:
    def test_tiktoken_path_when_available(self):
        try:
            import tiktoken
        except ImportError:
            pytest.skip("tiktoken 未安装")
        enc = tiktoken.get_encoding("cl100k_base")
        text = "数据分析报告 data analysis 12345"
        expected = len(enc.encode(text, disallowed_special=())) + 1
        assert LLMAdapter.estimate_tokens(text) == expected

    def test_fallback_heuristic_without_tiktoken(self, monkeypatch):
        monkeypatch.setattr(llm_adapter_mod, "_TIKTOKEN_ENCODER", None)
        monkeypatch.setattr(llm_adapter_mod, "_TIKTOKEN_TRIED", True)
        assert LLMAdapter.estimate_tokens("中文内容测试") > 0
        assert LLMAdapter.estimate_tokens("") == 0

    def test_window_for_model(self):
        assert (LLMAdapter.window_for_model("gpt-4o") or 0) > 0
        assert LLMAdapter.window_for_model("totally-unknown-model-xyz") is None


class TestBudgetToolResult:
    def test_disabled_or_within_budget_returns_none(self):
        assert budget_tool_result("x" * 100, None) is None
        assert budget_tool_result("x" * 100, 0) is None
        assert budget_tool_result("short", 8000) is None

    def test_plain_text_head_tail_truncation(self):
        text = "HEAD" + "x" * 60000 + "TAIL"
        out = budget_tool_result(text, 500)
        assert out is not None
        assert out.startswith("HEAD") and out.endswith("TAIL")
        assert "已省略中间" in out and "file_read" in out
        assert len(out) < len(text)

    def test_dict_preserves_key_fields_and_truncates_content(self):
        result = {
            "path": "/tmp/report.docx",
            "verified_success": True,
            "warnings": ["w1"],
            "design_audit": {"layout": "ok"},
            "content": "长" * 30000,
        }
        out = budget_tool_result(result, 800)
        assert out is not None
        data = json.loads(out)
        assert data["path"] == "/tmp/report.docx"
        assert data["verified_success"] is True
        assert data["warnings"] == ["w1"]
        assert data["design_audit"] == {"layout": "ok"}
        assert data["_truncated"] is True
        assert len(data["content"]) < 30000


class TestDynamicCompressThreshold:
    def test_derived_from_model_window(self):
        cfg = AgentConfig()
        cfg.llm.model = "gpt-4o"
        policy = AgentRuntimePolicy.from_config(cfg)
        window = LLMAdapter.window_for_model("gpt-4o")
        assert policy.compress_at_tokens == int(window * 0.55)

    def test_explicit_zero_disables(self):
        cfg = AgentConfig()
        cfg.llm.model = "gpt-4o"
        cfg.context_compress_at_tokens = 0
        assert AgentRuntimePolicy.from_config(cfg).compress_at_tokens == 0

    def test_unknown_model_falls_back_64k(self):
        cfg = AgentConfig()
        cfg.llm.model = "totally-unknown-model-xyz"
        assert AgentRuntimePolicy.from_config(cfg).compress_at_tokens == 64000


class TestToolSpecBudget:
    def test_toolspec_has_optional_override(self):
        spec = ToolSpec(
            name="demo", description="d", parameters={"type": "object"},
            handler=lambda: None,
        )
        assert getattr(spec, "result_token_budget", "missing") is None


class _FakeGateway:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0
        self.messages_seen = []

    async def complete(self, messages, tools=None, **kwargs):
        self.messages_seen.append(list(messages))
        response = self.responses[self.calls]
        self.calls += 1
        return response


class _BigOutputExecutor:
    def __init__(self, output):
        self.output = output
        self.registry = None

    async def execute_tool(self, tool_name, arguments, context=None):
        return ExecutionResult(True, self.output, tool_name, None)


def _mk(tmp_path, gateway, executor, policy=None):
    store = RunStore(tmp_path / "entelechy.db")
    return NativeAgentRunner(
        store=store, gateway=gateway, executor=executor,
        policy=policy or AgentRuntimePolicy(max_tool_calls=10, enable_planning=False),
        context={"workspace": str(tmp_path)},
    )


class TestRunnerTruncation:
    @pytest.mark.asyncio
    async def test_transcript_truncated_but_preview_keeps_full_result(self, tmp_path):
        big = {"path": "/tmp/x.txt", "content": "A" * 40000}
        gateway = _FakeGateway([
            ModelResponse(content="", tool_calls=[
                ToolCall(id="c1", name="demo", arguments="{}"),
            ]),
            ModelResponse(content="done"),
        ])
        runner = _mk(
            tmp_path, gateway, _BigOutputExecutor(big),
            policy=AgentRuntimePolicy(
                max_tool_calls=10, enable_planning=False, result_token_budget=400,
            ),
        )
        result = await runner.run("run demo", session_id="s1")
        assert result.status == "succeeded"
        transcript = runner.store.get_transcript(result.run_id)
        tool_msgs = [m for m in transcript if m["role"] == "tool"]
        assert tool_msgs and len(tool_msgs[0]["content"]) < 40000
        assert "已省略" in tool_msgs[0]["content"] or "_truncated" in tool_msgs[0]["content"]
        invocation = runner.store.list_tool_invocations(result.run_id)[0]
        preview = invocation["result_preview"]
        assert isinstance(preview, dict) and preview["content"] == "A" * 40000

    @pytest.mark.asyncio
    async def test_budget_zero_keeps_full_replay(self, tmp_path):
        big = {"path": "/tmp/x.txt", "content": "A" * 40000}
        gateway = _FakeGateway([
            ModelResponse(content="", tool_calls=[
                ToolCall(id="c1", name="demo", arguments="{}"),
            ]),
            ModelResponse(content="done"),
        ])
        runner = _mk(
            tmp_path, gateway, _BigOutputExecutor(big),
            policy=AgentRuntimePolicy(
                max_tool_calls=10, enable_planning=False, result_token_budget=0,
            ),
        )
        result = await runner.run("run demo", session_id="s1")
        transcript = runner.store.get_transcript(result.run_id)
        tool_msgs = [m for m in transcript if m["role"] == "tool"]
        assert "A" * 40000 in tool_msgs[0]["content"]


class TestEstimateErrorAndPriorDeliverables:
    @pytest.mark.asyncio
    async def test_progress_carries_estimate_error_after_usage(self, tmp_path):
        usage = {"input_tokens": 120, "output_tokens": 8}
        gateway = _FakeGateway([
            ModelResponse(content="", tool_calls=[
                ToolCall(id="c1", name="demo", arguments="{}"),
            ], usage=dict(usage)),
            ModelResponse(content="done", usage=dict(usage)),
        ])
        runner = _mk(tmp_path, gateway, _BigOutputExecutor({"ok": True}))
        result = await runner.run("run demo", session_id="s1")
        progress = [
            e["payload"] for e in runner.store.get_events(result.run_id)
            if e["type"] == "run.progress"
        ]
        assert any("estimate_error" in p for p in progress)

    @pytest.mark.asyncio
    async def test_prior_deliverables_text_in_first_user_context(self, tmp_path):
        gateway = _FakeGateway([ModelResponse(content="done")])
        store = RunStore(tmp_path / "entelechy.db")
        runner = NativeAgentRunner(
            store=store, gateway=gateway, executor=_BigOutputExecutor({}),
            policy=AgentRuntimePolicy(enable_planning=False),
            context={
                "workspace": str(tmp_path),
                "prior_deliverables_text": "上一轮交付物：report.docx（已验证）",
            },
        )
        result = await runner.run("继续完善", session_id="s1")
        assert result.status == "succeeded"
        first_user = next(m for m in gateway.messages_seen[0] if m.role == "user")
        assert "上一轮交付物" in str(first_user.content)
