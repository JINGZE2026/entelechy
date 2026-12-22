"""W44: seventh rectification batch — LLM semantic claim support verification."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace


class TestClaimSupport:
    def _report_and_sources(self):
        report = (
            "## 关键发现\n\n"
            "- 一季度 CPI 同比上涨 0.8% [统计局](https://www.stats.gov.cn/1.html)\n"
            "- PPI 降幅明显收窄 [财新](https://www.caixin.com/2.html)\n"
            "- 核心 CPI 保持稳定 [统计局](https://www.stats.gov.cn/1.html)\n"
        )
        sources = [
            {
                "title": "国家统计局", "url": "https://www.stats.gov.cn/1.html",
                "quality": {"tier": "official", "score": 5},
                "excerpt": "2026年一季度全国居民消费价格同比上涨0.8%，核心CPI同比上涨0.6%。",
            },
            {
                "title": "财新", "url": "https://www.caixin.com/2.html",
                "quality": {"tier": "authoritative_media", "score": 4},
                "excerpt": "PPI 同比降幅较上月收窄 0.3 个百分点。",
            },
        ]
        return report, sources

    def test_verify_claim_support_parses_llm_json(self, monkeypatch):
        from entelechy.research import deep_research

        class FakeLLM:
            def __init__(self):
                self.calls = 0

            async def chat(self, messages, **kwargs):
                self.calls += 1
                assert "claim:" in messages[0].content
                return SimpleNamespace(content=(
                    '```json\n{"checks":['
                    '{"index":0,"status":"supported","reason":"直接一致"},'
                    '{"index":1,"status":"partial","reason":"措辞略强"},'
                    '{"index":2,"status":"unsupported","reason":"摘录未提核心CPI稳定"}'
                    ']}\n```'
                ))

            async def close(self):
                return None

        llm = FakeLLM()
        monkeypatch.setattr(deep_research, "create_adapter", lambda cfg: llm)
        report, sources = self._report_and_sources()
        res = asyncio.run(deep_research._verify_claim_support(report, sources, SimpleNamespace()))
        assert res["skipped"] is False
        assert res["checked"] == 3
        assert res["supported"] == 1
        assert res["partial"] == 1
        assert res["unsupported"] == 1
        assert len(res["details"]) == 3
        assert res["details"][0]["claim"].startswith("一季度 CPI")
        assert llm.calls == 1

    def test_verify_claim_support_accepts_line_format(self, monkeypatch):
        from entelechy.research import deep_research

        class LineLLM:
            async def chat(self, messages, **kwargs):
                return SimpleNamespace(content="0|supported|数据直接一致\n1|partial|措辞偏强\n2|unsupported|摘录未提及")

            async def close(self):
                return None

        monkeypatch.setattr(deep_research, "create_adapter", lambda cfg: LineLLM())
        report, sources = self._report_and_sources()
        res = asyncio.run(deep_research._verify_claim_support(report, sources, SimpleNamespace()))
        assert res["skipped"] is False
        assert (res["supported"], res["partial"], res["unsupported"]) == (1, 1, 1)

    def test_verify_claim_support_invalid_json_falls_back(self, monkeypatch):
        from entelechy.research import deep_research

        class BadLLM:
            async def chat(self, messages, **kwargs):
                return SimpleNamespace(content="not json at all")

            async def close(self):
                return None

        monkeypatch.setattr(deep_research, "create_adapter", lambda cfg: BadLLM())
        report, sources = self._report_and_sources()
        res = asyncio.run(deep_research._verify_claim_support(report, sources, SimpleNamespace()))
        assert res["skipped"] is True
        assert res["checked"] == 0

    def test_no_excerpts_skips_without_calling_llm(self, monkeypatch):
        from entelechy.research import deep_research

        called = []
        monkeypatch.setattr(deep_research, "create_adapter", lambda cfg: called.append(1) or None)
        report, sources = self._report_and_sources()
        sources = [{k: v for k, v in s.items() if k != "excerpt"} for s in sources]
        res = asyncio.run(deep_research._verify_claim_support(report, sources, SimpleNamespace()))
        assert res["skipped"] is True
        assert called == []

    def test_claim_support_wired_into_research_result(self):
        from pathlib import Path

        src = (Path(__file__).resolve().parents[1] / "entelechy/research/deep_research.py").read_text(encoding="utf-8")
        assert 'citation_audit["claim_support"] = claim_support' in src
        card = (Path(__file__).resolve().parents[1] / "client/src/components/ResearchCard.tsx").read_text(encoding="utf-8")
        strings = (Path(__file__).resolve().parents[1] / "client/src/i18n/strings.ts").read_text(encoding="utf-8")
        assert 'tf("research.badge.support"' in card
        assert '"research.badge.support": "观点支持 {supported}/{checked}"' in strings
