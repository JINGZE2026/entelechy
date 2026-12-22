"""W53 / Phase B2 (v0.9.48+): B4 / B7 / B8 / B9 / B10.

Covers stateful science kernel + syntax preflight (B4), token/cost budget +
context compression + progress events (B7), PPT research gate + rendered
visual audit (B8), coding smoke gate (B9), reference dedupe + Crossref
metadata verification + source grading (B10).
"""
from __future__ import annotations

import asyncio
import json
import uuid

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


def _tool_call(name: str, args: dict | None = None, id_: str = "c1"):
    return ToolCall(id=id_, name=name, arguments=json.dumps(args or {}))


class _Gateway:
    """Scripted gateway: ``tools is None`` marks compressor summarization calls."""

    def __init__(self, responses, summary_text: str = "SUMMARY"):
        self.responses = list(responses)
        self.summary_text = summary_text
        self.calls = 0
        self.model_messages: list[list] = []
        self.summary_calls = 0

    async def complete(self, messages, tools=None):
        if tools is None:
            self.summary_calls += 1
            return ModelResponse(content=self.summary_text)
        self.model_messages.append(list(messages))
        response = self.responses[min(self.calls, len(self.responses) - 1)]
        self.calls += 1
        if callable(response):
            return await response(messages, tools)
        if isinstance(response, Exception):
            raise response
        return response


class _DummyRegistry:
    def to_openai_functions(self, *args, **kwargs):
        return [{
            "type": "function",
            "function": {"name": "demo", "parameters": {"type": "object", "properties": {}}},
        }]


class _DummyExecutor:
    def __init__(self, results=None):
        self.registry = _DummyRegistry()
        self.results = results or {}
        self.calls = []

    async def execute_tool(self, tool_name, arguments, context=None):
        self.calls.append((tool_name, arguments))
        spec = self.results.get(tool_name)
        if callable(spec):
            spec = spec(arguments)
        output = spec if spec is not None else {"tool": tool_name, "args": arguments}
        return ExecutionResult(True, output, tool_name, None)


# --------------------------------------------------------------------------- B4


class TestStatefulKernel:
    def test_prepare_analysis_code_fixes_and_syntax_error(self):
        from entelechy.tools.document_gen import prepare_analysis_code

        code, fixes, err = prepare_analysis_code("```python\nprint('hi')\n```")
        assert err is None and code == "print('hi')"
        assert "removed_code_fence" in fixes

        code, fixes, err = prepare_analysis_code("def broken(:\n  pass")
        assert err is not None and err["line"] == 1
        assert code == "def broken(:\n  pass"

        code, fixes, err = prepare_analysis_code("x = \u201cabc\u201d")
        assert err is None and "normalized_smart_quotes" in fixes

    def test_kernel_persists_dataframe_across_calls(self, tmp_path):
        from entelechy.tools.document_gen import run_python_analysis

        session = f"sess_{uuid.uuid4().hex[:6]}"
        r1 = asyncio.run(run_python_analysis(
            code=(
                "import pandas as pd\n"
                "df = pd.DataFrame({'a': [1, 2, 3], 'b': [10, 20, 30]})\n"
                "total = int(df['b'].sum())\n"
                "print('TOTAL', total, 'WS', WORKSPACE)\n"
            ),
            filename="k_step1",
            session=session,
            context={"workspace": str(tmp_path)},
            timeout=90,
        ))
        if not r1.get("success") and "未找到可用的 Python 解释器" in str(r1.get("error", "")):
            pytest.skip("no science python interpreter in this environment")
        assert r1["success"] is True, r1
        assert "TOTAL 60" in r1["stdout"]
        assert str(tmp_path.resolve()) in r1["stdout"]
        assert r1["kernel"]["enabled"] is True and r1["kernel"]["state_saved"] is True

        r2 = asyncio.run(run_python_analysis(
            code="print('ROWS', len(df), 'TOTAL2', total, df['a'].tolist())",
            filename="k_step2",
            session=session,
            context={"workspace": str(tmp_path)},
            timeout=90,
        ))
        assert r2["success"] is True, r2
        assert "ROWS 3 TOTAL2 60" in r2["stdout"]

    def test_syntax_error_returns_immediately_without_running(self):
        from entelechy.tools.document_gen import run_python_analysis

        res = asyncio.run(run_python_analysis(code="def broken(:\n  pass", filename="k_bad"))
        assert res["success"] is False
        assert "语法错误" in res["error"]
        assert res["syntax_error"]["line"] == 1


# --------------------------------------------------------------------------- B7


