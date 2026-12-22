"""v0.9.43 capability uplift regression tests.

Covers the fixes driven by the real-task capability audit:
- Node-backed inline JS preflight on file_write / make_html
- DOCX image embedding + reference URL audit
- PPTX automatic cover de-duplication
- Canonical runner system prompt grounded in the real workspace
- Dynamic workspace-trust recheck + untrusted denials not burning failure budget
- artifact_export conflict hint / real path note
"""
from __future__ import annotations

import asyncio
import base64
import json

import pytest

from entelechy.core.executor import ExecutionResult
from entelechy.core.model_gateway import ModelResponse
from entelechy.core.run_store import RunStore
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
from entelechy.models.llm_adapter import ToolCall

# 1x1 transparent PNG
_PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)


def _isolate(monkeypatch, tmp_path):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    monkeypatch.setenv("ENTELECHY_CONFIG_DIR", str(cfg))
    return cfg


class TestWebPreflight:
    def test_broken_inline_script_is_reported_and_fixed_passes(self, monkeypatch, tmp_path):
        from entelechy.core.web_verify import _node_bin, verify_html_text

        if not _node_bin():
            pytest.skip("node unavailable in this environment")
        bad = (
            "<html><body><h1>x</h1><script>\n"
            "const el = document.querySelector('.btn');\n"
            "el.style.transform='scale(2.4);el.style.opacity='0';\n"
            "</script></body></html>"
        )
        report = verify_html_text(bad, filename="index.html")
        assert report["ok"] is False
        assert report["errors"] and "SyntaxError" in report["errors"][0]["message"]
        assert report["errors"][0]["line"] is not None and report["errors"][0]["line"] >= 1

        good = bad.replace("el.style.transform='scale(2.4);el.style.opacity='0';",
                           "el.style.transform='scale(2.4)';el.style.opacity='0';")
        assert verify_html_text(good)["ok"] is True

    def test_file_write_returns_web_verification(self, monkeypatch, tmp_path):
        from entelechy.core.web_verify import _node_bin
        from entelechy.tools.file_tools import file_write

        if not _node_bin():
            pytest.skip("node unavailable in this environment")
        ws = tmp_path / "ws"
        ws.mkdir()
        ctx = {"workspace": str(ws), "workspace_trusted": True}
        broken = "<!doctype html><html><body><script>const a='x;const b='y';</script></body></html>"
        res = asyncio.run(file_write(path="index.html", content=broken, context=ctx))
        assert res["success"] is True
        assert res["web_verification"]["ok"] is False
        assert res.get("warnings")

        fixed = "<!doctype html><html><body><script>const a='x';const b='y';</script></body></html>"
        res2 = asyncio.run(file_write(path="index.html", content=fixed, context=ctx))
        assert res2["web_verification"]["ok"] is True
        assert "warnings" not in res2

    def test_make_html_reports_preflight(self, monkeypatch, tmp_path):
        from entelechy.core.web_verify import _node_bin
        from entelechy.tools.document_gen import make_html

        _isolate(monkeypatch, tmp_path)
        if not _node_bin():
            pytest.skip("node unavailable in this environment")
        res = asyncio.run(make_html(
            title="Broken",
            body="<h1>Hi</h1><script>const q='oops;</script>",
            filename="broken_preview.html",
        ))
        assert res["success"] is True
        assert res["web_verification"]["ok"] is False
        assert res.get("warning")

        ok = asyncio.run(make_html(
            title="Good",
            body="<h1>Hi</h1><script>document.body.dataset.ok='1';</script>",
            filename="good_preview.html",
        ))
        assert ok["web_verification"]["ok"] is True


class TestDocumentGenerators:
    def test_make_docx_embeds_images_and_audits_references(self, monkeypatch, tmp_path):
        from docx import Document
        from entelechy.tools.document_gen import make_docx

        _isolate(monkeypatch, tmp_path)
        png = tmp_path / "chart.png"
        png.write_bytes(_PNG_1X1)
        ws = tmp_path / "ws"
        ws.mkdir()
        res = asyncio.run(make_docx(
            title="数据分析报告",
            sections=[
                {"heading": "结果", "body": "关键数字 42。", "images": [{"path": str(png), "caption": "图 1 趋势"}]},
                {"heading": "参考文献", "body": "[1] 工信部. 白皮书. https://example.com/a\n[2] 佚名. 某书. 2024."},
            ],
            filename="img_report.docx",
            workspace=str(ws),
        ))
        assert res["success"] is True
        assert res["image_count"] == 1
        assert res["reference_audit"] == {"total": 2, "with_url": 1, "missing_url": 1}
        assert any("参考文献" in w for w in res.get("warnings", []))
        doc = Document(res["path"])
        assert len(doc.inline_shapes) == 1

        missing = asyncio.run(make_docx(
            title="缺图",
            sections=[{"heading": "x", "images": [str(tmp_path / "nope.png")]}],
            filename="missing_img.docx",
        ))
        assert missing["image_count"] == 0
        assert missing.get("missing_images")

    def test_make_pptx_skips_duplicate_cover_slides(self, monkeypatch, tmp_path):
        from pptx import Presentation
        from entelechy.tools.document_gen import make_pptx

        _isolate(monkeypatch, tmp_path)
        res = asyncio.run(make_pptx(
            title="年度展望",
            subtitle="路演材料",
            slides=[
                {"title": "封面", "layout": "bullets", "bullets": ["不应重复"]},
                {"title": "核心结论", "bullets": ["a", "b"]},
            ],
            filename="dedupe_cover.pptx",
        ))
        assert res["success"] is True
        assert res["skipped_cover_slides"] == 1
        assert res["slide_count"] == 2  # auto cover + one content slide
        assert len(Presentation(res["path"]).slides) == 2


