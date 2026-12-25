"""
缺陷专属通知编排与 EventBus 订阅处理器（迁自 services/notification_service.py）

架构职责（v2.3）：
- 本模块只负责缺陷业务规则（读 DefectNotificationConfig、拼装缺陷卡片/模板变量与每日待办汇总）；
- 所有实际通道投递（站内信、飞书群 Webhook、飞书 1v1 私聊）一律经 `notification_center.facade.send(...)` 发送；
- 严禁直接导入 `ai_platform`、`Project`、`Version` 或直接发 HTTP 请求。
"""

from __future__ import annotations

import asyncio
import logging
import os
import tempfile
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.database import async_session_factory
from app.core.redis import redis_client
from app.modules.notification_center.facade import notification_center
from app.modules.notification_center.types import NotificationMessage
from app.modules.work_items.defects.models import (
    Defect as DefectModel,
    DefectNotificationConfig as DefectNotificationConfigModel,
    DefectSeverity as DefectSeverityModel,
    DefectState as DefectStateModel,
    UserDefectPreference as UserDefectPreferenceModel,
)
from app.modules.work_items.events import (
    DefectBatchAssignedEvent,
    DefectCommentCreatedEvent,
    DefectCreatedEvent,
    DefectStatusChangedEvent,
    DefectUpdatedEvent,
)
from app.modules.work_items.shared.east8_time import SHANGHAI_TZ

logger = logging.getLogger(__name__)

DEFAULT_TEMPLATES = {
    "defect_created": "【新缺陷提醒】\n编号: {{编号}}\n标题: {{标题}}\n等级: {{等级}}\n创建人: {{创建人}}\n时间: {{创建时间}}\n详情: {{详情链接}}\n请关注: {{当前责任人}}",
    "defect_opened": "【新缺陷提醒】\n编号: {{编号}}\n标题: {{标题}}\n等级: {{等级}}\n创建人: {{创建人}}\n时间: {{创建时间}}\n详情: {{详情链接}}\n请关注: {{当前责任人}}",
    "status_changed": "【缺陷状态变更】\n编号: {{编号}}\n标题: {{标题}}\n状态: {{状态}}\n更新时间: {{创建时间}}\n详情: {{详情链接}}\n请关注: {{当前责任人}}",
    "manual_notify": "【缺陷催办提醒】\n您有一个缺陷需要及时处理：\n编号: {{编号}}\n标题: {{标题}}\n等级: {{等级}}\n状态: {{状态}}\n详情: {{详情链接}}\n请关注: {{当前责任人}}",
    "todo_reminder": "【今日缺陷待办汇总】\n各成员待办统计如下：\n{{汇总列表}}\n\n请各负责人及时跟进处理。",
}


def render_template(template: str, variables: dict[str, Any]) -> str:
    for key, value in variables.items():
        template = template.replace(f"{{{{{key}}}}}", str(value if value is not None else ""))
    return template


def hex_to_emoji(hex_color: str) -> str:
    if not hex_color:
        return "⚪"
    color_str = hex_color.upper().strip()
    mapping = {
        "RED": "🔴", "#F5222D": "🔴", "#FF4D4F": "🔴", "#CF1322": "🔴", "#A8071A": "🔴",
        "ORANGE": "🟠", "#FA8C16": "🟠", "#FFA940": "🟠",
        "YELLOW": "🟡", "#FADB14": "🟡", "#FFEC3D": "🟡",
        "GREEN": "🟢", "#52C41A": "🟢", "#73D13D": "🟢",
        "BLUE": "🔵", "#1890FF": "🔵", "#40A9FF": "🔵", "#096DD9": "🔵",
        "PURPLE": "🟣", "#722ED1": "🟣", "#9254DE": "🟣",
    }
    if color_str in mapping:
        return mapping[color_str]
    if color_str.startswith("#"):
        try:
            clean_hex = color_str.lstrip("#")
            if len(clean_hex) == 3:
                clean_hex = "".join(c * 2 for c in clean_hex)
            if len(clean_hex) == 6:
                r, g, b = int(clean_hex[0:2], 16), int(clean_hex[2:4], 16), int(clean_hex[4:6], 16)
                if r > 150 and r > g * 1.5 and r > b * 1.5:
                    return "🔴"
                if b > 150 and b > r * 1.2 and b > g * 1.2:
                    return "🔵"
                if g > 150 and g > r * 1.2 and g > b * 1.2:
                    return "🟢"
                if r > 200 and g > 100:
                    return "🟠" if r > g * 1.2 else "🟡"
        except Exception:
            pass
    if color_str.startswith(("#F", "#E", "#D", "#C")):
        return "🔴"
    return "⚪"


