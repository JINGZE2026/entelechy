"""Deep research mode — multi-source retrieval, cross-check, cited report.

Spawns parallel researcher sub-agents (each uses ``web_search`` to gather and
verify facts on a distinct facet of the topic), then a chief editor synthesizes
a structured, citation-bearing markdown report. This is the P1-3 deliverable.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from pathlib import Path
from typing import Any

from entelechy.config import AgentConfig
from entelechy.generated import get_generated_dir
from entelechy.models.llm_adapter import Message, create_adapter
from entelechy.tools.web_search import web_search

logger = logging.getLogger(__name__)

# Upper bound for concurrent facet researchers (plan_facets returns <= 4).
_MAX_PARALLEL_FACETS = 4


def _search_impl_key(fn: Any) -> str:
    """Stable discriminator for the active web_search callable.

    Keeps cached results from one implementation (e.g. a test stub) from
    leaking into another while remaining stable across calls in production.
    """
    code = getattr(fn, "__code__", None)
    module = getattr(fn, "__module__", "")
    qualname = getattr(fn, "__qualname__", getattr(fn, "__name__", ""))
    if code is not None:
        return f"{module}.{qualname}#{code.co_firstlineno}"
    return f"{module}.{type(fn).__module__}.{type(fn).__qualname__}#{id(fn)}"


async def plan_facets(topic: str, config: AgentConfig, llm=None) -> list[str]:
    """Break a topic into 3-4 non-overlapping research sub-questions."""
    llm = llm or create_adapter(config)
    prompt = (
        f"把研究主题「{topic}」拆成 3-4 个互不重叠、互补的研究子问题，"
        "覆盖背景/现状、关键事实、争议与风险、趋势与建议。\n"
        '只输出 JSON 数组，例如 ["问题1","问题2","问题3"]，不要解释。'
    )
    try:
        kwargs: dict[str, Any] = {"temperature": 0.3, "max_tokens": 600, "reasoning_effort": "low"}
        try:
            resp = await llm.chat([Message(role="user", content=prompt)], **kwargs)
        except TypeError:
            kwargs.pop("reasoning_effort", None)
            resp = await llm.chat([Message(role="user", content=prompt)], **kwargs)
        import json

        raw = (getattr(resp, "content", "") or "").strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.I | re.S).strip()
        match = re.search(r"\[.*\]", raw, re.S)
        facets = json.loads(match.group(0) if match else raw)
        if isinstance(facets, list):
            cleaned = [str(f).strip() for f in facets if str(f).strip()]
            if cleaned:
                return cleaned[:4]
    except Exception as exc:
        logger.warning("facet planning failed: %s", exc)
    # Deterministic fallback
    return [
        f"{topic} 的背景与定义",
        f"{topic} 的现状与关键事实",
        f"{topic} 的主要争议与风险",
        f"{topic} 的趋势与建议",
    ]


_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^\s)]+)\)")
_URL_RE = re.compile(r"https?://[^\s<>\)\]\"'）】]+")
_REF_HEADING_RE = re.compile(r"(?im)^#{1,3}\s*(参考来源|参考资料|参考文献|references|sources)\s*$")


def extract_sources(text: str) -> list[dict[str, str]]:
    """Extract unique http(s) sources (preferring markdown link titles)."""
    out: list[dict[str, str]] = []
    seen: set[str] = set()

    def _add(title: str, url: str) -> None:
        clean = url.strip().rstrip(".,;:!?。，；）)")
        if not clean.startswith(("http://", "https://")) or clean in seen:
            return
        seen.add(clean)
        out.append({"title": (title or clean).strip(), "url": clean})

    for m in _MD_LINK_RE.finditer(text or ""):
        _add(m.group(1), m.group(2))
    for m in _URL_RE.finditer(text or ""):
        _add("", m.group(0))
    return out


def _ensure_references(report: str, sources: list[dict[str, str]]) -> str:
    """Append a numbered reference list when the report lacks one."""
    if not sources or _REF_HEADING_RE.search(report or ""):
        return report
    lines = ["## 参考来源", ""]
    for idx, src in enumerate(sources, start=1):
        title = src.get("title") or src["url"]
        lines.append(f"{idx}. [{title}]({src['url']})")
    return (report or "").rstrip() + "\n\n" + "\n".join(lines)


def _audit_claim_coverage(report: str) -> dict[str, Any]:
    """Heuristic claim-level citation coverage for a markdown research report.

    Splits body bullets/sentences (excluding headings/tables/reference list)
    into claims and checks whether each claim carries a markdown link or [n]
    marker.  It is not semantic entailment, but gives a transparent, testable
    signal for "is every key point traceable to a source?".
    """
    total = 0
    cited = 0
    sections: dict[str, dict[str, int]] = {}
    current = "引言"
    in_refs = False
    in_code = False
    ref_titles = {"参考来源", "参考资料", "references", "reference"}
    for raw in (report or "").splitlines():
        line = raw.strip()
        if line.startswith("```"):
            in_code = not in_code
            continue
        if in_code or not line:
            continue
        heading = re.match(r"^(#{1,4})\s+(.*)$", line)
        if heading:
            title = heading.group(2).strip()
            if title.lower() in ref_titles or title in {"参考来源", "参考资料"}:
                in_refs = True
                current = title
                continue
            if len(heading.group(1)) <= 2:
                in_refs = False
                current = title or "正文"
                sections.setdefault(current, {"claims": 0, "cited": 0})
            continue
        if in_refs or line.startswith("|") or re.match(r"^:?-{2,}:?$", line):
            continue
        is_bullet = bool(re.match(r"^([-*•]|\d+[.)])\s+", line))
        body = re.sub(r"^([-*•]|\d+[.)])\s+", "", line)
        pieces = [body] if is_bullet else [
            p.strip() for p in re.split(r"(?<=[。！？!?])", body) if len(p.strip()) >= 8
        ]
        for piece in pieces:
            if len(piece.strip()) < 8:
                continue
            has_link = bool(extract_sources(piece)) or bool(re.search(r"\[\d{1,3}\]", piece))
            total += 1
            if has_link:
                cited += 1
            stat = sections.setdefault(current, {"claims": 0, "cited": 0})
            stat["claims"] += 1
            if has_link:
                stat["cited"] += 1
    sections_total = len([s for s in sections.values() if s["claims"] > 0])
    sections_with = len([s for s in sections.values() if s["claims"] > 0 and s["cited"] > 0])
    missing = [name for name, s in sections.items() if s["claims"] > 0 and s["cited"] == 0]
    return {
        "total_claims": total,
        "cited_claims": cited,
        "uncited_claims": max(0, total - cited),
        "coverage": round(cited / total, 3) if total else 0.0,
        "sections_total": sections_total,
        "sections_with_citations": sections_with,
        "sections_missing_citations": missing[:12],
    }


def _build_evidence_ledger(
    report: str,
    allowed_sources: list[dict[str, Any]],
    limit: int = 24,
) -> list[dict[str, Any]]:
    """Map cited report claims to their cited sources (claim → evidence table)."""
    source_map = {s.get("url"): s for s in allowed_sources if s.get("url")}
    ledger: list[dict[str, Any]] = []
    current = "引言"
    in_refs = False
    in_code = False
    ref_titles = {"参考来源", "参考资料", "references", "reference"}
    for raw in (report or "").splitlines():
        line = raw.strip()
        if line.startswith("```"):
            in_code = not in_code
            continue
        if in_code or not line:
            continue
        heading = re.match(r"^(#{1,4})\s+(.*)$", line)
        if heading:
            title = heading.group(2).strip()
            if title.lower() in ref_titles or title in {"参考来源", "参考资料"}:
                in_refs = True
                continue
            if len(heading.group(1)) <= 2:
                in_refs = False
                current = title or "正文"
            continue
        if in_refs or line.startswith("|"):
            continue
        is_bullet = bool(re.match(r"^([-*•]|\d+[.)])\s+", line))
        body = re.sub(r"^([-*•]|\d+[.)])\s+", "", line)
        pieces = [body] if is_bullet else [
            p.strip() for p in re.split(r"(?<=[。！？!?])", body) if len(p.strip()) >= 8
        ]
        for piece in pieces:
            cited = extract_sources(piece)
            if not cited:
                continue
            clean_claim = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", piece).strip()
            entries = []
            for src in cited[:4]:
                url = src["url"]
                meta = source_map.get(url) or {}
                entries.append({
                    "title": str(meta.get("title") or src.get("title") or url),
                    "url": url,
                    "verified": url in source_map,
                    "quality": meta.get("quality"),
                })
            ledger.append({
                "claim": clean_claim[:240],
                "section": current,
                "sources": entries,
            })
            if len(ledger) >= limit:
                return ledger
    return ledger


async def _verify_claim_support(
    report: str,
    allowed_sources: list[dict[str, Any]],
    config: Any,
    *,
    max_claims: int = 5,
) -> dict[str, Any]:
    """LLM entailment pass: check whether cited claims are supported by source excerpts."""
    ledger = _build_evidence_ledger(report, allowed_sources, limit=max_claims)
    if not ledger:
        return {"checked": 0, "supported": 0, "partial": 0, "unsupported": 0, "details": [], "skipped": True}
    source_map = {s.get("url"): s for s in allowed_sources if s.get("url")}
    items: list[dict[str, Any]] = []
    for idx, entry in enumerate(ledger):
        excerpt_parts: list[str] = []
        for src in entry.get("sources") or []:
            meta = source_map.get(src.get("url")) or {}
            ex = re.sub(r"\s+", " ", str(meta.get("excerpt") or "")).strip()
            if ex:
                excerpt_parts.append(f"[{src.get('title') or src.get('url')}] {ex[:420]}")
        if excerpt_parts:
            items.append({
                "index": idx,
                "claim": entry["claim"][:200],
                "evidence": "\n".join(excerpt_parts)[:900],
            })
    if not items:
        return {"checked": 0, "supported": 0, "partial": 0, "unsupported": 0, "details": [], "skipped": True}
    prompt = (
        "你是严格的事实核查员。请仅依据每条 claim 后给出的证据摘录，判断 claim 是否被证据支持。\n"
        "等级：supported（证据直接支持）、partial（部分支持/措辞过强）、unsupported（证据不支持或不足）。\n"
        "不要用外部知识，不要放宽标准。请严格按行输出，每行一条，不要 JSON、Markdown 或额外解释：\n"
        "index|status|不超过20字的理由\n\n"
        + "\n\n".join(
            f"index={it['index']}\nclaim: {it['claim']}\nevidence: {it['evidence']}" for it in items
        )
    )
    llm = None
    try:
        llm = create_adapter(config)
        kwargs: dict[str, Any] = {"temperature": 0.0, "max_tokens": 3000, "reasoning_effort": "low"}
        try:
            try:
                resp = await llm.chat([Message(role="user", content=prompt)], **kwargs)
            except TypeError:
                kwargs.pop("reasoning_effort", None)
                resp = await llm.chat([Message(role="user", content=prompt)], **kwargs)
        except Exception as exc:
            return {"checked": 0, "supported": 0, "partial": 0, "unsupported": 0, "details": [], "skipped": True, "error": str(exc)[:120]}
        raw = (getattr(resp, "content", "") or "").strip()
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.S).strip()
        by_idx: dict[int, dict[str, Any]] = {}
        # Preferred: strict line format `index|status|reason`.
        for line in raw.splitlines():
            m = re.match(r"^\s*(\d+)\s*[|｜]\s*(supported|partial|unsupported)\s*[|｜]?\s*(.*)$", line.strip(), re.I)
            if m:
                by_idx[int(m.group(1))] = {
                    "index": int(m.group(1)),
                    "status": m.group(2).lower(),
                    "reason": (m.group(3) or "").strip(),
                }
        if not by_idx:
            match = re.search(r"\{[\s\S]*\}", raw)
            if not match:
                return {"checked": 0, "supported": 0, "partial": 0, "unsupported": 0, "details": [], "skipped": True}
            try:
                parsed = json.loads(match.group(0))
            except Exception:
                return {"checked": 0, "supported": 0, "partial": 0, "unsupported": 0, "details": [], "skipped": True}
            checks = parsed.get("checks") if isinstance(parsed, dict) else None
            if not isinstance(checks, list):
                return {"checked": 0, "supported": 0, "partial": 0, "unsupported": 0, "details": [], "skipped": True}
            for c in checks:
                if isinstance(c, dict):
                    try:
                        by_idx[int(c.get("index"))] = c
                    except Exception:
                        continue
        valid_status = {"supported", "partial", "unsupported"}
        details: list[dict[str, Any]] = []
        counts = {"supported": 0, "partial": 0, "unsupported": 0}
        for it in items:
            c = by_idx.get(it["index"]) or {}
            status = str(c.get("status") or "").lower()
            if status not in valid_status:
                status = "partial"
            counts[status] += 1
            details.append({
                "claim": it["claim"],
                "status": status,
                "reason": str(c.get("reason") or "")[:80],
            })
        return {
            "checked": len(details),
            **counts,
            "details": details,
            "skipped": False,
        }
    except Exception as exc:
        logger.warning("claim support verification failed: %s", exc)
        return {"checked": 0, "supported": 0, "partial": 0, "unsupported": 0, "details": [], "skipped": True}
    finally:
        if llm is not None:
            try:
                await llm.close()
            except Exception:
                pass


def audit_citations(report: str, allowed_sources: list[dict[str, str]]) -> dict[str, Any]:
    """Check which cited URLs actually come from the retrieved source set."""
    allowed = {s["url"] for s in allowed_sources}
    cited = extract_sources(report)
    unverified: list[str] = []
    verified_count = 0
    for src in cited:
        if src["url"] in allowed:
            verified_count += 1
        else:
            unverified.append(src["url"])
    return {
        "cited_count": len(cited),
        "verified_count": verified_count,
        "unverified": unverified[:20],
        "grounded": len(unverified) == 0,
        "claim_coverage": _audit_claim_coverage(report),
    }


_REQUIRED_SECTIONS: list[tuple[str, ...]] = [
    ("执行摘要", "摘要"),
    ("背景",),
    ("关键发现", "核心发现"),
    ("争议与风险", "争议", "风险"),
    ("建议与展望", "建议", "展望", "结论"),
]


def _missing_required_sections(text: str) -> list[str]:
    """Return required section labels missing from the report's HEADINGS."""
    headings = "\n".join(
        line.strip().lstrip("#").strip()
        for line in (text or "").splitlines()
        if re.match(r"^\s{0,3}#{1,4}\s+\S", line)
    )
    return [
        group[0]
        for group in _REQUIRED_SECTIONS
        if not any(keyword in headings for keyword in group)
    ]


