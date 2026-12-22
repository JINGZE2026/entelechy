"""W42: fifth rectification batch — evidence ledger + static a11y CI gate."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class TestEvidenceLedger:
    def test_ledger_maps_claims_to_cited_sources(self):
        from entelechy.research.deep_research import _build_evidence_ledger

        report = (
            "## 关键发现\n\n"
            "- 一季度 CPI 上涨 0.8% [统计局](https://www.stats.gov.cn/1.html)\n"
            "- 二季度 PPI 收窄 [财新](https://www.caixin.com/2.html)\n"
            "- 没有引用的结论句\n\n"
            "## 建议与展望\n\n"
            "后续仍需观察 [统计局](https://www.stats.gov.cn/1.html)。\n"
        )
        sources = [
            {
                "title": "国家统计局", "url": "https://www.stats.gov.cn/1.html",
                "quality": {"tier": "official", "score": 5},
            },
            {
                "title": "财新", "url": "https://www.caixin.com/2.html",
                "quality": {"tier": "authoritative_media", "score": 4},
            },
        ]
        ledger = _build_evidence_ledger(report, sources)
        assert len(ledger) == 3
        first = ledger[0]
        assert "一季度 CPI 上涨 0.8%" in first["claim"]
        assert "[统计局]" not in first["claim"]
        assert first["section"] == "关键发现"
        assert first["sources"][0]["verified"] is True
        assert first["sources"][0]["quality"]["tier"] == "official"
        assert ledger[1]["sources"][0]["title"] == "财新"
        assert ledger[2]["section"] == "建议与展望"

    def test_ledger_flags_unverified_source(self):
        from entelechy.research.deep_research import _build_evidence_ledger

        report = "- 事实 [外链](https://unlisted.example/x)\n"
        ledger = _build_evidence_ledger(report, [{"title": "官网", "url": "https://a.example/1"}])
        assert len(ledger) == 1
        assert ledger[0]["sources"][0]["verified"] is False

    def test_research_result_carries_evidence_ledger(self):
        src = (ROOT / "entelechy/research/deep_research.py").read_text(encoding="utf-8")
        assert '"evidence_ledger": _build_evidence_ledger(report, all_sources)' in src


class TestA11yCiGate:
    def test_static_audit_script_passes_current_repo(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts/a11y_audit.py")],
            capture_output=True, text=True, timeout=30,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "A11Y_AUDIT_PASS" in proc.stdout

    def test_ci_runs_a11y_audit(self):
        ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        assert "python3 scripts/a11y_audit.py" in ci
        assert "name: Static accessibility & readability audit" in ci
