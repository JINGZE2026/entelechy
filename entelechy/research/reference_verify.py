"""B10: reference metadata verification, deduplication and source grading.

Complements the citation audit in ``deep_research`` and the reference section
audit in ``make_docx``:

* parse reference entries (DOI / URL / year / title),
* de-duplicate by normalized DOI, then URL, then title,
* grade sources into credibility tiers,
* verify DOI-bearing entries against Crossref (fallback Semantic Scholar) and
  report field mismatches instead of trusting model-written metadata.

All network access goes through an injectable ``fetcher`` and every call is
bounded by a short timeout, so offline runs degrade to ``verified: false``
without blocking document generation.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import os
import re
import urllib.parse
import urllib.request
from typing import Any, Awaitable, Callable

_DOI_RE = re.compile(r"10\.\d{4,9}/[^\s,;\"'<>）)】]+", re.IGNORECASE)
_URL_RE = re.compile(r"https?://[^\s)\]>\"'，。；）】]+", re.IGNORECASE)
_YEAR_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
_ENTRY_PREFIX_RE = re.compile(r"^\s*(?:\[\d{1,3}\]|\d{1,3}[.、)])\s*")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
_CJK_ALNUM_RE = re.compile(r"[^\w\u4e00-\u9fff]+")

_SCHOLARLY_DOMAINS = {
    "doi.org", "dx.doi.org", "pubmed.ncbi.nlm.nih.gov", "ncbi.nlm.nih.gov",
    "arxiv.org", "scholar.google.com", "ieee.org", "acm.org", "springer.com",
    "link.springer.com", "sciencedirect.com", "elsevier.com", "wiley.com",
    "nature.com", "science.org", "tandfonline.com", "sagepub.com",
    "cnki.net", "wanfangdata.com.cn", "cqvip.com", "biorxiv.org", "medrxiv.org",
    "ssrn.com", "jstor.org", "researchgate.net", "semanticscholar.org",
}
_OFFICIAL_DOMAINS = {
    "stats.gov.cn", "pbc.gov.cn", "miit.gov.cn", "mof.gov.cn", "ndrc.gov.cn",
    "mofcom.gov.cn", "samr.gov.cn", "chinatax.gov.cn", "customs.gov.cn",
    "who.int", "un.org", "worldbank.org", "oecd.org", "imf.org", "iea.org",
    "worldometers.info",
}
_MEDIA_DOMAINS = {
    "reuters.com", "bloomberg.com", "ft.com", "wsj.com", "cnbc.com",
    "economist.com", "apnews.com", "bbc.com", "bbc.co.uk", "xinhuanet.com",
    "news.cn", "people.com.cn", "cctv.com", "caixin.com", "yicai.com",
    "21jingji.com", "stcn.com", "cs.com.cn", "cls.cn", "36kr.com", "ifeng.com",
}


def normalize_doi(text: str) -> str | None:
    m = _DOI_RE.search(str(text or ""))
    if not m:
        return None
    doi = m.group(0).rstrip(".,;:。，；")
    return doi.lower() or None


def normalize_url(url: str) -> str:
    """Normalize a URL for duplicate detection (scheme/host/tracking params)."""
    raw = str(url or "").strip()
    if not raw:
        return ""
    try:
        parsed = urllib.parse.urlsplit(raw)
    except ValueError:
        return raw.lower()
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    query = [
        (k, v) for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
        if not k.lower().startswith(("utm_", "spm", "fbclid", "gclid", "ref", "from"))
    ]
    path = parsed.path.rstrip("/") or ""
    qs = urllib.parse.urlencode(sorted(query))
    out = f"{parsed.scheme.lower()}://{host}{path}"
    if qs:
        out += f"?{qs}"
    return out


_norm_url = normalize_url


def _norm_title(title: str) -> str:
    return _CJK_ALNUM_RE.sub("", str(title or "").lower())


def grade_source(url: str = "", doi: str = "") -> dict[str, Any]:
    """Credibility tier for a source: journal/official/media/general/unknown."""
    if doi:
        return {"tier": "journal", "score": 5, "domain": "doi.org"}
    raw = str(url or "").strip()
    if not raw:
        return {"tier": "unknown", "score": 2, "domain": ""}
    try:
        host = (urllib.parse.urlsplit(raw).hostname or "").lower()
    except ValueError:
        host = ""
    if host.startswith("www."):
        host = host[4:]
    if not host or host == "localhost" or host.replace(".", "").isdigit():
        return {"tier": "unknown", "score": 2, "domain": host}
    if any(host == d or host.endswith("." + d) for d in _SCHOLARLY_DOMAINS):
        return {"tier": "scholarly", "score": 5, "domain": host}
    if (
        host.endswith((".gov", ".gov.cn", ".edu", ".edu.cn", ".int"))
        or any(host == d or host.endswith("." + d) for d in _OFFICIAL_DOMAINS)
    ):
        return {"tier": "official", "score": 5, "domain": host}
    if any(host == d or host.endswith("." + d) for d in _MEDIA_DOMAINS):
        return {"tier": "authoritative_media", "score": 4, "domain": host}
    return {"tier": "general", "score": 3, "domain": host}


def parse_reference_entry(line: str) -> dict[str, Any]:
    raw = str(line or "").strip()
    body = _ENTRY_PREFIX_RE.sub("", raw).strip()
    doi = normalize_doi(body)
    urls = [m.group(0).rstrip(".,;。，；") for m in _URL_RE.finditer(body)]
    md = _MD_LINK_RE.search(body)
    title = ""
    if md:
        title = md.group(1).strip()
        if md.group(2) not in urls:
            urls.insert(0, md.group(2))
    url = urls[0] if urls else ""
    year_match = _YEAR_RE.search(body)
    year = year_match.group(1) if year_match else ""
    if not title:
        # Heuristic: text before the first sentence separator that is not the
        # URL/DOI itself.
        head = body
        if url:
            head = head.replace(url, "")
        if doi:
            head = re.sub(re.escape(doi), "", head, flags=re.I)
        head = re.split(r"[.。]\s|[.。](?=[^0-9])", head.strip())[0].strip(" .。:：;-")
        title = head[:160]
    return {
        "raw": raw,
        "title": title,
        "doi": doi,
        "url": url,
        "urls": urls,
        "year": year,
    }


def dedupe_entries(entries: list[Any]) -> dict[str, Any]:
    """De-duplicate reference entries by DOI → URL → title."""
    parsed: list[dict[str, Any]] = []
    for item in entries:
        if isinstance(item, dict):
            entry = dict(item)
            entry.setdefault("raw", str(item.get("raw") or item.get("title") or item.get("url") or ""))
            if not entry.get("doi"):
                entry["doi"] = normalize_doi(entry.get("raw") or entry.get("url") or "")
            if not entry.get("urls"):
                entry["urls"] = [entry["url"]] if entry.get("url") else []
        else:
            entry = parse_reference_entry(str(item))
        parsed.append(entry)

    seen: dict[tuple[str, str], int] = {}
    unique: list[dict[str, Any]] = []
    duplicates: list[dict[str, Any]] = []
    for entry in parsed:
        keys: list[tuple[str, str]] = []
        if entry.get("doi"):
            keys.append(("doi", str(entry["doi"]).lower()))
        for u in entry.get("urls") or ([entry["url"]] if entry.get("url") else []):
            norm = _norm_url(u)
            if norm:
                keys.append(("url", norm))
        norm_title = _norm_title(entry.get("title") or "")
        if norm_title and len(norm_title) >= 8:
            keys.append(("title", norm_title))
        matched: tuple[str, str, int] | None = None
        for kind, key in keys:
            if (kind, key) in seen:
                matched = (kind, key, seen[(kind, key)])
                break
        if matched is not None:
            kept_idx = matched[2]
            kept = unique[kept_idx]
            # Fill missing metadata from the duplicate.
            for field in ("doi", "url", "year", "title", "urls"):
                if not kept.get(field) and entry.get(field):
                    kept[field] = entry[field]
            duplicates.append({
                "kept_index": kept_idx,
                "kept": kept.get("raw") or kept.get("title") or kept.get("url"),
                "duplicate": entry.get("raw") or entry.get("title") or entry.get("url"),
                "matched_by": matched[0],
            })
            continue
        idx = len(unique)
        unique.append(entry)
        for kind, key in keys:
            seen.setdefault((kind, key), idx)
    return {
        "unique": unique,
        "duplicates": duplicates,
        "total": len(parsed),
        "unique_count": len(unique),
        "removed": len(duplicates),
    }


def extract_reference_lines(text: str) -> list[str]:
    """Pick reference entries from a reference section or numbered list."""
    lines = [ln.strip() for ln in str(text or "").splitlines()]
    in_refs = False
    out: list[str] = []
    for ln in lines:
        if not ln:
            continue
        clean = ln.lstrip("#>*- ").rstrip("：:").strip().lower()
        if clean in {"参考文献", "参考资料", "参考来源", "references", "reference", "sources"} and len(ln) < 40:
            in_refs = True
            continue
        if in_refs:
            if ln.startswith(("#", "##", "###")):
                in_refs = False
                continue
            out.append(ln)
            continue
        if re.match(r"^(?:\[\d{1,3}\]|\d{1,3}[.、)])\s+\S", ln) and (
            "http" in ln or "doi" in ln.lower() or len(ln) > 18
        ):
            out.append(ln)
    return out


# ---------------------------------------------------------------------------
# Metadata verification (Crossref with Semantic Scholar fallback)
# ---------------------------------------------------------------------------


def _default_fetch_json(url: str, timeout: float) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Entelechy-ReferenceCheck/1.0 (mailto:agent@entelechy.local)",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as resp:  # noqa: S310
        payload = resp.read().decode("utf-8", errors="replace")
    data = json.loads(payload)
    return data if isinstance(data, dict) else {}


Fetcher = Callable[[str, float], Any]


async def _fetch_json(url: str, timeout: float, fetcher: Fetcher | None) -> dict[str, Any] | None:
    try:
        fn = fetcher or _default_fetch_json
        if inspect.iscoroutinefunction(fn):
            result = fn(url, timeout)
        else:
            # Sync fetchers (default urllib / test doubles) must not block the
            # event loop, otherwise gathered lookups serialize.
            result = await asyncio.to_thread(fn, url, timeout)
        if inspect.isawaitable(result):
            result = await result
        if isinstance(result, str):
            result = json.loads(result)
        return result if isinstance(result, dict) else None
    except Exception:  # noqa: BLE001
        return None


def _parse_crossref(message: dict[str, Any]) -> dict[str, Any]:
    titles = message.get("title")
    title = str(titles[0]) if isinstance(titles, list) and titles else str(titles or "")
    authors: list[str] = []
    for author in message.get("author") or []:
        if isinstance(author, dict):
            name = " ".join(p for p in (author.get("given"), author.get("family")) if p)
            if name:
                authors.append(name)
    year = ""
    for key in ("issued", "published", "published-print", "published-online", "created"):
        parts = ((message.get(key) or {}).get("date-parts") or [[None]])[0]
        if parts and parts[0]:
            year = str(parts[0])
            break
    venues = message.get("container-title")
    venue = str(venues[0]) if isinstance(venues, list) and venues else str(venues or "")
    return {
        "title": title,
        "authors": authors[:12],
        "year": year,
        "venue": venue,
        "volume": str(message.get("volume") or ""),
        "issue": str(message.get("issue") or ""),
        "page": str(message.get("page") or ""),
        "doi": str(message.get("DOI") or ""),
        "url": str(message.get("URL") or ""),
        "source": "crossref",
    }


def _parse_semantic_scholar(data: dict[str, Any]) -> dict[str, Any]:
    authors = []
    for author in data.get("authors") or []:
        if isinstance(author, dict) and author.get("name"):
            authors.append(str(author["name"]))
    return {
        "title": str(data.get("title") or ""),
        "authors": authors[:12],
        "year": str(data.get("year") or ""),
        "venue": str(data.get("venue") or ""),
        "volume": "",
        "issue": "",
        "page": "",
        "doi": str((data.get("externalIds") or {}).get("DOI") or ""),
        "url": str(data.get("url") or ""),
        "source": "semantic_scholar",
    }


def _title_similarity(a: str, b: str) -> float:
    na, nb = _norm_title(a), _norm_title(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    sa, sb = set(na), set(nb)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / max(1, min(len(sa), len(sb)))


async def fetch_metadata(
    *,
    doi: str = "",
    title: str = "",
    fetcher: Fetcher | None = None,
    timeout: float = 5.0,
) -> dict[str, Any] | None:
    """Look up a work on Crossref, falling back to Semantic Scholar."""
    if doi:
        encoded = urllib.parse.quote(doi, safe="")
        data = await _fetch_json(f"https://api.crossref.org/works/{encoded}", timeout, fetcher)
        message = (data or {}).get("message")
        if isinstance(message, dict) and (message.get("title") or message.get("DOI")):
            return _parse_crossref(message)
        data = await _fetch_json(
            f"https://api.semanticscholar.org/graph/v1/paper/DOI:{encoded}"
            "?fields=title,authors,year,venue,externalIds,url",
            timeout, fetcher,
        )
        if isinstance(data, dict) and (data.get("title") or data.get("year")):
            return _parse_semantic_scholar(data)
        return None
    if title:
        query = urllib.parse.quote(title[:200])
        data = await _fetch_json(
            f"https://api.crossref.org/works?query.bibliographic={query}&rows=1", timeout, fetcher
        )
        items = ((data or {}).get("message") or {}).get("items") or []
        if items and isinstance(items[0], dict):
            meta = _parse_crossref(items[0])
            if _title_similarity(title, meta["title"]) >= 0.55:
                return meta
        data = await _fetch_json(
            f"https://api.semanticscholar.org/graph/v1/paper/search?query={query}"
            "&limit=1&fields=title,authors,year,venue,externalIds,url",
            timeout, fetcher,
        )
        papers = (data or {}).get("data") or []
        if papers and isinstance(papers[0], dict):
            meta = _parse_semantic_scholar(papers[0])
            if _title_similarity(title, meta["title"]) >= 0.55:
                return meta
    return None


def compare_metadata(entry: dict[str, Any], meta: dict[str, Any]) -> list[str]:
    """Return human-readable mismatches between the entry text and metadata."""
    mismatches: list[str] = []
    entry_year = str(entry.get("year") or "")
    meta_year = str(meta.get("year") or "")
    if entry_year and meta_year and entry_year != meta_year:
        mismatches.append(f"年份不一致：文档 {entry_year} ≠ {meta['source']} {meta_year}")
    entry_title = str(entry.get("title") or "")
    meta_title = str(meta.get("title") or "")
    if entry_title and meta_title and _title_similarity(entry_title, meta_title) < 0.5:
        mismatches.append(f"标题不一致：文档《{entry_title[:40]}》≠ {meta['source']}《{meta_title[:40]}》")
    entry_doi = str(entry.get("doi") or "").lower()
    meta_doi = str(meta.get("doi") or "").lower()
    if entry_doi and meta_doi and entry_doi != meta_doi:
        mismatches.append(f"DOI 不一致：{entry_doi} ≠ {meta_doi}")
    return mismatches


async def verify_reference_entry(
    entry: dict[str, Any],
    *,
    fetcher: Fetcher | None = None,
    timeout: float = 5.0,
    verify_titles: bool = False,
) -> dict[str, Any]:
    doi = str(entry.get("doi") or "")
    title = str(entry.get("title") or "")
    if not doi and not (verify_titles and title):
        return {
            **entry,
            "grade": grade_source(entry.get("url") or "", doi),
            "checked": False,
            "verified": False,
            "source": "none",
            "mismatches": [],
        }
    meta = await fetch_metadata(doi=doi, title=title if not doi else "", fetcher=fetcher, timeout=timeout)
    grade = grade_source(entry.get("url") or "", doi)
    if meta is None:
        return {
            **entry,
            "grade": grade,
            "checked": True,
            "verified": False,
            "source": "none",
            "metadata": None,
            "mismatches": [],
        }
    mismatches = compare_metadata(entry, meta)
    return {
        **entry,
        "grade": grade,
        "checked": True,
        "verified": len(mismatches) == 0,
        "source": meta.get("source"),
        "metadata": meta,
        "mismatches": mismatches,
    }


async def audit_references(
    entries: list[Any] | str,
    *,
    verify: bool = True,
    verify_titles: bool = False,
    max_verify: int = 8,
    timeout: float = 5.0,
    fetcher: Fetcher | None = None,
) -> dict[str, Any]:
    """Full reference audit: parse, dedupe, grade, optionally verify metadata."""
    if isinstance(entries, str):
        raw_entries: list[Any] = extract_reference_lines(entries)
    else:
        raw_entries = list(entries or [])
    deduped = dedupe_entries(raw_entries)
    unique: list[dict[str, Any]] = deduped["unique"]
    offline = os.environ.get("ENTELECHY_OFFLINE", "").strip().lower() in {"1", "true", "yes"}
    env_off = os.environ.get("ENTELECHY_REFERENCE_VERIFY", "1").strip().lower() in {"0", "off", "false", "no"}
    do_verify = bool(verify) and not offline and not env_off

    audited: list[dict[str, Any]] = []
    verify_targets = [
        idx for idx, entry in enumerate(unique)
        if do_verify and (entry.get("doi") or (verify_titles and entry.get("title")))
    ][: max(0, int(max_verify))]
    tasks = []
    for idx in verify_targets:
        tasks.append(verify_reference_entry(
            unique[idx], fetcher=fetcher, timeout=timeout, verify_titles=verify_titles
        ))
    results: dict[int, dict[str, Any]] = {}
    if tasks:
        try:
            gathered = await asyncio.wait_for(
                asyncio.gather(*tasks, return_exceptions=True), timeout=max(2.0, timeout * 2.5)
            )
            for idx, item in zip(verify_targets, gathered):
                if isinstance(item, Exception):
                    entry = dict(unique[idx])
                    entry.update({
                        "grade": grade_source(entry.get("url") or "", entry.get("doi") or ""),
                        "checked": True, "verified": False, "source": "none", "mismatches": [],
                    })
                    results[idx] = entry
                else:
                    results[idx] = item
        except asyncio.TimeoutError:
            for idx in verify_targets:
                if idx not in results:
                    entry = dict(unique[idx])
                    entry.update({
                        "grade": grade_source(entry.get("url") or "", entry.get("doi") or ""),
                        "checked": False, "verified": False, "source": "timeout", "mismatches": [],
                    })
                    results[idx] = entry
    for idx, entry in enumerate(unique):
        if idx in results:
            audited.append(results[idx])
        else:
            audited.append({
                **entry,
                "grade": grade_source(entry.get("url") or "", entry.get("doi") or ""),
                "checked": False, "verified": False, "source": "none", "mismatches": [],
            })

    tiers: dict[str, int] = {}
    for entry in audited:
        tier = str((entry.get("grade") or {}).get("tier") or "unknown")
        tiers[tier] = tiers.get(tier, 0) + 1
    mismatches = [
        {"entry": entry.get("raw") or entry.get("title") or entry.get("url"), "mismatch": msg}
        for entry in audited for msg in (entry.get("mismatches") or [])
    ]
    return {
        "total": deduped["total"],
        "unique": len(audited),
        "duplicate_count": len(deduped["duplicates"]),
        "duplicates": deduped["duplicates"][:20],
        "with_doi": sum(1 for e in audited if e.get("doi")),
        "with_url": sum(1 for e in audited if e.get("urls") or e.get("url")),
        "missing_url": sum(1 for e in audited if not (e.get("urls") or e.get("url")) and not e.get("doi")),
        "metadata_checked": sum(1 for e in audited if e.get("checked")),
        "metadata_verified": sum(1 for e in audited if e.get("verified")),
        "mismatches": mismatches[:20],
        "tiers": tiers,
        "entries": [
            {
                "title": e.get("title"),
                "url": e.get("url"),
                "doi": e.get("doi"),
                "year": e.get("year"),
                "tier": (e.get("grade") or {}).get("tier"),
                "score": (e.get("grade") or {}).get("score"),
                "checked": bool(e.get("checked")),
                "verified": bool(e.get("verified")),
                "source": e.get("source"),
                "mismatches": e.get("mismatches") or [],
            }
            for e in audited[:50]
        ],
    }
