"""W80 / 1.9.0: 执行流重做（叙述 + 可折叠活动组 + 人话摘要 + 内联审批 + 调试折叠）的静态契约。"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "client" / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_narrative_and_activity_model_exist():
    act = _read(SRC / "lib" / "activity.ts")
    for token in (
        "export function initialNarrative",
        "export function narrativeFromPlan",
        "export function approvalImpact",
        "export function approvalActionLabel",
        "export function buildActivity",
        "export function currentActivityLabel",
        "act.meta.sources",
        "act.meta.retry",
        "act.meta.http404",
    ):
        assert token in act, token
    # Tools are translated to human verbs, not dumped as raw names.
    for key in ("act.row.search", "act.row.openPage", "act.row.makePptxFile", "act.row.readFile", "act.row.codeRun"):
        assert key in act, key


def test_activity_stream_is_collapsible_quiet_list_with_inline_approval():
    ui = _read(SRC / "components" / "ActivityStream.tsx")
    assert 'className="act-group__head"' in ui and "aria-expanded={open}" in ui
    assert 'className="act-rows"' in ui
    assert 'className="act-row__main"' in ui
    assert "approval-inline" in ui
    assert 'onApprove(authorization, "allowed_once")' in ui
    assert 'onApprove(authorization, "allowed_project")' in ui
    assert 'onApprove(authorization, "denied")' in ui
    assert "approvalImpact(" in ui
    assert "act.approval.details" in ui
    # No raw pre blocks rendered unconditionally at the top level.
    assert "dangerouslySetInnerHTML" not in ui


def test_chat_panel_renders_narrative_and_activity_stream_without_raw_observation():
    chat = _read(SRC / "components" / "ChatPanel.tsx")
    assert 'turnNarrative(turn)' in chat
    assert '<p className="activity__narrative">{narrative}</p>' in chat
    assert "<ActivityStream" in chat
    assert 'kv-block__t">观察' not in chat
    assert "buildBlocks" not in chat
    assert "currentActivityLabel" in chat or "activity.current" in chat
    assert 'tf("chat.liveDoing"' in chat
    assert 'tf("chat.goalPrefix"' in chat
    assert 't("chat.mode.task")' in chat


def test_app_wires_narrative_phase_timestamps_multi_approval_and_cancel():
    app = _read(SRC / "App.tsx")
    assert 'initialNarrative(text)' in app
    assert "narrativeFromPlan(plan)" in app
    assert "phase: t.phase, at: new Date().toISOString()" in app
    assert 'kind: "approval"' in app and "authorizations" in app
    assert 'api.cancelRun(runId)' in app and 'tr("app.toast.runCancelled")' in app
    assert "const chatRunning = busy || runParked" in app
    assert "orphanApprovals" in app
    assert "busy={chatRunning}" in app
    assert 'decision === "allowed_project"' in app


def test_debug_metrics_are_opt_in_and_cost_is_honest():
    bar = _read(SRC / "components" / "RunMetricsBar.tsx")
    assert 'aria-expanded={open}' in bar
    assert 't("metrics.toggle")' in bar
    assert 't("metrics.costUnset")' in bar
    assert "useState(false)" in bar


def test_status_panel_puts_config_and_audit_behind_debug_fold_and_shows_goal():
    status = _read(SRC / "components" / "StatusPanel.tsx")
    assert 'className="insp-fold"' in status
    assert 't("status.debug.title")' in status
    assert "monitor-summary__task" in status and 't("status.currentTask")' in status
    # Runtime config is no longer a top-level section in the monitor.
    assert 't("status.section.runtime")' not in status.split("insp-fold", 1)[0]


def test_activity_css_is_single_line_and_responsive():
    css = _read(SRC / "styles" / "10-paper.css")
    for sel in (
        ".activity__narrative",
        ".act-group__head",
        ".act-rows",
        ".act-row__main",
        ".act-row__label",
        ".act-row__meta",
        ".act-row__status",
        ".act-spinner",
        ".act-detail",
        ".approval-inline",
        ".approval-inline__actions",
        ".insp-fold",
        ".run-metrics__toggle",
    ):
        assert sel in css, sel
    row_label = re.search(r"\.act-row__label\s*\{[^}]*\}", css)
    assert row_label and "white-space: nowrap" in row_label.group(0)
    assert "text-overflow: ellipsis" in row_label.group(0)


def test_activity_i18n_keys_have_en_parity():
    strings = _read(SRC / "i18n" / "strings.ts")
    zh_part = strings.split("export const zhCN", 1)[1].split("export const enUS", 1)[0]
    en_part = strings.split("export const enUS", 1)[1]
    zh_keys = set(re.findall(r'^\s{2}"(act\.[^"]+)"\s*:', zh_part, re.M))
    en_keys = set(re.findall(r'^\s{2}"(act\.[^"]+)"\s*:', en_part, re.M))
    assert zh_keys and zh_keys == en_keys
    for key in ('"act.narrative.plan3"', '"act.approval.allowProject"', '"act.meta.sources"', '"metrics.toggle"', '"status.debug.title"'):
        assert key in strings
    assert '"act.approval.allowProject": "本项目总是允许"' in strings
    assert '"act.narrative.doc": "我会先收集所需资料，再梳理结构与内容，最后生成可直接使用的文档。"' in strings
