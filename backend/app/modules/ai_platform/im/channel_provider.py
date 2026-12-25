"""
飞书 1v1 私聊通知通道插件（由 ai_platform 启动时反向 IoC 注册至 notification_center）

架构红线（v2.3）：
- L0 `notification_center` 零导入 `ai_platform`；
- Phase 0/1 由 `ai_platform` 通过 `register_channel_provider("feishu_dm", ...)` 注入本通道；
- 当 `ENABLED_MODULES` 关闭 `ai_platform` 时，本通道不注册，`notification_center` 安全降级跳过。
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.user import User
from app.modules.ai_platform.adapters.recipient_resolver import send_targeted_private_notification
from app.modules.ai_platform.im.reminders import (
    notify_defect_assigned_private,
    notify_defects_batch_assigned_private,
)
from app.modules.notification_center.facade import register_channel_provider
from app.modules.notification_center.types import NotificationMessage
from app.modules.notification_center.webhook import render_generic_feishu_card

logger = logging.getLogger(__name__)


class FeishuDmChannelProvider:
    async def send(self, db: AsyncSession, message: NotificationMessage) -> Any:
        overrides = message.channel_overrides or {}
        mode = overrides.get("feishu_dm_mode")

        actor: User | None = None
        if message.actor_id:
            actor = await db.get(User, message.actor_id)

        if mode == "defect_single" and overrides.get("defect_id"):
            from app.modules.work_items.defects.models import Defect

            did = uuid.UUID(str(overrides["defect_id"]))
            defect = (
                await db.execute(
                    select(Defect)
                    .where(Defect.id == did, Defect.tenant_id == message.tenant_id)
                    .options(
                        selectinload(Defect.assignees),
                        selectinload(Defect.developers),
                        selectinload(Defect.testers),
                    )
                )
            ).scalars().first()
            if defect is None:
                return []
            return await notify_defect_assigned_private(db, defect, actor=actor)

        if mode == "defect_batch" and overrides.get("defect_ids"):
            from app.modules.work_items.defects.models import Defect

            dids = [uuid.UUID(str(x)) for x in overrides["defect_ids"]]
            defects = list(
                (
                    await db.execute(
                        select(Defect)
                        .where(Defect.id.in_(dids), Defect.tenant_id == message.tenant_id)
                        .options(
                            selectinload(Defect.assignees),
                            selectinload(Defect.developers),
                            selectinload(Defect.testers),
                        )
                    )
                )
                .scalars()
                .all()
            )
            if not defects:
                return 0
            return await notify_defects_batch_assigned_private(
                db,
                defects,
                actor=actor,
                action_label=str(overrides.get("action_label") or "批量指派"),
            )

        # 通用非缺陷 1v1 私聊投递（自动将语义载荷渲染为飞书卡片）
        if not message.recipients:
            return []
        recipients = list(
            (
                await db.execute(
                    select(User).where(
                        User.id.in_(message.recipients),
                        User.tenant_id == message.tenant_id,
                    )
                )
            )
            .scalars()
            .all()
        )
        if not recipients:
            return []
        card = overrides.get("feishu_dm_card") or render_generic_feishu_card(
            title=message.title,
            summary=message.summary,
            fields=[(f.label, f.value) for f in message.fields],
            action_url=message.action_url,
        )
        return await send_targeted_private_notification(
            db,
            tenant_id=message.tenant_id,
            recipients=recipients,
            actor_id=message.actor_id,
            event_category=message.event_type,
            title=message.title,
            summary_text=message.summary,
            card=card,
            ref_type=message.link_type or message.source,
            ref_id=message.link_id or "",
            create_in_app=False,
        )


def register_ai_platform_notification_channels() -> None:
    register_channel_provider("feishu_dm", FeishuDmChannelProvider())


__all__ = ["FeishuDmChannelProvider", "register_ai_platform_notification_channels"]
