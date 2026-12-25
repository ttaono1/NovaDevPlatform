"""
纯飞书 Webhook 通道投递器（严格无业务模型依赖，供 notification_center 使用）
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import time
import uuid
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.config import NotificationChannel

logger = logging.getLogger(__name__)


def gen_feishu_webhook_sign(secret: str, timestamp: int) -> str:
    """生成飞书群机器人 Webhook HMAC-SHA256 签名"""
    string_to_sign = f"{timestamp}\n{secret}"
    hmac_code = hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
    return base64.b64encode(hmac_code).decode("utf-8")


def sanitize_card_at_tags(data: Any, *, force_downgrade: bool = False) -> Any:
    """
    清理飞书卡片中的 <at email="..." name="..."></at> 标签：
    - 合法企业邮箱保留真正 @ 提醒；
    - 占位/测试域名或 force_downgrade=True 时降级为 **@name**，防止 ErrCode 11246 导致卡片拒收。
    """
    if isinstance(data, dict):
        return {k: sanitize_card_at_tags(v, force_downgrade=force_downgrade) for k, v in data.items()}
    if isinstance(data, list):
        return [sanitize_card_at_tags(item, force_downgrade=force_downgrade) for item in data]
    if isinstance(data, str):
        raw_domains = os.getenv("FEISHU_AT_EMAIL_DOMAINS", "").strip()
        allowed_domains = [d.strip().lower().lstrip("@") for d in raw_domains.split(",") if d.strip()]
        placeholder_domains = {
            "example.com",
            "example.org",
            "example.net",
            "test.com",
            "localhost",
            "invalid",
        }

        def _replace(match: re.Match[str]) -> str:
            email = match.group(1).lower().strip()
            name = match.group(2)
            if force_downgrade or not email or "@" not in email:
                return f"**@{name}**"
            local_part, _, domain = email.partition("@")
            invalid = (
                not local_part
                or not domain
                or "." not in domain
                or domain.endswith(".local")
                or domain.endswith(".localhost")
                or domain.endswith(".invalid")
                or domain in placeholder_domains
                or "example.com" in domain
                or domain.startswith("test.")
                or "testops" in domain
            )
            if invalid:
                return f"**@{name}**"
            if allowed_domains and not any(domain == d or domain.endswith(f".{d}") for d in allowed_domains):
                return f"**@{name}**"
            return f'<at email="{email}" name="{name}"></at>'

        return re.sub(r'<at email="([^"]+)" name="([^"]+)"></at>', _replace, data)
    return data


async def list_enabled_webhook_channels(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    channel_type: str = "feishu",
) -> list[NotificationChannel]:
    stmt = select(NotificationChannel).where(
        NotificationChannel.tenant_id == tenant_id,
        NotificationChannel.enabled.is_(True),
        NotificationChannel.type == channel_type,
    )
    return list((await db.execute(stmt)).scalars().all())


async def send_feishu_webhook_text(
    webhook_url: str,
    content: str,
    *,
    title: str = "系统通知",
    keyword_prefix: str = "",
    secret: str | None = None,
) -> dict[str, Any] | None:
    if not webhook_url:
        return None
    header_title = title
    if keyword_prefix and keyword_prefix not in title:
        header_title = f"{keyword_prefix}{title}"

    processed = re.sub(
        r'<at email="([^"]+)" name="([^"]+)"></at>',
        r'<at email="\1">\2</at>',
        content,
    )
    payload: dict[str, Any] = {
        "msg_type": "text",
        "content": {"text": f"{header_title}\n{'-' * 20}\n{processed}"},
    }
    if secret:
        ts = int(time.time())
        payload["timestamp"] = str(ts)
        payload["sign"] = gen_feishu_webhook_sign(secret, ts)

    async with httpx.AsyncClient() as client:
        try:
            resp = await client.post(webhook_url, json=payload, timeout=10.0)
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:
            logger.warning("Failed to send Feishu webhook text to %s: %s", webhook_url, exc)
            return None


async def send_feishu_interactive_card(
    webhook_url: str,
    card_content: dict[str, Any],
    *,
    secret: str | None = None,
) -> dict[str, Any] | None:
    if not webhook_url:
        return None

    async def _post(client: httpx.AsyncClient, card_obj: dict[str, Any]) -> dict[str, Any]:
        payload: dict[str, Any] = {"msg_type": "interactive", "card": card_obj}
        if secret:
            ts = int(time.time())
            payload["timestamp"] = str(ts)
            payload["sign"] = gen_feishu_webhook_sign(secret, ts)
        resp = await client.post(webhook_url, json=payload, timeout=10.0)
        resp.raise_for_status()
        return resp.json()

    sanitized = sanitize_card_at_tags(card_content)
    async with httpx.AsyncClient() as client:
        try:
            res_json = await _post(client, sanitized)
            err_code = res_json.get("code") if isinstance(res_json, dict) else None
            if err_code is None and isinstance(res_json, dict):
                err_code = res_json.get("StatusCode")
            if err_code == 11246:
                logger.warning("Feishu card rejected with code 11246, retrying with downgraded @name")
                downgraded = sanitize_card_at_tags(card_content, force_downgrade=True)
                return await _post(client, downgraded)
            return res_json
        except Exception as exc:
            logger.warning("Failed to send Feishu interactive card to %s: %s", webhook_url, exc)
            return None


def render_generic_feishu_card(
    *,
    title: str,
    summary: str,
    fields: list[tuple[str, str]],
    action_url: str | None = None,
    template: str = "blue",
) -> dict[str, Any]:
    """将渠道无关的语义载荷自动渲染为飞书通用交互卡片"""
    elements: list[dict[str, Any]] = []
    if summary:
        elements.append({"tag": "markdown", "content": summary})
    if fields:
        field_items = [
            {
                "is_short": True,
                "text": {"tag": "lark_md", "content": f"**{label}**: {value}"},
            }
            for label, value in fields
        ]
        elements.append({"tag": "div", "fields": field_items})
    if action_url:
        elements.append(
            {
                "tag": "action",
                "actions": [
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "查看详情"},
                        "type": "primary",
                        "url": action_url,
                    }
                ],
            }
        )
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": title},
            "template": template,
        },
        "elements": elements,
    }