class TestRunnerPromptAndTrust:
    def test_runner_prompt_grounds_workspace_and_honesty(self):
        from entelechy.core.runner_prompt import build_runner_system_prompt

        prompt = build_runner_system_prompt(workspace="/Users/demo/project", tool_profile="office")
        assert "/Users/demo/project" in prompt
        assert "workspace_untrusted" in prompt
        assert "/workspace/" in prompt
        assert "不得编造" in prompt
        assert "window" not in prompt.lower()

    def test_executor_rechecks_trust_granted_mid_session(self, monkeypatch, tmp_path):
        from entelechy.config import AgentConfig
        from entelechy.core.executor import Executor
        from entelechy.core.workspace_trust import WorkspaceTrustStore
        from entelechy.tools import register_builtin_tools
        from entelechy.tools.registry import ToolRegistry

        _isolate(monkeypatch, tmp_path)
        ws = tmp_path / "ws"
        ws.mkdir()
        cfg = AgentConfig()
        cfg.workspace = str(ws)
        reg = ToolRegistry(cfg.tools)
        register_builtin_tools(reg)
        executor = Executor(reg, cfg)
        stale_ctx = {"workspace": str(ws), "workspace_trusted": False}
        before = executor.classify_call("shell_execute", {"command": "echo hi"}, stale_ctx)
        assert before["allowed"] is False and before["code"] == "workspace_untrusted"
        WorkspaceTrustStore().trust(ws)
        after = executor.classify_call("shell_execute", {"command": "echo hi"}, stale_ctx)
        assert after["code"] != "workspace_untrusted"
        assert after["allowed"] is True

    @pytest.mark.asyncio
    async def test_untrusted_denial_does_not_consume_failure_budget(self, tmp_path):
        class DenyExecutor:
            calls = 0

            async def execute_tool(self, tool_name, arguments, context=None):
                DenyExecutor.calls += 1
                return ExecutionResult(
                    False, None, tool_name,
                    "Hard harness denied (workspace_untrusted): Workspace is untrusted; tool cannot execute",
                )

        class Gateway:
            def __init__(self):
                self.n = 0

            async def complete(self, messages, tools=None):
                self.n += 1
                if self.n <= 3:
                    return ModelResponse(
                        content="", tool_calls=[ToolCall(id=f"c{self.n}", name="demo", arguments="{}")]
                    )
                return ModelResponse(content="需要先信任工作区后重试。")

        runner = NativeAgentRunner(
            store=RunStore(tmp_path / "entelechy.db"),
            gateway=Gateway(),
            executor=DenyExecutor(),
            policy=AgentRuntimePolicy(max_tool_calls=20, max_consecutive_failures=3),
        )
        result = await runner.run("do something", session_id="s_untrusted")
        assert result.status == "succeeded"
        assert DenyExecutor.calls == 3
        assert "信任工作区" in result.answer


class TestArtifactExportHints:
    def test_conflict_hint_and_real_path_note(self, monkeypatch, tmp_path):
        from entelechy.artifacts.generate import generate_artifact
        from entelechy.artifacts.store import ArtifactStore
        from entelechy.tools import artifact_tools

        _isolate(monkeypatch, tmp_path)
        store = ArtifactStore(tmp_path / "artifacts.db")
        artifact = generate_artifact(
            "docx",
            {"title": "导出提示", "sections": [{"heading": "一", "paragraphs": ["正文"]}]},
            template="memo",
            store=store,
        )
        monkeypatch.setattr(artifact_tools, "_store", lambda: store)
        ws = tmp_path / "ws"
        ws.mkdir()
        ctx = {"workspace": str(ws), "workspace_trusted": True, "run_id": "r1"}
        first = asyncio.run(artifact_tools.artifact_export(
            artifact_id=artifact["artifact_id"], filename="报告.docx", context=ctx
        ))
        assert first["success"] is True
        assert "path_note" in first
        assert str(ws) in first["path"]

        second = asyncio.run(artifact_tools.artifact_export(
            artifact_id=artifact["artifact_id"], filename="报告.docx", context=ctx
        ))
        assert second["success"] is False
        assert second["code"] == "conflict"
        assert "overwrite=true" in second["hint"]

        overwritten = asyncio.run(artifact_tools.artifact_export(
            artifact_id=artifact["artifact_id"], filename="报告.docx", overwrite=True, context=ctx
        ))
        assert overwritten["success"] is True
