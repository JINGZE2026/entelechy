"""P1 latency optimizations: bounded parallelism, caching, async offload."""
from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace


def _complete_report(source_url: str) -> str:
    return (
        "# 测试主题\n\n"
        "## 1. 执行摘要\n\n摘要内容，说明研究背景、主要结论及其对决策的意义。\n\n"
        "## 2. 背景\n\n背景说明，介绍行业环境、数据来源与研究范围。\n\n"
        "## 3. 关键发现\n\n"
        f"- 事实A [报告]({source_url})\n\n"
        "## 4. 争议与风险\n\n存在不确定性，需关注政策、口径与样本偏差。\n\n"
        "## 5. 建议与展望\n\n持续跟踪数据与政策变化，并在下一阶段补充更多来源交叉验证。\n"
    )


class TestDeepResearchFacetConcurrency:
    def test_four_facets_overlap_instead_of_serializing(self, tmp_path, monkeypatch):
        from entelechy.research import deep_research
        from entelechy.tools import document_gen

        monkeypatch.setattr(deep_research, "get_generated_dir", lambda: tmp_path)
        monkeypatch.setattr(document_gen, "get_generated_dir", lambda: tmp_path)

        class FakeLLM:
            async def chat(self, messages, **kwargs):
                return SimpleNamespace(content=_complete_report("https://ok.example/a"))

            async def close(self):
                return None

        monkeypatch.setattr(deep_research, "create_adapter", lambda cfg: FakeLLM())

        active = 0
        peak = 0
        facets = ["角度一", "角度二", "角度三", "角度四"]

        async def fake_facet(facet, config, max_sources, timeout_per):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.05)
            active -= 1
            idx = facets.index(facet) + 1
            findings = f"- 事实{idx} [来源](https://ok.example/{idx})"
            return {
                "facet": facet,
                "findings": findings,
                "sources": deep_research.extract_sources(findings),
            }

        monkeypatch.setattr(deep_research, "research_facet", fake_facet)
        result = asyncio.run(
            deep_research.run_deep_research("并发主题", SimpleNamespace(), facets=facets)
        )
        assert result["success"] is True
        assert peak == 4, f"expected all 4 facets active together, peak={peak}"


class TestDeepResearchSearchCache:
    def test_research_facet_search_goes_through_cached_call(self, monkeypatch):
        import entelechy.tools.search_cache as search_cache
        from entelechy.research import deep_research

        search_cache.clear_cache()
        monkeypatch.setenv("ENTELECHY_SEARCH_CACHE", "1")
        monkeypatch.setenv("ENTELECHY_SEARCH_CACHE_TTL", "600")

        calls: list[str] = []

        async def fake_search(query, **kwargs):
            calls.append(query)
            return {
                "results": [
                    {"title": "统计局", "link": "https://www.stats.gov.cn/1.html", "snippet": "a"},
                    {"title": "财新", "link": "https://www.caixin.com/2.html", "snippet": "b"},
                    {"title": "新华", "link": "https://www.xinhuanet.com/3.html", "snippet": "c"},
                ]
            }

        class GoodLLM:
            async def chat(self, messages, **kwargs):
                return SimpleNamespace(content=(
                    "- 事实一 [统计局](https://www.stats.gov.cn/1.html)\n"
                    "- 事实二 [财新](https://www.caixin.com/2.html)\n"
                    "- 事实三 [新华](https://www.xinhuanet.com/3.html)"
                ))

            async def close(self):
                return None

        recorded: list[tuple[str, dict]] = []
        real_cached_call = search_cache.cached_call

        async def spy_cached_call(namespace, payload, fn, **kwargs):
            recorded.append((namespace, dict(payload)))
            return await real_cached_call(namespace, payload, fn, **kwargs)

        monkeypatch.setattr(search_cache, "cached_call", spy_cached_call)
        monkeypatch.setattr(deep_research, "web_search", fake_search)
        monkeypatch.setattr(deep_research, "create_adapter", lambda cfg: GoodLLM())

        try:
            first = asyncio.run(deep_research.research_facet("缓存测试主题", SimpleNamespace(), 4, 30))
            second = asyncio.run(deep_research.research_facet("缓存测试主题", SimpleNamespace(), 4, 30))
        finally:
            search_cache.clear_cache()

        assert first["rounds"] == 1 and second["rounds"] == 1
        # Second identical facet run is served from the TTL cache.
        assert calls == ["缓存测试主题"]
        assert recorded and all(ns == "web_search" for ns, _ in recorded)
        payload = recorded[0][1]
        assert payload["query"] == "缓存测试主题"
        assert payload["max_results"] == 4
        assert payload["fetch_content"] is True
        assert payload["queries"] == [
            "缓存测试主题 最新 数据 分析",
            "缓存测试主题 风险 挑战 案例",
        ]


