"""W21 frontend P2 polish: settings grouping, shared PanelShell, i18n string foundation."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "client" / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class TestSharedPanelShell:
    def test_panel_shell_and_state_component(self):
        shell = _read(SRC / "components" / "PanelShell.tsx")
        assert "export default function PanelShell(" in shell
        assert "export function PanelState(" in shell
        assert 'className={`panel-state panel-state--${kind}`}' in shell
        assert "onRetry" in shell and '{t("panel.retry")}' in shell
        assert '"panel.retry": "重试"' in _read(SRC / "i18n" / "strings.ts")
        automations = _read(SRC / "components" / "AutomationsPanel.tsx")
        assert 'from "./PanelShell"' in automations
        assert "<PanelShell" in automations and "</PanelShell>" in automations
        assert '<PanelState kind="error"' in automations
        assert '<PanelState kind="loading"' in automations
        assert 'className="panel auto-panel"' not in automations

    def test_panel_state_and_settings_tabs_styles(self):
        css = _read(SRC / "styles" / "08-a11y.css")
        assert ".panel-state" in css and ".panel-state--error" in css
        assert ".settings-tabs" in css
        assert "[hidden]" in css


class TestSettingsGrouping:
    def test_settings_has_group_tabs_and_hidden_sections(self):
        settings = _read(SRC / "components" / "SettingsPanel.tsx")
        assert 'role="tablist"' in settings
        assert 'aria-selected={group === "core"}' in settings
        assert 'aria-selected={group === "service"}' in settings
        assert settings.count("hidden={group === \"core\"}") == 4
        assert settings.count("hidden={group === \"service\"}") == 3
        assert 'role="dialog"' in settings and 'aria-modal="true"' in settings
        assert "useFocusTrap(" in settings


class TestI18nFoundation:
    def test_string_table_and_migrated_surfaces(self):
        strings = _read(SRC / "i18n" / "strings.ts")
        assert "export const zhCN = {" in strings
        assert "export function t(key: StringKey): string" in strings
        assert '"settings.title": "设置"' in strings
        assert '"rail.chat.label": "新工作任务"' in strings
        assert (SRC / "i18n" / "strings.test.ts").is_file()

        rail = _read(SRC / "components" / "Rail.tsx")
        assert 'from "../i18n/strings"' in rail
        assert 'labelKey: "rail.chat.label"' in rail
        assert 'hintKey: "rail.gateway.hint"' in rail
        assert 'label: "新工作任务"' not in rail

        settings = _read(SRC / "components" / "SettingsPanel.tsx")
        assert 'from "../i18n/strings"' in settings
        assert '{t("settings.title")}' in settings
        assert '{t("settings.section.model")}' in settings
        assert "{t(\"settings.tab.service\")}" in settings
        assert "<h3>模型服务</h3>" not in settings