async def get_tenant_frontend_url(tenant_id: uuid.UUID | str, db: AsyncSession) -> str:
    target_tid = tenant_id
    if isinstance(tenant_id, str):
        try:
            target_tid = uuid.UUID(tenant_id)
        except Exception:
            pass
    stmt = select(DefectNotificationConfigModel).where(DefectNotificationConfigModel.tenant_id == target_tid)
    configs = (await db.execute(stmt)).scalars().all()
    for c in configs:
        url = ((c.extra_config or {}).get("frontend_url") or "").strip()
        if url:
            return url.rstrip("/")
    return settings.frontend_url.rstrip("/")


def build_defect_card_payload(
    defect: DefectModel,
    title: str,
    message_text: str,
    *,
    frontend_url: str | None = None,
) -> dict[str, Any]:
    color_map = {
        "P0": "red",
        "P1": "orange",
        "P2": "yellow",
        "P3": "blue",
        "P4": "grey",
        "紧急": "red",
        "高": "orange",
        "中": "blue",
        "低": "grey",
    }
    header_color = color_map.get(defect.severity, "wathet")
    base_url = (frontend_url or settings.frontend_url).rstrip("/")
    detail_url = f"{base_url}/defects/{defect.defect_num or defect.id}"
    return {
        "header": {
            "title": {"tag": "plain_text", "content": f"【缺陷】{title}"},
            "template": header_color,
        },
        "elements": [
            {"tag": "div", "text": {"tag": "lark_md", "content": message_text}},
            {
                "tag": "action",
                "actions": [
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "查看详情"},
                        "type": "primary",
                        "url": detail_url,
                    }
                ],
            },
        ],
        "config": {"wide_screen_mode": True},
    }


async def _load_defect_for_notify(db: AsyncSession, defect_id: uuid.UUID, tenant_id: uuid.UUID) -> DefectModel | None:
    stmt = (
        select(DefectModel)
        .where(DefectModel.id == defect_id, DefectModel.tenant_id == tenant_id)
        .options(
            selectinload(DefectModel.reporter),
            selectinload(DefectModel.assignees),
            selectinload(DefectModel.testers),
            selectinload(DefectModel.developers),
        )
    )
    return (await db.execute(stmt)).scalars().first()


