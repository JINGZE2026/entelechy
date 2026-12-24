"""W89 / 对标 Trae 收口：审批不重复 · 顶部/聊天比例 · Composer 收敛 · 过程简洁 · 成果台重心。"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "client" / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_approval_banner_does_not_duplicate_inline_card_in_active_session():
    app = _read(SRC / "App.tsx")
    assert "const inlinePendingIds = useMemo(() => {" in app
    assert "if (auth.status === \"pending\" && auth.request_id) ids.add(auth.request_id);" in app
    assert "const bannerApprovals = useMemo(" in app
    assert "pendingApprovals.filter((p) => !(isChat && inlinePendingIds.has(p.request_id)))" in app
    assert "{bannerApprovals.length > 0 && (" in app
    assert 'tf("app.approval.bannerTitle", { count: bannerApprovals.length })' in app
    assert "quickApprovePending(bannerApprovals[0])" in app
    assert "goToApproval(bannerApprovals[0])" in app
    # 侧栏仍用全量待确认会话；首页仍有待确认时隐藏 resume-goal
    assert "pendingSessionIds={pendingApprovals" in app
    assert "{resumableGoal && !busy && pendingApprovals.length === 0 && (" in app


def test_activity_stream_is_flat_and_approval_card_has_no_permanent_hint_line():
    stream = _read(SRC / "components" / "ActivityStream.tsx")
    assert 'className="approval-inline__hint"' not in stream
    assert 'title={t("act.approval.projectHint")}' in stream
    assert "const approvalOnly = group.rows.length > 0 && group.rows.every((row) => row.kind === \"approval\");" in stream
    assert "const flat = approvalOnly || group.rows.length <= 2;" in stream
    assert "{!flat && (" in stream
    assert "{(flat || open) && (" in stream


def test_header_and_workbench_proportions_are_compact():
    chat = _read(SRC / "components" / "ChatPanel.tsx")
    assert 'title={`${project || "default"} / ${sessionTitleText}`}' in chat
    app = _read(SRC / "App.tsx")
    assert "const [inspectorW, setInspectorW] = useState(360);" in app
    css = _read(SRC / "styles" / "18-trae-align.css")
    assert "height: 44px; min-height: 44px;" in css
    assert "html[data-theme][data-theme] .chat__sub { display: none; }" in css
    assert "html[data-theme][data-theme] .chat__workspace-name," in css
    assert "@media (max-width: 1180px)" in css
    assert "html[data-theme][data-theme] .inspector { max-width: 330px; }" in css
    entry = _read(SRC / "styles.css")
    assert entry.index('@import "./styles/18-trae-align.css";') > entry.index('@import "./styles/17-detail.css";')


def test_canned_narrative_removed_and_composer_secondary_chips_folded():
    app = _read(SRC / "App.tsx")
    assert "initialNarrative" not in app
    assert "        narrative: undefined,\n" in app
    chat = _read(SRC / "components" / "ChatPanel.tsx")
    # 次要 chip 从工具栏移入「更多」菜单
    assert 'className="composer__chip composer__chip--preset"' not in chat
    assert 'className="composer__chip composer__chip--clarify"' not in chat
    assert 'onClick={() => { setMoreMenuOpen(false); openClarify(); }}' in chat
    assert "applyPreset(item.id); setMoreMenuOpen(false);" in chat
    assert "onUseSkill?.(sk.name); setMoreMenuOpen(false);" in chat


def test_workbench_defaults_to_artifacts_and_monitor_diagnostics_are_folded():
    hook = _read(SRC / "hooks" / "useWorkbench.ts")
    assert 'useState<WorkbenchTab>("artifacts")' in hook
    assert ': "artifacts");' in hook
    panel = _read(SRC / "components" / "StatusPanel.tsx")
    assert '{ id: "artifacts", labelKey: "status.tab.artifacts", icon: "layers" },' in panel
    assert panel.index('id: "artifacts"') < panel.index('id: "monitor"')
    assert 'useState<WorkbenchTab>("artifacts")' in panel
    assert 'className="insp-fold insp-fold--advanced"' in panel
    assert 't("status.monitor.advanced")' in panel
    css = _read(SRC / "styles" / "18-trae-align.css")
    assert "html[data-theme][data-theme] .approval-inline { padding: 10px 12px; gap: 5px; }" in css
    assert "html[data-theme][data-theme] .act-group--flat { margin: 0; }" in css
    assert "!important" not in css
    strings = _read(SRC / "i18n" / "strings.ts")
    assert '"status.monitor.advanced": "权限、观测与能力详情"' in strings
    assert '"status.monitor.advanced": "Permissions, observability & capabilities"' in strings
