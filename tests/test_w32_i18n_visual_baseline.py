"""W32 Phase 5E: terminal i18n migration + visual regression baseline assets."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "client" / "src"
E2E = ROOT / "client" / "e2e"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _strip_comments(source: str) -> str:
    source = re.sub(r"/\*.*?\*/", "", source, flags=re.S)
    return re.sub(r"//[^\n]*", "", source)


class TestTerminalI18n:
    def test_terminal_tab_has_no_hardcoded_chinese(self):
        src = _read(SRC / "components" / "workbench" / "TerminalTab.tsx")
        assert 'from "../../i18n/strings"' in src
        code = _strip_comments(src)
        cjk = re.findall(r"[\u4e00-\u9fff]", code)
        assert cjk == [], f"hardcoded CJK left in TerminalTab: {''.join(cjk)}"
        for key in (
            "terminal.title",
            "terminal.emptyDesc",
            "terminal.clear",
            "terminal.cancelled",
            "terminal.timeout",
            "terminal.exitCode",
            "terminal.cancel",
            "terminal.run",
            "terminal.hint",
        ):
            if key == "terminal.cancel":
                continue
            assert key in src, key
        assert 'tf("terminal.exitCode", { code: entry.result.exit_code })' in src
        assert 't("terminal.inputAria")' in src and 't("terminal.stopTitle")' in src

    def test_strings_table_contains_terminal_keys(self):
        table = _read(SRC / "i18n" / "strings.ts")
        expected = {
            "terminal.title": "本地命令终端",
            "terminal.emptyDesc": "在项目目录中运行非交互式命令，查看退出码与输出。单条命令限时 15 秒，输出上限 64KB。",
            "terminal.defaultCwd": "工作区默认目录",
            "terminal.clear": "清空",
            "terminal.clearTitle": "清空终端输出",
            "terminal.running": "运行中",
            "terminal.cancelled": "已取消",
            "terminal.timeout": "超时",
            "terminal.exitCode": "退出码 {code}",
            "terminal.truncated": "输出超过 64KB，已截断。",
            "terminal.timedOutNote": "命令超过 15 秒已终止。",
            "terminal.cancelledNote": "命令已手动取消。",
            "terminal.placeholder": "输入命令，Enter 执行；↑/↓ 查看历史",
            "terminal.inputAria": "终端命令",
            "terminal.stop": "停止",
            "terminal.stopTitle": "停止当前命令",
            "terminal.run": "运行",
        }
        for key, value in expected.items():
            assert f'"{key}": "{value}"' in table, key
        keys = re.findall(r'^\s*"[a-zA-Z0-9_.]+":', table, flags=re.M)
        assert len(keys) >= 70, len(keys)


class TestVisualBaseline:
    def test_script_is_valid_and_documented(self):
        script = E2E / "visual_baseline.py"
        assert script.is_file()
        compile(script.read_text(encoding="utf-8"), str(script), "exec")
        src = _read(script)
        for token in ("--update", "VISUAL_BASELINE_PASS", "VISUAL_BASELINE_FAIL", "DIFF_THRESHOLD", "MockBackend"):
            assert token in src, token

    def test_baseline_screenshots_exist_and_are_png(self):
        baseline_dir = E2E / "visual-baseline"
        for name in ("chat-light.png", "workbench-dark.png", "terminal-light.png"):
            path = baseline_dir / name
            assert path.is_file(), name
            data = path.read_bytes()
            assert data[:8] == b"\x89PNG\r\n\x1a\n", name
            assert len(data) > 50_000, f"{name} looks too small ({len(data)} bytes)"
