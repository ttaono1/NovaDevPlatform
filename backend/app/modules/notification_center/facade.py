"""
独立通知中心对外门面（NotificationCenter Facade — L0-C · Phase 2A 完整版）

严守依赖红线（v2.3）：
- 零导入 ai_platform 或任意 L1 业务域模型（Defect / Project / TestPlan 等）；
- 内置 6 大原生 L0 通道：
  `in_app`、`feishu_webhook`、`feishu_dm`（L0 原生！关闭 ai_platform 仍独立可用）、
  `wechat_webhook`、`dingtalk_webhook`、`email`（SMTP）；
- 支持扩展通道插件覆盖 `register_channel_provider(name, provider)`；
- 内置 5 分钟 Redis 幂等去重（dedup_key）、外部通道自动 1 次退避重试、以及全通道统一投递审计日志；
- 同步承载 `ReminderSourceProvider` 注册表，让定时逾期/每日汇总循环按启用模块动态拉取待办。
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.notification_center.channels.dingtalk_webhook import (
    DingTalkWebhookChannelProvider,
    send_dingtalk_webhook_markdown,
)
from app.modules.notification_center.channels.email_smtp import (
    EmailSmtpChannelProvider,
    send_smtp_email,
)
from app.modules.notification_center.channels.feishu_dm import NativeFeishuDmChannelProvider
from app.modules.notification_center.channels.wechat_webhook import (
    WeChatWebhookChannelProvider,
    send_wechat_webhook_markdown,
)
from app.modules.notification_center.models import NotificationDeliveryLog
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

_DEDUP_PREFIX = "notif:dedup:"
_DEDUP_TTL_SECONDS = 300
_EXTERNAL_CHANNELS = {"feishu_webhook", "feishu_dm", "wechat_webhook", "dingtalk_webhook", "email"}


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


async def _check_and_mark_dedup(tenant_id: uuid.UUID, channel: str, dedup_key: str | None) -> bool:
    """5 分钟 Redis 去重窗口；返回 True 表示命中去重应跳过，False 表示允许投递"""
    if not dedup_key:
        return False
    try:
        from app.core.redis import redis_manager

        client = redis_manager.initialize()
        if client is None:
            return False
        rkey = f"{_DEDUP_PREFIX}{tenant_id}:{channel}:{dedup_key}"
        acquired = await client.set(rkey, "1", nx=True, ex=_DEDUP_TTL_SECONDS)
        return not bool(acquired)
    except Exception:
        return False


def _is_real_async_session(db: Any) -> bool:
    return isinstance(db, AsyncSession)


async def _write_delivery_audit(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    channel: str,
    source: str,
    event_type: str,
    title: str,
    recipient_count: int,
    status_val: str,
    dedup_key: str | None = None,
    error_message: str | None = None,
    latency_ms: int = 0,
    extra_meta: dict[str, Any] | None = None,
) -> None:
    """安全落库投递审计日志（对 Mock DB 或数据库异常完全容错，绝不阻断主投递链路）"""
    if not _is_real_async_session(db):
        return
    try:
        from app.core.database import async_session_factory

        async with async_session_factory() as audit_db:
            audit_db.add(
                NotificationDeliveryLog(
                    tenant_id=tenant_id,
                    channel=channel[:32],
                    source=(source or "system")[:50],
                    event_type=(event_type or "generic")[:64],
                    title=(title or "")[:200],
                    recipient_count=max(0, int(recipient_count)),
                    status=status_val[:24],
                    dedup_key=dedup_key[:200] if dedup_key else None,
                    error_message=(error_message or "")[:1000] or None,
                    latency_ms=max(0, int(latency_ms)),
                    extra_meta=dict(extra_meta or {}),
                )
            )
            await audit_db.commit()
    except Exception as exc:
        logger.debug("NotificationDeliveryLog write skipped: %s", exc)


class NotificationCenterFacade:
    def __init__(self) -> None:
        self._providers: dict[str, ChannelProvider] = {}
        self._reminder_sources: dict[str, ReminderSourceProvider] = {}
        self.reset_default_providers()

    def reset_default_providers(self) -> None:
        """重置为全部 6 大 L0 原生通道（关闭 ai_platform 时 feishu_dm 依然原生可用）"""
        self._providers = {
            "in_app": _InAppChannelProvider(),
            "feishu_webhook": _FeishuWebhookChannelProvider(),
            "feishu_dm": NativeFeishuDmChannelProvider(),
            "wechat_webhook": WeChatWebhookChannelProvider(),
            "dingtalk_webhook": DingTalkWebhookChannelProvider(),
            "email": EmailSmtpChannelProvider(),
        }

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
        """按 message.channels 逐通道路由投递（含 5 分钟去重、外部通道退避重试与投递审计）"""
        results: dict[str, Any] = {}
        recip_cnt = len(message.recipients)

        for channel_name in message.channels:
            t0 = time.monotonic()
            provider = self._providers.get(channel_name)
            if provider is None:
                logger.debug("Notification channel '%s' not registered; skipping safely", channel_name)
                results[channel_name] = {"skipped": True, "reason": "provider_not_registered"}
                await _write_delivery_audit(
                    db,
                    tenant_id=message.tenant_id,
                    channel=channel_name,
                    source=message.source,
                    event_type=message.event_type,
                    title=message.title,
                    recipient_count=recip_cnt,
                    status_val="skipped",
                    dedup_key=message.dedup_key,
                    error_message="provider_not_registered",
                )
                continue

            if await _check_and_mark_dedup(message.tenant_id, channel_name, message.dedup_key):
                results[channel_name] = {"deduped": True, "dedup_key": message.dedup_key}
                await _write_delivery_audit(
                    db,
                    tenant_id=message.tenant_id,
                    channel=channel_name,
                    source=message.source,
                    event_type=message.event_type,
                    title=message.title,
                    recipient_count=recip_cnt,
                    status_val="deduped",
                    dedup_key=message.dedup_key,
                )
                continue

            max_attempts = 2 if channel_name in _EXTERNAL_CHANNELS else 1
            last_err: Exception | None = None
            delivered_val: Any = None
            for attempt in range(max_attempts):
                try:
                    delivered_val = await provider.send(db, message)
                    last_err = None
                    break
                except Exception as exc:
                    last_err = exc
                    if attempt + 1 < max_attempts:
                        await asyncio.sleep(0.4)

            latency_ms = int((time.monotonic() - t0) * 1000)
            if last_err is not None:
                logger.warning("Notification channel '%s' send failed: %s", channel_name, last_err)
                results[channel_name] = {"error": str(last_err)}
                await _write_delivery_audit(
                    db,
                    tenant_id=message.tenant_id,
                    channel=channel_name,
                    source=message.source,
                    event_type=message.event_type,
                    title=message.title,
                    recipient_count=recip_cnt,
                    status_val="failed",
                    dedup_key=message.dedup_key,
                    error_message=str(last_err),
                    latency_ms=latency_ms,
                )
            else:
                results[channel_name] = delivered_val
                # 仅在确实产生了有效发送时记录 sent，返回 0/空列表记录 skipped（避免刷空日志）
                has_sent = bool(delivered_val) if not isinstance(delivered_val, dict) else not delivered_val.get("skipped")
                await _write_delivery_audit(
                    db,
                    tenant_id=message.tenant_id,
                    channel=channel_name,
                    source=message.source,
                    event_type=message.event_type,
                    title=message.title,
                    recipient_count=recip_cnt,
                    status_val="sent" if has_sent else "skipped",
                    dedup_key=message.dedup_key,
                    latency_ms=latency_ms,
                )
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

    async def test_channel(
        self,
        db: AsyncSession,
        channel_obj: Any,
        *,
        test_recipient_email: str | None = None,
    ) -> dict[str, Any]:
        """对指定 NotificationChannel 发起真实连通性测试并记录投递审计"""
        t0 = time.monotonic()
        ctype = (getattr(channel_obj, "type", "") or "").strip().lower()
        name = getattr(channel_obj, "name", ctype)
        tenant_id = getattr(channel_obj, "tenant_id", uuid.UUID("00000000-0000-0000-0000-000000000000"))
        title = f"NovaDev 通知渠道连通性测试 · {name}"
        summary = "这是一条来自 NovaDev 统一通知中心的连通性测试消息，收到即代表渠道配置正常。"

        try:
            if ctype == "feishu":
                card = render_generic_feishu_card(title=title, summary=summary)
                res = await send_feishu_interactive_card(
                    channel_obj.webhook, card, secret=getattr(channel_obj, "secret", None)
                )
                if res is None:
                    raise RuntimeError("飞书群 Webhook 投递未返回成功响应，请检查地址与签名密钥")
                ch_code = "feishu_webhook"
            elif ctype == "wechat":
                await send_wechat_webhook_markdown(channel_obj.webhook, f"### {title}\n{summary}")
                ch_code = "wechat_webhook"
            elif ctype == "dingtalk":
                await send_dingtalk_webhook_markdown(
                    channel_obj.webhook,
                    title,
                    f"#### {title}\n\n{summary}",
                    secret=getattr(channel_obj, "secret", None),
                )
                ch_code = "dingtalk_webhook"
            elif ctype == "email":
                to_list = [test_recipient_email] if test_recipient_email else []
                sent_cnt = await send_smtp_email(
                    channel_obj.webhook,
                    getattr(channel_obj, "secret", None),
                    to_addrs=to_list,
                    subject=title,
                    html_body=f"<h3>{title}</h3><p>{summary}</p>",
                )
                if sent_cnt <= 0:
                    raise RuntimeError("未找到可用收件人邮箱，请在 SMTP JSON 中配置 to_addrs 或完善当前管理员邮箱")
                ch_code = "email"
            else:
                raise RuntimeError(f"暂不支持测试渠道类型: {ctype}")

            latency_ms = int((time.monotonic() - t0) * 1000)
            await _write_delivery_audit(
                db,
                tenant_id=tenant_id,
                channel=ch_code,
                source="notification_center",
                event_type="channel_test",
                title=title,
                recipient_count=1,
                status_val="sent",
                latency_ms=latency_ms,
            )
            return {"status": "ok", "channel": ch_code, "latency_ms": latency_ms, "message": f"测试消息已成功发送到 {name}"}
        except Exception as exc:
            latency_ms = int((time.monotonic() - t0) * 1000)
            await _write_delivery_audit(
                db,
                tenant_id=tenant_id,
                channel=ctype or "unknown",
                source="notification_center",
                event_type="channel_test",
                title=title,
                recipient_count=1,
                status_val="failed",
                error_message=str(exc),
                latency_ms=latency_ms,
            )
            raise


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
