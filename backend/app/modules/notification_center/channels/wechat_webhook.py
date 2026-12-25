"""
企业微信群机器人 Webhook 通道 Provider（L0-C）
"""

from __future__ import annotations

import logging
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.notification_center.types import NotificationMessage
from app.modules.notification_center.webhook import list_enabled_webhook_channels

logger = logging.getLogger(__name__)


def render_wechat_markdown(message: NotificationMessage) -> str:
    lines = [f"### {message.title}"]
    if message.summary:
        lines.append(message.summary)
    for f in message.fields:
        lines.append(f"> **{f.label}**：{f.value}")
    if message.action_url:
        lines.append(f"\n[查看详情]({message.action_url})")
    return "\n".join(lines)[:4000]


async def send_wechat_webhook_markdown(webhook: str, content: str) -> dict[str, Any]:
    payload = {
        "msgtype": "markdown",
        "markdown": {"content": content},
    }
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(webhook, json=payload)
        resp.raise_for_status()
        data = resp.json()
    if data.get("errcode", 0) != 0:
        raise RuntimeError(f"企业微信 Webhook 发送失败: {data.get('errmsg')} (errcode={data.get('errcode')})")
    return data


class WeChatWebhookChannelProvider:
    async def send(self, db: AsyncSession, message: NotificationMessage) -> int:
        channels = await list_enabled_webhook_channels(db, message.tenant_id, channel_type="wechat")
        if not channels:
            return 0
        event_filter = (message.channel_overrides or {}).get("wechat_webhook_event_filter")
        md = (message.channel_overrides or {}).get("wechat_markdown") or render_wechat_markdown(message)
        sent = 0
        for ch in channels:
            if event_filter and ch.events and event_filter not in ch.events:
                continue
            await send_wechat_webhook_markdown(ch.webhook, md)
            sent += 1
        return sent


__all__ = ["WeChatWebhookChannelProvider", "render_wechat_markdown", "send_wechat_webhook_markdown"]
