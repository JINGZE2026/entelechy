"""W79 / 1.8.0: 前端体验审查 15 项修复的回归守卫（静态契约 + 后端管理端点）。"""
from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "client" / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


CJK = re.compile(r"[\u4e00-\u9fff]")


def _code_cjk_lines(path: Path, allow: tuple[str, ...] = ()) -> list[str]:
    bad: list[str] = []
    for line in _read(path).splitlines():
        stripped = line.strip()
        if not CJK.search(line):
            continue
        if stripped.startswith(("//", "*", "/*", "{/*")):
            continue
        if any(token in line for token in allow):
            continue
        bad.append(stripped[:120])
    return bad


# ---------------------------------------------------------------------------
# P0: setup guidance, send feedback, API base
# ---------------------------------------------------------------------------


def test_p0_api_base_is_same_origin_with_override_and_dev_fallback():
    api = _read(SRC / "api.ts")
    assert "localStorage.getItem(\"entelechy_api\")" in api
    assert "window.location.protocol" in api and "return origin" in api
    assert 'port === "5173" || port === "1420"' in api
    assert 'export type ApiErrorKind = "timeout" | "network" | "http" | "parse" | "auth"' in api
    assert 'status === 401 || status === 403' in api
    assert 'tf("api.network"' in api


def test_p0_setup_guidance_and_actionable_errors():
    chat = _read(SRC / "components" / "ChatPanel.tsx")
    app = _read(SRC / "App.tsx")
    assert "setup-banner" in chat and 't("setup.banner.title")' in chat
    assert "needsSetup" in chat and "onOpenSettings" in chat
    assert "chat-error" in chat and 't("chat.error.retry")' in chat
    assert "onRetryLast" in chat and "onRetry={onRetryLast}" in chat
    assert "classifyFailure" in app
    assert "if (needsSetup)" in app and 'tr("chat.noKeyToast")' in app
    assert 'phase: "understanding"' in app
    assert 'className="msg__live-spinner"' in chat


# ---------------------------------------------------------------------------
# P1: naming, navigation, capabilities, memory, automations, permissions
# ---------------------------------------------------------------------------


def test_p1_naming_and_navigation_are_unified():
    strings = _read(SRC / "i18n" / "strings.ts")
    sidebar = _read(SRC / "components" / "Sidebar.tsx")
    assert '"rail.chat.label": "新建任务"' in strings
    assert '"sidebar.newTask": "新建任务"' in strings
    assert '"app.cmd.new.name": "新建任务"' in strings
    assert '"sidebar.nav2.automations": "定时任务"' in strings
    assert '"sidebar.nav2.capabilities": "能力中心"' in strings
    assert '"sidebar.nav2.library": "记忆中心"' in strings
    # Workbench (tasks) and trace inspection were intentionally removed from the sidebar.
    assert 'onView("tasks")' not in sidebar
    assert 'onView("trace")' not in sidebar and 'tr("sidebar.more.trace")' not in sidebar
    assert 'onView("automations")' in sidebar and 'onView("skills")' in sidebar
    assert 'tr("sidebar.account.signIn")' in sidebar and "已登录" not in sidebar


def test_p1_capability_cards_are_accessible_and_detail_is_complete():
    skills = _read(SRC / "components" / "SkillsPanel.tsx")
    assert 'className="capability-card__hit"' in skills
    assert 'role="button"' not in skills
    assert "BUILTIN_SKILL_KEYS" in skills
    for token in ("cap.detail.source", "cap.detail.version", "cap.detail.status", "cap.detail.permissions", "cap.detail.examples"):
        assert token in skills
    assert "useEscape" in skills and "useFocusTrap" in skills


def test_p1_memory_center_is_paginated_searchable_and_manageable():
    evo = _read(SRC / "components" / "EvolutionPanel.tsx")
    assert "PAGE_SIZE = 20" in evo and "MEMORY_PAGE = 10" in evo
    assert "downloadJson" in evo and "Blob(" in evo
    assert "deleteMemoryEpisode" in evo and "deleteEvolutionReflection" in evo and "deleteEvolutionSkill" in evo
    assert "updateEvolutionReflection" in evo and "updateEvolutionSkill" in evo
    assert "includeArchived" in evo and "CollapsibleText" in evo
    assert "evo-edit-backdrop" in evo and "evo.badge.totalAria" in evo
    assert "memoryQueryRef.current = memoryQuery" in evo


