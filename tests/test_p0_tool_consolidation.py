"""P0 tool consolidation guard (2026-12).

Locks the model-facing tool surface after removing/merging redundant tools:
  * retired tools are no longer registered (implementations stay importable)
  * browser_interact is the single merged WebBridge interaction entry
  * heavy/placeholder tools only appear under the experimental profile
  * every registered tool still carries complete W03 metadata
"""
from __future__ import annotations

from pathlib import Path

import pytest

from entelechy.config import AgentConfig
from entelechy.tools import register_builtin_tools
from entelechy.tools.profiles import (
    BUILTIN_TOOL_NAMES,
    EXPERIMENTAL_TOOLS,
    RETIRED_TOOLS,
    VALID_PROFILES,
)
from entelechy.tools.registry import ToolRegistry

REPO_ROOT = Path(__file__).resolve().parents[1]


def _registry() -> ToolRegistry:
    cfg = AgentConfig()
    reg = ToolRegistry(cfg.tools)
    register_builtin_tools(reg)
    return reg


class TestRetiredTools:
    def test_retired_tools_are_not_registered(self):
        reg = _registry()
        registered = {t.name for t in reg.list_tools()}
        assert not (registered & set(RETIRED_TOOLS)), sorted(registered & set(RETIRED_TOOLS))
        for name in RETIRED_TOOLS:
            assert name not in registered, name
            assert name not in BUILTIN_TOOL_NAMES, name

    def test_retired_implementations_remain_importable(self):
        # 实现保留给内部/API 直接调用，只是不再暴露给模型。
        from entelechy.tools.notification import send_alert  # noqa: F401
        from entelechy.tools.scheduling import schedule_task  # noqa: F401
        from entelechy.tools.text_processing import text_summarize  # noqa: F401
        from entelechy.tools.remote_tools import remote_pair  # noqa: F401

        assert callable(send_alert) and callable(text_summarize)

    def test_retired_groups_fully_gone(self):
        reg = _registry()
        names = {t.name for t in reg.list_tools()}
        for group in (
            ("schedule_task", "list_tasks", "cancel_task", "run_scheduled_task"),
            ("send_alert", "gateway_status"),
            ("web_interact", "web_form_submit", "web_wait_for_element", "web_take_snapshot"),
            ("text_summarize", "text_extract_entities", "text_extract_keywords", "text_detect_language"),
            ("json_query", "csv_to_json", "yaml_to_json"),
            ("remote_status", "remote_pair", "remote_set_mode", "remote_qr", "remote_push", "remote_pull", "remote_execute"),
            ("code_session_create", "code_session_run", "code_session_verify", "code_session_pr", "code_session_list", "code_session_cleanup"),
            ("skill_install", "skill_uninstall", "skill_update"),
        ):
            assert not (names & set(group)), group

    def test_profile_source_has_no_stale_names(self):
        source = (REPO_ROOT / "entelechy" / "tools" / "profiles.py").read_text(encoding="utf-8")
        for stale in ("json_to_csv", "xml_to_json", "web_extract_structured", "spawn_background_task"):
            # 只能出现在注释里，不能作为元数据 key 或 profile 成员
            for line in source.splitlines():
                stripped = line.strip()
                if stale in stripped and not stripped.startswith("#"):
                    # RETIRED_TOOLS 集合里也不应包含它们（它们从未注册过）
                    assert stale not in stripped, stripped


