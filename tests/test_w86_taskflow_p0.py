"""W86 / P0 任务流与审批闭环（对标 Trae）：全局待确认、审批卡强调、状态机与校验止损。"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "client" / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_pending_approvals_are_polled_globally_and_surfaced_everywhere():
    app = _read(SRC / "App.tsx")
    # 全局轮询，不再只在切换会话时刷新
    assert "const timer = window.setInterval(() => {" in app
    assert "void refreshPendingApprovals();" in app
    assert "void refreshActiveRuns();" in app
    assert "}, 3000);" in app
    assert 'document.addEventListener("visibilitychange", onVisible)' in app
    # 全局横幅（所有视图）+ 一键允许 / 去确认
    assert 'className="approval-banner"' in app
    assert 'role="alert" aria-live="assertive"' in app
    assert 'tf("app.approval.bannerTitle", { count: bannerApprovals.length })' in app
    # 当前会话已有内联待确认卡时，顶部横幅不重复出现
    assert "const bannerApprovals = useMemo(" in app
    assert "inlinePendingIds.has(p.request_id)" in app
    assert "const goToApproval = useCallback(" in app
    assert "const quickApprovePending = useCallback(" in app
    assert "onClick={() => void quickApprovePending(bannerApprovals[0])}" in app
    assert "onClick={() => void goToApproval(bannerApprovals[0])}" in app
    # 旧的内联 orphan 横幅被统一横幅取代
    assert "orphan-approval" not in app
    assert "orphanApprovals" in app  # 仍用于 runSummary / 兼容
    # 有待确认时不再显示误导性的"继续上次任务"
    assert "{resumableGoal && !busy && pendingApprovals.length === 0 && (" in app
    # 侧栏接收待确认会话列表
    assert "pendingSessionIds={pendingApprovals" in app


def test_sidebar_marks_sessions_waiting_for_confirmation():
    sidebar = _read(SRC / "components" / "Sidebar.tsx")
    assert "pendingSessionIds?: string[]" in sidebar
    assert "pendingSessionIds = []" in sidebar
    assert "pendingSessionIds.includes(s.id) ? \" is-pending\" : \"\"" in sidebar
    assert 'className="session__pending"' in sidebar
    assert 'tr("sidebar.session.pending")' in sidebar


def test_approval_card_is_prominent_auto_scrolled_and_has_project_hint():
    stream = _read(SRC / "components" / "ActivityStream.tsx")
    assert "data-approval-id={authorization.request_id || undefined}" in stream
    assert "cardRef.current?.scrollIntoView(" in stream
    assert 'block: "center"' in stream
    assert "prefers-reduced-motion: reduce" in stream
    # 常驻说明行已移除，改为按钮 tooltip，避免审批卡过高
    assert 'className="approval-inline__hint"' not in stream
    assert 'title={t("act.approval.projectHint")}' in stream
    # 内联审批处理抽成 callback，供横幅一键允许复用
    app = _read(SRC / "App.tsx")
    assert "const handleApprovePermission = useCallback(" in app
    assert "onApprovePermission={handleApprovePermission}" in app
    assert "const scrollToApproval = useCallback(" in app


def test_taskflow_layer_is_last_and_styles_pending_states():
    entry = _read(SRC / "styles.css")
    imp_polish = entry.index('@import "./styles/14-polish.css";')
    imp_taskflow = entry.index('@import "./styles/15-taskflow.css";')
    assert imp_taskflow > imp_polish
    css = _read(SRC / "styles" / "15-taskflow.css")
    assert "P0 任务流与审批闭环" in css
    assert "!important" not in css
    assert "html[data-theme][data-theme] .approval-banner {" in css
    assert "html[data-theme][data-theme] .approval-inline--pending {" in css
    assert "box-shadow: 0 0 0 3px var(--accent-ring), var(--shadow-sm);" in css
    assert "html[data-theme][data-theme] .approval-inline--approved .approval-inline__impact { display: none; }" in css
    assert "html[data-theme][data-theme] .session__pending {" in css


def test_i18n_keys_exist_in_both_locales():
    strings = _read(SRC / "i18n" / "strings.ts")
    zh_pairs = [
        ('"app.approval.bannerTitle": "有 {count} 个操作等待你确认"',),
        ('"app.approval.bannerHint": "确认后任务会自动继续"',),
        ('"app.approval.goReview": "去确认"',),
        ('"sidebar.session.pending": "待确认"',),
        ('"act.approval.projectHint": "选择「本项目总是允许」后，本项目内同一工具不再逐次询问。"',),
    ]
    en_pairs = [
        ('"app.approval.bannerTitle": "{count} action(s) waiting for your confirmation"',),
        ('"app.approval.bannerHint": "The task continues automatically after you confirm"',),
        ('"app.approval.goReview": "Review"',),
        ('"sidebar.session.pending": "Needs review"',),
        ('"act.approval.projectHint": "After choosing this, the same tool will not ask again in this project."',),
    ]
    for (line,) in zh_pairs + en_pairs:
        assert line in strings


def test_non_blocking_verification_warning_no_longer_asks_model_to_retry():
    tools = _read(ROOT / "entelechy" / "tools" / "artifact_tools.py")
    assert "校验提示（非阻塞，可直接交付，无需重复生成）" in tools
    # 真正的失败仍然要求修正
    assert "独立验证未通过（{categories}）；请修正后重试或调用 artifact_verify 核查。" in tools
    assert 'if verification.get("verdict") == "warning":' in tools