class TestBudgetsAndCompression:
    def test_token_budget_exceeded_stops_run(self, tmp_path):
        usage = {"input_tokens": 500, "output_tokens": 100, "total_tokens": 600}
        gateway = _Gateway([
            ModelResponse(
                content="", tool_calls=[_tool_call("demo")], usage=usage,
            ),
        ])
        runner = NativeAgentRunner(
            store=RunStore(tmp_path / "r.db"),
            gateway=gateway,
            executor=_DummyExecutor(),
            policy=AgentRuntimePolicy(
                max_iterations=10, max_tool_calls=10,
                max_total_tokens=500, compress_at_tokens=0,
            ),
        )
        result = asyncio.run(runner.run("task", session_id="s1"))
        assert result.status == "budget_exceeded"
        assert "token 预算" in (result.error or "")

    def test_cost_budget_exceeded_stops_run(self, tmp_path):
        usage = {"input_tokens": 1000, "output_tokens": 500, "total_tokens": 1500}
        gateway = _Gateway([
            ModelResponse(content="", tool_calls=[_tool_call("demo")], usage=usage),
        ])
        runner = NativeAgentRunner(
            store=RunStore(tmp_path / "r.db"),
            gateway=gateway,
            executor=_DummyExecutor(),
            policy=AgentRuntimePolicy(
                max_iterations=10, max_tool_calls=10,
                max_cost_usd=0.0001, cost_per_1k_input=1.0, cost_per_1k_output=1.0,
                compress_at_tokens=0,
            ),
        )
        result = asyncio.run(runner.run("task", session_id="s1"))
        assert result.status == "budget_exceeded"
        assert "费用预算" in (result.error or "")

    def test_long_context_is_compressed_and_event_persisted(self, tmp_path):
        store = RunStore(tmp_path / "c.db")
        run = store.create_run(session_id="s1", kind="native_agent", spec={}, policy={})
        run_id = run["run_id"]
        store.add_run_message(run_id, "s1", "user", "USER_START " + "A" * 4000)
        for i in range(8):
            store.add_run_message(run_id, "s1", "assistant", f"TURN{i} " + "B" * 4000)

        gateway = _Gateway([ModelResponse(content="done after compression")])
        runner = NativeAgentRunner(
            store=store,
            gateway=gateway,
            executor=_DummyExecutor(),
            policy=AgentRuntimePolicy(
                max_iterations=10, max_tool_calls=10,
                compress_at_tokens=300, compress_keep_turns=2,
            ),
        )
        result = asyncio.run(runner.run("", session_id="s1", run_id=run_id))
        assert result.status == "succeeded"
        assert gateway.summary_calls >= 1
        assert gateway.model_messages, "model was never called"
        sent = gateway.model_messages[0]
        # The compressed replay must carry the summary block instead of all turns.
        contents = "\n".join(str(getattr(m, "content", "")) for m in sent)
        assert "Compressed Context" in contents or "SUMMARY" in contents
        assert contents.count("TURN7") <= 1
        assert len(sent) < 11, "old turns were not compressed"
        events = store.get_events(run_id, limit=10000)
        compressed = [e for e in events if e["type"] == "run.context_compressed"]
        assert compressed, "context_compressed event not persisted"
        progress = [e for e in events if e["type"] == "run.progress"]
        assert progress, "run.progress event not persisted"
        assert progress[-1].get("payload")

    def test_progress_event_carries_token_usage(self, tmp_path):
        usage = {"input_tokens": 120, "output_tokens": 30, "total_tokens": 150}
        gateway = _Gateway([ModelResponse(content="done", usage=usage)])
        store = RunStore(tmp_path / "p.db")
        runner = NativeAgentRunner(
            store=store,
            gateway=gateway,
            executor=_DummyExecutor(),
            policy=AgentRuntimePolicy(max_iterations=5, max_tool_calls=5, compress_at_tokens=0),
        )
        result = asyncio.run(runner.run("task", session_id="s1"))
        assert result.status == "succeeded"
        progress = [e for e in store.get_events(runner.store.list_runs()[0]["run_id"], limit=10000)
                    if e["type"] == "run.progress"]
        payload = progress[-1]["payload"] if progress else {}
        if isinstance(payload, str):
            payload = json.loads(payload)
        assert payload.get("total_tokens") == 150
        assert payload.get("input_tokens") == 120


# --------------------------------------------------------------------------- B8


