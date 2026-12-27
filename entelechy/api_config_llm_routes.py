"""Config, LLM provider/proxy and daemon/queue status routes.

Extracted from api_server.create_app; registered at the same position in the
route table so FastAPI path-matching order is preserved.
"""
from __future__ import annotations

from fastapi import FastAPI

from entelechy.config import AgentConfig

from entelechy.api_server import (
    ConfigResponse,
)

def register_config_llm_routes(app: FastAPI, *, ENTELECHY_VERSION, JSONResponse, PROVIDER_PRESETS, _api_state, asyncio, daemon_status, datetime, get_config_dir, httpx, install_daemon, logger, os, platform, uninstall_daemon, uuid) -> None:
    @app.get("/config", response_model=ConfigResponse)
    async def get_config():
        cfg: AgentConfig = _api_state["config"]
        return ConfigResponse(
            llm={
                "provider": cfg.llm.provider,
                "model": cfg.llm.model,
                "base_url": cfg.llm.base_url,
                "temperature": cfg.llm.temperature,
                "max_tokens": cfg.llm.max_tokens,
            },
            memory={
                "db_path": cfg.memory.db_path,
                "working_window": cfg.memory.working_window,
                "recall_top_k": cfg.memory.recall_top_k,
            },
            evolution={
                "skill_dir": cfg.evolution.skill_dir,
                "complexity_threshold": cfg.evolution.complexity_threshold,
            },
            tools={
                "default_timeout": cfg.tools.default_timeout,
                "code_execute_timeout": cfg.tools.code_execute_timeout,
            },
        )

    @app.get("/config/models")
    async def list_models():
        """Return available providers and their models for the client dropdown."""
        from entelechy import secrets_store

        out = []
        for provider, preset in PROVIDER_PRESETS.items():
            out.append(
                {
                    "provider": provider,
                    "label": preset.get("name") or preset.get("label") or provider,
                    "emoji": preset.get("emoji", ""),
                    "models": preset.get("models", []),
                    "default_model": preset.get("default_model"),
                    "base_url": preset.get("base_url"),
                    "env_key": preset.get("env_key"),
                    "has_key": bool(
                        secrets_store.get_secret(provider)
                        or (preset.get("env_key") and os.getenv(preset["env_key"]))
                    ),
                }
            )
        return {"providers": out}

    @app.get("/cost/estimate")
    async def cost_estimate_endpoint(task: str = "", task_type: str = ""):
        """C12: deterministic token/cost estimate for a task before running it."""
        from entelechy.core.cost_estimate import estimate_run

        cfg: AgentConfig = _api_state["config"]
        llm = cfg.llm
        return estimate_run(
            task,
            task_type=task_type or None,
            max_iterations=cfg.max_react_iterations,
            max_tool_calls=cfg.max_tool_calls,
            cost_per_1k_input=float(getattr(llm, "cost_per_1k_input", 0.0) or 0.0),
            cost_per_1k_output=float(getattr(llm, "cost_per_1k_output", 0.0) or 0.0),
        )

    @app.get("/config/router")
    async def router_status():
        """Return multi-model routing status (enabled, profiles, task routing).

        Usage data is per-session (lives on the agent), so this endpoint only
        reports configuration-level state; per-model cost/health is available
        through the agent trace logs.
        """
        cfg: AgentConfig = _api_state["config"]
        routing = cfg.routing
        return {
            "enabled": routing.enabled,
            "profiles": [
                {
                    "name": p.name,
                    "provider": p.provider,
                    "model": p.model,
                    "priority": p.priority,
                    "task_types": p.task_types,
                    "reasoning_model": p.reasoning_model,
                    "supports_vision": p.supports_vision,
                }
                for p in routing.profiles
            ],
            "routing": routing.routing,
            "prefer_cheap_for": routing.prefer_cheap_for,
            "primary": {
                "provider": cfg.llm.provider,
                "model": cfg.llm.model,
            },
        }

    def _persist_config(cfg: AgentConfig) -> None:
        """Write the runtime config back to disk, never including the API key.

        Keys live in the OS keychain (see ``entelechy.secrets_store``); writing
        them into a JSON file would undo that protection and would also make
        the file useless to sync or inspect.
        """
        from entelechy.capabilities import persist_config

        persist_config(cfg)

    async def _reset_agent_pool() -> None:
        """Drop cached agents so the next request picks up the new credentials."""
        async with _api_state["agents_lock"]:
            pool = _api_state.get("agents", {})
            for agent in list(pool.values()):
                try:
                    await agent.close()
                except Exception:  # pragma: no cover - defensive
                    pass
            pool.clear()

    def _key_source(cfg: AgentConfig) -> str:
        """Where the currently-effective key came from, for the settings UI."""
        from entelechy import secrets_store

        preset = PROVIDER_PRESETS.get(cfg.llm.provider, {})
        env_key = preset.get("env_key")
        if env_key and os.getenv(env_key):
            return "env"
        if os.getenv("ENTELECHY_API_KEY"):
            return "env"
        if secrets_store.get_secret(cfg.llm.provider):
            return "keychain"
        return "none"

    # ---- 托管试用（无需用户自备 API Key） -------------------------------
    #
    # 客户端只保存代理签发的短期设备令牌；上游 Key、配额与限流都在代理侧。
    # 这样"安装即用"不再依赖用户先去某个平台注册并充值。

    def _device_id() -> str:
        """稳定的本机匿名标识，用于配额归属；不含任何硬件指纹。"""
        path = get_config_dir() / "device_id"
        try:
            value = path.read_text(encoding="utf-8").strip()
            if value:
                return value
        except OSError:
            pass

        value = uuid.uuid4().hex
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(value + "\n", encoding="utf-8")
            os.chmod(path, 0o600)
        except OSError as exc:
            logger.warning("could not persist device_id: %s", exc)
        return value

    def _proxy_base_url() -> str:
        return (
            os.getenv("ENTELECHY_PROXY_URL")
            or PROVIDER_PRESETS["entelechy"]["base_url"]
        ).rstrip("/")

    @app.post("/llm/proxy/activate")
    async def activate_proxy():
        """登记设备 → 领取试用额度 → 切到托管 Provider。"""
        from entelechy import secrets_store

        base = _proxy_base_url()
        if not base:
            return JSONResponse(
                status_code=503,
                content={
                    "ok": False,
                    "active": False,
                    "error": "托管服务未配置，请使用自带 API Key，或部署 entelechy.proxy 并设置 ENTELECHY_PROXY_URL",
                    "code": "proxy_not_configured",
                },
            )
        device = _device_id()
        payload = {
            "device_id": device,
            "app_version": ENTELECHY_VERSION,
            "platform": f"{platform.system()}-{platform.machine()}",
        }

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.post(f"{base}/devices/register", json=payload)
        except httpx.HTTPError as exc:
            logger.warning("proxy activation failed: %s", exc)
            return JSONResponse(
                status_code=503,
                content={
                    "ok": False,
                    "active": False,
                    "error": "托管服务暂不可用，请改用自带 Key",
                    "code": "proxy_unavailable",
                },
            )

        try:
            data = response.json()
        except ValueError:
            data = {}

        if response.status_code >= 400 or not data.get("token"):
            message = "托管服务暂不可用，请改用自带 Key"
            error = data.get("error") if isinstance(data, dict) else None
            if isinstance(error, dict) and error.get("message"):
                message = str(error["message"])
            return JSONResponse(
                status_code=response.status_code if response.status_code >= 400 else 502,
                content={
                    "ok": False,
                    "active": False,
                    "error": message,
                    "code": (error or {}).get("code", "proxy_error") if isinstance(error, dict) else "proxy_error",
                    "quota": data.get("quota"),
                },
            )

        token = str(data["token"])
        cfg: AgentConfig = _api_state["config"]
        cfg.llm.provider = "entelechy"
        cfg.llm.model = "entelechy-auto"
        cfg.llm.base_url = base
        secrets_store.set_secret("entelechy", token)
        cfg.llm.api_key = token

        try:
            _persist_config(cfg)
            persisted = True
        except OSError as exc:
            logger.warning("could not persist config.json: %s", exc)
            persisted = False

        await _reset_agent_pool()

        return {
            "ok": True,
            "active": True,
            "provider": cfg.llm.provider,
            "model": cfg.llm.model,
            "base_url": cfg.llm.base_url,
            "expires_at": data.get("expires_at"),
            "quota": data.get("quota"),
            "persisted": persisted,
        }

    @app.get("/llm/proxy/quota")
    async def proxy_quota():
        """查询托管试用剩余额度；未启用时返回 active=false。"""
        from entelechy import secrets_store

        cfg: AgentConfig = _api_state["config"]
        if not _proxy_base_url():
            return {"active": False, "quota": None, "error": "托管服务未配置"}
        token = (
            cfg.llm.api_key
            if cfg.llm.provider == "entelechy"
            else secrets_store.get_secret("entelechy")
        )
        if not token:
            return {"active": False, "quota": None}

        base = _proxy_base_url()
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(
                    f"{base}/quota",
                    headers={"Authorization": f"Bearer {token}"},
                )
        except httpx.HTTPError:
            return {
                "active": cfg.llm.provider == "entelechy",
                "quota": None,
                "error": "托管服务暂不可用",
            }

        if response.status_code == 401:
            return {
                "active": False,
                "quota": None,
                "error": "设备令牌已失效，请重新启用试用",
            }
        if response.status_code >= 400:
            return {
                "active": cfg.llm.provider == "entelechy",
                "quota": None,
                "error": f"查询额度失败（HTTP {response.status_code}）",
            }

        try:
            data = response.json()
        except ValueError:
            return {"active": True, "quota": None, "error": "额度响应无法解析"}

        return {
            "active": cfg.llm.provider == "entelechy",
            "quota": data.get("quota"),
        }

    @app.post("/llm/proxy/deactivate")
    async def deactivate_proxy():
        """停用托管试用，回到 OpenAI Provider 让用户自填 Key。"""
        from entelechy import secrets_store

        cfg: AgentConfig = _api_state["config"]
        removed = secrets_store.delete_secret("entelechy")

        if cfg.llm.provider == "entelechy":
            preset = PROVIDER_PRESETS["openai"]
            cfg.llm.provider = "openai"
            cfg.llm.model = preset["default_model"]
            cfg.llm.base_url = preset["base_url"]
            cfg.llm.api_key = None
            try:
                _persist_config(cfg)
            except OSError as exc:
                logger.warning("could not persist config.json: %s", exc)
            await _reset_agent_pool()

        return {"ok": True, "active": False, "removed": removed}

    @app.get("/config/llm")
    async def get_llm_config():
        """Current LLM settings. The key itself is never returned — only a mask."""
        from entelechy import secrets_store

        cfg: AgentConfig = _api_state["config"]
        return {
            "provider": cfg.llm.provider,
            "model": cfg.llm.model,
            "base_url": cfg.llm.base_url,
            "temperature": cfg.llm.temperature,
            "max_tokens": cfg.llm.max_tokens,
            "timeout": cfg.llm.timeout,
            "has_api_key": bool(cfg.llm.api_key),
            "masked_key": secrets_store.mask(cfg.llm.api_key),
            "key_source": _key_source(cfg),
            "keychain_backend": secrets_store.backend_name(),
        }

    @app.post("/config/llm")
    async def set_llm(payload: dict):
        """Update provider/model/params and (optionally) store an API key.

        The key goes to the OS keychain, everything else to ``config.json``.
        Cached agents are dropped so the change takes effect immediately.
        """
        from entelechy import secrets_store

        cfg: AgentConfig = _api_state["config"]
        provider = payload.get("provider") or cfg.llm.provider
        preset = PROVIDER_PRESETS.get(provider, {})

        switching_provider = provider != cfg.llm.provider
        cfg.llm.provider = provider

        if model := payload.get("model"):
            cfg.llm.model = model
        elif switching_provider and preset.get("default_model"):
            cfg.llm.model = preset["default_model"]

        # base_url: explicit value wins, otherwise re-derive from the preset
        # whenever the provider actually changed.
        if "base_url" in payload and payload["base_url"]:
            cfg.llm.base_url = payload["base_url"]
        elif switching_provider and preset.get("base_url"):
            cfg.llm.base_url = preset["base_url"]

        for field in ("temperature", "max_tokens", "timeout"):
            if payload.get(field) is not None:
                try:
                    setattr(cfg.llm, field, type(getattr(cfg.llm, field))(payload[field]))
                except (TypeError, ValueError):
                    pass

        stored_with = None
        api_key = (payload.get("api_key") or "").strip()
        if api_key:
            stored_with = secrets_store.set_secret(provider, api_key)
            cfg.llm.api_key = api_key
        else:
            # Provider switch: re-resolve the credential for the new provider.
            secrets_store.invalidate_cache(provider)
            env_key = preset.get("env_key")
            cfg.llm.api_key = (
                (env_key and os.getenv(env_key))
                or os.getenv("ENTELECHY_API_KEY")
                or secrets_store.get_secret(provider)
            )

        try:
            _persist_config(cfg)
            persisted = True
        except OSError as exc:
            logger.warning("could not persist config.json: %s", exc)
            persisted = False

        await _reset_agent_pool()

        return {
            "provider": cfg.llm.provider,
            "model": cfg.llm.model,
            "base_url": cfg.llm.base_url,
            "temperature": cfg.llm.temperature,
            "max_tokens": cfg.llm.max_tokens,
            "has_api_key": bool(cfg.llm.api_key),
            "masked_key": secrets_store.mask(cfg.llm.api_key),
            "key_source": _key_source(cfg),
            "stored_with": stored_with,
            "persisted": persisted,
        }

    @app.delete("/config/llm/key")
    async def delete_llm_key(provider: str | None = None):
        """Forget a stored API key."""
        from entelechy import secrets_store

        cfg: AgentConfig = _api_state["config"]
        target = provider or cfg.llm.provider
        removed = secrets_store.delete_secret(target)
        if target == cfg.llm.provider:
            preset = PROVIDER_PRESETS.get(target, {})
            env_key = preset.get("env_key")
            cfg.llm.api_key = (env_key and os.getenv(env_key)) or os.getenv(
                "ENTELECHY_API_KEY"
            ) or None
            await _reset_agent_pool()
        return {"removed": removed, "provider": target, "has_api_key": bool(cfg.llm.api_key)}

    @app.post("/config/llm/test")
    async def test_llm(payload: dict | None = None):
        """Send a 1-token probe to verify credentials actually work.

        Validating on save is what separates a usable settings page from one
        that silently accepts a typo and fails later inside a chat stream.
        """
        from entelechy import secrets_store
        from entelechy.models.llm_adapter import Message, create_adapter

        cfg: AgentConfig = _api_state["config"]
        payload = payload or {}

        probe = cfg.model_copy(deep=True)
        provider = payload.get("provider") or cfg.llm.provider
        preset = PROVIDER_PRESETS.get(provider, {})
        probe.llm.provider = provider
        probe.llm.model = payload.get("model") or (
            cfg.llm.model if provider == cfg.llm.provider else preset.get("default_model", cfg.llm.model)
        )
        probe.llm.base_url = payload.get("base_url") or (
            cfg.llm.base_url if provider == cfg.llm.provider else preset.get("base_url")
        )
        probe.llm.api_key = (payload.get("api_key") or "").strip() or (
            secrets_store.get_secret(provider)
            or (preset.get("env_key") and os.getenv(preset["env_key"]))
            or os.getenv("ENTELECHY_API_KEY")
        )
        probe.llm.timeout = min(float(cfg.llm.timeout or 30.0), 30.0)

        if not probe.llm.api_key and provider != "local":
            return {"ok": False, "error": "缺少 API Key", "provider": provider}

        started = datetime.now()
        adapter = None
        try:
            adapter = create_adapter(probe)
            reply = await adapter.chat(
                [Message(role="user", content="ping")],
                max_tokens=16,
                temperature=0.0,
            )
            text = getattr(reply, "content", "") or ""
            return {
                "ok": True,
                "provider": provider,
                "model": probe.llm.model,
                "latency_ms": int((datetime.now() - started).total_seconds() * 1000),
                "sample": text.strip()[:120],
            }
        except Exception as exc:
            return {
                "ok": False,
                "provider": provider,
                "model": probe.llm.model,
                "error": f"{type(exc).__name__}: {exc}"[:400],
            }
        finally:
            if adapter is not None:
                close = getattr(adapter, "close", None)
                if close:
                    try:
                        result = close()
                        if hasattr(result, "__await__"):
                            await result
                    except Exception:  # pragma: no cover - defensive
                        pass

    @app.get("/version")
    async def get_version():
        """Return the running app/API version for the client's update checker."""
        return {"app": "entelechy", "version": ENTELECHY_VERSION, "api": ENTELECHY_VERSION}

    # ---- P0-3: background daemon + durable queue ----
    @app.get("/daemon/status")
    async def get_daemon_status():
        return await asyncio.to_thread(daemon_status)

    @app.post("/daemon/install")
    async def enable_daemon():
        return await asyncio.to_thread(install_daemon)

    @app.post("/daemon/uninstall")
    async def disable_daemon():
        # Defer the launchctl bootout so this response can reach the UI first.
        return await asyncio.to_thread(uninstall_daemon, defer=True)

    @app.get("/tasks/queue/stats")
    async def task_queue_stats():
        manager = _api_state.get("background_tasks")
        if manager is None:
            return {"total": 0, "running": 0, "queued": 0, "failed": 0, "active": 0}
        return await asyncio.to_thread(manager.queue_stats)