async def trigger_defect_webhook_notification(
    defect: DefectModel,
    event_type: str,
    db: AsyncSession,
) -> None:
    """按缺陷通知模板配置拼装载荷，并通过 notification_center 飞书群通道投递"""
    stmt = select(DefectNotificationConfigModel).where(
        DefectNotificationConfigModel.tenant_id == defect.tenant_id,
        DefectNotificationConfigModel.event_type == event_type,
    )
    config = (await db.execute(stmt)).scalar_one_or_none()
    if config and not config.enabled:
        return

    template_content = None
    if event_type == "defect_opened":
        if config and config.template_content and config.template_content.strip():
            template_content = config.template_content
        else:
            created_cfg = (
                await db.execute(
                    select(DefectNotificationConfigModel).where(
                        DefectNotificationConfigModel.tenant_id == defect.tenant_id,
                        DefectNotificationConfigModel.event_type == "defect_created",
                    )
                )
            ).scalar_one_or_none()
            if created_cfg and created_cfg.template_content and created_cfg.template_content.strip():
                template_content = created_cfg.template_content
            else:
                template_content = DEFAULT_TEMPLATES.get("defect_created")
    else:
        template_content = config.template_content if config else DEFAULT_TEMPLATES.get(event_type)

    if not template_content:
        return

    reporter_name = (defect.reporter.full_name or defect.reporter.username) if defect.reporter else "未知"
    testers_name = ", ".join((u.full_name or u.username) for u in (defect.testers or []))
    developers_name = ", ".join((u.full_name or u.username) for u in (defect.developers or []))

    target_users = list(defect.assignees or [])
    if not target_users and event_type == "status_changed" and defect.reporter:
        target_users.append(defect.reporter)

    at_mentions = ""
    for user in target_users:
        if user.email:
            name = user.full_name or user.username
            at_mentions += f'<at email="{user.email}" name="{name}"></at> '

    severities = (await db.execute(select(DefectSeverityModel))).scalars().all()
    level_icons = {s.name: f"{hex_to_emoji(s.color)} {s.name}" for s in severities}

    states = (await db.execute(select(DefectStateModel))).scalars().all()
    status_icon_map = {"新建": "🆕", "已修复": "✅", "已完成": "🏁", "已关闭": "❌", "挂起": "⏳"}
    status_icons = {s.name: f"{status_icon_map.get(s.name, hex_to_emoji(s.color))} {s.name}" for s in states}

    extra = (config.extra_config or {}) if config else {}
    msg_format = extra.get("msg_format") or extra.get("format") or "text"
    custom_frontend_url = await get_tenant_frontend_url(defect.tenant_id, db)

    variables = {
        "编号": defect.defect_num or "N/A",
        "标题": defect.title,
        "状态": status_icons.get(defect.status, defect.status),
        "等级": level_icons.get(defect.severity, defect.severity),
        "创建时间": defect.created_at.strftime("%Y-%m-%d %H:%M:%S") if defect.created_at else "N/A",
        "创建人": reporter_name,
        "测试责任人": testers_name,
        "开发责任人": developers_name,
        "详情链接": f"{custom_frontend_url}/defects/{defect.defect_num or defect.id}",
        "当前责任人": at_mentions.strip(),
    }
    message_text = render_template(template_content, variables)

    is_custom_opened = bool(
        event_type == "defect_opened" and config and config.template_content and config.template_content.strip()
    )
    title_map = {
        "defect_created": "新缺陷创建",
        "defect_opened": "缺陷打开提醒" if is_custom_opened else "新缺陷创建",
        "status_changed": "缺陷状态变更",
        "manual_notify": "缺陷催办提醒",
    }
    msg_title = title_map.get(event_type, "缺陷通知")

    overrides: dict[str, Any] = {
        "feishu_keyword_prefix": "【缺陷】",
        "feishu_webhook_event_filter": event_type,
    }
    if msg_format == "interactive":
        overrides["feishu_webhook_card"] = build_defect_card_payload(
            defect, msg_title, message_text, frontend_url=custom_frontend_url
        )
    else:
        overrides["feishu_webhook_text"] = message_text

    # 兼容既有细粒度开关（若渠道仅配置了 defect_notification 总开关，也在 provider 外兜底筛选）
    await _dispatch_defect_feishu_webhook(
        db=db,
        tenant_id=defect.tenant_id,
        event_type=event_type,
        title=msg_title,
        summary=message_text,
        overrides=overrides,
    )