class TestWebSearchMultiQueryDedup:
    def test_duplicate_url_fetched_once_and_order_preserved(self, monkeypatch):
        import importlib

        wf_mod = importlib.import_module("entelechy.tools.web_fetch")
        ws = importlib.import_module("entelechy.tools.web_search")

        monkeypatch.delenv("TAVILY_API_KEY", raising=False)

        async def no_results(query, max_results):
            return []

        async def bing(query, max_results):
            if query == "q1":
                return [
                    {"title": "来源标题甲", "link": "https://dup.example/a", "snippet": "摘要甲"},
                    {"title": "来源标题乙", "link": "https://uniq.example/b", "snippet": "摘要乙"},
                ]
            if query == "q2":
                return [
                    {"title": "来源标题甲副本", "link": "https://dup.example/a", "snippet": "摘要副本"},
                    {"title": "来源标题丙", "link": "https://uniq.example/c", "snippet": "摘要丙"},
                ]
            return []

        monkeypatch.setattr(ws, "_search_bing", bing)
        for name in (
            "_search_so360", "_search_ddg_lite", "_search_ddg_html",
            "_search_baidu", "_search_sogou",
        ):
            monkeypatch.setattr(ws, name, no_results)

        fetch_calls: list[str] = []

        async def fake_fetch(url, **kwargs):
            fetch_calls.append(url)
            await asyncio.sleep(0)
            return {
                "success": True,
                "url": url,
                "content": f"正文内容 {url}",
                "status_code": 200,
            }

        monkeypatch.setattr(wf_mod, "web_fetch", fake_fetch)

        res = asyncio.run(
            ws.web_search("q1", max_results=5, queries=["q2"], fetch_content=True)
        )
        assert fetch_calls.count("https://dup.example/a") == 1
        assert len(fetch_calls) == 3
        links = [r["link"] for r in res["results"]]
        assert links == [
            "https://dup.example/a",
            "https://uniq.example/b",
            "https://uniq.example/c",
        ]
        assert [r["index"] for r in res["results"]] == [1, 2, 3]
        assert [r["citation"] for r in res["results"]] == ["[1]", "[2]", "[3]"]
        assert all(r.get("fetched") for r in res["results"])

    def test_enrich_results_memoizes_duplicate_links(self, monkeypatch):
        import importlib

        wf_mod = importlib.import_module("entelechy.tools.web_fetch")
        from entelechy.tools.web_search import _enrich_results

        fetch_calls: list[str] = []

        async def fake_fetch(url, **kwargs):
            fetch_calls.append(url)
            await asyncio.sleep(0.01)
            return {"success": True, "url": url, "content": "正文", "status_code": 200}

        monkeypatch.setattr(wf_mod, "web_fetch", fake_fetch)

        res = asyncio.run(_enrich_results(
            [
                {"title": "甲", "link": "https://dup.example/a", "snippet": "s1"},
                {"title": "乙", "link": "https://dup.example/a", "snippet": "s2"},
                {"title": "丙", "link": "https://unique.example/c", "snippet": "s3"},
            ],
            5,
        ))
        assert fetch_calls.count("https://dup.example/a") == 1
        assert len(fetch_calls) == 2
        assert [r["link"] for r in res] == [
            "https://dup.example/a",
            "https://dup.example/a",
            "https://unique.example/c",
        ]
        assert all(r.get("fetched") for r in res)


class TestReferenceVerifyConcurrency:
    def test_sync_fetcher_overlaps_across_entries(self):
        from entelechy.research.reference_verify import audit_references

        lock = threading.Lock()
        state = {"active": 0, "peak": 0, "calls": 0}
        delay = 0.2

        def slow_fetcher(url, timeout):
            with lock:
                state["active"] += 1
                state["calls"] += 1
                state["peak"] = max(state["peak"], state["active"])
            try:
                time.sleep(delay)
                return {
                    "message": {
                        "title": ["研究标题"],
                        "DOI": "10.1000/x",
                        "issued": {"date-parts": [[2024]]},
                    }
                }
            finally:
                with lock:
                    state["active"] -= 1

        entries = [
            {
                "raw": f"[{i}] 研究标题. 2024. https://doi.org/10.1000/test{i}",
                "title": "研究标题",
                "doi": f"10.1000/test{i}",
                "url": f"https://doi.org/10.1000/test{i}",
                "year": "2024",
            }
            for i in range(4)
        ]
        t0 = time.perf_counter()
        audit = asyncio.run(
            audit_references(entries, verify=True, fetcher=slow_fetcher, timeout=1.0)
        )
        elapsed = time.perf_counter() - t0
        assert audit["metadata_checked"] == 4
        assert state["calls"] == 4
        assert state["peak"] >= 2
        assert elapsed < delay * 4 * 0.75