def test_p1_automations_list_first_and_modal_escape():
    auto = _read(SRC / "components" / "AutomationsPanel.tsx")
    assert "useEscape(showForm, closeForm)" in auto
    assert "ConfirmDialog" in auto
    assert "auto.list.title" in auto and "auto.templates.toggle" not in auto
    assert "auto.form.modelValue" in auto and "auto.form.timezone" in auto
    assert "auto.form.cronNote" in auto
    assert "工作任务 · Auto" not in auto and "快速模型" not in auto
    assert "auto-card-error" in auto and "auto.last.errorPrefix" in auto


def test_p1_permission_risk_and_sandbox_status():
    app = _read(SRC / "App.tsx")
    chat = _read(SRC / "components" / "ChatPanel.tsx")
    status = _read(SRC / "components" / "StatusPanel.tsx")
    assert "ConfirmDialog" in app and "pendingPermission" in app
    assert 'tr("perm.fullAuto.warning")' in app and 'tr("perm.fullAuto.confirm")' in app
    assert "perm.mode.suggest" in chat and "perm.mode.fullAuto" in chat
    assert "permission-safety" in status and "perm.workspace.trust" in status and "perm.sandbox.label" in status


def test_p1_workbench_autopens_and_sessions_manageable():
    app = _read(SRC / "App.tsx")
    sidebar = _read(SRC / "components" / "Sidebar.tsx")
    assert "useWorkspaceTabs({" in app and "openWorkspace" in app
    assert '"entelechy_pinned_sessions_v1"' in sidebar
    assert '"entelechy_archived_sessions_v1"' in sidebar
    assert 'tr("sidebar.session.pin")' in sidebar and 'tr("sidebar.session.archive")' in sidebar
    assert "search" in sidebar.lower()


def test_p1_model_selector_shows_configuration_and_capabilities():
    models = _read(SRC / "lib" / "models.ts")
    assert "modelCapabilityKeys" in models
    for name in ("ChatPanel.tsx", "TopBar.tsx", "SettingsPanel.tsx"):
        src = _read(SRC / "components" / name)
        assert "has_key" in src, name
    chat = _read(SRC / "components" / "ChatPanel.tsx")
    assert "model.menu.configureFirst" in chat and "modelCapabilityKeys(m)" in chat


# ---------------------------------------------------------------------------
# P2: Esc consistency, dark theme, i18n completion
# ---------------------------------------------------------------------------


def test_p2_escape_and_focus_trap_shared():
    focus = _read(SRC / "lib" / "focus.ts")
    assert "export function useEscape" in focus and "event.key !== \"Escape\"" in focus
    for name in ("EvolutionPanel.tsx", "AutomationsPanel.tsx", "SkillsPanel.tsx", "ChatPanel.tsx"):
        src = _read(SRC / "components" / name)
        assert "Escape" in src, name
    sidebar = _read(SRC / "components" / "Sidebar.tsx")
    assert 'event.key !== "Escape"' in sidebar


def test_p2_dark_theme_is_warm_paper_and_hero_is_compact():
    # Phase 1 (v1.10): the effective palette moved to Pure White Precision in
    # 11-precision.css; the compact hero metric still lives in 10-paper.css.
    paper = _read(SRC / "styles" / "layers" / "10-paper.css")
    assert "font-size: clamp(26px, 2.8vw, 34px);" in paper
    precision = _read(SRC / "styles" / "layers" / "11-precision.css")
    assert "--bg: #ffffff;" in precision
    assert "--bg: #0f1115;" in precision
    assert "--accent: #2563eb;" in precision
    assert "--accent: #7aa2ff;" in precision


def test_p2_panels_have_no_hardcoded_chinese_copy():
    panels = [
        SRC / "components" / "AutomationsPanel.tsx",
        SRC / "components" / "SkillsPanel.tsx",
        SRC / "components" / "GatewayPanel.tsx",
        SRC / "components" / "gateway" / "GatewayInbox.tsx",
        SRC / "components" / "gateway" / "GatewayLogs.tsx",
        SRC / "components" / "gateway" / "GatewayNav.tsx",
        SRC / "components" / "gateway" / "GatewayQrCard.tsx",
        SRC / "components" / "gateway" / "gatewayShared.tsx",
    ]
    for panel in panels:
        src = _read(panel)
        assert 'i18n/strings' in src, panel.name
        assert not _code_cjk_lines(panel, allow=('includes("过期")',)), f"{panel.name}: {_code_cjk_lines(panel)}"


# ---------------------------------------------------------------------------
# Backend endpoints added for memory management
# ---------------------------------------------------------------------------