async def _dispatch_defect_feishu_webhook(
    *,
    db: AsyncSession,
    tenant_id: uuid.UUID,
    event_type: str,
    title: str,
    summary: str,
    overrides: dict[str, Any],
) -> None:
    """保持与原 NotificationService 100% 一致的细粒度事件/总开关订阅过滤语义"""
    from app.modules.notification_center.webhook import (
        list_enabled_webhook_channels,
        send_feishu_interactive_card,
        send_feishu_webhook_text,
    )

    channels = await list_enabled_webhook_channels(db, tenant_id, channel_type="feishu")
    fine_events = ("defect_created", "status_changed", "defect_opened", "manual_notify", "todo_reminder")
    for ch in channels:
        ch_events = ch.events or []
        has_fine = any(sub in ch_events for sub in fine_events)
        subscribed = (event_type in ch_events) if has_fine else ("defect_notification" in ch_events)
        if not subscribed:
            continue
        card = overrides.get("feishu_webhook_card")
        if card is not None:
            await send_feishu_interactive_card(ch.webhook, card, secret=ch.secret)
        else:
            await send_feishu_webhook_text(
                ch.webhook,
                str(overrides.get("feishu_webhook_text") or summary),
                title=title,
                keyword_prefix=str(overrides.get("feishu_keyword_prefix", "【缺陷】")),
                secret=ch.secret,
            )


async def send_tenant_todo_summaries(
    db: AsyncSession | None = None,
    tenant_id: uuid.UUID | None = None,
) -> None:
    """租户每日缺陷待办汇总（供定时任务与原 NotificationService shim 复用）"""
    if db is None:
        async with async_session_factory() as session:
            return await send_tenant_todo_summaries(session, tenant_id)

    stmt = select(DefectNotificationConfigModel).where(
        DefectNotificationConfigModel.event_type == "todo_reminder",
        DefectNotificationConfigModel.enabled.is_(True),
    )
    if tenant_id:
        stmt = stmt.where(DefectNotificationConfigModel.tenant_id == tenant_id)

    configs = (await db.execute(stmt)).scalars().all()
    for config in configs:
        tid = config.tenant_id
        extra = config.extra_config or {}
        msg_format = extra.get("msg_format") or extra.get("format") or "text"

        open_states = list(
            (
                await db.execute(
                    select(DefectStateModel.name).where(
                        DefectStateModel.tenant_id == tid,
                        DefectStateModel.is_closed.is_(False),
                    )
                )
            )
            .scalars()
            .all()
        )
        if not open_states:
            continue

        all_open_defects = (
            await db.execute(
                select(DefectModel)
                .where(DefectModel.tenant_id == tid, DefectModel.status.in_(open_states))
                .options(selectinload(DefectModel.assignees))
            )
        ).scalars().all()
        if not all_open_defects:
            continue

        user_counts: dict[uuid.UUID, dict[str, Any]] = {}
        for d in all_open_defects:
            for user in (d.assignees or []):
                entry = user_counts.setdefault(
                    user.id,
                    {
                        "name": user.full_name or user.username,
                        "email": user.email,
                        "count": 0,
                        "status_counts": {},
                    },
                )
                entry["count"] += 1
                entry["status_counts"][d.status] = entry["status_counts"].get(d.status, 0) + 1
        if not user_counts:
            continue

        prefs = {
            p.user_id: p.todo_reminder_enabled
            for p in (
                await db.execute(
                    select(UserDefectPreferenceModel).where(
                        UserDefectPreferenceModel.tenant_id == tid,
                        UserDefectPreferenceModel.user_id.in_(list(user_counts.keys())),
                    )
                )
            )
            .scalars()
            .all()
        }

        final_summaries: list[str] = []
        for uid, info in user_counts.items():
            if prefs.get(uid, True):
                at_tag = (
                    f'<at email="{info["email"]}" name="{info["name"]}"></at>'
                    if info["email"]
                    else info["name"]
                )
                details = "，".join(
                    f"{st} {ct}条"
                    for st, ct in sorted(info["status_counts"].items(), key=lambda x: x[1], reverse=True)
                )
                final_summaries.append(f"{at_tag} (共{info['count']}条：{details})")
        if not final_summaries:
            continue

        template = config.template_content or DEFAULT_TEMPLATES["todo_reminder"]
        message_text = render_template(template, {"汇总列表": "\n".join(final_summaries)})

        overrides: dict[str, Any] = {"feishu_keyword_prefix": "【缺陷】"}
        if msg_format == "interactive":
            overrides["feishu_webhook_card"] = {
                "header": {"title": {"tag": "plain_text", "content": "【缺陷】每日待办汇总"}, "template": "blue"},
                "elements": [{"tag": "div", "text": {"tag": "lark_md", "content": message_text}}],
            }
        else:
            overrides["feishu_webhook_text"] = message_text

        await _dispatch_defect_feishu_webhook(
            db=db,
            tenant_id=tid,
            event_type="todo_reminder",
            title="每日待办汇总",
            summary=message_text,
            overrides=overrides,
        )


