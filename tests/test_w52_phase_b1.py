"""W52 / Phase B1 (v0.9.47): verification wiring + office structure + path semantics.

Covers B1 (task-derived verifier spec, URL/reference number noise, repair
nudge), B2 (make_docx explicit tables, make_xlsx formulas/charts/formats),
B3 (browser tools in the default profile), B5 (code_execute whitelist +
exec/dunder guard) and B6 (workspace-relative path semantics).
"""
from __future__ import annotations

import asyncio
import json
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


# --------------------------------------------------------------------------- B1


class TestTaskDerivedSpec:
    def test_pptx_slide_bounds(self):
        from entelechy.core.deliverable_spec import derive_constraints

        assert derive_constraints("做一份 10 页的新能源汽车路演 PPT", "pptx")["min_slides"] == 10
        assert derive_constraints("做一个不超过 8 页的演示文稿", "pptx")["max_slides"] == 8
        assert derive_constraints("公司介绍 PPT，共十二页", "pptx").get("min_slides") == 12
        assert derive_constraints("写一个 HTML 网页", "pptx") == {}

    def test_docx_sections_and_tables(self):
        from entelechy.core.deliverable_spec import derive_constraints

        spec = derive_constraints(
            "写一份咖啡销售分析报告，要求包含表格，包含以下章节：摘要、市场分析、结论", "docx"
        )
        assert spec["min_tables"] == 1
        assert spec["required_sections"] == ["摘要", "市场分析", "结论"]

    def test_xlsx_rows_and_sheets(self):
        from entelechy.core.deliverable_spec import derive_constraints

        spec = derive_constraints("清理数据后至少 100 行，工作表包括：明细、汇总", "xlsx")
        assert spec["min_rows"] == 100
        assert spec["required_sheets"] == ["明细", "汇总"]

    def test_expected_numbers_keep_percent_and_skip_small_units(self):
        from entelechy.core.deliverable_spec import derive_expected_numbers

        nums = derive_expected_numbers("本期销售额 18462 元，同比增长 12.5%，共 3 个门店")
        assert "18462" in nums
        assert "12.5%" in nums
        assert "3" not in nums

    def test_merge_constraints_prefers_explicit_and_takes_max(self):
        from entelechy.core.deliverable_spec import merge_constraints, merge_numbers

        merged = merge_constraints(
            {"min_slides": 12, "required_titles": ["结论"]},
            {"min_slides": 10, "max_slides": 20},
        )
        assert merged["min_slides"] == 12
        assert merged["required_titles"] == ["结论"]
        assert merged["max_slides"] == 20
        assert merge_numbers(["18462"], ["18462", "12.5%"]) == ["18462", "12.5%"]

    def test_verifier_numbers_ignore_urls_dois_and_refs(self):
        from entelechy.artifacts.verifier import _extract_numbers

        text = "营收 18462 元 [3]，来源 https://example.com/2024/9988?ref=6633 与 doi:10.1234/5678"
        nums = _extract_numbers(text)
        assert "18462" in nums
        for noise in ("2024", "9988", "6633", "5678", "3"):
            assert noise not in nums

    def test_docx_with_url_references_passes_strict_numbers(self):
        from entelechy.artifacts.verifier import verify_artifact_file
        from entelechy.tools.document_gen import make_docx

        suffix = uuid.uuid4().hex[:6]
        made = asyncio.run(
            make_docx(
                title="数字核验报告",
                sections=[
                    {"heading": "经营数据", "body": "本期销售额 18462 元 [1]，覆盖 221 行记录。"},
                    {
                        "heading": "参考文献",
                        "body": "[1] 某机构. 行业月报. https://example.com/2024/9988?ref=6633",
                    },
                ],
                filename=f"vurl_{suffix}",
            )
        )
        assert made["success"] is True
        verdict = verify_artifact_file(
            made["filename"],
            expected_numbers=["18462"],
            source_text="销售额 18462 元，共 221 行",
            strict_numbers=True,
        )
        assert verdict["verdict"] == "pass", verdict.get("checks")

    @pytest.mark.asyncio
    async def test_make_docx_auto_verification_from_task_text(self, registry, tmp_path):
        suffix = uuid.uuid4().hex[:6]
        ctx = {
            "run_id": f"run_auto_{suffix}",
            "workspace": str(tmp_path),
            "task_text": "写一份分析报告，要求包含表格，包含以下章节：摘要、结论",
        }
        # No table -> derived min_tables/required_sections fail automatically.
        bad = await registry.execute(
            "make_docx",
            {
                "title": f"无表格-{suffix}",
                "sections": [{"heading": "摘要", "body": "只有文字。"}],
                "filename": f"no_table_{suffix}",
            },
            context=ctx,
            user_confirmed=True,
        )
        bdata = bad["result"]
        assert bdata["success"] is True
        assert bdata["verified_success"] is False
        assert "structure_mismatch" in bdata["verification"]["failure_categories"]

        good = await registry.execute(
            "make_docx",
            {
                "title": f"带表格-{suffix}",
                "sections": [
                    {
                        "heading": "摘要",
                        "body": "本期结论。",
                        "tables": [
                            {
                                "headers": ["指标", "数值"],
                                "rows": [["营收", "18462"], ["门店", "3"]],
                                "caption": "核心指标",
                            }
                        ],
                    },
                    {"heading": "结论", "body": "保持增长。"},
                ],
                "filename": f"with_table_{suffix}",
            },
            context=ctx,
            user_confirmed=True,
        )
        gdata = good["result"]
        assert gdata["success"] is True
        assert gdata["table_count"] == 1
        assert gdata["verified_success"] is True, gdata["verification"]
        assert gdata["verification"]["applied_constraints"]["min_tables"] == 1


