"""W15 closure tests: model-callable W11/W12 artifact tools and runtime verification."""
from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest

from entelechy.config import AgentConfig
from entelechy.tools import register_builtin_tools
from entelechy.tools.registry import ToolRegistry


@pytest.fixture
def registry() -> ToolRegistry:
    cfg = AgentConfig()
    reg = ToolRegistry(cfg.tools)
    register_builtin_tools(reg)
    return reg


def _doc_spec(suffix: str) -> dict:
    return {
        "title": f"季度研究报告-{suffix}",
        "subtitle": "Q3 复盘",
        "author": "研究组",
        "sections": [
            {
                "heading": "核心结论",
                "paragraphs": ["营收同比增长 12% [1]，利润率保持稳定。"],
                "bullets": ["保持投入", "关注回款风险"],
                "citations": ["[1] Q3 财务数据表"],
            },
            {
                "heading": "关键数据",
                "table": {"headers": ["指标", "数值"], "rows": [["营收", "1280"], ["利润", "230"]]},
            },
        ],
        "citations": ["[2] 内部访谈纪要"],
    }


class TestArtifactTools:
    @pytest.mark.asyncio
    async def test_generate_edit_verify_export_handoff_roundtrip(self, registry: ToolRegistry, tmp_path: Path):
        from entelechy.artifacts.model import resolve_generated_name

        suffix = uuid.uuid4().hex[:6]
        ctx = {"run_id": f"run_{suffix}", "workspace": str(tmp_path)}

        gen = await registry.execute(
            "artifact_generate",
            {"kind": "docx", "spec": _doc_spec(suffix), "template": "report", "source_files": ["brief.pdf"]},
            context=ctx,
            user_confirmed=True,
        )
        assert gen["success"] is True
        art = gen["result"]
        assert art["success"] is True
        assert art["artifact_id"].startswith("art_")
        assert art["latest_version"] == 1
        assert art["source_run_id"] == f"run_{suffix}"
        artifact_id = art["artifact_id"]
        generated_name = art["name"]

        edit = await registry.execute(
            "artifact_edit",
            {
                "artifact_id": artifact_id,
                "operation": "replace_paragraph",
                "find": "核心结论",
                "replace": "核心结论（修订）",
            },
            context=ctx,
            user_confirmed=True,
        )
        assert edit["success"] is True
        edited = edit["result"]
        assert edited["latest_version"] == 2
        assert edited["name"].endswith("_v2.docx")
        from docx import Document

        edited_path = resolve_generated_name(edited["name"])
        paragraphs = [p.text for p in Document(str(edited_path)).paragraphs]
        assert any("核心结论（修订）" in p for p in paragraphs)
        assert generated_name != edited["name"]

        verify = await registry.execute(
            "artifact_verify",
            {
                "artifact_id": artifact_id,
                "expected_numbers": ["1280", "230", "12%"],
                "expected_citations": ["Q3 财务数据表", "内部访谈纪要"],
            },
            context=ctx,
            user_confirmed=True,
        )
        assert verify["success"] is True
        verdict = verify["result"]
        assert verdict["success"] is True
        assert verdict["verified_success"] is True, json.dumps(verdict, ensure_ascii=False)[:800]
        assert verdict["verdict"] == "pass"
        assert verdict["verified_success_recorded"] is True
        assert verdict["artifact_id"] == artifact_id
        assert verdict["version"] == 2

        export = await registry.execute(
            "artifact_export",
            {"artifact_id": artifact_id, "filename": f"export_{suffix}.docx"},
            context=ctx,
            user_confirmed=True,
        )
        exported = export["result"]
        assert exported["success"] is True
        exported_path = Path(exported["path"])
        assert exported_path.is_file()
        assert exported_path.parent == tmp_path.resolve()
        assert isinstance(exported["content_hash"], str) and len(exported["content_hash"]) == 64

        escaped = await registry.execute(
            "artifact_export",
            {"artifact_id": artifact_id, "filename": "escape.docx", "target_dir": "/tmp"},
            context=ctx,
            user_confirmed=True,
        )
        escaped_res = escaped["result"]
        assert escaped_res["success"] is False
        assert escaped_res["code"] == "invalid_target_dir"
        assert not (Path("/tmp") / "escape.docx").exists()

        handoff = await registry.execute(
            "artifact_handoff",
            {"artifact_id": artifact_id, "dry_run": True},
            context=ctx,
            user_confirmed=True,
        )
        ho = handoff["result"]
        assert ho["success"] is True
        assert ho["dry_run"] is True
        assert ho["external_editor"] is True
        assert ho["command"]

        listed = await registry.execute("artifact_list", {"limit": 100}, context=ctx, user_confirmed=True)
        listed_ids = {item["artifact_id"] for item in listed["result"]["artifacts"]}
        assert artifact_id in listed_ids

    @pytest.mark.asyncio
    async def test_handoff_requires_confirmation_without_grant(self, registry: ToolRegistry, tmp_path: Path):
        spec = registry.get("artifact_handoff")
        assert spec.requires_confirm is True
        result = await registry.execute(
            "artifact_handoff",
            {"artifact_id": "art_missing"},
            context={"workspace": str(tmp_path)},
            user_confirmed=False,
        )
        assert result["success"] is False
        assert "requires user confirmation" in (result["error"] or "")


