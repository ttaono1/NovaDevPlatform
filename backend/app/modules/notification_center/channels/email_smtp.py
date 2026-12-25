"""
SMTP 邮件通知通道 Provider（L0-C，零外部依赖，asyncio.to_thread 非阻塞）

配置约定（复用 NotificationChannel.type == 'email'，0 改表）：
- `webhook` 字段存 SMTP 配置 JSON 或 URI，例如：
  `{"host":"smtp.example.com","port":465,"username":"bot@example.com","from_addr":"bot@example.com","use_ssl":true,"to_addrs":["team@example.com"]}`
  或 `smtps://user@smtp.example.com:465`
- `secret` 字段存 SMTP 密码 / 授权码。
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
import smtplib
import urllib.parse
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.modules.notification_center.types import NotificationMessage
from app.modules.notification_center.webhook import list_enabled_webhook_channels

logger = logging.getLogger(__name__)


def parse_smtp_config(webhook: str, secret: str | None = None) -> dict[str, Any]:
    raw = (webhook or "").strip()
    if raw.startswith("{"):
        cfg = json.loads(raw)
        if secret and not cfg.get("password"):
            cfg["password"] = secret
        return cfg

    parsed = urllib.parse.urlparse(raw)
    scheme = (parsed.scheme or "smtps").lower()
    use_ssl = scheme in ("smtps", "ssl")
    return {
        "host": parsed.hostname or "",
        "port": parsed.port or (465 if use_ssl else 587),
        "username": urllib.parse.unquote(parsed.username or ""),
        "password": secret or urllib.parse.unquote(parsed.password or ""),
        "from_addr": urllib.parse.unquote(parsed.username or ""),
        "use_ssl": use_ssl,
        "use_tls": scheme == "smtp+tls",
        "to_addrs": [],
    }


def render_email_html(message: NotificationMessage) -> str:
    rows = "".join(
        f"<tr><td style='padding:6px 12px;color:#666;white-space:nowrap;'><b>{html.escape(f.label)}</b></td>"
        f"<td style='padding:6px 12px;color:#222;'>{html.escape(f.value)}</td></tr>"
        for f in message.fields
    )
    btn = (
        f"<p style='margin-top:16px;'><a href='{html.escape(message.action_url)}' "
        f"style='display:inline-block;padding:8px 16px;background:#1677ff;color:#fff;"
        f"text-decoration:none;border-radius:4px;'>查看详情</a></p>"
        if message.action_url
        else ""
    )
    return (
        "<div style='font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,sans-serif;max-width:600px;'>"
        f"<h3 style='margin:0 0 12px;color:#111;'>{html.escape(message.title)}</h3>"
        f"<p style='color:#333;line-height:1.6;'>{html.escape(message.summary)}</p>"
        + (f"<table style='border-collapse:collapse;margin-top:8px;'>{rows}</table>" if rows else "")
        + btn
        + "<hr style='border:none;border-top:1px solid #eee;margin-top:20px;'/>"
        "<p style='font-size:12px;color:#999;'>NovaDev 统一通知中心自动发送</p></div>"
    )


def _send_smtp_sync(cfg: dict[str, Any], *, to_addrs: list[str], subject: str, html_body: str) -> None:
    host = str(cfg.get("host") or "").strip()
    if not host:
        raise ValueError("SMTP 配置缺少 host")
    port = int(cfg.get("port") or 465)
    username = str(cfg.get("username") or "").strip()
    password = str(cfg.get("password") or "")
    from_addr = str(cfg.get("from_addr") or username or "novadev@localhost").strip()
    use_ssl = bool(cfg.get("use_ssl", port == 465))
    use_tls = bool(cfg.get("use_tls", False))

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = from_addr
    msg["To"] = ", ".join(to_addrs)
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    if use_ssl:
        with smtplib.SMTP_SSL(host, port, timeout=12) as server:
            if username and password:
                server.login(username, password)
            server.sendmail(from_addr, to_addrs, msg.as_string())
    else:
        with smtplib.SMTP(host, port, timeout=12) as server:
            if use_tls:
                server.starttls()
            if username and password:
                server.login(username, password)
            server.sendmail(from_addr, to_addrs, msg.as_string())


async def send_smtp_email(
    webhook: str,
    secret: str | None,
    *,
    to_addrs: list[str],
    subject: str,
    html_body: str,
) -> int:
    cfg = parse_smtp_config(webhook, secret)
    final_to = [a.strip() for a in (to_addrs or cfg.get("to_addrs") or []) if a and "@" in a]
    if not final_to:
        return 0
    await asyncio.to_thread(_send_smtp_sync, cfg, to_addrs=final_to, subject=subject, html_body=html_body)
    return len(final_to)


class EmailSmtpChannelProvider:
    async def send(self, db: AsyncSession, message: NotificationMessage) -> int:
        channels = await list_enabled_webhook_channels(db, message.tenant_id, channel_type="email")
        if not channels:
            return 0
        recipient_emails: list[str] = []
        if message.recipients:
            rows = (
                await db.execute(
                    select(User.email).where(
                        User.id.in_(list(message.recipients)),
                        User.tenant_id == message.tenant_id,
                        User.is_active == True,  # noqa: E712
                    )
                )
            ).scalars().all()
            recipient_emails = [e for e in rows if e and "@" in e and not e.endswith("@webtmux.shadow")]

        html_body = render_email_html(message)
        sent = 0
        for ch in channels:
            cnt = await send_smtp_email(
                ch.webhook,
                ch.secret,
                to_addrs=recipient_emails,
                subject=message.title or "NovaDev 通知",
                html_body=html_body,
            )
            sent += cnt
        return sent


__all__ = ["EmailSmtpChannelProvider", "parse_smtp_config", "render_email_html", "send_smtp_email"]
