"""W24 frontend Phase 2: structured steps, clarification card, / and @, presets, browser sync."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "client" / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class TestComposerAssistants:
    def test_slash_commands_and_at_references(self):
        chat = _read(SRC / "components" / "ChatPanel.tsx")
        for marker in ("SLASH_COMMANDS", "/计划", "/调研", "/总结", "/任务", "/聊天", "/技能"):
            assert marker in chat, marker
        assert "composer__popover--slash" in chat and "composer__popover--at" in chat
        assert "const applySlash =" in chat and "const applyAt =" in chat
        assert "getFsTree(" in chat and "flattenFiles(" in chat
        assert "applyAt(atItems[" in chat
        assert 'aria-label="指令"' in chat and 'aria-label="引用"' in chat

    def test_presets_switch_mode_and_permission(self):
        chat = _read(SRC / "components" / "ChatPanel.tsx")
        assert "type PresetId =" in chat
        assert 'label: "标准"' in chat and 'label: "研究"' in chat and 'label: "代码"' in chat and 'label: "极简"' in chat
        assert "模式预设" in chat and "applyPreset(item.id)" in chat
        assert "const applyPreset =" in chat
        assert 'onModeChange("chat")' in chat and 'onPermissionModeChange?.(id === "standard" ? "suggest" : "auto_edit")' in chat

    def test_clarification_card_before_execution(self):
        chat = _read(SRC / "components" / "ChatPanel.tsx")
        assert "ClarifyState" in chat and "clarifyOptionsFor" in chat
        assert "const openClarify =" in chat and "const sendClarified =" in chat
        assert "clarify-card" in chat and "发送前澄清" in chat
        assert "[澄清确认]" in chat
        assert "先澄清" in chat and "setMoreMenuOpen(false); openClarify();" in chat
        assert "跳过确认，直接执行" in chat


class TestStructuredMessageFlow:
    def test_steps_wrapped_and_approval_hierarchy(self):
        chat = _read(SRC / "components" / "ChatPanel.tsx")
        activity = _read(SRC / "components" / "ActivityStream.tsx")
        assert "<ActivityStream" in chat and 'className="activity"' in activity
        # v0.9.41: no task shell; WorkBuddy-style inline elapsed/live meta inside the message.
        # v1.8.0: copy is resolved through the shared i18n table.
        # v1.9.0: steps render as quiet activity rows; approvals are inline with allow-project.
        strings = _read(SRC / "i18n" / "strings.ts")
        assert "msg__elapsed" in chat and 'tf("chat.elapsed"' in chat
        assert '"chat.elapsed": "已处理 {elapsed}"' in strings
        assert "ExecutionSummary" not in chat and "execution-summary" not in chat
        assert 'onClick={() => onApprove(authorization, "allowed_once")}' in activity
        assert 'onClick={() => onApprove(authorization, "allowed_project")}' in activity
        assert 'onClick={() => onApprove(authorization, "denied")}' in activity
        assert '"act.approval.allowOnce": "允许一次"' in strings
        assert '"act.approval.allowProject": "本项目总是允许"' in strings
        assert '"act.approval.deny": "拒绝"' in strings

    def test_css_phase2_components(self):
        css = _read(SRC / "styles" / "09-workbench.css")
        for sel in (".turn-steps", ".clarify-card", ".clarify-option", ".composer__popover", ".monitor-summary"):
            assert sel in css, sel


class TestBrowserAndMonitorSync:
    def test_browser_tool_opens_workbench(self):
        card = _read(SRC / "components" / "BrowserToolCard.tsx")
        assert "onOpenInWorkbench?: (url: string) => void;" in card
        assert "在工作台打开" in card
        chat = _read(SRC / "components" / "ChatPanel.tsx")
        assert "onOpenBrowser={onOpenBrowser}" in chat
        activity = _read(SRC / "components" / "ActivityStream.tsx")
        assert "onOpenInWorkbench={onOpenBrowser}" in activity
        app = _read(SRC / "App.tsx")
        hook = _read(SRC / "hooks" / "useWorkbench.ts")
        assert "const openBrowserInWorkbench = useCallback" in hook
        assert "setBrowserRequest({ url, nonce: Date.now() })" in hook
        assert "onOpenBrowser={openBrowserInWorkbench}" in app
        browser = _read(SRC / "components" / "InspectorBrowser.tsx")
        assert "request?: { url: string; nonce: number } | null;" in browser
        assert "External requests" in browser and "request?.nonce" in browser

    def test_workbench_controlled_tab_and_monitor_summary(self):
        status = _read(SRC / "components" / "StatusPanel.tsx")
        assert "export type WorkbenchTab =" in status
        assert "tab?: WorkbenchTab;" in status and "onTabChange?: (tab: WorkbenchTab) => void;" in status
        assert "browserRequest?: { url: string; nonce: number } | null;" in status
        assert "runSummary?:" in status and "monitor-summary" in status
        strings = _read(SRC / "i18n" / "strings.ts")
        assert 't("status.summary.current")' in status and 't("status.stat.pending")' in status
        assert '"status.summary.current": "当前任务"' in strings
        assert '"status.stat.pending": "待审批"' in strings
        assert "<InspectorBrowser toast={toast} sessionId={sessionId} request={browserRequest} />" in status
        app = _read(SRC / "App.tsx")
        assert 'openTab({ kind: "browser", title: browserTabTitle(browserRequest.url)' in app
        # 1.15.0：工作区网页标签改用专用 BrowserTab（旧 InspectorBrowser 仅保留在 legacy StatusPanel）
        assert 'wsActiveTab?.kind === "browser"' in app
        assert "ws-tabbody--browser" in app
        assert "tabId={browserTab ? browserTab.id : null}" in app
        assert "onTabMeta=" in app
