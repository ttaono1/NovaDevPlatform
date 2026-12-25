"""
独立通知中心 API（/api/v1/notifications/* — 归属 notification_center L0-C）

100% 兼容既有站内通知全部路由，新增：
- GET /deliveries：全通道统一投递审计日志查询（支持按 channel / status / source 筛选）
- GET /channels/supported：返回当前已注册的多通道能力元信息
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import check_permission, get_current_user
from app.core.database import get_async_session
from app.models.notification import InAppNotification
from app.models.user import User
from app.modules.notification_center.facade import notification_center
from app.modules.notification_center.models import NotificationDeliveryLog
from app.schemas.notification import (
    NotificationFeatureConfig,
    NotificationListResponse,
    NotificationRead,
    SystemNotificationCreate,
    UnreadCountResponse,
    UserNotificationSettingRead,
    UserNotificationSettingUpdate,
)
from app.services.in_app_notification_service import (
    InAppNotificationService,
    get_notification_feature_enabled,
    set_notification_feature_enabled,
)

router = APIRouter()


class DeliveryLogRead(BaseModel):
    id: uuid.UUID
    channel: str
    source: str
    event_type: str
    title: str
    recipient_count: int
    status: str
    dedup_key: str | None = None
    error_message: str | None = None
    latency_ms: int
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class DeliveryLogListResponse(BaseModel):
    items: list[DeliveryLogRead]
    total: int


def _to_read(notif: InAppNotification) -> NotificationRead:
    sender_name = None
    if notif.sender:
        sender_name = notif.sender.full_name or notif.sender.username
    return NotificationRead(
        id=notif.id,
        source=notif.source,
        type=notif.type,
        title=notif.title,
        content=notif.content,
        is_read=notif.is_read,
        link_type=notif.link_type,
        link_id=notif.link_id,
        sender_name=sender_name,
        created_at=notif.created_at,
    )


# ===========================================================================
# 固定路径路由 —— 必须在 /{notification_id} 之前声明
# ===========================================================================

@router.get("/unread-count", response_model=UnreadCountResponse)
async def get_unread_count(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    enabled = await get_notification_feature_enabled()
    if not enabled:
        return {"count": 0, "enabled": False}
    count = await InAppNotificationService.get_unread_count(db, current_user.id, current_user.tenant_id)
    return {"count": count, "enabled": True}


@router.put("/read-all", status_code=status.HTTP_200_OK)
async def mark_all_as_read(
    source: Optional[str] = Query(None, description="仅标记指定来源的通知"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    count = await InAppNotificationService.mark_all_as_read(
        db, current_user.id, current_user.tenant_id, source
    )
    await db.commit()
    return {"status": "ok", "affected": count}


@router.get("/settings", response_model=UserNotificationSettingRead)
async def get_notification_settings(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    setting = await InAppNotificationService.get_or_create_setting(
        db, current_user.id, current_user.tenant_id
    )
    await db.commit()
    return setting


@router.put("/settings", response_model=UserNotificationSettingRead)
async def update_notification_settings(
    data: UserNotificationSettingUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    setting = await InAppNotificationService.get_or_create_setting(
        db, current_user.id, current_user.tenant_id
    )
    prefs = data.preferences.copy()
    prefs["system:announcement"] = True
    setting.preferences = prefs
    await db.commit()
    await db.refresh(setting)
    return setting


@router.post("/system", status_code=status.HTTP_201_CREATED)
async def send_system_notification(
    data: SystemNotificationCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    if not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="仅超级管理员可发送系统通知")

    if data.recipient_ids:
        recipients = data.recipient_ids
    else:
        res = await db.execute(
            select(User.id).where(
                User.tenant_id == current_user.tenant_id,
                User.is_active == True,  # noqa: E712
                User.is_deleted == False,  # noqa: E712
            )
        )
        recipients = [row[0] for row in res.fetchall()]

    created = await InAppNotificationService.notify(
        db=db,
        tenant_id=current_user.tenant_id,
        source="system",
        type_="announcement",
        recipients=recipients,
        title=data.title,
        content=data.content,
        sender_id=current_user.id,
        force=True,
    )
    await db.commit()
    return {"status": "ok", "sent_to": len(created)}


@router.get("/feature-config", response_model=NotificationFeatureConfig)
async def get_feature_config(
    current_user: User = Depends(get_current_user),
) -> Any:
    enabled = await get_notification_feature_enabled()
    return {"enabled": enabled, "description": "消息中心功能全局开关，关闭后所有用户无法使用站内通知"}


@router.put("/feature-config", response_model=NotificationFeatureConfig)
async def update_feature_config(
    data: NotificationFeatureConfig,
    current_user: User = Depends(get_current_user),
) -> Any:
    if not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="仅超级管理员可配置消息中心开关")
    await set_notification_feature_enabled(data.enabled)
    return {"enabled": data.enabled, "description": "消息中心功能全局开关"}


@router.get("/channels/supported")
async def list_supported_channels(
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """返回当前通知中心已注册的全部投递通道列表"""
    labels = {
        "in_app": "站内信",
        "feishu_webhook": "飞书群机器人 Webhook",
        "feishu_dm": "飞书 1v1 机器人私聊",
        "wechat_webhook": "企业微信群机器人",
        "dingtalk_webhook": "钉钉群机器人（支持加签）",
        "email": "SMTP 邮件",
    }
    codes = notification_center.list_channels()
    return {
        "channels": [{"code": c, "label": labels.get(c, c)} for c in codes],
    }


@router.get("/deliveries", response_model=DeliveryLogListResponse)
async def list_delivery_logs(
    channel: Optional[str] = Query(None),
    status_filter: Optional[str] = Query(None, alias="status"),
    source: Optional[str] = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(30, ge=1, le=200),
    current_user: User = Depends(check_permission("config:notify:view")),
    db: AsyncSession = Depends(get_async_session),
) -> DeliveryLogListResponse:
    """分页查询全通道统一投递审计日志"""
    where = [NotificationDeliveryLog.tenant_id == current_user.tenant_id]
    if channel:
        where.append(NotificationDeliveryLog.channel == channel.strip())
    if status_filter:
        where.append(NotificationDeliveryLog.status == status_filter.strip())
    if source:
        where.append(NotificationDeliveryLog.source == source.strip())

    total = (
        await db.execute(select(func.count()).select_from(NotificationDeliveryLog).where(*where))
    ).scalar_one()
    rows = (
        await db.execute(
            select(NotificationDeliveryLog)
            .where(*where)
            .order_by(NotificationDeliveryLog.created_at.desc())
            .offset(skip)
            .limit(limit)
        )
    ).scalars().all()
    return DeliveryLogListResponse(items=[DeliveryLogRead.model_validate(r) for r in rows], total=total)


# ===========================================================================
# 通知列表 (GET /) 与单条操作
# ===========================================================================

@router.get("", response_model=NotificationListResponse)
async def list_notifications(
    source: Optional[str] = Query(None, description="来源模块筛选: defect/system"),
    is_read: Optional[bool] = Query(None, description="已读状态筛选"),
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    enabled = await get_notification_feature_enabled()
    if not enabled:
        return {"items": [], "total": 0, "unread_count": 0}

    base_where = [
        InAppNotification.recipient_id == current_user.id,
        InAppNotification.tenant_id == current_user.tenant_id,
    ]
    if source:
        base_where.append(InAppNotification.source == source)
    if is_read is not None:
        base_where.append(InAppNotification.is_read == is_read)

    total = (await db.execute(select(func.count()).select_from(InAppNotification).where(*base_where))).scalar_one()
    unread_count = await InAppNotificationService.get_unread_count(db, current_user.id, current_user.tenant_id)

    stmt = (
        select(InAppNotification)
        .where(*base_where)
        .options(
            selectinload(InAppNotification.sender),
            selectinload(InAppNotification.recipient),
        )
        .order_by(InAppNotification.created_at.desc())
        .offset(skip)
        .limit(limit)
    )
    items = (await db.execute(stmt)).scalars().all()
    return {
        "items": [_to_read(n) for n in items],
        "total": total,
        "unread_count": unread_count,
    }


@router.put("/{notification_id}/read", status_code=status.HTTP_200_OK)
async def mark_as_read(
    notification_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    ok = await InAppNotificationService.mark_as_read(db, notification_id, current_user.id)
    if not ok:
        raise HTTPException(status_code=404, detail="通知不存在或无权操作")
    await db.commit()
    return {"status": "ok"}


@router.delete("/{notification_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_notification(
    notification_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> None:
    notif = await db.get(InAppNotification, notification_id)
    if not notif or notif.recipient_id != current_user.id or notif.tenant_id != current_user.tenant_id:
        raise HTTPException(status_code=404, detail="通知不存在或无权操作")
    await db.delete(notif)
    await db.commit()