async def check_and_send_defect_summaries_job() -> None:
    """每分钟定时检查各租户缺陷待办汇总（由 work_items.register_schedulers 自注册至 APScheduler）"""
    now = datetime.now(SHANGHAI_TZ)
    current_time_str = now.strftime("%H:%M")
    lock_key = f"scheduler:lock:defect_summary:{current_time_str}"

    try:
        is_locked = await redis_client.set(lock_key, "1", ex=60, nx=True)
        if not is_locked:
            return
    except Exception as exc:
        logger.warning("Redis lock failed for defect summary scheduler: %s", exc)
        fallback_lock_dir = os.path.join(
            tempfile.gettempdir(), f"novadev_summary_lock_{current_time_str.replace(':', '')}"
        )
        try:
            os.makedirs(fallback_lock_dir)
        except FileExistsError:
            return
        except Exception:
            pass

    async with async_session_factory() as db:
        configs = (
            await db.execute(
                select(DefectNotificationConfigModel).where(
                    DefectNotificationConfigModel.event_type == "todo_reminder",
                    DefectNotificationConfigModel.enabled.is_(True),
                )
            )
        ).scalars().all()
        for config in configs:
            scheduled_time = (config.extra_config or {}).get("time", "09:00")
            if scheduled_time == current_time_str:
                logger.info("Triggering daily defect summary for tenant %s", config.tenant_id)
                asyncio.create_task(send_tenant_todo_summaries(tenant_id=config.tenant_id))


# ===========================================================================
# EventBus 订阅处理器（严格独立短事务会话 + 纯快照载荷 + 走 notification_center）
# ===========================================================================

async def handle_defect_created_in_app(event: DefectCreatedEvent) -> None:
    if not event.assignee_ids:
        return
    async with async_session_factory() as db:
        await notification_center.send(
            db,
            NotificationMessage(
                tenant_id=event.tenant_id,
                source="defect",
                event_type="assign",
                recipients=list(event.assignee_ids),
                actor_id=event.actor_id,
                channels=("in_app",),
                title=f"缺陷指派给您: {event.defect_num}",
                summary=f"{event.actor_name} 创建了缺陷 [{event.title}] 并指派给您处理",
                link_type="defect",
                link_id=event.defect_num,
            ),
        )
        await db.commit()


async def handle_defect_created_external(event: DefectCreatedEvent) -> None:
    async with async_session_factory() as db:
        defect = await _load_defect_for_notify(db, event.defect_id, event.tenant_id)
        if defect is not None:
            await trigger_defect_webhook_notification(defect, "defect_created", db)
        await notification_center.send(
            db,
            NotificationMessage(
                tenant_id=event.tenant_id,
                source="defect",
                event_type="defect_assign",
                recipients=list(event.assignee_ids),
                actor_id=event.actor_id,
                channels=("feishu_dm",),
                title=f"缺陷指派: [{event.defect_num}] {event.title}",
                summary=f"状态: {event.status} | 级别: {event.severity}",
                link_type="defect",
                link_id=str(event.defect_id),
                channel_overrides={"feishu_dm_mode": "defect_single", "defect_id": str(event.defect_id)},
            ),
        )
        await db.commit()


