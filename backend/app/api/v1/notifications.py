"""
站内通知 API

包含:
- 通知列表 / 未读计数
- 标记已读（单条 / 全部）
- 删除通知
- 用户通知偏好管理
- 管理员发送系统通知
- 管理员配置消息中心全局开关
"""

import uuid
from typing import Any, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select, func, and_, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import get_async_session
from app.api.deps import get_current_user
from app.models.user import User
from app.models.notification import InAppNotification, UserNotificationSetting
from app.schemas.notification import (
    NotificationRead, NotificationListResponse, UnreadCountResponse,
    UserNotificationSettingRead, UserNotificationSettingUpdate,
    SystemNotificationCreate, NotificationFeatureConfig,
)
from app.services.in_app_notification_service import (
    InAppNotificationService,
    get_notification_feature_enabled,
    set_notification_feature_enabled,
)

router = APIRouter()


def _to_read(notif: InAppNotification) -> NotificationRead:
    """将模型转换为 Schema，自动填充 sender_name"""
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
# 固定路径路由 —— 必须在含路径参数的路由之前声明，避免路由匹配冲突
# ===========================================================================

# ---------------------------------------------------------------------------
# 未读数量 (轮询接口，轻量)
# ---------------------------------------------------------------------------

@router.get("/unread-count", response_model=UnreadCountResponse)
async def get_unread_count(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """获取当前用户未读通知数量，同时返回功能是否启用"""
    enabled = await get_notification_feature_enabled()
    if not enabled:
        return {"count": 0, "enabled": False}

    count = await InAppNotificationService.get_unread_count(
        db, current_user.id, current_user.tenant_id
    )
    return {"count": count, "enabled": True}


# ---------------------------------------------------------------------------
# 全部标记已读（PUT /read-all 必须在 PUT /{notification_id}/read 之前）
# ---------------------------------------------------------------------------

@router.put("/read-all", status_code=status.HTTP_200_OK)
async def mark_all_as_read(
    source: Optional[str] = Query(None, description="仅标记指定来源的通知"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """全部标记为已读"""
    count = await InAppNotificationService.mark_all_as_read(
        db, current_user.id, current_user.tenant_id, source
    )
    await db.commit()
    return {"status": "ok", "affected": count}


# ---------------------------------------------------------------------------
# 用户通知偏好
# ---------------------------------------------------------------------------

@router.get("/settings", response_model=UserNotificationSettingRead)
async def get_notification_settings(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """获取当前用户通知偏好设置"""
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
    """更新当前用户通知偏好设置"""
    setting = await InAppNotificationService.get_or_create_setting(
        db, current_user.id, current_user.tenant_id
    )
    # 系统公告强制忽略用户设置（后端确保始终为 true）
    prefs = data.preferences.copy()
    prefs["system:announcement"] = True
    setting.preferences = prefs
    await db.commit()
    await db.refresh(setting)
    return setting


# ---------------------------------------------------------------------------
# 管理员: 发送系统通知
# ---------------------------------------------------------------------------

@router.post("/system", status_code=status.HTTP_201_CREATED)
async def send_system_notification(
    data: SystemNotificationCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """
    发送系统通知（仅管理员）。
    recipient_ids=None 表示发送给租户内所有活跃用户。
    """
    if not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="仅超级管理员可发送系统通知")

    if data.recipient_ids:
        recipients = data.recipient_ids
    else:
        # 全员发送：查询租户内所有活跃用户
        from app.models.user import User as UserModel
        res = await db.execute(
            select(UserModel.id).where(
                UserModel.tenant_id == current_user.tenant_id,
                UserModel.is_active == True,
                UserModel.is_deleted == False,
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
        force=True,  # 系统通知强制送达
    )
    await db.commit()
    return {"status": "ok", "sent_to": len(created)}


# ---------------------------------------------------------------------------
# 管理员: 消息中心全局开关
# ---------------------------------------------------------------------------

@router.get("/feature-config", response_model=NotificationFeatureConfig)
async def get_feature_config(
    current_user: User = Depends(get_current_user),
) -> Any:
    """获取消息中心全局开关状态"""
    enabled = await get_notification_feature_enabled()
    return {"enabled": enabled, "description": "消息中心功能全局开关，关闭后所有用户无法使用站内通知"}


@router.put("/feature-config", response_model=NotificationFeatureConfig)
async def update_feature_config(
    data: NotificationFeatureConfig,
    current_user: User = Depends(get_current_user),
) -> Any:
    """更新消息中心全局开关（仅超级管理员）"""
    if not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="仅超级管理员可配置消息中心开关")
    await set_notification_feature_enabled(data.enabled)
    return {"enabled": data.enabled, "description": "消息中心功能全局开关"}


# ===========================================================================
# 通知列表 (GET /)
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
    """获取当前用户通知列表（分页）"""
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

    # 总数
    count_stmt = select(func.count()).select_from(InAppNotification).where(*base_where)
    total = (await db.execute(count_stmt)).scalar_one()

    # 未读数（不受 is_read 筛选影响）
    unread_count = await InAppNotificationService.get_unread_count(
        db, current_user.id, current_user.tenant_id
    )

    # 分页列表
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
    res = await db.execute(stmt)
    items = res.scalars().all()

    return {
        "items": [_to_read(n) for n in items],
        "total": total,
        "unread_count": unread_count,
    }


# ===========================================================================
# 含路径参数的路由 —— 放在最后，避免吞掉固定路径
# ===========================================================================

# ---------------------------------------------------------------------------
# 标记单条已读
# ---------------------------------------------------------------------------

@router.put("/{notification_id}/read", status_code=status.HTTP_200_OK)
async def mark_as_read(
    notification_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """标记单条通知为已读"""
    ok = await InAppNotificationService.mark_as_read(db, notification_id, current_user.id)
    if not ok:
        raise HTTPException(status_code=404, detail="通知不存在或无权操作")
    await db.commit()
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# 删除通知
# ---------------------------------------------------------------------------

@router.delete("/{notification_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_notification(
    notification_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> None:
    """删除单条通知（仅本人可删）"""
    notif = await db.get(InAppNotification, notification_id)
    if not notif or notif.recipient_id != current_user.id:
        raise HTTPException(status_code=404, detail="通知不存在或无权操作")
    await db.delete(notif)
    await db.commit()
