"""
独立通知中心对外门面（NotificationCenter Facade — L0-C）

严守依赖红线（v2.3）：
- 零导入 ai_platform 或任意 L1 业务域模型（Defect / Project / TestPlan 等）；
- 内置 L0 通道：`in_app`（站内信）、`feishu_webhook`（纯飞书群 Webhook 投递）；
- 扩展通道通过 `register_channel_provider(name, provider)` 反向 IoC 注册（如 Phase 0/1 由 ai_platform 反向注册 `feishu_dm`；关闭 ai_platform 时安全跳过零报错）；
- 同步承载 `ReminderSourceProvider` 注册表，让定时逾期/每日汇总循环按启用模块动态拉取待办，不再硬查业务表。
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.notification_center.types import (
    ChannelProvider,
    NotificationMessage,
    ReminderSourceProvider,
)
from app.modules.notification_center.webhook import (
    list_enabled_webhook_channels,
    render_generic_feishu_card,
    send_feishu_interactive_card,
    send_feishu_webhook_text,
)
from app.services.in_app_notification_service import in_app_notification_service

logger = logging.getLogger(__name__)


class _InAppChannelProvider:
    async def send(self, db: AsyncSession, message: NotificationMessage) -> int:
        if not message.recipients:
            return 0
        force = bool(message.channel_overrides.get("in_app_force", False))
        created = await in_app_notification_service.notify(
            db=db,
            tenant_id=message.tenant_id,
            source=message.source,
            type_=message.event_type,
            recipients=list(message.recipients),
            title=message.title,
            content=message.summary,
            sender_id=message.actor_id,
            link_type=message.link_type,
            link_id=message.link_id,
            extra_data=message.extra_data or None,
            force=force,
        )
        return len(created) if isinstance(created, list) else int(bool(created))


class _FeishuWebhookChannelProvider:
    async def send(self, db: AsyncSession, message: NotificationMessage) -> int:
        channels = await list_enabled_webhook_channels(db, message.tenant_id, channel_type="feishu")
        if not channels:
            return 0

        event_filter = message.channel_overrides.get("feishu_webhook_event_filter")
        custom_card = message.channel_overrides.get("feishu_webhook_card")
        custom_text = message.channel_overrides.get("feishu_webhook_text")
        keyword_prefix = str(message.channel_overrides.get("feishu_keyword_prefix", ""))

        sent = 0
        for ch in channels:
            if event_filter and ch.events and event_filter not in ch.events:
                continue
            if custom_card is not None:
                res = await send_feishu_interactive_card(ch.webhook, custom_card, secret=ch.secret)
            elif custom_text is not None:
                res = await send_feishu_webhook_text(
                    ch.webhook,
                    str(custom_text),
                    title=message.title,
                    keyword_prefix=keyword_prefix,
                    secret=ch.secret,
                )
            else:
                card = render_generic_feishu_card(
                    title=message.title,
                    summary=message.summary,
                    fields=[(f.label, f.value) for f in message.fields],
                    action_url=message.action_url,
                )
                res = await send_feishu_interactive_card(ch.webhook, card, secret=ch.secret)
            if res is not None:
                sent += 1
        return sent


class NotificationCenterFacade:
    def __init__(self) -> None:
        self._providers: dict[str, ChannelProvider] = {
            "in_app": _InAppChannelProvider(),
            "feishu_webhook": _FeishuWebhookChannelProvider(),
        }
        self._reminder_sources: dict[str, ReminderSourceProvider] = {}

    def register_channel_provider(self, channel_name: str, provider: ChannelProvider) -> None:
        self._providers[channel_name] = provider

    def unregister_channel_provider(self, channel_name: str) -> None:
        self._providers.pop(channel_name, None)

    def has_channel_provider(self, channel_name: str) -> bool:
        return channel_name in self._providers

    def list_channels(self) -> list[str]:
        return sorted(self._providers.keys())

    def register_reminder_source(self, provider: ReminderSourceProvider) -> None:
        self._reminder_sources[provider.source_code] = provider

    def unregister_reminder_source(self, source_code: str) -> None:
        self._reminder_sources.pop(source_code, None)

    def clear_reminder_sources(self) -> None:
        self._reminder_sources.clear()

    def list_reminder_sources(self) -> list[ReminderSourceProvider]:
        return list(self._reminder_sources.values())

    async def send(self, db: AsyncSession, message: NotificationMessage) -> dict[str, Any]:
        """按 message.channels 逐通道路由投递；未注册或异常通道均安全隔离"""
        results: dict[str, Any] = {}
        for channel_name in message.channels:
            provider = self._providers.get(channel_name)
            if provider is None:
                logger.debug("Notification channel '%s' not registered; skipping safely", channel_name)
                results[channel_name] = {"skipped": True, "reason": "provider_not_registered"}
                continue
            try:
                results[channel_name] = await provider.send(db, message)
            except Exception as exc:
                logger.warning("Notification channel '%s' send failed: %s", channel_name, exc)
                results[channel_name] = {"error": str(exc)}
        return results

    async def send_batch(
        self,
        db: AsyncSession,
        messages: list[NotificationMessage],
    ) -> list[dict[str, Any]]:
        outputs: list[dict[str, Any]] = []
        for msg in messages:
            outputs.append(await self.send(db, msg))
        return outputs


notification_center = NotificationCenterFacade()


def register_channel_provider(channel_name: str, provider: ChannelProvider) -> None:
    notification_center.register_channel_provider(channel_name, provider)


def register_reminder_source(provider: ReminderSourceProvider) -> None:
    notification_center.register_reminder_source(provider)


__all__ = [
    "NotificationCenterFacade",
    "notification_center",
    "register_channel_provider",
    "register_reminder_source",
]