async def handle_defect_updated_in_app(event: DefectUpdatedEvent) -> None:
    if not event.assignee_changed or not event.assignee_ids:
        return
    async with async_session_factory() as db:
        await notification_center.send(
            db,
            NotificationMessage(
                tenant_id=event.tenant_id,
                source="defect",
                event_type="assign",
                recipients=list(event.assignee_ids),
                actor_id=event.actor_id,
                channels=("in_app",),
                title=f"缺陷已重新指派给您: {event.defect_num}",
                summary=f"{event.actor_name} 将缺陷 [{event.title}] 指派给您处理",
                link_type="defect",
                link_id=event.defect_num,
            ),
        )
        await db.commit()


async def handle_defect_updated_external(event: DefectUpdatedEvent) -> None:
    if not event.assignee_changed:
        return
    async with async_session_factory() as db:
        defect = await _load_defect_for_notify(db, event.defect_id, event.tenant_id)
        if defect is not None:
            await trigger_defect_webhook_notification(defect, "manual_notify", db)
        await notification_center.send(
            db,
            NotificationMessage(
                tenant_id=event.tenant_id,
                source="defect",
                event_type="defect_assign",
                recipients=list(event.assignee_ids),
                actor_id=event.actor_id,
                channels=("feishu_dm",),
                title=f"缺陷指派: [{event.defect_num}] {event.title}",
                summary=f"状态: {event.status} | 级别: {event.severity}",
                link_type="defect",
                link_id=str(event.defect_id),
                channel_overrides={"feishu_dm_mode": "defect_single", "defect_id": str(event.defect_id)},
            ),
        )
        await db.commit()


async def handle_defect_status_changed_in_app(event: DefectStatusChangedEvent) -> None:
    if not event.notify or not event.assignee_ids:
        return
    if event.old_status in ("新建", "打开") and event.new_status == "处理中" and not event.assignee_changed:
        return
    is_opened = event.old_status == "新建" and event.new_status == "打开"
    async with async_session_factory() as db:
        await notification_center.send(
            db,
            NotificationMessage(
                tenant_id=event.tenant_id,
                source="defect",
                event_type="defect_opened" if is_opened else "status_change",
                recipients=list(event.assignee_ids),
                actor_id=event.actor_id,
                channels=("in_app",),
                title=(
                    f"缺陷指派给您: {event.defect_num}"
                    if is_opened
                    else f"缺陷状态变更: {event.defect_num}"
                ),
                summary=(
                    f"{event.actor_name} 创建了缺陷 [{event.title}] 并指派给您处理"
                    if is_opened
                    else f"{event.actor_name} 将缺陷 [{event.title}] 的状态由「{event.old_status}」变更为「{event.new_status}」，指派给您处理。"
                ),
                link_type="defect",
                link_id=event.defect_num,
            ),
        )
        await db.commit()


async def handle_defect_status_changed_external(event: DefectStatusChangedEvent) -> None:
    if not event.notify:
        return
    if event.old_status in ("新建", "打开") and event.new_status == "处理中" and not event.assignee_changed:
        return
    webhook_event = "defect_opened" if (event.old_status == "新建" and event.new_status == "打开") else "status_changed"
    async with async_session_factory() as db:
        defect = await _load_defect_for_notify(db, event.defect_id, event.tenant_id)
        if defect is not None:
            await trigger_defect_webhook_notification(defect, webhook_event, db)
        if event.assignee_changed and event.assignee_ids:
            await notification_center.send(
                db,
                NotificationMessage(
                    tenant_id=event.tenant_id,
                    source="defect",
                    event_type="defect_assign",
                    recipients=list(event.assignee_ids),
                    actor_id=event.actor_id,
                    channels=("feishu_dm",),
                    title=f"缺陷状态变更指派: [{event.defect_num}] {event.title}",
                    summary=f"状态: {event.old_status} → {event.new_status}",
                    link_type="defect",
                    link_id=str(event.defect_id),
                    channel_overrides={"feishu_dm_mode": "defect_single", "defect_id": str(event.defect_id)},
                ),
            )
            await db.commit()


