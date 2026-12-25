"""
L0 原生飞书 1v1 私聊通道（NativeFeishuDmChannelProvider）

严守依赖红线：
- 仅依赖 L0 `feishu_app.load_l0_feishu_client` 与 L0 `iam.identities.get_users_external_ids_map`；
- 即使 `ENABLED_MODULES` 关闭 `ai_platform`，飞书 1v1 私聊通知仍可独立正常投递！
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.iam.identities import get_users_external_ids_map
from app.modules.notification_center.feishu_app import load_l0_feishu_client
from app.modules.notification_center.types import NotificationMessage
from app.modules.notification_center.webhook import render_generic_feishu_card

logger = logging.getLogger(__name__)


class NativeFeishuDmChannelProvider:
    """L0 原生飞书 1v1 卡片投递器"""

    async def send(self, db: AsyncSession, message: NotificationMessage) -> int:
        if not message.recipients:
            return 0

        client = await load_l0_feishu_client(db, message.tenant_id)
        if client is None:
            return 0

        ident_map = await get_users_external_ids_map(
            db,
            tenant_id=message.tenant_id,
            user_ids=list(message.recipients),
            provider="feishu",
        )
        if not ident_map:
            return 0

        card = (message.channel_overrides or {}).get("feishu_dm_card") or render_generic_feishu_card(
            title=message.title,
            summary=message.summary,
            fields=[(f.label, f.value) for f in message.fields],
            action_url=message.action_url,
        )

        sent = 0
        for uid in message.recipients:
            if message.actor_id and uid == message.actor_id and not (message.channel_overrides or {}).get("include_actor"):
                continue
            ident = ident_map.get(uid)
            if ident is None or not ident.notify_enabled or not ident.external_id:
                continue
            if (ident.extra_meta or {}).get(message.event_type) is False:
                continue
            try:
                await client.send_private_card(ident.external_id, card)
                sent += 1
            except Exception as exc:
                logger.warning("L0 Feishu DM failed (user_id=%s): %s", uid, exc)
        return sent


__all__ = ["NativeFeishuDmChannelProvider"]