def _make_cfg(tmp_path: Path):
    from entelechy.config import AgentConfig

    cfg = AgentConfig.load_default()
    cfg.memory.db_path = str(tmp_path / "memory.db")
    cfg.evolution.skill_dir = str(tmp_path / "skills")
    return cfg


def test_backend_memory_search_reports_archived_flag(tmp_path, monkeypatch):
    from entelechy import api_server
    from entelechy.memory.episodic_store import EpisodicStore

    cfg = _make_cfg(tmp_path)
    EpisodicStore(db_path=cfg.memory.db_path)
    with sqlite3.connect(cfg.memory.db_path) as conn:
        conn.execute(
            "INSERT INTO episodes (query, response, trace_json, success, created_at, project, tags, archived) VALUES (?,?,?,?,?,?,?,?)",
            ("已归档问题", "已归档回答", "[]", 1, "2026-12-23T00:00:00+00:00", "default", "", 1),
        )
        conn.execute(
            "INSERT INTO episodes (query, response, trace_json, success, created_at, project, tags, archived) VALUES (?,?,?,?,?,?,?,?)",
            ("当前问题", "当前回答", "[]", 1, "2026-12-23T00:01:00+00:00", "default", "", 0),
        )
        conn.commit()

    with TestClient(api_server.create_app()) as client:
        monkeypatch.setitem(api_server._api_state, "config", cfg)
        default = client.get("/memory/search").json()
        assert [it["query"] for it in default["items"]] == ["当前问题"]
        assert all(it["archived"] is False for it in default["items"])
        archived = client.get("/memory/search", params={"include_archived": "true"}).json()
        by_query = {it["query"]: it["archived"] for it in archived["items"]}
        assert by_query == {"当前问题": False, "已归档问题": True}

        # archive a row via PATCH, then delete it
        target = default["items"][0]["id"]
        assert client.patch(f"/memory/episodes/{target}", json={"archived": True}).status_code == 200
        assert client.delete(f"/memory/episodes/{target}").status_code == 200


def test_backend_reflection_edit_delete_and_skill_summary_archive(tmp_path, monkeypatch):
    from entelechy import api_server
    from entelechy.memory.episodic_store import EpisodicStore

    cfg = _make_cfg(tmp_path)
    EpisodicStore(db_path=cfg.memory.db_path)
    with sqlite3.connect(cfg.memory.db_path) as conn:
        cur = conn.execute(
            "INSERT INTO episodes (query, response, trace_json, success, created_at) VALUES (?,?,?,?,?)",
            ("q", "a", "[]", 0, "2026-12-23T00:00:00+00:00"),
        )
        ep_id = cur.lastrowid
        cur = conn.execute(
            "INSERT INTO reflections (episode_id, failure_point, root_cause, strategy, created_at) VALUES (?,?,?,?,?)",
            (ep_id, "fp-old", "rc-old", "st-old", "2026-12-23T00:00:00+00:00"),
        )
        rf_id = cur.lastrowid
        conn.commit()

    skill = Path(cfg.evolution.skill_dir) / "demo_skill"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("# Demo", encoding="utf-8")
    (skill / "meta.json").write_text(json.dumps({"name": "demo_skill", "description": "old"}), encoding="utf-8")

    with TestClient(api_server.create_app()) as client:
        monkeypatch.setitem(api_server._api_state, "config", cfg)
        patched = client.patch(f"/evolution/reflections/{rf_id}", json={"root_cause": "rc-new", "strategy": "st-new"})
        assert patched.status_code == 200
        with sqlite3.connect(cfg.memory.db_path) as conn:
            row = conn.execute("SELECT root_cause, strategy FROM reflections WHERE id = ?", (rf_id,)).fetchone()
        assert row == ("rc-new", "st-new")

        summary = client.patch("/evolution/skills/demo_skill", json={"summary": "新的技能摘要"})
        assert summary.status_code == 200
        meta = json.loads((skill / "meta.json").read_text(encoding="utf-8"))
        assert meta["description"] == "新的技能摘要"

        archived = client.delete("/evolution/skills/demo_skill")
        assert archived.status_code == 200
        assert not skill.exists()
        assert (Path(cfg.evolution.skill_dir) / "_archive" / "demo_skill").is_dir()

        assert client.delete(f"/evolution/reflections/{rf_id}").status_code == 200
        with sqlite3.connect(cfg.memory.db_path) as conn:
            assert conn.execute("SELECT COUNT(*) FROM reflections").fetchone()[0] == 0
