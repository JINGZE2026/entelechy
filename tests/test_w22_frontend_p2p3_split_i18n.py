"""W22 P2/P3: large panel splits and expanded i18n coverage."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "client" / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _lines(path: Path) -> int:
    return len(_read(path).splitlines())


class TestLargePanelSplits:
    def test_code_panel_split(self):
        panel = SRC / "components" / "CodePanel.tsx"
        detail = SRC / "components" / "code" / "CodeDetailPane.tsx"
        assert detail.is_file()
        assert _lines(panel) <= 400, f"CodePanel still {_lines(panel)} lines"
        text = _read(panel)
        assert 'from "./code/CodeDetailPane"' in text
        detail_text = _read(detail)
        assert "export function DetailPane(" in detail_text
        assert "function parseDiffFiles(" in detail_text or "export function parseDiffFiles(" in detail_text
        assert "getCodeDiff(" in detail_text and "decideCodeDiffFile(" in detail_text

    def test_gateway_panel_split(self):
        panel = SRC / "components" / "GatewayPanel.tsx"
        files = {
            "gatewayShared.tsx": ["export function BrandLogo(", "export function fmtAgo(", "export function fmtClock("],
            "GatewayInbox.tsx": ["export default function GatewayInbox("],
            "GatewayQrCard.tsx": ["export default function GatewayQrCard("],
            "GatewayNav.tsx": ["export default function GatewayNav("],
            "GatewayLogs.tsx": ["export default function GatewayLogs("],
        }
        for name, markers in files.items():
            path = SRC / "components" / "gateway" / name
            assert path.is_file(), f"missing {name}"
            content = _read(path)
            for marker in markers:
                assert marker in content, f"{marker} missing in {name}"
        text = _read(panel)
        assert _lines(panel) <= 700, f"GatewayPanel still {_lines(panel)} lines"
        for imp in ("./gateway/gatewayShared", "./gateway/GatewayInbox", "./gateway/GatewayQrCard",
                    "./gateway/GatewayNav", "./gateway/GatewayLogs"):
            assert f'from "{imp}"' in text, f"missing import {imp}"
        assert "gw-qr-box" not in text
        assert "Reusable WeChat-style inbox" not in text

    def test_extracted_modules_have_no_silent_catches(self):
        for path in (SRC / "components" / "code").glob("*.tsx"):
            assert "catch {" not in _read(path) or "/* ignore" not in _read(path)


class TestExpandedI18n:
    def test_strings_table_supports_interpolation(self):
        strings = _read(SRC / "i18n" / "strings.ts")
        assert "export function tf(key: StringKey, vars: Record<string, string | number>): string" in strings
        for key in ("topbar.conn.offline", "palette.title", "error.title", "error.retry"):
            assert f'"{key}"' in strings

    def test_topbar_palette_error_boundary_migrated(self):
        topbar = _read(SRC / "components" / "TopBar.tsx")
        assert 'from "../i18n/strings"' in topbar
        assert 't("topbar.conn.offline")' in topbar
        assert 'tf("topbar.conn.error", { error: connError })' in topbar
        assert 'title="切换模型"' not in topbar
        assert '"后端未连接"' not in topbar

        palette = _read(SRC / "components" / "CommandPalette.tsx")
        assert 'from "../i18n/strings"' in palette
        assert 'tr("palette.title")' in palette
        assert 'aria-label="命令面板"' not in palette
        assert 'placeholder="输入命令…"' not in palette

        boundary = _read(SRC / "components" / "ErrorBoundary.tsx")
        assert 'from "../i18n/strings"' in boundary
        assert 't("error.title")' in boundary
        assert 't("error.retry")' in boundary
        assert "界面遇到问题" not in boundary