def _is_report_complete(text: str) -> bool:
    """Report must be substantial and have headings for all required sections.

    Checking only headings matters: a truncated report that stops after
    "关键发现" often still mentions "风险"/"建议" in body text, which would
    otherwise cause a false positive and skip the completeness retry.
    """
    if not text or len(text.strip()) < 150:
        return False
    return not _missing_required_sections(text)


def _deck_clean(text: str) -> str:
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r"\1", str(text or ""))
    return text.replace("**", "").strip()


def _parse_md_table(lines: list[str], start: int) -> tuple[list[str], list[list[str]], int]:
    """Parse a pipe table starting at ``lines[start]``; returns headers, rows, next index."""
    block: list[list[str]] = []
    i = start
    while i < len(lines):
        s = lines[i].strip()
        if not (s.startswith("|") and s.endswith("|")):
            break
        cells = [c.strip() for c in s.strip("|").split("|")]
        if not all(re.match(r"^:?-{2,}:?$", c) for c in cells if c):
            block.append([_deck_clean(c) for c in cells])
        i += 1
    if not block:
        return [], [], i
    return block[0][:6], [row[:6] for row in block[1:12]], i


def _markdown_to_deck_spec(topic: str, report: str) -> dict[str, Any]:
    """Derive a ready-to-edit PPTX spec from a markdown research report.

    Supports bullet continuation slides (>6 bullets), markdown table slides,
    and puts fuller section prose into speaker notes.
    """
    sections: list[tuple[str, list[str], int]] = []
    top_headings: list[str] = []
    cur_heading = ""
    cur_level = 2
    cur_lines: list[str] = []
    for raw_line in (report or "").splitlines():
        line = raw_line.rstrip()
        if line.startswith("### "):
            if cur_heading or cur_lines:
                sections.append((cur_heading, cur_lines, cur_level))
            cur_heading, cur_level, cur_lines = line[4:].strip(), 3, []
        elif line.startswith("## "):
            if cur_heading or cur_lines:
                sections.append((cur_heading, cur_lines, cur_level))
            cur_heading, cur_level, cur_lines = line[3:].strip(), 2, []
            top_headings.append(cur_heading)
        elif line.startswith("# "):
            continue
        else:
            cur_lines.append(line)
    if cur_heading or cur_lines:
        sections.append((cur_heading, cur_lines, cur_level))

    ref_re = re.compile(r"(参考来源|参考资料|参考文献|references|sources)", re.I)
    hr_re = re.compile(r"^[-*_]{3,}$")
    slides: list[dict[str, Any]] = []
    agenda = [h for h in top_headings if h and not ref_re.search(h)][:6]
    if agenda:
        slides.append({"title": "目录", "layout": "agenda", "agenda": agenda})

    for heading, lines, _level in sections:
        if not heading or ref_re.search(heading):
            continue
        bullets: list[str] = []
        tables: list[tuple[list[str], list[list[str]]]] = []
        prose: list[str] = []
        i = 0
        while i < len(lines):
            s = lines[i].strip()
            if not s or hr_re.match(s):
                i += 1
                continue
            if s.startswith("|") and s.endswith("|"):
                headers, rows, nxt = _parse_md_table(lines, i)
                if headers:
                    tables.append((headers, rows))
                i = nxt if nxt > i else i + 1
                continue
            if re.match(r"^\*\*报告撰写.*\*\*$", s):
                i += 1
                continue
            clean = _deck_clean(s)
            prose.append(clean)
            m_list = re.match(r"^([-*•]|\d+[.)、])\s+(.*)$", s)
            if m_list:
                val = _deck_clean(m_list.group(2))
                if val:
                    bullets.append(val[:180])
            i += 1
        if not bullets:
            bullets = [p[:180] for p in prose[:4]]
        notes_text = "\n".join(prose)[:900]
        title = heading[:60]
        if bullets:
            chunks = [bullets[j:j + 6] for j in range(0, len(bullets), 6)]
            for ci, chunk in enumerate(chunks[:3]):
                slides.append({
                    "title": title if ci == 0 else f"{title}（续）",
                    "layout": "bullets",
                    "bullets": chunk,
                    "notes": notes_text if ci == 0 else "",
                })
        for headers, rows in tables[:2]:
            slides.append({
                "title": f"{title} · 数据表" if bullets else title,
                "layout": "table",
                "table": {"headers": headers, "rows": rows},
                "notes": notes_text,
            })
    if len(slides) <= 1:
        slides.append({
            "title": "核心摘要",
            "layout": "bullets",
            "bullets": [
                _deck_clean(ln)[:180] for ln in (report or "").splitlines()
                if ln.strip() and not ln.strip().startswith("#") and not hr_re.match(ln.strip())
            ][:5] or [topic],
        })
    return {"title": topic, "slides": slides[:18]}


