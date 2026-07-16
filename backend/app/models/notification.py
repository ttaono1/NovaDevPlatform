"""
站内通知模型

包含:
- InAppNotification: 站内通知记录
- UserNotificationSetting: 用户通知偏好设置
"""

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, ForeignKey, String, Text, Index
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel

if TYPE_CHECKING:
    from app.models.user import User


class InAppNotification(BaseModel):
    """站内通知"""
    __tablename__ = "in_app_notifications"

    # 接收人（强制）
    recipient_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="接收人 user_id",
    )
    # 发送人（系统通知为 NULL）
    sender_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="发送人 user_id，系统通知为 NULL",
    )
    # 来源模块: defect / api_test / system
    source: Mapped[str] = mapped_column(
        String(50), nullable=False, index=True,
        comment="来源模块: defect/api_test/system",
    )
    # 通知类型: assign / comment_mention / status_change / announcement
    type: Mapped[str] = mapped_column(
        String(50), nullable=False, index=True,
        comment="通知类型: assign/comment_mention/status_change/announcement",
    )
    # 标题
    title: Mapped[str] = mapped_column(
        String(200), nullable=False, comment="通知标题"
    )
    # 内容摘要
    content: Mapped[str] = mapped_column(
        Text, nullable=False, comment="通知内容摘要"
    )
    # 已读状态
    is_read: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False, comment="是否已读"
    )
    # 跳转链接信息
    link_type: Mapped[str | None] = mapped_column(
        String(50), nullable=True, comment="关联业务类型: defect/case/execution"
    )
    link_id: Mapped[str | None] = mapped_column(
        String(100), nullable=True, comment="关联业务 ID 或编号"
    )
    # 扩展数据
    extra_data: Mapped[dict | None] = mapped_column(
        JSONB, nullable=True, comment="扩展数据"
    )

    # 关系
    recipient: Mapped["User"] = relationship(
        "User", foreign_keys=[recipient_id], lazy="selectin"
    )
    sender: Mapped["User | None"] = relationship(
        "User", foreign_keys=[sender_id], lazy="selectin"
    )

    __table_args__ = (
        Index("ix_notif_recipient_read", "recipient_id", "is_read"),
        Index("ix_notif_recipient_created", "recipient_id", "created_at"),
        Index("ix_notif_source_type", "source", "type"),
        Index("ix_notif_tenant", "tenant_id"),
    )


class UserNotificationSetting(BaseModel):
    """用户通知偏好设置"""
    __tablename__ = "user_notification_settings"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="用户 ID",
    )
    # 偏好 JSONB，key 格式: "source:type" 或特殊 key
    # 示例:
    # {
    #   "defect:assign": true,
    #   "defect:comment_mention": true,
    #   "defect:status_change": false,
    #   "toast_enabled": true,
    #   "system:announcement": true  <- 后端强制忽略用户设置，始终送达
    # }
    preferences: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict,
        comment="通知偏好 JSON 配置",
    )

    __table_args__ = (
        Index("ix_user_notif_setting_tenant_user", "tenant_id", "user_id", unique=True),
        Index("ix_user_notif_setting_user_id", "user_id"),
    )
