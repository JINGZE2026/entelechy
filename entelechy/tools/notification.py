"""Notification tools for Entelechy.

Provides notification and alert capabilities.
"""

from __future__ import annotations

import json
import logging
import smtplib
import subprocess
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


async def send_notification(
    message: str,
    title: str | None = None,
    method: str = "desktop",
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Send a notification.

    Args:
        message: Notification message.
        title: Optional notification title.
        method: Notification method ("desktop", "email", "webhook").
        context: Execution context.

    Returns:
        Dict with notification result.
    """
    try:
        if method == "desktop":
            return await _send_desktop_notification(message, title)
        elif method == "email":
            return await _send_email_notification(message, title, context)
        elif method == "webhook":
            return await _send_webhook_notification(message, title, context)
        else:
            return {
                "success": False,
                "error": f"Unsupported notification method: {method}",
            }

    except Exception as exc:
        logger.error("send_notification failed: %s", exc)
        return {"success": False, "error": str(exc)}


async def _send_desktop_notification(
    message: str,
    title: str | None = None,
) -> dict[str, Any]:
    """Send a desktop notification."""
    try:
        # macOS: use osascript
        import platform
        if platform.system() == "Darwin":
            script = f'display notification "{message}"'
            if title:
                script += f' with title "{title}"'
            subprocess.run(["osascript", "-e", script], check=True)
            return {"success": True, "method": "desktop", "message": "Desktop notification sent"}

        # Linux: use notify-send
        elif platform.system() == "Linux":
            cmd = ["notify-send"]
            if title:
                cmd.append(title)
            cmd.append(message)
            subprocess.run(cmd, check=True)
            return {"success": True, "method": "desktop", "message": "Desktop notification sent"}

        # Windows: use PowerShell
        elif platform.system() == "Windows":
            script = f'New-BurstNotification -Text "{message}"'
            if title:
                script += f' -Title "{title}"'
            subprocess.run(["powershell", "-Command", script], check=True)
            return {"success": True, "method": "desktop", "message": "Desktop notification sent"}

        else:
            return {
                "success": False,
                "error": f"Desktop notifications not supported on {platform.system()}",
            }

    except Exception as exc:
        logger.error("Desktop notification failed: %s", exc)
        return {"success": False, "error": str(exc)}


async def _send_email_notification(
    message: str,
    title: str | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Send an email notification."""
    try:
        # Get email config from context or config file
        email_config = (context or {}).get("email_config", {})
        if not email_config:
            return {
                "success": False,
                "error": "Email configuration not found. Provide email_config in context.",
            }

        # Create email
        msg = MIMEText(message)
        msg["Subject"] = title or "Entelechy Notification"
        msg["From"] = email_config["from"]
        msg["To"] = email_config["to"]

        # Send email
        with smtplib.SMTP(email_config["smtp_server"], email_config["smtp_port"]) as server:
            if email_config.get("use_tls"):
                server.starttls()
            if email_config.get("username"):
                server.login(email_config["username"], email_config["password"])
            server.send_message(msg)

        return {"success": True, "method": "email", "message": "Email notification sent"}

    except Exception as exc:
        logger.error("Email notification failed: %s", exc)
        return {"success": False, "error": str(exc)}


async def _send_webhook_notification(
    message: str,
    title: str | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Send a webhook notification."""
    try:
        import httpx

        # Get webhook URL from context or config file
        webhook_url = (context or {}).get("webhook_url")
        if not webhook_url:
            return {
                "success": False,
                "error": "Webhook URL not found. Provide webhook_url in context.",
            }

        # Prepare payload
        payload = {
            "message": message,
            "title": title,
            "timestamp": str(context.get("timestamp")) if context else None,
        }

        # Send webhook
        async with httpx.AsyncClient() as client:
            resp = await client.post(webhook_url, json=payload)
            resp.raise_for_status()

        return {
            "success": True,
            "method": "webhook",
            "message": "Webhook notification sent",
            "status_code": resp.status_code,
        }

    except Exception as exc:
        logger.error("Webhook notification failed: %s", exc)
        return {"success": False, "error": str(exc)}


async def send_alert(
    alert: str,
    severity: str = "info",
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Send an alert notification.

    Args:
        alert: Alert message.
        severity: Alert severity ("info", "warning", "error", "critical").
        context: Execution context.

    Returns:
        Dict with alert result.
    """
    try:
        # Add severity emoji
        emoji_map = {
            "info": "ℹ️",
            "warning": "⚠️",
            "error": "❌",
            "critical": "🚨",
        }
        emoji = emoji_map.get(severity, "ℹ️")
        message = f"{emoji} {alert}"

        # Send notification
        return await send_notification(
            message=message,
            title=f"Alert: {severity.upper()}",
            method="desktop",
            context=context,
        )

    except Exception as exc:
        logger.error("send_alert failed: %s", exc)
        return {"success": False, "error": str(exc)}