def _has_unclosed_markdown_link(text: str) -> bool:
    opens = len(re.findall(r"\]\(https?://", text or ""))
    closed = len(re.findall(r"\]\(https?://[^\s)]+\)", text or ""))
    return opens > closed


def _valid_findings(text: str, allowed_links: set[str]) -> bool:
    if not text or len(text.strip()) < 20:
        return False
    if _has_unclosed_markdown_link(text):
        return False
    sources = extract_sources(text)
    if not sources:
        return False
    return all(s["url"] in allowed_links for s in sources)


def _fallback_findings(search_results: list[dict[str, Any]]) -> str:
    """Deterministic sourced bullets from real search results (no LLM needed).

    Guarantees complete URLs and real snippets even when the LLM answer is
    truncated mid-link or refuses to follow the citation format.
    """
    bullets: list[str] = []
    for item in search_results[:5]:
        link = str(item.get("link") or "").strip()
        if not link.startswith(("http://", "https://")):
            continue
        title = re.sub(r"[\[\]\r\n]+", " ", str(item.get("title") or link)).strip()[:80]
        snippet = re.sub(
            r"\s+", " ", str(item.get("snippet") or item.get("content") or "")
        ).strip()[:200]
        if snippet:
            bullets.append(f"- **{title}**：{snippet} [来源]({link})")
        else:
            bullets.append(f"- [{title}]({link})")
    return "\n".join(bullets)


