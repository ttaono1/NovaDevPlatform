"""
站内通知 Pydantic Schema
"""

import uuid
from typing import Optional, List
from datetime import datetime
from pydantic import BaseModel


# ============== 通知条目 ==============

class NotificationRead(BaseModel):
    id: uuid.UUID
    source: str
    type: str
    title: str
    content: str
    is_read: bool
    link_type: Optional[str] = None
    link_id: Optional[str] = None
    sender_name: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True


class NotificationListResponse(BaseModel):
    items: List[NotificationRead]
    total: int
    unread_count: int


class UnreadCountResponse(BaseModel):
    count: int
    enabled: bool  # 系统是否开启了消息中心功能


# ============== 用户偏好 ==============

class UserNotificationSettingRead(BaseModel):
    preferences: dict

    class Config:
        from_attributes = True


class UserNotificationSettingUpdate(BaseModel):
    preferences: dict


# ============== 系统通知发送 (管理员) ==============

class SystemNotificationCreate(BaseModel):
    title: str
    content: str
    recipient_ids: Optional[List[uuid.UUID]] = None  # None = 全体用户


# ============== 全局功能开关 (管理员配置中心) ==============

class NotificationFeatureConfig(BaseModel):
    """消息中心全局开关"""
    enabled: bool
    description: Optional[str] = None
