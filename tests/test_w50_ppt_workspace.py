"""v0.9.44 tests: default workspace fix, export fallback and PPT design uplift."""
from __future__ import annotations

import asyncio

import pytest


def _isolate(monkeypatch, tmp_path):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    monkeypatch.setenv("ENTELECHY_CONFIG_DIR", str(cfg))
    return cfg


class TestDefaultWorkspace:
    def test_root_or_empty_workspace_maps_to_managed_default(self, tmp_path):
        from entelechy.config import AgentConfig, default_workspace_dir

        default = default_workspace_dir()
        assert str(default) != "/"
        assert default.name == "Entelechy"
        for raw in ("/", "", "   "):
            cfg = AgentConfig(workspace=raw)
            assert cfg.workspace == str(default)

        custom = str(tmp_path / "myproj")
        assert AgentConfig(workspace=custom).workspace == custom

    def test_default_workspace_is_auto_trusted_but_explicit_untrust_wins(self, monkeypatch, tmp_path):
        from entelechy.config import default_workspace_dir
        from entelechy.core.workspace_trust import WorkspaceTrustStore

        _isolate(monkeypatch, tmp_path)
        store = WorkspaceTrustStore()
        default = default_workspace_dir()
        assert store.status(default) == "trusted"
        assert store.is_trusted(default) is True
        # other arbitrary folders still require explicit trust
        other = tmp_path / "other"
        other.mkdir()
        assert store.status(other) == "unknown"
        assert store.is_trusted(other) is False
        store.untrust(default)
        assert store.status(default) == "untrusted"


class TestArtifactExportRootWorkspace:
    def test_root_workspace_exports_to_default_folder(self, monkeypatch, tmp_path):
        from entelechy.artifacts.generate import generate_artifact
        from entelechy.artifacts.store import ArtifactStore
        from entelechy.tools import artifact_tools
        import entelechy.config as config_mod

        _isolate(monkeypatch, tmp_path)
        fallback_dir = tmp_path / "Downloads" / "Entelechy"
        monkeypatch.setattr(config_mod, "default_workspace_dir", lambda: fallback_dir)
        store = ArtifactStore(tmp_path / "artifacts.db")
        artifact = generate_artifact(
            "pptx",
            {"title": "根路径导出", "slides": [{"title": "结论", "bullets": ["a"]}]},
            template="briefing",
            store=store,
        )
        monkeypatch.setattr(artifact_tools, "_store", lambda: store)
        # Legacy workspace="/" (launchd cwd) + target_dir="." used to fail 4x with invalid_target_dir
        res = asyncio.run(artifact_tools.artifact_export(
            artifact_id=artifact["artifact_id"],
            filename="根路径导出.pptx",
            target_dir=".",
            context={"workspace": "/", "workspace_trusted": False},
        ))
        assert res["success"] is True
        assert res["code"] if "code" in res else True
        out = res["path"]
        assert out.startswith(str(fallback_dir))
        assert (fallback_dir / "根路径导出.pptx").exists()
        assert "path_note" in res


class TestPptDesignUplift:
    def test_skips_filler_closing_and_auto_splits_dense_bullets(self, monkeypatch, tmp_path):
        from pptx import Presentation
        from pptx.enum.shapes import MSO_SHAPE
        from entelechy.tools.document_gen import make_pptx

        _isolate(monkeypatch, tmp_path)
        dense = [
            "条目一：低空经济连续三年写入政府工作报告，战略定位持续升级",
            "条目二：空域分类管理试点扩至 12 个城市，审批周期明显缩短",
            "条目三：地方专项债与产业基金规模突破千亿元，覆盖全产业链",
            "条目四：eVTOL 适航取证进入密集期，多家头部企业完成关键审定",
            "条目五：低空基础设施加速铺设，起降点与通信导航网络同步推进",
            "条目六：安全监管与运行标准逐步完善，商业化运营边界更加清晰",
        ]
        res = asyncio.run(make_pptx(
            title="低空经济展望",
            slides=[
                {"title": "核心结论", "bullets": dense},
                {"title": "风险提示", "bullets": ["适航认证周期长", "基础设施仍不均衡"]},
                {"title": "谢谢", "bullets": ["感谢聆听"]},
            ],
            filename="design_uplift.pptx",
        ))
        assert res["success"] is True
        assert res["skipped_filler_slides"] == 1
        assert res["slide_count"] == 3  # cover + 2 content slides
        assert res["design_audit"]["layouts"].get("two-col-split") == 1
        prs = Presentation(res["path"])
        assert len(prs.slides) == 3
        dense_slide = prs.slides[1]
        rounded = []
        for sh in dense_slide.shapes:
            try:
                if sh.auto_shape_type == MSO_SHAPE.ROUNDED_RECTANGLE:
                    rounded.append(sh)
            except (ValueError, AttributeError):
                continue
        assert len(rounded) == 2  # auto-split into two rounded panels

    def test_design_audit_warns_about_text_wall(self, monkeypatch, tmp_path):
        from entelechy.tools.document_gen import make_pptx

        _isolate(monkeypatch, tmp_path)
        slides = [
            {"title": f"第{i}部分", "bullets": [f"要点 {i}-1", f"要点 {i}-2", f"要点 {i}-3"]}
            for i in range(1, 7)
        ]
        res = asyncio.run(make_pptx(title="文字墙测试", slides=slides, filename="text_wall.pptx"))
        assert res["success"] is True
        audit = res["design_audit"]
        assert audit["bullet_slides"] == 6
        assert audit["data_visual_slides"] == 0
        warnings = " ".join(res.get("warnings") or [])
        assert "版式偏单一" in warnings
        assert "缺少数据/视觉版式" in warnings

    def test_runner_prompt_has_ppt_design_rules(self):
        from entelechy.core.runner_prompt import build_runner_system_prompt

        prompt = build_runner_system_prompt(workspace="/tmp/ws", tool_profile="office")
        assert "演示稿" in prompt
        assert "不得超过内容页一半" in prompt
        assert "design_audit" in prompt
