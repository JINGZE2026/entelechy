"""W56: quality-gate cleanup (axe automation, a11y fixes, i18n batch, lint, secret hygiene)."""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLIENT = ROOT / "client"
SRC = CLIENT / "src"
STRINGS = SRC / "i18n" / "strings.ts"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


PAIR = re.compile(r'^\s{2}"([^"]+)":\s*"((?:[^"\\]|\\.)*)",\s*$', re.M)


def _dicts() -> tuple[dict[str, str], dict[str, str]]:
    text = _read(STRINGS)
    zh_body = text.split("export const zhCN = {", 1)[1].split("} as const;", 1)[0]
    en_body = text.split("export const enUS: Record<StringKey, string> = {", 1)[1].split("\n};", 1)[0]
    return dict(PAIR.findall(zh_body)), dict(PAIR.findall(en_body))


def test_axe_gate_script_dependency_and_ci_wiring():
    script = CLIENT / "e2e" / "a11y_axe.py"
    assert script.is_file()
    src = _read(script)
    for token in ("axe.run(", "BLOCKING_IMPACTS", "A11Y_AXE_PASS", "A11Y_AXE_FAIL", "axe-core", "wcag2aa"):
        assert token in src, token
    pkg = json.loads(_read(CLIENT / "package.json"))
    assert "axe-core" in pkg["devDependencies"]
    assert pkg["scripts"]["a11y:axe"] == "python3 e2e/a11y_axe.py"
    ci = _read(ROOT / ".github" / "workflows" / "ci.yml")
    assert "Axe accessibility audit" in ci
    assert "python3 e2e/a11y_axe.py" in ci


def test_sidebar_buttons_accessible_name_matches_visible_text():
    sidebar = _read(SRC / "components" / "Sidebar.tsx")
    assert 'aria-label={tr("sidebar.nav.automations")}' not in sidebar
    assert 'aria-label={tr("sidebar.nav.skills")}' not in sidebar
    assert 'title={tr("sidebar.nav.automations")}' in sidebar
    assert 'title={tr("sidebar.nav.skills")}' in sidebar
    assert '<span>{tr("sidebar.nav2.automations")}</span>' in sidebar
    assert '<span>{tr("sidebar.nav2.capabilities")}</span>' in sidebar


def test_contrast_tokens_pass_axe():
    css = _read(SRC / "styles" / "layers" / "10-paper.css")
    assert "html[data-theme] .side-empty__s { opacity: 1; }" in css
    precision = _read(SRC / "styles" / "layers" / "11-precision.css")
    assert "--primary-btn-muted: #a8a29a;" in precision
    assert "--primary-btn-muted: #4b5563;" in precision
    assert "--primary-btn-muted: #6f5d38;" not in precision


def test_research_surfaces_migrated_to_i18n():
    zh, en = _dicts()
    expected_zh = {
        "metrics.aria": "运行指标",
        "outline.title": "确认研究提纲",
        "outline.facetsAria": "研究角度列表",
        "research.reportTitle": "深度研究报告 · {topic}",
        "research.badge.support": "观点支持 {supported}/{checked}",
        "research.sourcesSummary": "参考来源（{count}）",
    }
    for key, value in expected_zh.items():
        assert zh.get(key) == value, key
        assert en.get(key), key
    components = {
        "RunMetricsBar.tsx": ["运行指标", "费用 $", "上下文已压缩"],
        "ResearchOutlineModal.tsx": ["确认研究提纲", "研究主题", "开始研究", "重新拆解"],
        "ResearchCard.tsx": ["深度研究报告 ·", "观点支持", "证据核对表", "参考来源（"],
    }
    for name, literals in components.items():
        src = _read(SRC / "components" / name)
        assert 'from "../i18n/strings"' in src
        for literal in literals:
            assert literal not in src, f"{name}: hardcoded {literal}"


def test_lint_regressions_fixed_in_source():
    app = _read(SRC / "App.tsx")
    assert "let giveUp: any;" not in app
    assert "const giveUp = setTimeout(" in app
    app_component = app.split("export default function App", 1)[1]
    assert "const RESEARCH_RE" not in app_component
    chat = _read(SRC / "components" / "ChatPanel.tsx")
    assert "getApiBase" not in chat
    evo = _read(SRC / "components" / "EvolutionPanel.tsx")
    assert "memoryQueryRef.current = memoryQuery" in evo
    browser = _read(SRC / "components" / "InspectorBrowser.tsx")
    assert "activeIdForNav" in browser and "activeUrlForNav" in browser


def test_benchmark_script_has_no_hardcoded_api_key():
    src = _read(ROOT / "benchmarks" / "judge_gate_experiment.py")
    assert 'os.environ.get("DEEPSEEK_API_KEY"' in src
    assert not re.search(r"sk-[A-Za-z0-9]{16,}", src)
    gitignore = _read(ROOT / ".gitignore")
    for pattern in ("client/src-tauri/backend.bak*/", "benchmarks/task_suite/out*", "benchmarks/industry/cache/", "*.bak"):
        assert pattern in gitignore, pattern
