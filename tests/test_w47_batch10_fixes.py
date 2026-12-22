"""W47: tenth rectification batch — zh-CN/en-US i18n foundation + shell migration."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLIENT = ROOT / "client/src"
STRINGS = CLIENT / "i18n/strings.ts"

PAIR = re.compile(r'^\s{2}"([^"]+)":\s*"((?:[^"\\]|\\.)*)",\s*$', re.M)
PLACEHOLDER = re.compile(r"\{(\w+)\}")


def _zh_dict() -> dict[str, str]:
    text = STRINGS.read_text(encoding="utf-8")
    body = text.split("export const zhCN = {", 1)[1].split("} as const;", 1)[0]
    return dict(PAIR.findall(body))


def _en_dict() -> dict[str, str]:
    text = STRINGS.read_text(encoding="utf-8")
    body = text.split("export const enUS: Record<StringKey, string> = {", 1)[1].split("\n};", 1)[0]
    return dict(PAIR.findall(body))


def test_dictionaries_have_full_key_parity():
    zh = _zh_dict()
    en = _en_dict()
    assert len(zh) >= 250, f"zhCN dictionary shrunk: {len(zh)}"
    assert set(en) == set(zh), f"en-US key mismatch: missing={set(zh)-set(en)} extra={set(en)-set(zh)}"
    for key, value in en.items():
        assert value.strip(), f"empty en-US copy for {key}"
        assert sorted(PLACEHOLDER.findall(value)) == sorted(PLACEHOLDER.findall(zh[key])), (
            f"placeholder mismatch for {key}"
        )


def test_zh_cn_default_copy_preserved():
    zh = _zh_dict()
    assert zh["settings.title"] == "设置"
    assert zh["settings.tab.service"] == "服务与高级"
    assert zh["rail.chat.label"] == "新工作任务"
    assert zh["sidebar.newTask"] == "新工作任务"
    assert zh["splash.starting"] == "正在启动本地智能体服务…"
    assert zh["terminal.exitCode"] == "退出码 {code}"


def test_locale_switching_infrastructure_present():
    text = STRINGS.read_text(encoding="utf-8")
    assert 'LOCALE_STORAGE_KEY = "entelechy.locale"' in text
    assert 'export type Locale = "zh-CN" | "en-US"' in text
    assert "export function setLocale" in text
    assert "export function initLocale" in text
    assert "export function useLocale" in text
    assert "useSyncExternalStore" in text
    assert "document.documentElement.lang = currentLocale" in text
    assert 'export const DEFAULT_LOCALE: Locale = "zh-CN"' in text
    assert "LOCALE_OPTIONS" in text and '"简体中文"' in text and '"English"' in text

    main = (CLIENT / "main.tsx").read_text(encoding="utf-8")
    assert "initLocale()" in main


def test_shell_components_consume_i18n():
    shell = [
        "App.tsx",
        "components/Sidebar.tsx",
        "components/SettingsPanel.tsx",
        "components/Splash.tsx",
        "components/PanelShell.tsx",
        "components/Rail.tsx",
        "components/TopBar.tsx",
        "components/CommandPalette.tsx",
        "components/ErrorBoundary.tsx",
    ]
    for rel in shell:
        src = (CLIENT / rel).read_text(encoding="utf-8")
        assert "i18n/strings" in src, f"{rel} does not import the shared string table"

    settings = (CLIENT / "components/SettingsPanel.tsx").read_text(encoding="utf-8")
    assert "LOCALE_OPTIONS" in settings and "setLocale" in settings and "useLocale" in settings

    app = (CLIENT / "App.tsx").read_text(encoding="utf-8")
    assert "useLocale" in app
    assert "getRailItems" in app

    # Rail labels resolve at render time so a language switch updates them.
    rail = (CLIENT / "components/Rail.tsx").read_text(encoding="utf-8")
    assert "getRailItems" in rail and "useLocale" in rail