class TestRepairNudge:
    def test_failed_verification_is_fed_back_once(self, tmp_path):
        class _Gateway:
            def __init__(self):
                self.calls = 0
                self.messages_seen = []

            async def complete(self, messages, tools=None):
                self.messages_seen.append(list(messages))
                self.calls += 1
                if self.calls <= 2:
                    return ModelResponse(
                        content="", tool_calls=[ToolCall(id=f"c{self.calls}", name="make_docx", arguments="{}")]
                    )
                return ModelResponse(content="已修复")

        class _Executor:
            async def execute_tool(self, tool_name, arguments, context=None):
                return ExecutionResult(
                    True,
                    {
                        "success": True,
                        "filename": "report.docx",
                        "artifact_id": "art_fixed",
                        "verified_success": False,
                        "verification": {
                            "failure_categories": ["structure_mismatch"],
                            "checks": [{"status": "fail", "detail": "表格数 0 < 1"}],
                        },
                    },
                    tool_name,
                    None,
                )

        gateway = _Gateway()
        runner = NativeAgentRunner(
            store=RunStore(tmp_path / "entelechy.db"),
            gateway=gateway,
            executor=_Executor(),
            policy=AgentRuntimePolicy(max_iterations=8, max_tool_calls=10),
        )
        result = asyncio.run(runner.run("写一份带表格的报告", session_id="s1"))
        assert result.status == "succeeded"
        nudges = [
            m.content
            for msgs in gateway.messages_seen
            for m in msgs
            if m.role == "user" and "未通过独立验证" in str(m.content)
        ]
        assert len(nudges) == 1
        assert "表格数 0 < 1" in nudges[0]


# --------------------------------------------------------------------------- B2


class TestDocxTables:
    def test_sections_tables_render_real_word_table(self, tmp_path):
        from docx import Document

        from entelechy.tools.document_gen import make_docx

        suffix = uuid.uuid4().hex[:6]
        res = asyncio.run(
            make_docx(
                title=f"表格-{suffix}",
                sections=[
                    {
                        "heading": "销售明细",
                        "body": ["本段为说明。"],
                        "tables": [
                            {
                                "headers": ["门店", "销售额"],
                                "rows": [["华东", "18462"], ["华南", "9231"]],
                                "caption": "分店销售",
                            }
                        ],
                    }
                ],
                filename=f"tbl_{suffix}",
            )
        )
        assert res["success"] is True
        assert res["table_count"] == 1
        doc = Document(res["path"])
        assert len(doc.tables) == 1
        table = doc.tables[0]
        assert [c.text for c in table.rows[0].cells] == ["门店", "销售额"]
        assert [c.text for c in table.rows[1].cells] == ["华东", "18462"]
        texts = [p.text for p in doc.paragraphs]
        assert any("表 1" in t and "分店销售" in t for t in texts)


class TestXlsxFormulasAndCharts:
    def test_formulas_charts_formats_and_verification(self, registry, tmp_path):
        import openpyxl

        suffix = uuid.uuid4().hex[:6]
        res = asyncio.run(
            __import__("entelechy.tools.document_gen", fromlist=["make_xlsx"]).make_xlsx(
                sheets=[
                    {
                        "name": "销售",
                        "headers": ["月份", "销售额", "占比"],
                        "rows": [
                            ["1月", 1000, "=B2/SUM(B2:B4)"],
                            ["2月", 1200, "=B3/SUM(B2:B4)"],
                            ["合计", {"formula": "SUM(B2:B3)"}, ""],
                        ],
                        "col_formats": {"销售额": "#,##0", "占比": "0.0%"},
                        "cond_formats": [{"col": "销售额", "type": "data_bar"}],
                        "charts": [
                            {
                                "type": "bar",
                                "title": "月度销售",
                                "categories": "月份",
                                "values": ["销售额"],
                            }
                        ],
                    }
                ],
                filename=f"xchart_{suffix}",
            )
        )
        assert res["success"] is True
        assert res["formula_count"] == 3
        assert res["chart_count"] == 1
        wb = openpyxl.load_workbook(res["path"])
        ws = wb.active
        assert ws["C2"].value == "=B2/SUM(B2:B4)"
        assert ws["B4"].value == "=SUM(B2:B3)"
        assert ws["B2"].number_format == "#,##0"
        assert ws.freeze_panes == "A2"
        assert ws.auto_filter.ref == "A1:C4"
        assert len(ws._charts) == 1
        chart = ws._charts[0]
        assert chart.series[0].val.numRef.f == "'销售'!$B$2:$B$4"
        assert chart.series[0].cat.numRef.f == "'销售'!$A$2:$A$4"
        assert len(list(ws.conditional_formatting)) == 1

    @pytest.mark.asyncio
    async def test_make_xlsx_tool_wires_constraints(self, registry, tmp_path):
        suffix = uuid.uuid4().hex[:6]
        res = await registry.execute(
            "make_xlsx",
            {
                "headers": ["区域", "收入"],
                "rows": [["华东", 600], ["华南", 500]],
                "charts": [{"type": "pie", "title": "占比", "values": ["收入"], "categories": "区域"}],
                "filename": f"xtool_{suffix}",
                "constraints": {"required_sheets": ["不存在的表"]},
            },
            context={"run_id": f"run_x_{suffix}", "workspace": str(tmp_path)},
            user_confirmed=True,
        )
        data = res["result"]
        assert data["success"] is True
        assert data["chart_count"] == 1
        assert data["verified_success"] is False
        assert "missing_section" in data["verification"]["failure_categories"]


