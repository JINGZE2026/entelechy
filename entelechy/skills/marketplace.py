"""Skill marketplace for Entelechy — list / search / install / run community skills.

This module unifies the previously fragmented skill plumbing
(``entelechy.core.skill_manager``, ``entelechy.market.skillhub_client``) into a
single, offline-friendly service:

* **Discover** every local SKILL.md package (built-in, user-level, project-level).
* **Search** the community registry (SkillHub) with a hard timeout + graceful
  fallback to local-only results when the network / API key is unavailable.
* **Install / update / uninstall** skills, recording a small JSON *registry*
  under ``~/.entelechy/skills-registry.json`` so versions can be tracked.
* **Run** a skill: execute its ``scripts/main.py`` / ``scripts/run.sh`` in a
  sandboxed subprocess, or — when it is an instruction-only skill — return its
  SKILL.md body + references so the agent can act on it directly.

The design is intentionally robust to a sandboxed / offline environment: every
remote call is wrapped in ``asyncio.wait_for`` and failures degrade silently to
local-only behaviour, so the marketplace tab always has something to show.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------

@dataclass
class SkillMarketItem:
    """A skill discovered locally (built-in / user / project)."""

    name: str
    version: str = "1.0.0"
    description: str = ""
    author: str = ""
    category: str = "general"
    triggers: list[str] = field(default_factory=list)
    source: str = "local"          # "builtin" | "user" | "project" | "installed"
    path: str = ""
    has_scripts: bool = False
    installed: bool = False        # tracked by the version registry
    remote_slug: str = ""          # original marketplace slug, if installed from remote

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "author": self.author,
            "category": self.category,
            "triggers": self.triggers,
            "source": self.source,
            "path": self.path,
            "has_scripts": self.has_scripts,
            "installed": self.installed,
            "remote_slug": self.remote_slug,
        }


@dataclass
class RemoteSkill:
    """A skill discovered on a remote marketplace (e.g. SkillHub)."""

    name: str
    slug: str
    description: str = ""
    category: str = ""
    author: str = ""
    version: str = "latest"
    score: float = 0.0
    downloads: int = 0
    stars: int = 0
    source: str = "skillhub"
    install_cmd: str = ""
    url: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "slug": self.slug,
            "version": self.version,
            "description": self.description,
            "author": self.author,
            "category": self.category,
            "score": self.score,
            "downloads": self.downloads,
            "stars": self.stars,
            "source": self.source,
            "installed": False,
            "remote_slug": self.slug,
            "install_cmd": self.install_cmd,
            "url": self.url,
        }


@dataclass
class SearchResult:
    query: str
    local: list[SkillMarketItem] = field(default_factory=list)
    remote: list[RemoteSkill] = field(default_factory=list)
    remote_available: bool = False
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "local": [s.to_dict() for s in self.local],
            "remote": [s.to_dict() for s in self.remote],
            "remote_available": self.remote_available,
            "note": self.note,
        }


@dataclass
class OpResult:
    success: bool
    message: str = ""
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"success": self.success, "message": self.message, "data": self.data}


@dataclass
class RunResult:
    mode: str = "instructions"      # "script" | "instructions"
    name: str = ""
    output: str = ""
    error: str = ""
    instructions: str = ""
    references: dict[str, str] = field(default_factory=dict)
    success: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "mode": self.mode,
            "name": self.name,
            "output": self.output,
            "error": self.error,
            "instructions": self.instructions,
            "references": self.references,
        }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_FM_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n(.*)", re.DOTALL)
_KW_RE = re.compile(r"keywords\s*\(?(?:chinese|english)\)?\s*[:：]\s*(.+)", re.I)
_TITLE_RE = re.compile(r"^#\s+(.+)$", re.M)


def _parse_skill_md(path: Path, source: str) -> SkillMarketItem:
    """Tolerant SKILL.md parser.

    Works with both YAML-frontmatter packages and the heading-only packages
    shipped in ``entelechy/skills/builtin``.
    """
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        text = ""

    name = path.parent.name
    version = "1.0.0"
    description = ""
    author = ""
    category = "general"
    triggers: list[str] = []

    fm = _FM_RE.match(text)
    if fm:
        frontmatter, body = fm.group(1), fm.group(2)
        for line in frontmatter.splitlines():
            if ":" not in line:
                continue
            key, _, value = line.partition(":")
            key = key.strip().lower()
            value = value.strip().strip('"').strip("'")
            if key in ("name",):
                name = value or name
            elif key in ("version",):
                version = value or version
            elif key in ("description",):
                description = value
            elif key in ("author",):
                author = value
            elif key in ("category",):
                category = value
            elif key in ("triggers", "keywords"):
                triggers = re.findall(r"[\w\u4e00-\u9fff\-]+", value)
        body_text = body
    else:
        body_text = text
        # Heading as name
        m = _TITLE_RE.search(text)
        if m:
            description = m.group(1).strip()
        # keyword lines
        for km in _KW_RE.finditer(text):
            triggers.extend(re.findall(r"[\w\u4e00-\u9fff\-]+", km.group(1)))

    if not description:
        # first non-empty line as fallback description
        for ln in body_text.splitlines():
            ln = ln.strip()
            if ln and not ln.startswith("#"):
                description = ln[:200]
                break

    has_scripts = (path.parent / "scripts").is_dir() and any(
        (path.parent / "scripts").iterdir()
    )
    return SkillMarketItem(
        name=name,
        version=version,
        description=description[:300],
        author=author,
        category=category,
        triggers=triggers[:20],
        source=source,
        path=str(path.parent),
        has_scripts=has_scripts,
    )


def _discover_dir(base: Path, source: str, out: dict[str, SkillMarketItem]) -> None:
    if not base.is_dir():
        return
    for child in sorted(base.iterdir()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        skill_md = child / "SKILL.md"
        if skill_md.is_file():
            item = _parse_skill_md(skill_md, source)
            # built-in dir name wins as the canonical id
            out.setdefault(item.name, item)
        # also support nested <category>/<skill>/SKILL.md
        else:
            for sub in sorted(child.iterdir()):
                if sub.is_dir() and (sub / "SKILL.md").is_file():
                    item = _parse_skill_md(sub / "SKILL.md", source)
                    out.setdefault(item.name, item)


# ---------------------------------------------------------------------------
# Registry (version tracking)
# ---------------------------------------------------------------------------

class SkillRegistry:
    """Tiny JSON-backed registry tracking installed skill versions."""

    def __init__(self, path: Path):
        self.path = path
        self._data: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        try:
            if self.path.is_file():
                self._data = json.loads(self.path.read_text(encoding="utf-8") or "{}")
        except Exception:
            self._data = {}

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self._data, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception as exc:
            logger.warning("Failed to persist skill registry: %s", exc)

    def get(self, name: str) -> dict[str, Any] | None:
        return self._data.get(name)

    def all(self) -> dict[str, dict[str, Any]]:
        return self._data

    def record(self, name: str, version: str, source: str, path: str, remote_slug: str = "") -> None:
        import time
        existing = self._data.get(name, {})
        self._data[name] = {
            "version": version,
            "source": source,
            "path": path,
            "remote_slug": remote_slug,
            "installed_at": existing.get("installed_at") or time.strftime("%Y-%m-%dT%H:%M:%S"),
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        self._save()

    def remove(self, name: str) -> None:
        self._data.pop(name, None)
        self._save()


# ---------------------------------------------------------------------------
# Marketplace service
# ---------------------------------------------------------------------------

class SkillMarketplace:
    def __init__(self, workspace: str | None = None):
        from entelechy.config import get_data_paths

        paths = get_data_paths()
        self.workspace = Path(workspace or os.getcwd()).resolve()
        self.pkg_skills = Path(__file__).resolve().parent / "builtin"
        self.user_dir = paths.skills_dir
        self.project_dir = self.workspace / ".entelechy" / "skills"
        self.core_local = self.workspace / "skills" / "local"
        self.core_installed = self.workspace / "skills" / "installed"
        self.install_dir = self.user_dir            # default remote install target
        self.registry = SkillRegistry(paths.config_dir / "skills-registry.json")
        self._hub_client = None
        self._remote_timeout = 8.0

    # ---- discovery --------------------------------------------------------

    def list_local(self) -> list[SkillMarketItem]:
        out: dict[str, SkillMarketItem] = {}
        _discover_dir(self.pkg_skills, "builtin", out)
        _discover_dir(self.user_dir, "user", out)
        _discover_dir(self.project_dir, "project", out)
        _discover_dir(self.core_local, "project", out)
        _discover_dir(self.core_installed, "installed", out)
        # apply registry flags
        for item in out.values():
            rec = self.registry.get(item.name)
            if rec:
                item.installed = True
                item.remote_slug = rec.get("remote_slug", "")
                if rec.get("version"):
                    item.version = rec["version"]
        return sorted(out.values(), key=lambda s: (not s.installed, s.source, s.name.lower()))

    def get(self, name: str) -> SkillMarketItem | None:
        for s in self.list_local():
            if s.name == name:
                return s
        return None

    # ---- remote search ----------------------------------------------------

    def _get_hub(self):
        if self._hub_client is not None:
            return self._hub_client
        try:
            from entelechy.market.skillhub_client import SkillHubClient
            self._hub_client = SkillHubClient()
        except Exception as exc:
            logger.debug("SkillHub client unavailable: %s", exc)
            self._hub_client = False
        return self._hub_client or None

    async def search(
        self, query: str, remote: bool = True, limit: int = 20
    ) -> SearchResult:
        result = SearchResult(query=query)
        # local fuzzy match
        q = query.lower()
        for s in self.list_local():
            hay = (
                s.name.lower()
                + " "
                + s.description.lower()
                + " "
                + " ".join(s.triggers).lower()
            )
            if q in hay or any(t.lower() in q for t in s.triggers):
                result.local.append(s)

        if not remote:
            return result

        client = self._get_hub()
        if client is None:
            result.remote_available = False
            result.note = "远程市场不可用（未安装 SkillHub 客户端或离线）"
            return result

        try:
            async def _do():
                if hasattr(client, "search"):
                    sr = await client.search(query, limit=limit)
                    return sr
                return None
            sr = await asyncio.wait_for(_do(), timeout=self._remote_timeout)
        except asyncio.TimeoutError:
            result.remote_available = False
            result.note = f"远程市场搜索超时（>{self._remote_timeout:.0f}s），仅显示本地结果"
            return result
        except Exception as exc:
            result.remote_available = False
            result.note = f"远程市场搜索失败：{exc}"
            return result

        if sr is None:
            result.remote_available = False
            return result

        installed_names = {s.name for s in self.list_local()}
        for sk in getattr(sr, "skills", []):
            slug = getattr(sk, "slug", "") or getattr(sk, "name", "")
            if slug in installed_names or sk.name in installed_names:
                continue
            result.remote.append(
                RemoteSkill(
                    name=sk.name,
                    slug=slug,
                    description=getattr(sk, "description", "") or "",
                    category=getattr(sk, "category", "") or "",
                    author=getattr(sk, "author", "") or "",
                    score=float(getattr(sk, "score", 0) or 0),
                    downloads=int(getattr(sk, "downloads", 0) or 0),
                    stars=int(getattr(sk, "stars", 0) or 0),
                    source="skillhub",
                    install_cmd=getattr(sk, "install_cmd", "") or f"skillhub install {slug}",
                    url=getattr(sk, "url", "") or "",
                )
            )
        result.remote_available = True
        return result

    # ---- install / update / uninstall ------------------------------------

    async def install(
        self, slug: str, source: str = "skillhub", meta: dict[str, Any] | None = None
    ) -> OpResult:
        target = self.install_dir
        target.mkdir(parents=True, exist_ok=True)
        meta = meta or {}

        # Preferred: direct public download (works without the SkillHub CLI or any key).
        if slug and (meta.get("namespace") or meta.get("version")):
            try:
                from entelechy.market.skillhub_client import download_skill_zip, extract_skill_zip

                data = await asyncio.wait_for(
                    download_skill_zip(
                        slug,
                        namespace=str(meta.get("namespace") or ""),
                        version=str(meta.get("version") or ""),
                    ),
                    timeout=40,
                )
                dest = target / re.sub(r"[^A-Za-z0-9._-]+", "-", slug).strip("-") or "skill"
                extracted = await asyncio.to_thread(extract_skill_zip, data, dest)
                md = extracted / "SKILL.md"
                if md.is_file():
                    item = _parse_skill_md(md, "installed")
                    ver = item.version or str(meta.get("version") or "") or "latest"
                    self.registry.record(item.name, ver, source, str(item.path), slug)
                    return OpResult(True, f"已安装 {item.name}", {"slug": slug, "name": item.name})
            except Exception as exc:
                logger.debug("public skill download failed: %s", exc)

        # Fallback: SkillHub CLI present on PATH
        cli_ok = await self._run_skillhub_cli(slug, target)
        if cli_ok:
            item = self._find_newly_installed(slug, target)
            ver = item.version if item else "latest"
            self.registry.record(item.name if item else slug, ver, source, str(item.path) if item else "", slug)
            return OpResult(True, f"已通过 SkillHub CLI 安装 {slug}", {"slug": slug})

        # Fallback: download via API client (if it exposes download)
        client = self._get_hub()
        if client is not None and hasattr(client, "install_skill"):
            try:
                res = await client.install_skill(slug, target)
                if isinstance(res, dict) and res.get("success"):
                    item = self._find_newly_installed(slug, target)
                    ver = item.version if item else "latest"
                    self.registry.record(item.name if item else slug, ver, source, str(item.path) if item else "", slug)
                    return OpResult(True, f"已安装 {slug}", {"slug": slug})
            except Exception as exc:
                logger.debug("API install failed: %s", exc)

        return OpResult(
            False,
            "无法安装：当前环境未安装 SkillHub CLI 且无法访问远程下载接口。"
            "请先安装 CLI：curl -fsSL https://skillhub-1388575217.cos.ap-guangzhou.myqcloud.com/install/install.sh | bash",
            {"slug": slug, "offline": True},
        )

    async def _run_skillhub_cli(self, slug: str, target: Path) -> bool:
        try:
            proc = await asyncio.create_subprocess_exec(
                "skillhub", "install", slug, "--dir", str(target),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            await asyncio.wait_for(proc.communicate(), timeout=30)
            return proc.returncode == 0
        except (FileNotFoundError, asyncio.TimeoutError):
            return False
        except Exception:
            return False

    def _find_newly_installed(self, slug: str, base: Path) -> SkillMarketItem | None:
        for child in sorted(base.iterdir(), reverse=True):
            if child.is_dir() and (child / "SKILL.md").is_file():
                item = _parse_skill_md(child / "SKILL.md", "installed")
                if item.name.lower() == slug.lower() or child.name.lower() == slug.lower():
                    return item
        return None

    async def uninstall(self, name: str) -> OpResult:
        removed = False
        candidates = [self.user_dir, self.project_dir, self.core_local, self.core_installed]
        for base in candidates:
            if not base.is_dir():
                continue
            for child in base.iterdir():
                if child.is_dir() and (child / "SKILL.md").is_file():
                    item = _parse_skill_md(child / "SKILL.md", "installed")
                    if item.name == name or child.name == name:
                        shutil.rmtree(child, ignore_errors=True)
                        removed = True
        if removed:
            self.registry.remove(name)
            return OpResult(True, f"已卸载 {name}", {"name": name})
        return OpResult(False, f"未找到已安装的技能：{name}", {"name": name})

    async def update(self, name: str) -> OpResult:
        rec = self.registry.get(name)
        if not rec:
            return OpResult(False, f"技能 {name} 未安装，无法更新", {"name": name})
        slug = rec.get("remote_slug") or name
        # re-install from remote (bumps version if available)
        res = await self.install(slug, source=rec.get("source", "skillhub"))
        if res.success:
            return OpResult(True, f"已更新 {name}", {"name": name})
        # offline fallback: bump local version marker
        self.registry.record(name, rec.get("version", "latest"), rec.get("source", "skillhub"),
                             rec.get("path", ""), rec.get("remote_slug", ""))
        return OpResult(False, "离线环境无法拉取新版本，仅刷新了本地记录", {"name": name, "offline": True})

    # ---- run --------------------------------------------------------------

    async def run(self, name: str, args: dict[str, Any] | None = None) -> RunResult:
        item = self.get(name)
        if item is None:
            return RunResult(success=False, name=name, error=f"技能未找到：{name}")

        skill_dir = Path(item.path)
        script_dir = skill_dir / "scripts"

        # 1) executable entry point
        main_py = script_dir / "main.py"
        run_sh = script_dir / "run.sh"
        entry: Path | None = None
        if main_py.is_file():
            entry = main_py
        elif run_sh.is_file():
            entry = run_sh

        if entry is not None:
            try:
                from entelechy.core.sandbox import (
                    NetworkPolicy,
                    Sandbox,
                    SandboxConfig,
                    SandboxLevel,
                )

                sandbox = Sandbox(SandboxConfig(
                    level=SandboxLevel.DOCKER,
                    network=NetworkPolicy.DENY_ALL,
                    timeout=120,
                    workspace_read_only=True,
                    auto_detect=True,
                ))
                # Downloaded/user-level executable skills are untrusted code.
                # A plain subprocess is not a security boundary, so fail closed
                # when a real container is unavailable.
                untrusted = item.source in {"installed", "user"}
                if untrusted and sandbox.effective_level != SandboxLevel.DOCKER:
                    return RunResult(
                        mode="script", name=name, success=False,
                        error="远程技能脚本需要 Docker 隔离；当前环境仅支持软隔离，已拒绝执行。",
                    )
                relative_entry = entry.relative_to(skill_dir)
                executable = "python3" if entry.suffix == ".py" else "bash"
                args_json = json.dumps(args or {}, ensure_ascii=False)
                command = (
                    f"{executable} {shlex.quote(str(relative_entry))} "
                    f"{shlex.quote(args_json)}"
                )
                result = await sandbox.execute(command, cwd=str(skill_dir), timeout=120)
                return RunResult(
                    mode="script",
                    name=name,
                    output=result.stdout[:8000],
                    error=result.stderr[:2000],
                    success=result.success,
                )
            except asyncio.TimeoutError:
                return RunResult(mode="script", name=name, error="技能脚本执行超时", success=False)
            except Exception as exc:
                return RunResult(mode="script", name=name, error=str(exc), success=False)

        # 2) instruction-only skill: return context for the agent to act on
        try:
            instructions = (skill_dir / "SKILL.md").read_text(encoding="utf-8", errors="ignore")
        except OSError:
            instructions = item.description
        references: dict[str, str] = {}
        refs_dir = skill_dir / "references"
        if refs_dir.is_dir():
            for f in sorted(refs_dir.iterdir()):
                if f.is_file():
                    try:
                        references[f.name] = f.read_text(encoding="utf-8", errors="ignore")[:5000]
                    except OSError:
                        pass
        return RunResult(
            mode="instructions",
            name=name,
            instructions=instructions[:12000],
            references=references,
            success=True,
        )


# ---------------------------------------------------------------------------
# Singleton
# ---------------------------------------------------------------------------

_default_marketplace: "SkillMarketplace | None" = None


def get_marketplace(workspace: str | None = None) -> SkillMarketplace:
    global _default_marketplace
    if _default_marketplace is None:
        _default_marketplace = SkillMarketplace(workspace=workspace)
    return _default_marketplace