_OFFICIAL_DOMAINS = {
    "stats.gov.cn", "pbc.gov.cn", "mof.gov.cn", "ndrc.gov.cn", "mofcom.gov.cn",
    "imf.org", "worldbank.org", "oecd.org", "un.org", "nber.org", "cnki.net",
    "gov.cn", "edu.cn", "who.int", "adb.org", "bis.org", "fred.stlouisfed.org",
}
_MAJOR_MEDIA_DOMAINS = {
    "xinhuanet.com", "news.cn", "people.com.cn", "cctv.com", "chinanews.com.cn",
    "caixin.com", "yicai.com", "21jingji.com", "stcn.com", "cs.com.cn",
    "reuters.com", "bloomberg.com", "ft.com", "wsj.com", "cnbc.com",
    "economist.com", "apnews.com", "bbc.com", "ifeng.com", "sina.com.cn",
}


def source_quality(url: str) -> dict[str, Any]:
    """Heuristic credibility tier for a research source URL (for ranking/UI)."""
    from urllib.parse import urlparse

    host = (urlparse(url or "").hostname or "").lower()
    if host == "localhost" or host.replace(".", "").isdigit():
        return {"tier": "unknown", "score": 2, "domain": host}
    if any(host == d or host.endswith("." + d) for d in _OFFICIAL_DOMAINS):
        return {"tier": "official", "score": 5, "domain": host}
    if any(host == d or host.endswith("." + d) for d in _MAJOR_MEDIA_DOMAINS):
        return {"tier": "authoritative_media", "score": 4, "domain": host}
    if host and "." in host:
        return {"tier": "general", "score": 3, "domain": host}
    return {"tier": "unknown", "score": 2, "domain": host}


