"""W57: i18n batch 4 — workbench StatusPanel fully migrated to strings.ts."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "client" / "src"
STRINGS = SRC / "i18n" / "strings.ts"
PANEL = SRC / "components" / "StatusPanel.tsx"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


PAIR = re.compile(r'^\s{2}"([^"]+)":\s*"((?:[^"\\]|\\.)*)",\s*$', re.M)


def _dicts() -> tuple[dict[str, str], dict[str, str]]:
    text = _read(STRINGS)
    zh_body = text.split("export const zhCN = {", 1)[1].split("} as const;", 1)[0]
    en_body = text.split("export const enUS: Record<StringKey, string> = {", 1)[1].split("\n};", 1)[0]
    return dict(PAIR.findall(zh_body)), dict(PAIR.findall(en_body))


def test_status_panel_uses_i18n_helpers_and_locale():
    src = _read(PANEL)
    assert 'from "../i18n/strings"' in src
    assert "useLocale();" in src
    assert "localeTag()" in src
    for token in (
        't("status.title")',
        't("status.tabsAria")',
        't("status.summary.current")',
        'tf("status.summary.runningPhase"',
        'tf("status.observe.history"',
        't("status.section.capabilities")',
        't("status.cost.title")',
        't("status.tools.requiresConfirm")',
    ):
        assert token in src, token


def test_status_panel_has_no_hardcoded_ui_copy():
    src = _read(PANEL)
    # The only CJK allowed is the backend tool-category lookup table (data keys).
    for line in src.splitlines():
        if re.search(r"[\u4e00-\u9fff]", line):
            assert any(cat in line for cat in ("搜索:", "推理:")), line.strip()


def test_workbench_tabs_resolve_from_dictionary():
    src = _read(PANEL)
    zh, en = _dicts()
    keys = re.findall(r'labelKey: "([^"]+)"', src)
    assert keys == [
        "status.tab.monitor",
        "status.tab.artifacts",
        "status.tab.browser",
        "status.tab.files",
        "status.tab.changes",
        "status.tab.terminal",
    ]
    for key in keys:
        assert zh.get(key) and en.get(key), key
    assert zh["status.tab.monitor"] == "任务监控"
    assert "{t(item.labelKey)}" in src


def test_phase_and_permission_action_labels_are_keyed():
    src = _read(PANEL)
    zh, en = _dicts()
    for phase, value in (
        ("understanding", "理解"),
        ("budget_exceeded", "预算暂停"),
        ("unknown", "需核查"),
        ("waiting", "等待审批"),
    ):
        key = re.search(rf'\b{phase}: "(status\.phase\.[^"]+)"', src).group(1)
        assert zh.get(key) == value
        assert en.get(key)
    for action, value in (
        ("file_read", "读取文件"),
        ("command_exec", "执行命令"),
        ("web_fetch", "读取网页"),
    ):
        key = re.search(rf'\b{action}: "(status\.action\.[^"]+)"', src).group(1)
        assert zh.get(key) == value
        assert en.get(key)


def test_status_dictionary_is_complete_bilingual():
    zh, en = _dicts()
    status_keys = [k for k in zh if k.startswith("status.")]
    assert len(status_keys) >= 95
    for key in status_keys:
        assert zh[key].strip() and en.get(key, "").strip(), key
    for key, value in (
        ("status.title", "成果工作台"),
        ("status.offline.title", "等待服务连接"),
        ("status.perm.mode.autoEdit", "自动执行可逆操作"),
        ("status.skills.meta", "v{version} · 使用 {count} 次"),
        ("status.cost.title", "Token 与费用"),
    ):
        assert zh[key] == value, key
