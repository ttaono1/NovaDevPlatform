"""
独立通知中心模型（L0-C）

严守依赖红线：零导入 ai_platform 或任意 L1 业务域模型。
"""

from __future__ import annotations

from sqlalchemy import Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel
from app.models.notification import InAppNotification, UserNotificationSetting


class NotificationDeliveryLog(BaseModel):
    """全通道统一投递审计日志（站内信 / 飞书群 / 飞书私聊 / 企微 / 钉钉 / 邮件）"""

    __tablename__ = "notification_delivery_logs"
    __table_args__ = (
        Index("ix_notif_delivery_tenant_time", "tenant_id", "created_at"),
        Index("ix_notif_delivery_channel_status", "tenant_id", "channel", "status"),
    )

    channel: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        comment="通道: in_app | feishu_webhook | feishu_dm | wechat_webhook | dingtalk_webhook | email",
    )
    source: Mapped[str] = mapped_column(String(50), nullable=False, default="system", comment="来源模块")
    event_type: Mapped[str] = mapped_column(String(64), nullable=False, default="generic", comment="业务事件类型")
    title: Mapped[str] = mapped_column(String(200), nullable=False, default="", comment="通知标题")
    recipient_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="目标接收人数")
    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="sent",
        comment="投递状态: sent | failed | skipped | deduped",
    )
    dedup_key: Mapped[str | None] = mapped_column(String(200), nullable=True, comment="幂等去重键")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True, comment="失败原因摘要")
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="投递耗时(ms)")
    extra_meta: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, comment="扩展诊断元数据")


__all__ = ["InAppNotification", "UserNotificationSetting", "NotificationDeliveryLog"]