async def research_facet(
    facet: str, config: AgentConfig, max_sources: int, timeout_per: float
) -> dict[str, Any]:
    """Research one facet: real web search + grounded, validated bullet findings.

    Using a single enriched web_search and one low-reasoning synthesis call is
    faster than a multi-step ReAct agent and avoids the failure mode where the
    agent's final answer is truncated mid-URL (losing all sources). If the LLM
    output is truncated/invalid after retries, deterministic bullets built from
    real search results are returned so sources stay complete and verifiable.
    """
    max_results = max(4, min(int(max_sources or 8), 8))
    search_results: list[dict[str, Any]] = []
    seen: set[str] = set()

    async def _search_wave(query: str, extra_queries: list[str] | None = None) -> int:
        added = 0
        from entelechy.tools.search_cache import cached_call

        cache_payload = {
            "query": query,
            "max_results": max_results,
            "fetch_content": True,
            "queries": list(extra_queries) if extra_queries else None,
            "_impl": _search_impl_key(web_search),
        }

        async def _do_search() -> dict[str, Any]:
            return await web_search(
                query, max_results=max_results, fetch_content=True, queries=extra_queries
            )

        try:
            search = await cached_call("web_search", cache_payload, _do_search)
        except Exception as exc:
            logger.warning("facet web_search failed: %s", exc)
            return 0
        for item in (search.get("results") or []):
            link = str(item.get("link") or "").strip()
            if not link.startswith(("http://", "https://")) or link in seen:
                continue
            seen.add(link)
            search_results.append(item)
            added += 1
            if len(search_results) >= max_results:
                break
        return added

    # Wave 1: parallel multi-query search (core facet + latest data + risks/cases).
    await _search_wave(
        facet,
        [f"{facet} 最新 数据 分析", f"{facet} 风险 挑战 案例"],
    )
    # Empty-result retry with simplified/alternative queries.
    for retry_query in (f"{facet} 最新 数据 分析", f"{facet} 数据 报告"):
        if search_results:
            break
        await asyncio.sleep(1.2)
        await _search_wave(retry_query)
    if not search_results:
        return {
            "facet": facet,
            "findings": "（研究失败：未检索到可用来源）",
            "sources": [],
            "rounds": 1,
        }

    def _build_digest() -> tuple[str, set[str]]:
        # Prefer authoritative sources first in the digest (stable for ties).
        search_results.sort(key=lambda it: -int(source_quality(str(it.get("link") or ""))["score"]))
        parts: list[str] = []
        for idx, item in enumerate(search_results, start=1):
            title = str(item.get("title") or "").strip()
            link = str(item.get("link") or "").strip()
            snippet = re.sub(r"\s+", " ", str(item.get("snippet") or "")).strip()[:400]
            content = re.sub(r"\s+", " ", str(item.get("content") or "")).strip()[:2200]
            q = source_quality(link)
            part = (
                f"[{idx}] 标题：{title}\nURL：{link}\n"
                f"来源可信度：{q['tier']}（{q['score']}/5）\n摘要：{snippet}"
            )
            if content:
                part += f"\n正文：{content}"
            parts.append(part)
        return "\n\n".join(parts), {str(r.get("link")) for r in search_results}

    digest, allowed_links = _build_digest()

    def _prompt(strict: bool, reflection: bool = False) -> str:
        head = (
            f"你是严谨的研究员。请仅基于下面的检索结果，围绕子问题「{facet}」写出 3-5 条事实要点。\n"
            "硬性要求：\n"
            "1) 每条以 '- ' 开头，一句话陈述事实，句末附 Markdown 链接 [来源标题](完整URL)；\n"
            "2) URL 必须从检索结果的 URL 行逐字复制，完整保留协议与路径，严禁截断、改写或编造；\n"
            "3) 尽量引用至少 2 个不同来源（结果足够时），优先采用官方/学术/权威媒体来源；\n"
            "4) 只输出事实要点，不要解释或输出工具过程。\n"
        )
        if reflection:
            head += (
                "5) 这是补充检索后的整合：请覆盖新增权威来源中的关键事实，剔除重复或低质量来源，"
                "输出更完整、可交叉验证的要点。\n"
            )
        elif strict:
            head += "5) 上一次输出被截断或包含无效链接，这次务必逐字复制完整 URL 并闭合括号。\n"
        return head + f"\n检索结果：\n{digest}"

    findings = ""
    llm = None
    rounds = 1
    try:
        llm = create_adapter(config)

        async def _call(strict: bool, reflection: bool = False) -> str:
            for budget, is_strict in ((3500, False), (6000, True)) if not strict else ((5000, True),):
                kwargs: dict[str, Any] = {
                    "temperature": 0.3,
                    "max_tokens": budget,
                    "reasoning_effort": "low",
                }
                try:
                    try:
                        resp = await llm.chat(
                            [Message(role="user", content=_prompt(is_strict or strict, reflection))],
                            **kwargs,
                        )
                    except TypeError:
                        kwargs.pop("reasoning_effort", None)
                        resp = await llm.chat(
                            [Message(role="user", content=_prompt(is_strict or strict, reflection))],
                            **kwargs,
                        )
                except Exception as exc:
                    logger.warning("facet synthesis failed: %s", exc)
                    continue
                content = (getattr(resp, "content", "") or "").strip()
                if _valid_findings(content, allowed_links):
                    return content
            return ""

        findings = await _call(False)
        sources_now = extract_sources(findings) if findings else []
        # Reflection wave: if coverage is thin or no authoritative source was
        # cited, run one supplementary authoritative search and re-synthesize.
        weak = (
            len(sources_now) < min(3, max_results)
            or not any(source_quality(s["url"])["score"] >= 4 for s in sources_now)
        )
        if weak:
            prev_count = len(search_results)
            added = await _search_wave(
                f"{facet} 官方 数据 报告",
                [f"{facet} 权威 来源 统计"],
            )
            if added > 0 and len(search_results) > prev_count:
                rounds = 2
                digest, allowed_links = _build_digest()
                refined = await _call(True, reflection=True)
                if refined:
                    new_sources = extract_sources(refined)
                    if len(new_sources) >= len(sources_now):
                        findings = refined
    finally:
        if llm is not None:
            try:
                await llm.close()
            except Exception:
                pass

    if not _valid_findings(findings, allowed_links):
        findings = _fallback_findings(search_results)
    by_link = {str(r.get("link") or ""): r for r in search_results}
    sources: list[dict[str, Any]] = []
    for src in extract_sources(findings):
        rec = by_link.get(src["url"]) or {}
        excerpt = re.sub(r"\s+", " ", str(rec.get("content") or rec.get("snippet") or "")).strip()[:800]
        entry = {**src, "quality": source_quality(src["url"])}
        if excerpt:
            entry["excerpt"] = excerpt
        sources.append(entry)
    return {
        "facet": facet,
        "findings": findings,
        "sources": sources,
        "rounds": rounds,
    }


