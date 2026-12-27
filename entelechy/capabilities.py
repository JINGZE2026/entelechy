"""能力中心（Capability Center）：能力配置 + 能力清单。

对标 Harness 插件模块的「插件配置 / 插件列表」双视图，但所有数据都来自
Entelechy 的真实后端：工具集配置（AgentConfig.tools）、浏览器策略
（browser_policy）、技能市场、MCP 运行时、消息网关、浏览器中继与电脑操控。

- ``get_capabilities_config``：只读快照（含 defaults / overridden / revision）。
- ``save_capabilities_config``：按命名空间合并 patch，校验后写盘；
  revision 过期返回冲突（CapabilityConflictError → HTTP 409）。
- ``build_inventory``：实时汇总技能、MCP、网关、浏览器、电脑操控与工具集状态。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

from entelechy.config import AgentConfig, ToolConfig, get_config_dir
from entelechy.security.browser_policy import (
    DEFAULT_POLICY as BROWSER_DEFAULT_POLICY,
    get_browser_policy,
    policy_path as browser_policy_path,
    save_browser_policy,
)

# ---- 工具集命名空间 --------------------------------------------------------
_TOOLS_FIELDS: tuple[str, ...] = (
    "default_profile",
    "default_timeout",
    "code_execute_timeout",
    "max_profile_schema_tokens",
)
# ToolConfig.default_profile 的可选值（experimental 需要显式 profile，不在此列）。
_PROFILE_OPTIONS: tuple[str, ...] = ("core", "office", "coding", "web", "computer", "admin", "all")
# 清单展示顺序（含 experimental；"all" 代表不裁剪）。
_PROFILE_ORDER: tuple[str, ...] = (
    "core",
    "office",
    "coding",
    "web",
    "computer",
    "experimental",
    "admin",
    "all",
)
# 与 tools/profiles.py::_INTENT_RULES 的键保持一致：默认 core 时按任务意图自动升级。
_INTENT_PROFILES: tuple[str, ...] = ("office", "coding", "web", "computer")
_TOOLS_LIMITS: dict[str, tuple[float, float]] = {
    "default_timeout": (1.0, 3600.0),
    "code_execute_timeout": (1.0, 3600.0),
    "max_profile_schema_tokens": (1000.0, 200000.0),
}

# ---- 浏览器策略命名空间 ----------------------------------------------------
_BROWSER_FIELDS: tuple[str, ...] = ("homepage", "searchEngine", "permission", "allowDomains", "blockDomains")
_BROWSER_ENGINES: tuple[str, ...] = ("bing", "baidu", "google")
_BROWSER_PERMISSIONS: tuple[str, ...] = ("ask", "read_only", "allow")
_BROWSER_MAX_FIELD_CHARS = 4000

_TOOLS_FIELDS_META: list[dict[str, Any]] = [
    {
        "key": "default_profile",
        "kind": "select",
        "label_key": "cap.cfg.tools.defaultProfile",
        "hint_key": "cap.cfg.tools.defaultProfileHint",
        "options": [{"value": p, "label_key": f"cap.inv.profile.{p}.name"} for p in _PROFILE_OPTIONS],
    },
    {
        "key": "default_timeout",
        "kind": "number",
        "label_key": "cap.cfg.tools.defaultTimeout",
        "hint_key": "cap.cfg.tools.defaultTimeoutHint",
        "min": 1,
        "max": 3600,
        "step": 1,
    },
    {
        "key": "code_execute_timeout",
        "kind": "number",
        "label_key": "cap.cfg.tools.codeExecuteTimeout",
        "hint_key": "cap.cfg.tools.codeExecuteTimeoutHint",
        "min": 1,
        "max": 3600,
        "step": 1,
    },
    {
        "key": "max_profile_schema_tokens",
        "kind": "number",
        "label_key": "cap.cfg.tools.maxSchemaTokens",
        "hint_key": "cap.cfg.tools.maxSchemaTokensHint",
        "min": 1000,
        "max": 200000,
        "step": 1000,
    },
]

_BROWSER_FIELDS_META: list[dict[str, Any]] = [
    {
        "key": "homepage",
        "kind": "text",
        "label_key": "cap.cfg.browser.homepage",
        "hint_key": "cap.cfg.browser.homepageHint",
        "placeholder": "https://example.com",
    },
    {
        "key": "searchEngine",
        "kind": "select",
        "label_key": "cap.cfg.browser.searchEngine",
        "hint_key": "cap.cfg.browser.searchEngineHint",
        "options": [{"value": v, "label_key": f"cap.cfg.opt.engine.{v}"} for v in _BROWSER_ENGINES],
    },
    {
        "key": "permission",
        "kind": "select",
        "label_key": "cap.cfg.browser.permission",
        "hint_key": "cap.cfg.browser.permissionHint",
        "options": [{"value": v, "label_key": f"cap.cfg.opt.perm.{v}"} for v in _BROWSER_PERMISSIONS],
    },
    {
        "key": "allowDomains",
        "kind": "textarea",
        "label_key": "cap.cfg.browser.allowDomains",
        "hint_key": "cap.cfg.browser.allowDomainsHint",
        "placeholder": "example.com\ndocs.example.com",
    },
    {
        "key": "blockDomains",
        "kind": "textarea",
        "label_key": "cap.cfg.browser.blockDomains",
        "hint_key": "cap.cfg.browser.blockDomainsHint",
        "placeholder": "ads.example.com",
    },
]


class CapabilityError(ValueError):
    """Base error for capability config writes."""


class CapabilityValidationError(CapabilityError):
    """Invalid namespace / field / value (HTTP 400)."""


class CapabilityConflictError(CapabilityError):
    """Revision mismatch: the config changed elsewhere (HTTP 409)."""


# ---------------------------------------------------------------------------
# Persistence helpers
# ---------------------------------------------------------------------------


def persist_config(cfg: AgentConfig) -> Path:
    """Write the runtime config to config.json without the API key."""
    data = cfg.model_dump(mode="json")
    if isinstance(data.get("llm"), dict):
        data["llm"]["api_key"] = None
    path = get_config_dir() / "config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)
    os.chmod(path, 0o600)
    return path


def _path_writable(path: Path) -> bool:
    """True when the nearest existing ancestor of ``path`` accepts writes."""
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    return os.access(probe, os.W_OK)


def _config_dir_writable() -> bool:
    return _path_writable(get_config_dir() / "config.json")


def _browser_policy_writable() -> bool:
    return _path_writable(browser_policy_path())


# ---------------------------------------------------------------------------
# Namespace snapshots
# ---------------------------------------------------------------------------


def _tools_values(cfg: AgentConfig) -> dict[str, Any]:
    data = cfg.tools.model_dump()
    timeout = data.get("default_timeout")
    code_timeout = data.get("code_execute_timeout")
    budget = data.get("max_profile_schema_tokens")
    return {
        "default_profile": str(data.get("default_profile") or "core"),
        "default_timeout": float(60.0 if timeout is None else timeout),
        "code_execute_timeout": float(30.0 if code_timeout is None else code_timeout),
        "max_profile_schema_tokens": int(12000 if budget is None else budget),
    }


def _tools_defaults() -> dict[str, Any]:
    default = ToolConfig()
    return {
        "default_profile": str(default.default_profile),
        "default_timeout": float(default.default_timeout),
        "code_execute_timeout": float(default.code_execute_timeout),
        "max_profile_schema_tokens": int(default.max_profile_schema_tokens),
    }


def _browser_snapshot() -> tuple[dict[str, str], bool]:
    raw = get_browser_policy(include_meta=True)
    configured = bool(raw.get("configured"))
    values = {key: str(raw.get(key, BROWSER_DEFAULT_POLICY[key]) or "") for key in _BROWSER_FIELDS}
    return values, configured


def _revision(cfg: AgentConfig) -> str:
    browser, _ = _browser_snapshot()
    blob = json.dumps(
        {"tools": _tools_values(cfg), "browser": browser},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha1(blob.encode("utf-8"), usedforsecurity=False).hexdigest()[:16]


def get_capabilities_config(cfg: AgentConfig) -> dict[str, Any]:
    """Snapshot used by the 能力配置 view (values + defaults + field schema)."""
    tools_values = _tools_values(cfg)
    tools_defaults = _tools_defaults()
    browser_values, browser_configured = _browser_snapshot()
    browser_defaults = {key: str(BROWSER_DEFAULT_POLICY[key]) for key in _BROWSER_FIELDS}
    return {
        "revision": _revision(cfg),
        "writable": _config_dir_writable(),
        "namespaces": [
            {
                "id": "tools",
                "title_key": "cap.cfg.ns.tools.title",
                "desc_key": "cap.cfg.ns.tools.desc",
                "writable": _config_dir_writable(),
                "values": tools_values,
                "defaults": tools_defaults,
                "overridden": {key: tools_values[key] != tools_defaults[key] for key in _TOOLS_FIELDS},
                "fields": _TOOLS_FIELDS_META,
            },
            {
                "id": "browser",
                "title_key": "cap.cfg.ns.browser.title",
                "desc_key": "cap.cfg.ns.browser.desc",
                "writable": _browser_policy_writable(),
                "configured": browser_configured,
                "values": browser_values,
                "defaults": browser_defaults,
                "overridden": {key: browser_values[key] != browser_defaults[key] for key in _BROWSER_FIELDS},
                "fields": _BROWSER_FIELDS_META,
            },
        ],
    }


# ---------------------------------------------------------------------------
# Config writes
# ---------------------------------------------------------------------------


def _coerce_number(key: str, raw: Any) -> float:
    if isinstance(raw, bool):
        raise CapabilityValidationError(f"{key} must be a number")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise CapabilityValidationError(f"{key} must be a number") from None
    if value != value or value in (float("inf"), float("-inf")):
        raise CapabilityValidationError(f"{key} must be a finite number")
    return value


def _apply_tools_patch(cfg: AgentConfig, patch: dict[str, Any]) -> None:
    unknown = sorted(key for key in patch if key not in _TOOLS_FIELDS)
    if unknown:
        raise CapabilityValidationError(f"unknown tools field: {', '.join(unknown)}")
    updates: dict[str, Any] = {}
    for key, raw in patch.items():
        if key == "default_profile":
            value = str(raw or "").strip()
            if value not in _PROFILE_OPTIONS:
                raise CapabilityValidationError(
                    f"default_profile must be one of: {', '.join(_PROFILE_OPTIONS)}"
                )
            updates[key] = value
            continue
        number = _coerce_number(key, raw)
        low, high = _TOOLS_LIMITS[key]
        if not low <= number <= high:
            raise CapabilityValidationError(
                f"{key} must be between {int(low)} and {int(high)}"
            )
        updates[key] = int(number) if key == "max_profile_schema_tokens" else number

    merged = cfg.tools.model_dump()
    merged.update(updates)
    try:
        new_tools = ToolConfig(**merged)
    except Exception as exc:  # pydantic ValidationError
        raise CapabilityValidationError(f"invalid tool config: {exc}") from exc
    previous = cfg.tools
    cfg.tools = new_tools
    try:
        persist_config(cfg)
    except Exception:
        cfg.tools = previous
        raise


def _apply_browser_patch(patch: dict[str, Any]) -> None:
    unknown = sorted(key for key in patch if key not in _BROWSER_FIELDS)
    if unknown:
        raise CapabilityValidationError(f"unknown browser field: {', '.join(unknown)}")
    merged = dict(get_browser_policy())
    for key, raw in patch.items():
        if not isinstance(raw, str):
            raise CapabilityValidationError(f"{key} must be a string")
        value = raw.strip()
        if key == "searchEngine" and value not in _BROWSER_ENGINES:
            raise CapabilityValidationError(
                f"searchEngine must be one of: {', '.join(_BROWSER_ENGINES)}"
            )
        if key == "permission" and value not in _BROWSER_PERMISSIONS:
            raise CapabilityValidationError(
                f"permission must be one of: {', '.join(_BROWSER_PERMISSIONS)}"
            )
        if len(value) > _BROWSER_MAX_FIELD_CHARS:
            raise CapabilityValidationError(f"{key} exceeds {_BROWSER_MAX_FIELD_CHARS} characters")
        merged[key] = value
    save_browser_policy(merged)


def save_capabilities_config(
    cfg: AgentConfig,
    namespace: str,
    patch: Any,
    revision: str = "",
) -> dict[str, Any]:
    """Apply a draft patch to one namespace and persist it.

    ``revision`` guards against stale writes: when the stored revision no longer
    matches, nothing is written and ``CapabilityConflictError`` is raised so the
    UI can ask the user to discard the draft and retry.
    """
    ns = str(namespace or "").strip()
    if ns not in ("tools", "browser"):
        raise CapabilityValidationError(f"unknown capability namespace: {ns or '(empty)'}")
    if not isinstance(patch, dict) or not patch:
        raise CapabilityValidationError("patch must be a non-empty object")
    if revision and str(revision) != _revision(cfg):
        raise CapabilityConflictError("设置已在其他位置更新。请放弃修改后重试。")
    if ns == "tools":
        _apply_tools_patch(cfg, patch)
    else:
        _apply_browser_patch(patch)
    return get_capabilities_config(cfg)


# ---------------------------------------------------------------------------
# Inventory (能力列表)
# ---------------------------------------------------------------------------


def _profile_items(cfg: AgentConfig) -> list[dict[str, Any]]:
    from entelechy.tools import register_builtin_tools
    from entelechy.tools.profiles import TOOL_PROFILES, filter_by_profile
    from entelechy.tools.registry import ToolRegistry

    registry = ToolRegistry(cfg.tools)
    register_builtin_tools(registry)
    specs = registry.list_tools()
    default = str(cfg.tools.default_profile or "core")
    items: list[dict[str, Any]] = []
    for name in _PROFILE_ORDER:
        profile = TOOL_PROFILES.get(name)
        if profile is None and name != "all":
            continue
        tools = [getattr(spec, "name", "") for spec in filter_by_profile(specs, name)]
        description = profile.description if profile is not None else "All registered tools (no filtering)"
        if name == "core" or name == default:
            status, enabled, conditional, condition_kind, runtime = "enabled", True, False, None, "active"
        elif default == "core" and name in _INTENT_PROFILES:
            status, enabled, conditional, condition_kind, runtime = "conditional", False, True, "intent", "unobserved"
        else:
            status, enabled, conditional, condition_kind, runtime = "disabled", False, False, "optIn", "unobserved"
        items.append(
            {
                "id": f"profile:{name}",
                "kind": "profile",
                "group": "task",
                "name": f"entelechy.tools.profile.{name}",
                "short": name,
                "status": status,
                "enabled": enabled,
                "conditional": conditional,
                "failed": False,
                "source": "builtin",
                "description": description,
                "condition_kind": condition_kind,
                "config_state": status,
                "runtime": runtime,
                "counts": {"tools": len(tools)},
                "tools": [{"name": tool} for tool in tools if tool],
                "meta": {"default": name == default},
            }
        )
    return items


def _browser_items() -> list[dict[str, Any]]:
    from entelechy.browser.automation import get_engine
    from entelechy.tools.native_browser import native_status

    status = get_engine().status()
    native = native_status()
    relay_connected = bool(native.get("frontend_connected"))
    engine_ready = bool(status.available and status.browser_installed)
    enabled = relay_connected or engine_ready
    return [
        {
            "id": "browser:relay",
            "kind": "browser",
            "group": "global",
            "name": "entelechy.browser.relay",
            "short": "browser-relay",
            "status": "enabled" if enabled else "disabled",
            "enabled": enabled,
            "conditional": False,
            "failed": False,
            "source": "local",
            "description": status.message,
            "condition_kind": None if enabled else "offline",
            "config_state": "enabled" if enabled else "disabled",
            "runtime": "active" if enabled else "unobserved",
            "counts": None,
            "tools": None,
            "meta": {
                "relay_connected": relay_connected,
                "relay_pending": int(native.get("pending") or 0),
                "available": bool(status.available),
                "browser_installed": bool(status.browser_installed),
                "running": bool(status.running),
                "message": status.message,
            },
        }
    ]


def _computer_items() -> list[dict[str, Any]]:
    from entelechy.tools.computer_use import computer_use_status

    status = computer_use_status()
    supported = bool(status.get("supported"))
    screen = bool(status.get("screen_recording"))
    accessibility = bool(status.get("accessibility"))
    if not supported:
        item_status, enabled, runtime, condition_kind = "disabled", False, "unobserved", "unsupported"
    elif screen and accessibility:
        item_status, enabled, runtime, condition_kind = "enabled", True, "active", None
    else:
        item_status, enabled, runtime, condition_kind = "conditional", False, "pending", "permissions"
    return [
        {
            "id": "computer:use",
            "kind": "computer",
            "group": "global",
            "name": "entelechy.computer.use",
            "short": "computer-use",
            "status": item_status,
            "enabled": enabled,
            "conditional": item_status == "conditional",
            "failed": False,
            "source": "local",
            "description": str(status.get("note") or ""),
            "condition_kind": condition_kind,
            "config_state": item_status,
            "runtime": runtime,
            "counts": None,
            "tools": None,
            "meta": {
                "platform": str(status.get("platform") or ""),
                "supported": supported,
                "screen_recording": screen,
                "accessibility": accessibility,
                "ax_trusted": bool(status.get("ax_trusted")),
                "screen": status.get("screen"),
                "frontmost_app": status.get("frontmost_app"),
                "hint": str(status.get("hint") or ""),
            },
        }
    ]


async def _mcp_items() -> list[dict[str, Any]]:
    from entelechy.tools.mcp_runtime import get_runtime

    servers = await get_runtime().list_servers()
    items: list[dict[str, Any]] = []
    for server in servers:
        name = str(server.get("name") or "")
        if not name:
            continue
        connected = bool(server.get("connected"))
        tools = [
            {
                "name": str(tool.get("name") or ""),
                "prefixed": str(tool.get("prefixed") or ""),
                "description": str(tool.get("description") or ""),
            }
            for tool in (server.get("tools") or [])
            if isinstance(tool, dict)
        ]
        items.append(
            {
                "id": f"mcp:{name}",
                "kind": "mcp",
                "group": "global",
                "name": f"entelechy.mcp.{name}",
                "short": name,
                "status": "enabled" if connected else "failed",
                "enabled": connected,
                "conditional": False,
                "failed": not connected,
                "source": "mcp",
                "description": str(server.get("url") or server.get("transport") or ""),
                "condition_kind": None if connected else "unreachable",
                "config_state": "enabled" if connected else "disabled",
                "runtime": "active" if connected else "failed",
                "counts": {"tools": int(server.get("tool_count") or 0)},
                "tools": tools,
                "meta": {
                    "transport": str(server.get("transport") or ""),
                    "url": str(server.get("url") or ""),
                    "configured": bool(server.get("configured")),
                },
            }
        )
    return items


def _gateway_items() -> list[dict[str, Any]]:
    from entelechy.gateway.manager import get_gateway

    channels = get_gateway().status().get("channels") or {}
    items: list[dict[str, Any]] = []
    for cid, channel in channels.items():
        if not isinstance(channel, dict):
            continue
        bound = bool(channel.get("bound"))
        enabled = bool(channel.get("enabled"))
        active = bound and enabled
        items.append(
            {
                "id": f"gateway:{cid}",
                "kind": "gateway",
                "group": "global",
                "name": f"entelechy.gateway.{cid}",
                "short": str(cid),
                "status": "enabled" if active else "disabled",
                "enabled": active,
                "conditional": False,
                "failed": False,
                "source": "gateway",
                "description": str(channel.get("desc") or ""),
                "condition_kind": None if bound else "unbound",
                "config_state": "enabled" if active else "disabled",
                "runtime": "active" if active else "unobserved",
                "counts": None,
                "tools": None,
                "meta": {
                    "label": str(channel.get("label") or cid),
                    "group": str(channel.get("group") or ""),
                    "bound": bound,
                    "enabled": enabled,
                    "tested_ok": bool(channel.get("tested_ok")),
                },
            }
        )
    return items


def _skill_items(marketplace: Any = None) -> list[dict[str, Any]]:
    from entelechy.skills.marketplace import get_marketplace

    mp = marketplace or get_marketplace()
    items: list[dict[str, Any]] = []
    for skill in mp.list_local():
        source = str(getattr(skill, "source", "builtin") or "builtin")
        installed = bool(getattr(skill, "installed", False))
        enabled = installed or source != "installed"
        triggers = list(getattr(skill, "triggers", None) or [])
        items.append(
            {
                "id": f"skill:{skill.name}",
                "kind": "skill",
                "group": "global",
                "name": f"entelechy.skill.{skill.name}",
                "short": str(skill.name),
                "status": "enabled" if enabled else "disabled",
                "enabled": enabled,
                "conditional": False,
                "failed": False,
                "source": source,
                "description": str(getattr(skill, "description", "") or ""),
                "condition_kind": None if enabled else "notInstalled",
                "config_state": "enabled" if enabled else "disabled",
                "runtime": "active" if enabled else "unobserved",
                "counts": {"triggers": len(triggers)},
                "tools": None,
                "meta": {
                    "version": str(getattr(skill, "version", "") or ""),
                    "author": str(getattr(skill, "author", "") or ""),
                    "category": str(getattr(skill, "category", "") or ""),
                    "path": str(getattr(skill, "path", "") or ""),
                    "triggers": triggers,
                    "has_scripts": bool(getattr(skill, "has_scripts", False)),
                    "installed": installed,
                    "remote_slug": str(getattr(skill, "remote_slug", "") or ""),
                },
            }
        )
    return items


async def build_inventory(cfg: AgentConfig, marketplace: Any = None) -> dict[str, Any]:
    """Aggregate live capability state into task/global groups.

    Every source is isolated: one broken integration records an entry in the
    group's ``errors`` list instead of failing the whole listing.
    """
    task_group: dict[str, Any] = {
        "id": "task",
        "title_key": "cap.inv.group.task",
        "subtitle_key": "cap.inv.group.taskSub",
        "items": [],
        "errors": [],
    }
    try:
        task_group["items"] = _profile_items(cfg)
    except Exception as exc:  # noqa: BLE001
        task_group["errors"].append(f"profiles: {type(exc).__name__}: {exc}")

    global_group: dict[str, Any] = {
        "id": "global",
        "title_key": "cap.inv.group.global",
        "subtitle_key": "cap.inv.group.globalSub",
        "items": [],
        "errors": [],
    }
    sources: list[tuple[str, Any]] = [
        ("browser", _browser_items),
        ("computer", _computer_items),
        ("mcp", _mcp_items),
        ("gateway", _gateway_items),
        ("skills", lambda: _skill_items(marketplace)),
    ]
    for label, builder in sources:
        try:
            produced = builder()
            if hasattr(produced, "__await__"):
                produced = await produced
            global_group["items"].extend(produced or [])
        except Exception as exc:  # noqa: BLE001
            global_group["errors"].append(f"{label}: {type(exc).__name__}: {exc}")

    groups = [task_group, global_group]
    items = [item for group in groups for item in group["items"]]
    return {
        "ok": True,
        "generated_at": time.time(),
        "default_profile": str(cfg.tools.default_profile or "core"),
        "counts": {
            "total": len(items),
            "enabled": sum(1 for item in items if item["status"] == "enabled"),
            "failed": sum(1 for item in items if item["status"] == "failed"),
        },
        "groups": groups,
    }


# ---- 能力市场（技能生态） ---------------------------------------------------

_MARKET_TIMEOUT = 8.0


def _skillhub_module():
    from entelechy.market import skillhub as skillhub_mod

    return skillhub_mod


def _market_key() -> str:
    try:
        data = _skillhub_module().load_skillhub_config() or {}
    except Exception:  # noqa: BLE001
        return ""
    return str(data.get("api_key") or "").strip()


def market_key_state() -> dict[str, Any]:
    """Whether a SkillHub API key is bound, plus a masked hint for display."""
    key = _market_key()
    hint = ""
    if key:
        hint = f"{key[:4]}...{key[-4:]}" if len(key) > 10 else "****"
    return {"configured": bool(key), "key_hint": hint}


def save_market_key(api_key: str) -> dict[str, Any]:
    """Persist (or clear) the SkillHub API key in the local skillhub config file."""
    mod = _skillhub_module()
    data = dict(mod.load_skillhub_config() or {})
    key = (api_key or "").strip()
    if key:
        data["api_key"] = key
    else:
        data.pop("api_key", None)
    mod.save_skillhub_config(data)
    try:
        os.chmod(mod.SKILLHUB_CONFIG_PATH, 0o600)
    except OSError:
        pass
    return {"ok": True, "configured": bool(key)}


async def verify_market_key(api_key: str) -> tuple[bool, str]:
    """Check a SkillHub key against the catalog endpoint (1 item probe)."""
    from entelechy.market.skillhub_client import SkillHubClient

    try:
        client = SkillHubClient(api_key=api_key, timeout=_MARKET_TIMEOUT)
        await asyncio.wait_for(client.catalog(limit=1), timeout=_MARKET_TIMEOUT + 2)
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"
    return True, ""


def _local_skill_dict(item: Any) -> dict[str, Any]:
    if hasattr(item, "to_dict"):
        return dict(item.to_dict())
    return {
        "name": getattr(item, "name", ""),
        "version": getattr(item, "version", ""),
        "description": getattr(item, "description", ""),
        "author": getattr(item, "author", ""),
        "category": getattr(item, "category", ""),
        "triggers": list(getattr(item, "triggers", []) or []),
        "source": getattr(item, "source", ""),
        "path": getattr(item, "path", ""),
        "has_scripts": bool(getattr(item, "has_scripts", False)),
        "installed": bool(getattr(item, "installed", False)),
        "remote_slug": getattr(item, "remote_slug", ""),
    }


def _remote_skill_dict(info: Any) -> dict[str, Any]:
    from entelechy.market.skillhub_client import SKILLHUB_CATEGORY_NAMES

    category = str(info.category or "")
    return {
        "name": getattr(info, "title", "") or info.name or info.slug,
        "slug": info.slug or info.name,
        "namespace": info.namespace or "",
        "canonical": info.canonical or "",
        "version": info.version or "",
        "description": info.description or "",
        "category": category,
        "category_label": SKILLHUB_CATEGORY_NAMES.get(category, category),
        "author": info.author or "",
        "publisher": info.publisher or "",
        "verified": bool(info.verified),
        "source": info.source or "",
        "icon_url": info.icon_url or "",
        "homepage": info.homepage or info.url or "",
        "url": info.url or "",
        "stars": int(info.stars or 0),
        "downloads": int(info.downloads or 0),
        "installs": int(info.installs or 0),
        "tags": list(info.tags or []),
        "updated_at": int(info.updated_at or 0),
    }


def market_categories() -> list[dict[str, str]]:
    from entelechy.market.skillhub_client import SKILLHUB_CATEGORIES

    return [{"key": key, "label": zh, "label_en": en} for key, zh, en in SKILLHUB_CATEGORIES]


async def search_market(
    query: str = "",
    limit: int = 24,
    marketplace: Any = None,
) -> dict[str, Any]:
    """Local skill catalog + public SkillHub ecosystem (no API key required)."""
    limit = max(1, min(int(limit or 24), 300))
    query = (query or "").strip()
    errors: list[str] = []

    local: list[dict[str, Any]] = []
    try:
        from entelechy.skills.marketplace import get_marketplace

        market = marketplace or get_marketplace()
        local = [_local_skill_dict(item) for item in market.list_local()]
    except Exception as exc:  # noqa: BLE001
        errors.append(f"local: {type(exc).__name__}: {exc}")

    state = market_key_state()
    remote: list[dict[str, Any]] = []
    total = 0
    source = "skillhub"
    note = ""
    try:
        from entelechy.market.skillhub_client import SkillHubClient

        client = SkillHubClient(api_key=None, timeout=_MARKET_TIMEOUT)
        result = await asyncio.wait_for(
            client.search_public(query=query, limit=limit), timeout=_MARKET_TIMEOUT + 4
        )
        remote = [_remote_skill_dict(info) for info in result.skills]
        total = int(getattr(result, "total", 0) or len(remote))
        source = str(getattr(result, "source", "") or "skillhub")
    except Exception as exc:  # noqa: BLE001
        note = f"{type(exc).__name__}: {exc}"
        errors.append(f"skillhub: {note}")
        source = "unavailable"

    installed_names = {str(item.get("name") or "") for item in local}
    installed_slugs = {str(item.get("remote_slug") or "") for item in local}
    for entry in remote:
        entry["installed"] = (
            entry["slug"] in installed_slugs
            or entry["name"] in installed_names
            or entry.get("canonical", "") in installed_slugs
        )

    return {
        "ok": True,
        "configured": state["configured"],
        "key_hint": state["key_hint"],
        "query": query,
        "local": local,
        "remote": remote,
        "total": total,
        "source": source,
        "categories": market_categories(),
        "note": note,
        "errors": errors,
    }
