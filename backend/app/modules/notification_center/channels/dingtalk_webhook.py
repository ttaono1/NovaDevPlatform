"""
钉钉群机器人 Webhook 通道 Provider（L0-C，支持 HMAC-SHA256 加签）
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import time
import urllib.parse
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.notification_center.types import NotificationMessage
from app.modules.notification_center.webhook import list_enabled_webhook_channels

logger = logging.getLogger(__name__)


def sign_dingtalk_webhook(webhook: str, secret: str | None) -> str:
    """按钉钉开放平台规范生成 timestamp + sign 查询参数"""
    if not secret:
        return webhook
    ts = str(round(time.time() * 1000))
    string_to_sign = f"{ts}\n{secret}".encode("utf-8")
    digest = hmac.new(secret.encode("utf-8"), string_to_sign, digestmod=hashlib.sha256).digest()
    sign = urllib.parse.quote_plus(base64.b64encode(digest).decode("utf-8"))
    sep = "&" if "?" in webhook else "?"
    return f"{webhook}{sep}timestamp={ts}&sign={sign}"


def render_dingtalk_markdown(message: NotificationMessage) -> str:
    lines = [f"#### {message.title}"]
    if message.summary:
        lines.append(f"\n{message.summary}\n")
    for f in message.fields:
        lines.append(f"- **{f.label}**：{f.value}")
    if message.action_url:
        lines.append(f"\n[点击查看详情]({message.action_url})")
    return "\n".join(lines)[:4000]


async def send_dingtalk_webhook_markdown(
    webhook: str,
    title: str,
    text: str,
    *,
    secret: str | None = None,
) -> dict[str, Any]:
    url = sign_dingtalk_webhook(webhook, secret)
    payload = {
        "msgtype": "markdown",
        "markdown": {
            "title": title[:100] or "NovaDev 通知",
            "text": text,
        },
    }
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(url, json=payload)
        resp.raise_for_status()
        data = resp.json()
    if data.get("errcode", 0) != 0:
        raise RuntimeError(f"钉钉 Webhook 发送失败: {data.get('errmsg')} (errcode={data.get('errcode')})")
    return data


class DingTalkWebhookChannelProvider:
    async def send(self, db: AsyncSession, message: NotificationMessage) -> int:
        channels = await list_enabled_webhook_channels(db, message.tenant_id, channel_type="dingtalk")
        if not channels:
            return 0
        event_filter = (message.channel_overrides or {}).get("dingtalk_webhook_event_filter")
        md = (message.channel_overrides or {}).get("dingtalk_markdown") or render_dingtalk_markdown(message)
        sent = 0
        for ch in channels:
            if event_filter and ch.events and event_filter not in ch.events:
                continue
            await send_dingtalk_webhook_markdown(ch.webhook, message.title, md, secret=ch.secret)
            sent += 1
        return sent


__all__ = [
    "DingTalkWebhookChannelProvider",
    "sign_dingtalk_webhook",
    "render_dingtalk_markdown",
    "send_dingtalk_webhook_markdown",
]