class TestConsolidatedSurface:
    def test_registry_counts_after_consolidation(self):
        reg = _registry()
        # 113 → 81（P0：下线 33 个 + 新增 browser_interact）
        # → 83（P2：新增 MCP 连接器工具 mcp_list_tools / mcp_call_tool）
        # → 87（1.19 computer use 升级：新增 mouse_drag / window_list / ui_inspect / ui_action）
        # → 88（P1：新增 ptc_run 程序化工具调用，进入 core profile）
        assert len(reg.list_tools()) == 88
        assert len(reg.to_openai_functions(profile="admin")) == 88
        assert len(reg.to_openai_functions(profile="core")) == 57
        assert len(reg.to_openai_functions(profile="experimental")) == 62
        computer = {s["function"]["name"] for s in reg.to_openai_functions(profile="computer")}
        assert {"screen_capture", "mouse_click", "mouse_drag", "ui_inspect", "ui_action", "window_list"} <= computer
        assert "file_read" in computer  # additive over core like web/coding/office

    def test_all_registered_tools_keep_complete_metadata(self):
        reg = _registry()
        for spec in reg.list_tools():
            assert spec.metadata_complete is True, spec.name
            assert spec.profiles, spec.name
            assert spec.side_effect_scope != "unknown", spec.name

    def test_browser_interact_is_the_merged_web_entry(self):
        reg = _registry()
        spec = reg.get("browser_interact")
        assert spec.category == "browser"
        # browser_interact includes click/fill/submit_form/execute_js, so it
        # must not be classified as read-only (it was previously duplicated in
        # READ_ONLY_SCOPES, which hid its network_write side effects).
        assert spec.read_only is False
        assert spec.side_effect_scope == "network_write"
        assert set(spec.profiles) == {"core", "web"}
        enum = spec.parameters["properties"]["action"]["enum"]
        assert {"click", "fill", "scroll", "wait", "execute_js", "snapshot", "wait_for_element", "submit_form"} <= set(enum)
        core = {t.name for t in reg.list_tools(profile="core")}
        assert "browser_interact" in core

    def test_experimental_tools_never_leak_into_default_profiles(self):
        reg = _registry()
        for profile in ("core", "office", "coding", "web"):
            names = {t.name for t in reg.list_tools(profile=profile)}
            assert not (names & set(EXPERIMENTAL_TOOLS)), (profile, names & set(EXPERIMENTAL_TOOLS))
        experimental = {t.name for t in reg.list_tools(profile="experimental")}
        assert set(EXPERIMENTAL_TOOLS) <= experimental
        assert "experimental" in VALID_PROFILES

    def test_skill_marketplace_and_automation_stay(self):
        reg = _registry()
        names = {t.name for t in reg.list_tools()}
        # 技能只保留发现/运行；定时任务只保留 automation 一套
        assert {"skill_list", "skill_search", "skill_run"} <= names
        assert {"automation_create", "automation_list", "automation_delete", "automation_run"} <= names
        assert {"send_notification", "gateway_send"} <= names


class TestSearchCitations:
    def test_search_results_carry_citation_numbers(self):
        from entelechy.tools.web_search import _number_citations

        numbered = _number_citations([
            {"title": "a", "link": "https://a.example"},
            {"title": "b", "link": "https://b.example"},
        ])
        assert [r["citation"] for r in numbered] == ["[1]", "[2]"]
        assert [r["index"] for r in numbered] == [1, 2]

    def test_prompt_reuses_search_citation_numbers(self):
        source = (REPO_ROOT / "entelechy" / "core" / "runner_prompt.py").read_text(encoding="utf-8")
        assert "citation" in source and "[n]" in source


class TestInteractiveChartHtml:
    @pytest.mark.asyncio
    async def test_make_chart_can_emit_interactive_html(self, tmp_path):
        csv = tmp_path / "sales.csv"
        csv.write_text("月份,销量\n1月,120\n2月,150\n3月,90\n", encoding="utf-8")
        reg = _registry()
        out = await reg.execute(
            "make_chart",
            {
                "data_path": str(csv),
                "chart_type": "bar",
                "x": "月份",
                "y": "销量",
                "title": "月度销量",
                "output": "html",
            },
            context={"workspace": str(tmp_path)},
        )
        assert out["success"] is True, out.get("error")
        result = out["result"]
        assert result["success"] is True, result
        assert result["output"] == "html"
        html = Path(result["path"]).read_text(encoding="utf-8")
        assert "<svg" in html and "class=\"mark\"" in html
        assert "<title>1月 · 销量: 120</title>" in html
        assert "月度销量" in html

    def test_make_chart_rejects_unknown_output(self, tmp_path):
        from entelechy.tools.data_viz import make_chart

        csv = tmp_path / "d.csv"
        csv.write_text("a,b\n1,2\n", encoding="utf-8")
        res = make_chart(data_path=str(csv), x="a", y="b", output="pdf", workspace=str(tmp_path))
        assert res["success"] is False and "png / html" in res["error"]