class TestPptGatesAndRenderAudit:
    def test_ppt_research_nudge_injected_for_ppt_tasks(self, tmp_path):
        gateway = _Gateway([ModelResponse(content="done")])
        runner = NativeAgentRunner(
            store=RunStore(tmp_path / "p.db"),
            gateway=gateway,
            executor=_DummyExecutor(),
            policy=AgentRuntimePolicy(max_iterations=5, max_tool_calls=5, compress_at_tokens=0),
        )
        result = asyncio.run(runner.run("请制作一份 12 页的新能源汽车出海路演 PPT", session_id="s1"))
        assert result.status == "succeeded"
        first = "\n".join(str(getattr(m, "content", "")) for m in gateway.model_messages[0])
        assert "这是 PPT/演示稿任务" in first
        # Chinese-adjacent wording ("做成ppt") must be detected too.
        gateway2 = _Gateway([ModelResponse(content="done")])
        runner2 = NativeAgentRunner(
            store=RunStore(tmp_path / "p2.db"),
            gateway=gateway2,
            executor=_DummyExecutor(),
            policy=AgentRuntimePolicy(max_iterations=5, max_tool_calls=5, compress_at_tokens=0),
        )
        asyncio.run(runner2.run("把这个报告做成ppt", session_id="s2"))
        first2 = "\n".join(str(getattr(m, "content", "")) for m in gateway2.model_messages[0])
        assert "这是 PPT/演示稿任务" in first2
        events = runner.store.get_events(
            runner.store.list_runs()[0]["run_id"], limit=1000
        )
        assert any(e["type"] == "run.ppt_research_gate" for e in events)

    def test_ppt_research_nudge_skipped_when_material_provided(self, tmp_path):
        gateway = _Gateway([ModelResponse(content="done")])
        runner = NativeAgentRunner(
            store=RunStore(tmp_path / "p.db"),
            gateway=gateway,
            executor=_DummyExecutor(),
            policy=AgentRuntimePolicy(max_iterations=5, max_tool_calls=5, compress_at_tokens=0),
        )
        asyncio.run(runner.run("根据提供的材料制作一份 PPT 汇报", session_id="s1"))
        first = "\n".join(str(getattr(m, "content", "")) for m in gateway.model_messages[0])
        assert "这是 PPT/演示稿任务" not in first

    def test_render_audit_detects_out_of_bounds_shapes(self, tmp_path, monkeypatch):
        from pptx import Presentation
        from pptx.util import Inches

        from entelechy.core.pptx_render_audit import audit_pptx_render

        monkeypatch.setenv("ENTELECHY_PPT_RENDER", "0")
        prs = Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        box = slide.shapes.add_textbox(Inches(-2), Inches(1), Inches(3), Inches(1))
        box.text_frame.text = "溢出元素"
        path = tmp_path / "oob.pptx"
        prs.save(path)
        audit = audit_pptx_render(path)
        codes = {i["code"] for i in audit["issues"]}
        assert "shape_out_of_bounds" in codes

    @pytest.mark.asyncio
    async def test_make_pptx_tool_returns_render_audit(self, registry, tmp_path, monkeypatch):
        monkeypatch.setenv("ENTELECHY_PPT_RENDER", "0")
        res = await registry.execute(
            "make_pptx",
            {
                "title": f"渲染自检-{uuid.uuid4().hex[:6]}",
                "slides": [
                    {"title": "要点", "layout": "kpi", "kpis": [{"value": "60%", "label": "渗透率"}]},
                ],
                "filename": f"render_{uuid.uuid4().hex[:6]}",
            },
            context={"run_id": "run_render", "workspace": str(tmp_path)},
            user_confirmed=True,
        )
        data = res["result"]
        assert data["success"] is True
        assert "render_audit" in data
        assert data["render_audit"]["renderer"] == "none"


# --------------------------------------------------------------------------- B9


class TestCodingSmokeGate:
    def test_smoke_nudge_after_code_write_without_verification(self, tmp_path):
        gateway = _Gateway([
            ModelResponse(content="", tool_calls=[_tool_call("file_write", {"path": "app.py", "content": "print(1)"})]),
            ModelResponse(content="已完成 app.py"),
            ModelResponse(content="已运行测试并通过"),
        ])
        runner = NativeAgentRunner(
            store=RunStore(tmp_path / "s.db"),
            gateway=gateway,
            executor=_DummyExecutor(),
            policy=AgentRuntimePolicy(max_iterations=8, max_tool_calls=10, compress_at_tokens=0),
        )
        result = asyncio.run(runner.run("写一个 python 脚本 app.py", session_id="s1"))
        assert result.status == "succeeded"
        assert result.answer == "已运行测试并通过"
        final_call = "\n".join(str(getattr(m, "content", "")) for m in gateway.model_messages[-1])
        assert "你修改/创建了代码文件但之后还没有运行任何验证" in final_call

    def test_no_smoke_nudge_when_verification_ran_after_write(self, tmp_path):
        gateway = _Gateway([
            ModelResponse(content="", tool_calls=[_tool_call("file_write", {"path": "app.py", "content": "print(1)"})]),
            ModelResponse(content="", tool_calls=[_tool_call("shell_execute", {"command": "pytest -q"}, id_="c2")]),
            ModelResponse(content="测试通过"),
        ])
        runner = NativeAgentRunner(
            store=RunStore(tmp_path / "s.db"),
            gateway=gateway,
            executor=_DummyExecutor(),
            policy=AgentRuntimePolicy(max_iterations=8, max_tool_calls=10, compress_at_tokens=0),
        )
        result = asyncio.run(runner.run("写一个 python 脚本 app.py 并测试", session_id="s1"))
        assert result.status == "succeeded"
        joined = "\n".join(
            str(getattr(m, "content", "")) for msgs in gateway.model_messages for m in msgs
        )
        assert "你修改/创建了代码文件但之后还没有运行任何验证" not in joined