class TestLegacyOfficeRuntimeVerification:
    @pytest.mark.asyncio
    async def test_make_pptx_adopts_and_verifies_with_citations_and_numbers(
        self, registry: ToolRegistry, tmp_path: Path
    ):
        suffix = uuid.uuid4().hex[:6]
        ctx = {"run_id": f"run_pptx_{suffix}", "workspace": str(tmp_path)}
        result = await registry.execute(
            "make_pptx",
            {
                "title": f"运行时校验-{suffix}",
                "slides": [
                    {"title": "增长亮点", "bullets": ["收入增长 15% [1]"], "notes": "来源 brief.pdf"},
                    {"title": "参考资料", "bullets": ["[1] Q3 数据表"]},
                ],
                "subtitle": "来源：brief.pdf",
                "expected_citations": ["Q3 数据表"],
                "expected_numbers": ["15%"],
            },
            context=ctx,
            user_confirmed=True,
        )
        assert result["success"] is True
        data = result["result"]
        assert data["success"] is True
        assert data["artifact_id"].startswith("art_")
        assert data["artifact_version"] >= 1
        assert data["verified_success"] is True, json.dumps(data.get("verification"), ensure_ascii=False)[:1000]
        assert data["verification"]["verdict"] == "pass"
        categories = data["verification"]["failure_categories"]
        assert categories == []

        from entelechy.artifacts.store import ArtifactStore
        from entelechy.artifacts.model import resolve_generated_name

        store = ArtifactStore()
        artifact = store.get_artifact(data["artifact_id"])
        assert artifact["verified_success"] is True
        assert artifact["kind"] == "pptx"
        assert artifact["verification"]["verdict"] == "pass"
        assert resolve_generated_name(data["filename"]).is_file()

    @pytest.mark.asyncio
    async def test_make_pptx_unresolved_citation_fails_runtime_verification(
        self, registry: ToolRegistry, tmp_path: Path
    ):
        suffix = uuid.uuid4().hex[:6]
        result = await registry.execute(
            "make_pptx",
            {
                "title": f"引用缺失-{suffix}",
                "slides": [
                    {"title": "结论", "bullets": ["关键结论 [9]"]},
                ],
            },
            context={"run_id": f"run_bad_{suffix}", "workspace": str(tmp_path)},
            user_confirmed=True,
        )
        assert result["success"] is True
        data = result["result"]
        assert data["success"] is True
        assert data["verified_success"] is False
        assert "unresolved_citation" in data["verification"]["failure_categories"]
        assert "warning" in data

    @pytest.mark.asyncio
    async def test_make_docx_missing_expected_number_fails_runtime_verification(
        self, registry: ToolRegistry, tmp_path: Path
    ):
        suffix = uuid.uuid4().hex[:6]
        result = await registry.execute(
            "make_docx",
            {
                "title": f"数字缺失-{suffix}",
                "sections": [{"heading": "摘要", "body": "本期营收 1280 万元。"}],
                "expected_numbers": ["1280", "9999"],
            },
            context={"run_id": f"run_docx_{suffix}", "workspace": str(tmp_path)},
            user_confirmed=True,
        )
        assert result["success"] is True
        data = result["result"]
        assert data["verified_success"] is False
        assert "missing_number" in data["verification"]["failure_categories"]
        assert data["artifact_id"].startswith("art_")

    @pytest.mark.asyncio
    async def test_make_xlsx_and_html_are_adopted_with_verification(
        self, registry: ToolRegistry, tmp_path: Path
    ):
        suffix = uuid.uuid4().hex[:6]
        ctx = {"run_id": f"run_misc_{suffix}", "workspace": str(tmp_path)}
        xlsx = await registry.execute(
            "make_xlsx",
            {"headers": ["区域", "收入"], "rows": [["华东", 600]], "filename": f"tbl_{suffix}"},
            context=ctx,
            user_confirmed=True,
        )
        xdata = xlsx["result"]
        assert xdata["success"] is True
        assert xdata["artifact_id"].startswith("art_")
        assert xdata["verified_success"] is True

        html = await registry.execute(
            "make_html",
            {"title": f"页面-{suffix}", "body": "<h1>Hello</h1><p>正文</p>"},
            context=ctx,
            user_confirmed=True,
        )
        hdata = html["result"]
        assert hdata["success"] is True
        assert hdata["artifact_id"].startswith("art_")
        assert hdata["verified_success"] is True