class TestFileProcessorOffload:
    def test_process_document_does_not_block_event_loop(self):
        from entelechy.tools.file_processor import FileContent, FileProcessor

        proc = FileProcessor()
        parsed = FileContent(
            file_path="fake.pdf",
            file_name="fake.pdf",
            file_type="document",
            text="# 解析结果",
        )

        def slow_parse(path):
            time.sleep(0.2)
            return parsed

        proc._advanced_parse = slow_parse

        async def scenario():
            ticks = 0
            stop = False

            async def ticker():
                nonlocal ticks
                while not stop:
                    ticks += 1
                    await asyncio.sleep(0.01)

            tick_task = asyncio.ensure_future(ticker())
            try:
                res = await proc.process_document("fake.pdf")
            finally:
                stop = True
                await tick_task
            return res, ticks

        res, ticks = asyncio.run(scenario())
        assert res.text == "# 解析结果"
        assert ticks >= 3, f"event loop blocked during document parse (ticks={ticks})"


class TestWebFetchValidationOffload:
    def test_validation_runs_off_event_loop_and_blocks(self, monkeypatch):
        import entelechy.security.network_policy as np
        from entelechy.tools.web_fetch import web_fetch

        calls: list[tuple[str, bool, object]] = []
        validate_started = threading.Event()
        validate_finished = threading.Event()

        def slow_validate(url, *, resolve_dns=False, workspace=None, allow_loopback=False):
            calls.append((url, resolve_dns, workspace))
            validate_started.set()
            time.sleep(0.2)
            validate_finished.set()
            return np.NetworkDecision(False, "local_host", "blocked for test")

        monkeypatch.setattr(np, "validate_url", slow_validate)

        async def scenario():
            ticks = 0

            async def ticker():
                nonlocal ticks
                while not validate_started.is_set():
                    await asyncio.sleep(0.001)
                while not validate_finished.is_set():
                    ticks += 1
                    await asyncio.sleep(0.01)

            fetched, _ = await asyncio.gather(
                web_fetch("https://example.com/x", context={"workspace": "/tmp/ws"}),
                ticker(),
            )
            return fetched, ticks

        fetched, ticks = asyncio.run(scenario())
        assert fetched["success"] is False
        assert "Blocked by network policy (local_host)" in fetched["error"]
        assert calls == [("https://example.com/x", True, "/tmp/ws")]
        assert ticks >= 3, f"event loop blocked during DNS validation (ticks={ticks})"


class TestDeepResearchSingleReferenceAudit:
    def test_duplicate_reference_audit_skipped_via_docx_result(self, tmp_path, monkeypatch):
        from entelechy.research import deep_research, reference_verify
        from entelechy.tools import document_gen

        monkeypatch.setattr(deep_research, "get_generated_dir", lambda: tmp_path)
        monkeypatch.setattr(document_gen, "get_generated_dir", lambda: tmp_path)
        monkeypatch.setenv("ENTELECHY_OFFLINE", "1")

        audit_calls: list[object] = []
        real_audit = reference_verify.audit_references

        async def counting_audit(entries, **kwargs):
            audit_calls.append(entries)
            return await real_audit(entries, **kwargs)

        monkeypatch.setattr(reference_verify, "audit_references", counting_audit)

        report = _complete_report("https://ok.example/a") + (
            "\n## 参考文献\n\n"
            "[1] 报告. 2024. https://ok.example/a\n"
        )

        class FakeLLM:
            async def chat(self, messages, **kwargs):
                return SimpleNamespace(content=report)

            async def close(self):
                return None

        async def fake_facet(facet, config, max_sources, timeout_per):
            findings = "- 事实A [报告](https://ok.example/a)"
            return {
                "facet": facet,
                "findings": findings,
                "sources": deep_research.extract_sources(findings),
            }

        monkeypatch.setattr(deep_research, "create_adapter", lambda cfg: FakeLLM())
        monkeypatch.setattr(deep_research, "research_facet", fake_facet)

        result = asyncio.run(
            deep_research.run_deep_research("参考主题", SimpleNamespace(), facets=["角度"])
        )
        assert result["success"] is True
        # make_docx audits the 参考文献 section once; deep_research reuses it.
        assert len(audit_calls) == 1
        assert isinstance(result["reference_audit"], dict)
        assert result["reference_audit"]["unique"] == 1
