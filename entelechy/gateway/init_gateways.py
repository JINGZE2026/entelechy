"""Gateway initialization helper — auto-register gateways from AgentConfig.

Usage in agent startup::

    from entelechy.gateway.init_gateways import init_gateways

    # After agent.gateway_registry is created and agent is bound:
    await init_gateways(agent)
    await agent.gateway_registry.start_all()
"""
from __future__ import annotations

import logging
import os

from entelechy.config import AgentConfig

logger = logging.getLogger(__name__)


def _keychain_secret(account: str) -> str:
    """Look up a gateway secret in the OS keychain by account name.

    Used as a last fallback when the value is neither in config.json nor in
    the environment — this is what makes headless LaunchAgent/systemd daemons
    work, because launchd does not inherit the shell's exported variables.
    """
    try:
        from entelechy.secrets_store import get_secret

        value = get_secret(account)
        if value:
            logger.debug("gateway secret for '%s' resolved from keychain", account)
            return value
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("keychain lookup failed for '%s': %s", account, exc)
    return ""


async def init_gateways(agent) -> None:
    """Initialize and register all configured gateways on an agent.

    Reads gateway configuration from ``agent.config`` and registers
    each enabled platform gateway on ``agent.gateway_registry``.
    Gateways that are not configured (missing credentials) are silently
    skipped.

    After calling this, run ``await agent.gateway_registry.start_all()``
    to start webhook servers, and ``await agent.gateway_registry.listen_all()``
    to begin dispatching messages.
    """
    registry = agent.gateway_registry
    if registry is None:
        logger.warning("init_gateways: agent.gateway_registry is None — skipping")
        return

    config: AgentConfig = agent.config

    if not config.gateway_enabled:
        logger.info("Gateway system disabled in config")
        return

    # ---- Feishu / Lark ----
    feishu_app_id = config.gateway_feishu_app_id or os.getenv("FEISHU_APP_ID", "")
    feishu_app_secret = (
        config.gateway_feishu_app_secret
        or os.getenv("FEISHU_APP_SECRET", "")
        or _keychain_secret("feishu")
    )
    feishu_token = config.gateway_feishu_verification_token or os.getenv("FEISHU_VERIFICATION_TOKEN", "")
    feishu_encrypt = config.gateway_feishu_encrypt_key or os.getenv("FEISHU_ENCRYPT_KEY", "")
    # Mode can be overridden via env var (useful for quick testing)
    if "FEISHU_MODE" in os.environ:
        config.gateway_feishu_mode = os.environ["FEISHU_MODE"].lower()

    if feishu_app_id and feishu_app_secret:
        try:
            from entelechy.gateway.feishu_gateway import FeishuGateway
            gw = FeishuGateway(
                app_id=feishu_app_id,
                app_secret=feishu_app_secret,
                verification_token=feishu_token,
                encrypt_key=feishu_encrypt,
                host=config.gateway_webhook_host,
                port=config.gateway_feishu_port,
                mode=config.gateway_feishu_mode,
            )
            registry.register("feishu", gw)
            logger.info("Feishu gateway registered (app_id=%s..., mode=%s)", feishu_app_id[:6], config.gateway_feishu_mode)
        except Exception as exc:
            logger.warning("Feishu gateway registration failed: %s", exc)
    else:
        logger.debug("Feishu gateway skipped — no app_id/app_secret configured")

    # ---- WeCom (企业微信) ----
    wecom_corp_id = config.gateway_wecom_corp_id or os.getenv("WECOM_CORP_ID", "")
    wecom_agent_id = config.gateway_wecom_agent_id or os.getenv("WECOM_AGENT_ID", "")
    wecom_secret = (
        config.gateway_wecom_secret
        or os.getenv("WECOM_SECRET", "")
        or _keychain_secret("wecom")
    )
    wecom_token = config.gateway_wecom_token or os.getenv("WECOM_TOKEN", "")
    wecom_aes_key = config.gateway_wecom_encoding_aes_key or os.getenv("WECOM_ENCODING_AES_KEY", "")

    if wecom_corp_id and wecom_secret:
        try:
            from entelechy.gateway.wecom_gateway import WeComGateway
            gw = WeComGateway(
                corp_id=wecom_corp_id,
                agent_id=wecom_agent_id,
                secret=wecom_secret,
                token=wecom_token,
                encoding_aes_key=wecom_aes_key,
                host=config.gateway_webhook_host,
                port=config.gateway_wecom_port,
            )
            registry.register("wecom", gw)
            logger.info("WeCom gateway registered (corp_id=%s...)", wecom_corp_id[:6])
        except Exception as exc:
            logger.warning("WeCom gateway registration failed: %s", exc)
    else:
        logger.debug("WeCom gateway skipped — no corp_id/secret configured")

    # ---- Personal WeChat (个人微信) ----
    wechat_mode = config.gateway_wechat_bridge_mode or os.getenv("WECHAT_BRIDGE_MODE", "webhook")
    wechat_url = config.gateway_wechat_bridge_url or os.getenv("WECHAT_BRIDGE_URL", "")
    wechat_secret = config.gateway_wechat_bridge_secret or os.getenv("WECHAT_BRIDGE_SECRET", "")
    wechat_ilink_account_id = config.gateway_wechat_ilink_account_id or os.getenv("WECHAT_ILINK_ACCOUNT_ID", "")
    wechat_ilink_token = (
        config.gateway_wechat_ilink_token
        or os.getenv("WECHAT_ILINK_TOKEN", "")
        or _keychain_secret("wechat_ilink")
    )
    wechat_ilink_base_url = config.gateway_wechat_ilink_base_url or os.getenv("WECHAT_ILINK_BASE_URL", "https://ilinkai.weixin.qq.com")
    wechat_ilink_home_channel = config.gateway_wechat_ilink_home_channel or os.getenv("WECHAT_ILINK_HOME_CHANNEL", "")

    # Register WeChat gateway if any mode is configured
    wechat_should_register = (
        wechat_mode == "ilink"
        or wechat_url
        or wechat_mode == "wcferry"
    )

    if wechat_should_register:
        try:
            from entelechy.gateway.wechat_gateway import WeChatGateway
            gw = WeChatGateway(
                bridge_mode=wechat_mode,
                bridge_url=wechat_url,
                bridge_secret=wechat_secret,
                host=config.gateway_webhook_host,
                port=config.gateway_wechat_port,
                ilink_account_id=wechat_ilink_account_id,
                ilink_token=wechat_ilink_token,
                ilink_base_url=wechat_ilink_base_url,
                ilink_home_channel=wechat_ilink_home_channel,
            )
            registry.register("wechat", gw)
            logger.info("WeChat gateway registered (mode=%s)", wechat_mode)
        except Exception as exc:
            logger.warning("WeChat gateway registration failed: %s", exc)
    else:
        logger.debug("WeChat gateway skipped — no bridge configured")

    # ---- Telegram ----
    telegram_token = (
        config.gateway_telegram_bot_token
        or os.getenv("TELEGRAM_BOT_TOKEN", "")
        or _keychain_secret("telegram")
    )

    if telegram_token:
        try:
            from entelechy.gateway.telegram_gateway import TelegramGateway
            gw = TelegramGateway(bot_token=telegram_token)
            registry.register("telegram", gw)
            logger.info("Telegram gateway registered (token=%s...)", telegram_token[:6])
        except Exception as exc:
            logger.warning("Telegram gateway registration failed: %s", exc)
    else:
        logger.debug("Telegram gateway skipped — no bot_token configured")

    # ---- CLI (always available) ----
    try:
        from entelechy.gateway.cli_gateway import CliGateway
        gw = CliGateway()
        registry.register("cli", gw)
        logger.debug("CLI gateway registered")
    except Exception as exc:
        logger.warning("CLI gateway registration failed: %s", exc)

    registered = registry.list_gateways()
    if registered:
        logger.info("Gateway system ready: %s", ", ".join(registered))
    else:
        logger.warning("No gateways registered — configure credentials to enable platforms")

    # ---- Conversation Manager (multi-turn context) ----
    try:
        from entelechy.gateway.conversation import ConversationManager
        mgr = ConversationManager()
        registry.conversation_mgr = mgr
        await mgr.start_cleanup()
        logger.info("ConversationManager enabled (auto-cleanup started)")
    except Exception as exc:
        logger.warning("ConversationManager init failed: %s", exc)

    # ---- Enable dispatch queue (overflow protection) ----
    registry.enable_dispatch_queue(maxsize=100)
    logger.info("Dispatch queue enabled (maxsize=100)")