# --------------------------------------------------------------------------- B10


class TestReferenceVerification:
    def test_dedupe_by_doi_url_and_title(self):
        from entelechy.research.reference_verify import dedupe_entries

        entries = [
            "[1] 张三. 行业报告. 2024. https://example.com/report?id=1&utm_source=x",
            "[2] 同一报告副本. https://www.example.com/report/?id=1",
            "[3] A. Nature paper. 2023. https://doi.org/10.1038/s41586-023-00001-1",
            "[4] B. Same DOI. 2023. 10.1038/S41586-023-00001-1",
        ]
        out = dedupe_entries(entries)
        assert out["total"] == 4
        assert out["unique_count"] == 2
        assert out["removed"] == 2
        assert {d["matched_by"] for d in out["duplicates"]} == {"url", "doi"}

    def test_source_grading(self):
        from entelechy.research.reference_verify import grade_source

        assert grade_source(doi="10.1038/x")["tier"] == "journal"
        assert grade_source("https://www.stats.gov.cn/sj/")["tier"] == "official"
        assert grade_source("https://arxiv.org/abs/1234.5678")["tier"] == "scholarly"
        assert grade_source("https://www.reuters.com/business")["tier"] == "authoritative_media"
        assert grade_source("https://random-blog.example/post")["tier"] == "general"
        assert grade_source("")["score"] == 2

    def test_audit_references_verifies_metadata_with_fetcher(self):
        from entelechy.research.reference_verify import audit_references

        def fetcher(url: str, timeout: float):
            if "crossref.org/works/10.1038" in url:
                return {
                    "message": {
                        "title": ["真实标题"],
                        "author": [{"given": "Alice", "family": "Zhang"}],
                        "issued": {"date-parts": [[2023]]},
                        "container-title": ["Nature"],
                        "volume": "615",
                        "issue": "2",
                        "page": "10-20",
                        "DOI": "10.1038/s41586-023-00001-1",
                        "URL": "https://doi.org/10.1038/s41586-023-00001-1",
                    }
                }
            return {}

        entries = [
            "[1] 真实标题. 2023. https://doi.org/10.1038/s41586-023-00001-1",
            "[2] 造假年份标题. 1999. https://doi.org/10.1038/s41586-023-00002-2",
        ]
        audit = asyncio.run(audit_references(entries, verify=True, fetcher=fetcher, timeout=1.0))
        assert audit["total"] == 2 and audit["unique"] == 1 + 1
        assert audit["metadata_checked"] == 2
        assert audit["metadata_verified"] == 1
        assert audit["mismatches"], "year mismatch not reported"
        assert "年份不一致" in audit["mismatches"][0]["mismatch"]
        assert audit["entries"][0]["tier"] == "journal"
        assert audit["entries"][0]["source"] == "crossref"

    def test_audit_references_offline_degrades(self, monkeypatch):
        from entelechy.research.reference_verify import audit_references

        monkeypatch.setenv("ENTELECHY_OFFLINE", "1")
        audit = asyncio.run(audit_references(
            ["[1] t. 2023. https://doi.org/10.1038/s41586-023-00001-1"], verify=True
        ))
        assert audit["metadata_checked"] == 0 and audit["with_doi"] == 1

    def test_make_docx_reports_duplicates_and_reference_audit(self, monkeypatch):
        from entelechy.tools.document_gen import make_docx

        monkeypatch.setenv("ENTELECHY_OFFLINE", "1")
        suffix = uuid.uuid4().hex[:6]
        res = asyncio.run(make_docx(
            title="文献报告",
            sections=[
                {"heading": "正文", "body": "结论见 [1][2]。"},
                {
                    "heading": "参考文献",
                    "body": [
                        "[1] 报告A. 2024. https://example.com/data?id=7",
                        "[2] 报告A副本. 2024. https://example.com/data?id=7",
                    ],
                },
            ],
            filename=f"refdup_{suffix}",
        ))
        audit = res["reference_audit"]
        check = res["reference_check"]
        assert audit == {"total": 2, "with_url": 2, "missing_url": 0}
        assert check["duplicate_count"] == 1
        assert check["metadata_checked"] == 0
        assert any("重复" in w for w in res.get("warnings", []))
