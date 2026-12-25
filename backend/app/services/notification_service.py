"""
过渡期兼容封装（NotificationService）：
- 纯飞书 Webhook 签名与卡片发送已迁入 L0-C `app.modules.notification_center.webhook`；
- 缺陷专属卡片构建、通知触发与每日待办汇总已迁入 L1 `app.modules.work_items.defects.notifications`。
保留本类方法签名 100% 兼容，防止旧调用方中断。
"""

from __future__ import annotations

import uuid
from typing import Any, Dict, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.notification_center.webhook import (
    gen_feishu_webhook_sign,
    sanitize_card_at_tags,
    send_feishu_interactive_card as _send_feishu_interactive_card,
    send_feishu_webhook_text,
)
from app.modules.work_items.defects.notifications import (
    DEFAULT_TEMPLATES,
    build_defect_card_payload,
    get_tenant_frontend_url,
    hex_to_emoji,
    render_template,
    send_tenant_todo_summaries as _send_tenant_todo_summaries,
    trigger_defect_webhook_notification,
)


class NotificationService:
    DEFAULT_TEMPLATES = DEFAULT_TEMPLATES

    @classmethod
    async def _get_tenant_frontend_url(cls, tenant_id: Any, db: AsyncSession) -> str:
        return await get_tenant_frontend_url(tenant_id, db)

    @staticmethod
    def _render_template(template: str, variables: Dict[str, Any]) -> str:
        return render_template(template, variables)

    @staticmethod
    def _gen_sign(secret: str, timestamp: int) -> str:
        return gen_feishu_webhook_sign(secret, timestamp)

    @classmethod
    async def send_feishu_webhook(
        cls,
        webhook_url: str,
        content: str,
        event_type: str,
        title: str = "缺陷通知",
        secret: Optional[str] = None,
    ):
        return await send_feishu_webhook_text(
            webhook_url,
            content,
            title=title,
            keyword_prefix="【缺陷】",
            secret=secret,
        )

    @classmethod
    def _sanitize_card_at_tags(cls, data: Any, *, force_downgrade: bool = False) -> Any:
        return sanitize_card_at_tags(data, force_downgrade=force_downgrade)

    @classmethod
    async def send_feishu_interactive_card(
        cls,
        webhook_url: str,
        card_content: Dict[str, Any],
        secret: Optional[str] = None,
    ):
        return await _send_feishu_interactive_card(webhook_url, card_content, secret=secret)

    @classmethod
    def _build_defect_card_payload(
        cls,
        defect: Any,
        title: str,
        message_text: str,
        at_mentions: str,
        frontend_url: str | None = None,
        event_type: str | None = None,
    ) -> Dict[str, Any]:
        return build_defect_card_payload(defect, title, message_text, frontend_url=frontend_url)

    @staticmethod
    def _hex_to_emoji(hex_color: str) -> str:
        return hex_to_emoji(hex_color)

    @classmethod
    async def trigger_defect_notification(cls, defect: Any, event_type: str, db: AsyncSession):
        return await trigger_defect_webhook_notification(defect, event_type, db)

    @classmethod
    async def send_tenant_todo_summaries(
        cls,
        db: Optional[AsyncSession] = None,
        tenant_id: Optional[uuid.UUID] = None,
    ):
        return await _send_tenant_todo_summaries(db=db, tenant_id=tenant_id)


notification_service = NotificationService()