async def handle_defect_batch_in_app(event: DefectBatchAssignedEvent) -> None:
    if not event.items:
        return
    async with async_session_factory() as db:
        for item in event.items:
            if not item.assignee_ids:
                continue
            if item.status_changed:
                title = f"缺陷状态变更: {item.defect_num}"
                summary = f"{event.actor_name} 将缺陷 [{item.title}] 的状态由「{item.old_status}」变更为「{item.new_status}」"
            elif item.assignee_changed:
                title = f"缺陷已重新指派给您: {item.defect_num}"
                summary = f"{event.actor_name} 将缺陷 [{item.title}] 指派给您处理"
            else:
                continue
            await notification_center.send(
                db,
                NotificationMessage(
                    tenant_id=event.tenant_id,
                    source="defect",
                    event_type="assign",
                    recipients=list(item.assignee_ids),
                    actor_id=event.actor_id,
                    channels=("in_app",),
                    title=title,
                    summary=summary,
                    link_type="defect",
                    link_id=item.defect_num,
                ),
            )
        await db.commit()


async def handle_defect_batch_external(event: DefectBatchAssignedEvent) -> None:
    assigned_items = [item for item in event.items if item.assignee_changed and item.assignee_ids]
    if not assigned_items:
        return
    assigned_ids = [str(item.defect_id) for item in assigned_items]
    recipient_ids: list[uuid.UUID] = []
    seen_recipients: set[uuid.UUID] = set()
    for item in assigned_items:
        for uid in item.assignee_ids:
            if uid not in seen_recipients:
                seen_recipients.add(uid)
                recipient_ids.append(uid)

    async with async_session_factory() as db:
        await notification_center.send(
            db,
            NotificationMessage(
                tenant_id=event.tenant_id,
                source="defect",
                event_type="defect_batch_assign",
                recipients=recipient_ids,
                actor_id=event.actor_id,
                channels=("feishu_dm",),
                title=f"批量缺陷指派（{len(assigned_ids)} 条）",
                summary=f"{event.actor_name} 执行了{event.action_label}，涉及 {len(assigned_ids)} 条缺陷，请及时跟进处理。",
                link_type="defect",
                channel_overrides={
                    "feishu_dm_mode": "defect_batch",
                    "defect_ids": assigned_ids,
                    "action_label": event.action_label,
                },
            ),
        )
        await db.commit()


async def handle_defect_comment_in_app(event: DefectCommentCreatedEvent) -> None:
    async with async_session_factory() as db:
        if not event.is_edit and event.replied_user_id and event.replied_user_id != event.actor_id:
            await notification_center.send(
                db,
                NotificationMessage(
                    tenant_id=event.tenant_id,
                    source="defect",
                    event_type="comment_mention",
                    recipients=[event.replied_user_id],
                    actor_id=event.actor_id,
                    channels=("in_app",),
                    title=f"缺陷评论新回复: {event.defect_num}",
                    summary=f"{event.actor_name} 回复了您在缺陷 [{event.defect_title}] 中的评论",
                    link_type="defect",
                    link_id=event.defect_num,
                ),
            )

        if event.mentioned_user_ids:
            await notification_center.send(
                db,
                NotificationMessage(
                    tenant_id=event.tenant_id,
                    source="defect",
                    event_type="comment_mention",
                    recipients=list(event.mentioned_user_ids),
                    actor_id=event.actor_id,
                    channels=("in_app",),
                    title="有人在评论中提到了您",
                    summary=f"{event.actor_name} 在缺陷 [{event.defect_num}] 的评论中@了您：\n{event.comment_snippet}",
                    link_type="defect",
                    link_id=event.defect_num,
                ),
            )
        await db.commit()