# --------------------------------------------------------------------------- B5


class TestCodeExecuteGuard:
    def test_safe_modules_extended_and_escapes_blocked(self):
        from entelechy.tools.code_execute import _is_ast_safe

        ok, _ = _is_ast_safe("import openpyxl\nimport zipfile\nwb = openpyxl.Workbook()")
        assert ok is True

        for bad in (
            "exec(open('x').read())",
            "open('/etc/passwd').read()",
            "eval('1+1')",
            "__import__('os').system('id')",
            "x = (1).__class__.__bases__[0]",
            "print(__builtins__)",
        ):
            ok, reason = _is_ast_safe(bad)
            assert ok is False, bad

    def test_code_execute_rejects_exec(self):
        from entelechy.tools.code_execute import code_execute

        res = asyncio.run(code_execute(code="exec('print(1)')", timeout=10))
        assert res["success"] is False
        assert "not allowed" in res["stderr"]


# --------------------------------------------------------------------------- B6


class TestPathSemantics:
    def test_get_file_info_workspace_relative(self, tmp_path):
        from entelechy.tools.system_info import get_file_info

        target = tmp_path / "report.docx"
        target.write_bytes(b"hello")
        res = asyncio.run(get_file_info("report.docx", context={"workspace": str(tmp_path)}))
        assert res["success"] is True
        assert res["file_info"]["path"] == str(target.resolve())
        assert res["file_info"]["size"] == 5

        missing = asyncio.run(get_file_info("nope.docx", context={"workspace": str(tmp_path)}))
        assert missing["success"] is False
        assert missing.get("searched")

    def test_get_directory_tree_workspace_relative(self, tmp_path):
        from entelechy.tools.system_info import get_directory_tree

        (tmp_path / "sub").mkdir()
        (tmp_path / "sub" / "a.txt").write_text("x", encoding="utf-8")
        res = asyncio.run(
            get_directory_tree("sub", max_depth=2, context={"workspace": str(tmp_path)})
        )
        assert res["success"] is True
        assert res["tree"]["name"] == "sub"
        assert any(c.get("name") == "a.txt" for c in res["tree"].get("children", []))

    def test_run_python_analysis_resolves_workspace_input_data(self, tmp_path):
        from entelechy.tools.document_gen import run_python_analysis

        (tmp_path / "data.csv").write_text("a,b\n1,2\n3,4\n", encoding="utf-8")
        res = asyncio.run(
            run_python_analysis(
                code=(
                    "import pandas as pd\n"
                    "df = pd.read_csv('input_data.csv')\n"
                    "print('ROWS', len(df), int(df['b'].sum()))\n"
                ),
                filename=f"wsinput_{uuid.uuid4().hex[:6]}",
                input_data="data.csv",
                timeout=60,
                context={"workspace": str(tmp_path)},
            )
        )
        if not res.get("success") and "未找到可用的 Python 解释器" in str(res.get("error", "")):
            pytest.skip("no science python interpreter in this environment")
        assert res["success"] is True, res
        assert "ROWS 2 6" in res["stdout"]


# --------------------------------------------------------------------------- B3


class TestBrowserInCore:
    def test_browser_acceptance_tools_in_core_profile(self):
        from entelechy.tools import profiles

        for name in ("browser_navigate", "browser_screenshot", "browser_click", "browser_fill"):
            assert name in profiles.CORE_TOOLS
            assert "core" in profiles.profiles_for(name, "browser")

    def test_core_filter_includes_browser_screenshot(self, registry):
        from entelechy.tools.profiles import filter_by_profile

        names = {s.name for s in filter_by_profile(registry.list_tools(), "core")}
        assert {"browser_navigate", "browser_screenshot", "browser_extract"} <= names