async def run_deep_research(
    topic: str,
    config: AgentConfig,
    max_sources: int = 8,
    facets: list[str] | None = None,
    timeout_per: float = 180.0,
    on_progress=None,
    export_pptx: bool = False,
) -> dict[str, Any]:
    """Execute a deep-research flow and return a cited markdown report.

    Args:
        topic: Research topic.
        config: AgentConfig for adapters/agents.
        max_sources: Max web sources per facet researcher.
        facets: Pre-planned facets (optional; auto-planned when omitted).
        timeout_per: Per-facet timeout in seconds.
        on_progress: Optional async callable(phase, detail, done, total) called
            with real progress events ("plan" / "facet" / "synthesize").
        export_pptx: Also render a ready-to-edit PPTX deck from the report.

    Returns a dict with keys: success, topic, facets, report, filename, url,
    sources, citation_audit, docx, pptx (when requested), sub_results.
    """
    llm = create_adapter(config)
    if on_progress:
        await on_progress("plan", "正在拆解研究角度…", 0, 0)
    if facets is None:
        facets = await plan_facets(topic, config, llm)

    sem = asyncio.Semaphore(max(1, min(len(facets), _MAX_PARALLEL_FACETS)))
    total = len(facets)
    done_count = 0

    async def _bounded(f: str) -> dict[str, Any]:
        nonlocal done_count
        async with sem:
            r = await asyncio.wait_for(
                research_facet(f, config, max_sources, timeout_per), timeout=timeout_per
            )
        done_count += 1
        if on_progress:
            await on_progress("facet", f"完成子问题 {done_count}/{total}", done_count, total)
        return r

    t0 = time.time()
    results = await asyncio.gather(*[_bounded(f) for f in facets])
    if on_progress:
        await on_progress("synthesize", "正在综合成稿…", total, total)

    # Collect real sources from successful facets (deduped, ordered).
    from entelechy.research.reference_verify import normalize_url

    all_sources: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for r in results:
        f = str(r.get("findings") or "")
        if f.startswith("（研究失败"):
            continue
        for src in (r.get("sources") or extract_sources(f)):
            key = normalize_url(src["url"]) or src["url"]
            if key not in seen_urls:
                seen_urls.add(key)
                enriched = dict(src)
                enriched["quality"] = source_quality(src["url"])
                all_sources.append(enriched)
    source_count = len(all_sources)
    quality_counts: dict[str, int] = {}
    for src in all_sources:
        tier = str((src.get("quality") or {}).get("tier") or "unknown")
        quality_counts[tier] = quality_counts.get(tier, 0) + 1
    source_summary = {
        "total": source_count,
        "authoritative": sum(1 for s in all_sources if int((s.get("quality") or {}).get("score") or 0) >= 4),
        "by_tier": quality_counts,
    }

    combined = "\n\n".join(f"### {r['facet']}\n{r['findings']}" for r in results)
    source_block = "\n".join(
        f"[S{i}] {s['title']} — {s['url']}" for i, s in enumerate(all_sources, start=1)
    )
    prompt = (
        f"你是研究主编。基于以下针对「{topic}」的多角度调研，撰写一份结构化研究报告"
        "（markdown）。必须严格按以下 5 个二级标题**完整输出，缺一不可，不要只写到第 3 节就停止**：\n"
        "## 1. 执行摘要\n## 2. 背景\n## 3. 关键发现\n## 4. 争议与风险\n## 5. 建议与展望\n"
        "要求：关键事实后使用 [来源标题](url) 标注引用；结论有依据、对矛盾信息给出权衡、"
        "不要编造来源；只能引用下方「可用来源列表」中的 URL；每节保持精炼（2-4 条/句），"
        "务必写到最后一部分「## 5. 建议与展望」结束。\n\n"
        + (f"可用来源列表：\n{source_block}\n\n" if source_block else "")
        + combined
    )
    report = ""
    report_complete = False
    attempt_prompt = prompt

    async def _call_chat(content_prompt: str, max_tokens: int, effort: str):
        kwargs: dict[str, Any] = {"temperature": 0.4, "max_tokens": max_tokens}
        if effort:
            kwargs["reasoning_effort"] = effort
        try:
            return await llm.chat([Message(role="user", content=content_prompt)], **kwargs)
        except TypeError:
            kwargs.pop("reasoning_effort", None)
            return await llm.chat([Message(role="user", content=content_prompt)], **kwargs)

    # Reasoning models can burn the completion budget on hidden reasoning and
    # truncate the report mid-sentence (finish_reason=length). Ask for low
    # reasoning effort with a larger budget, verify all required sections
    # exist, and retry once with an explicit completeness instruction.
    for budget, effort, is_retry in ((6000, "low", False), (10000, "low", True)):
        if is_retry:
            missing_now = _missing_required_sections(report) if report else []
            missing_hint = "、".join(missing_now) if missing_now else "全部 5 个部分"
            attempt_prompt = (
                prompt
                + f"\n\n注意：上一次输出不完整（缺少/未检测到章节：{missing_hint}）。"
                "请从头完整输出全部 5 个二级标题章节（执行摘要、背景、关键发现、争议与风险、建议与展望），"
                "务必写到最后一部分结束，不要只写前几节，不要中途截断。"
            )
        try:
            resp = await _call_chat(attempt_prompt, budget, effort)
        except Exception as exc:
            logger.warning("report synthesis attempt failed: %s", exc)
            continue
        content = getattr(resp, "content", "") or ""
        if not content.strip():
            continue
        report = content
        report_complete = _is_report_complete(content)
        if report_complete:
            break

    # Final repair pass: ask only for the missing sections and append them.
    if report.strip() and not report_complete:
        missing = _missing_required_sections(report)
        if missing:
            repair_prompt = (
                "以下是一份研究报告草稿，但缺少部分必需章节：\n\n"
                + report
                + f"\n\n请仅补充输出缺失的章节（不要重复已有章节），必须使用二级标题："
                + "、".join(f"## {m}" for m in missing)
                + "。请基于以下调研材料撰写，仅引用可用来源列表中的 URL，"
                "直接输出缺失章节 markdown（从对应的 '## ' 标题开始），每节 2-4 条/句。\n\n"
                + (f"可用来源列表：\n{source_block}\n\n" if source_block else "")
                + combined
            )
            try:
                repaired = await _call_chat(repair_prompt, 5000, "low")
                extra = (getattr(repaired, "content", "") or "").strip()
                if extra:
                    report = report.rstrip() + "\n\n" + extra
                    report_complete = _is_report_complete(report)
            except Exception as exc:
                logger.warning("report repair pass failed: %s", exc)

    try:
        await llm.close()
    except Exception:
        pass

    failed = [r for r in results if str(r.get("findings") or "").startswith("（研究失败")]

    if source_count == 0:
        # No web sources came back at all — report the limitation truthfully.
        report = (
            f"# {topic} — 深度调研\n\n"
            "⚠️ 本次调研**未能获取到任何真实网络来源**。可能原因：当前网络环境无法访问"
            "搜索引擎（DuckDuckGo/Bing 被限流或封锁，百度/搜狗返回验证页），或未配置 "
            "TAVILY_API_KEY 等搜索 API。\n\n"
            "为避免生成无依据的“伪报告”，已停止合成。建议：在可访问外网的环境运行，或在"
            "环境变量中配置 `TAVILY_API_KEY` / `BRAVE_API_KEY` 后重试。\n\n"
            "--- 各子问题原始返回（仅供参考）---\n\n" + combined
        )
        report_complete = False
        success = False
    else:
        if not report.strip():
            report = f"# {topic} 调研\n\n" + combined
        if not report_complete:
            report = report.rstrip() + (
                "\n\n> ⚠️ 报告可能未完整生成（未检测到全部章节或输出被截断），"
                "建议重试或将主题拆小后再次研究。"
            )
        report = _ensure_references(report, all_sources)
        success = True

    citation_audit = audit_citations(report, all_sources) if source_count else {
        "cited_count": 0, "verified_count": 0, "unverified": [], "grounded": False
    }
    if report_complete and source_count:
        claim_support = await _verify_claim_support(report, all_sources, config)
        if not claim_support.get("skipped"):
            citation_audit["claim_support"] = claim_support
    # Reference dedupe / grading / DOI metadata verification is performed once:
    # make_docx audits reference sections itself and returns ``reference_check``
    # for reports whose heading make_docx recognizes; reuse that instead of
    # repeating the network verification, and only audit here otherwise.
    reference_audit: dict[str, Any] | None = None
    docx_reference_check: dict[str, Any] | None = None

    slug = re.sub(r"[^\w一-鿿-]+", "_", topic)[:40].strip("_") or "topic"
    ts = time.strftime("%Y%m%d-%H%M%S")
    fname = f"research_{slug}_{ts}.md"
    path: Path = get_generated_dir() / fname
    path.write_text(report, encoding="utf-8")

    # Also produce a Word (.docx) version so the report is directly usable.
    docx_name = f"research_{slug}_{ts}.docx"
    try:
        from entelechy.tools.document_gen import make_docx
        sections = []
        # Parse the markdown report into rough {heading, body} sections.
        current_heading = ""
        current_body: list[Any] = []
        for line in report.splitlines():
            if line.startswith("### "):
                if current_heading or current_body:
                    sections.append({"heading": current_heading or "概述", "body": current_body})
                current_heading = line[4:].strip()
                current_body = []
            elif line.startswith("## "):
                if current_heading or current_body:
                    sections.append({"heading": current_heading or "概述", "body": current_body})
                current_heading = line[3:].strip()
                current_body = []
            elif line.startswith("# "):
                continue
            elif line.strip():
                current_body.append(line.strip())
        if current_heading or current_body:
            sections.append({"heading": current_heading or "概述", "body": current_body})
        if not sections:
            sections = [{"heading": "调研结果", "body": report}]
        dr = await make_docx(topic, sections=sections, filename=docx_name)
        if dr.get("success"):
            actual_name = dr.get("filename") or docx_name
            docx_result = {
                "filename": actual_name,
                "url": dr.get("url", f"/generated/{actual_name}"),
            }
            if isinstance(dr.get("reference_check"), dict):
                docx_reference_check = dr["reference_check"]
        else:
            docx_result = {"filename": docx_name, "url": ""}
    except Exception as exc:
        logger.warning("docx report export failed: %s", exc)
        docx_result = {"filename": docx_name, "url": ""}

    if docx_reference_check is not None:
        reference_audit = docx_reference_check
    else:
        try:
            from entelechy.research.reference_verify import audit_references

            reference_audit = await audit_references(report, verify=True)
        except Exception as exc:  # noqa: BLE001
            logger.debug("deep_research reference audit failed: %s", exc)

    pptx_result: dict[str, str] = {}
    if export_pptx:
        try:
            from entelechy.tools.document_gen import make_pptx

            deck_spec = _markdown_to_deck_spec(topic, report)
            pptx_name = f"research_{slug}_{ts}.pptx"
            pr = await make_pptx(
                title=deck_spec["title"],
                slides=deck_spec["slides"],
                subtitle="深度研究报告",
                theme="blue",
                filename=pptx_name,
            )
            if pr.get("success"):
                actual_pptx = pr.get("filename") or pptx_name
                pptx_result = {
                    "filename": actual_pptx,
                    "url": pr.get("url", f"/generated/{actual_pptx}"),
                    "slide_count": int(pr.get("slide_count", 0)),
                }
            else:
                pptx_result = {"filename": pptx_name, "url": "", "error": str(pr.get("error", ""))}
        except Exception as exc:
            logger.warning("pptx export failed: %s", exc)

    md_links = [f"[📄 {fname}]({f'/generated/{fname}'})"]
    if docx_result.get("url"):
        md_links.append(f"[📝 {docx_result['filename']}]({docx_result['url']})")
    if pptx_result.get("url"):
        md_links.append(f"[📊 {pptx_result['filename']}]({pptx_result['url']})")

    return {
        "success": success,
        "topic": topic,
        "facets": facets,
        "report": report,
        "filename": fname,
        "url": f"/generated/{fname}",
        "sources": all_sources,
        "source_count": source_count,
        "source_summary": source_summary,
        "report_complete": report_complete,
        "citation_audit": citation_audit,
        "reference_audit": reference_audit,
        "evidence_ledger": _build_evidence_ledger(report, all_sources),
        "failed_facets": [r.get("facet") for r in failed],
        "docx": docx_result,
        "pptx": pptx_result,
        "markdown": "\n".join(md_links),
        "sub_results": results,
        "duration": round(time.time() - t0, 2),
    }
