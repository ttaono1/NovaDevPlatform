"""
飞书与通用 IM 双向集成模型（对应迁移 v69）

包含：
1. AIUserImBinding：平台用户与飞书 open_id 1:1 绑定（支持按邮箱/手机号自动匹配与管理员手工锁定）
2. AIImEvent：入站消息与卡片回调事件幂等去重表（UNIQUE(tenant_id, channel, event_id)）
3. AIFeishuUserToken：个人飞书文档 OAuth 授权加密托管表（支持单飞刷新且网络超时不踢出授权）
4. AINotificationDelivery：1v1 私聊投递追踪、逾期/日报去重与高频变更降噪聚合窗口记录
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel


class AIUserImBinding(BaseModel):
    """用户与飞书/钉钉账号 1:1 映射表"""

    __tablename__ = "ai_user_im_bindings"
    __table_args__ = (
        UniqueConstraint("tenant_id", "channel", "user_id", name="uq_ai_im_bind_tenant_chan_user"),
        UniqueConstraint("tenant_id", "channel", "open_id", name="uq_ai_im_bind_tenant_chan_openid"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True, comment="平台用户 ID"
    )
    channel: Mapped[str] = mapped_column(String(24), nullable=False, default="feishu", comment="渠道: feishu | dingtalk")
    open_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True, comment="飞书 open_id / 钉钉 userid")
    union_id: Mapped[str | None] = mapped_column(String(128), nullable=True, comment="飞书 union_id")
    external_user_id: Mapped[str | None] = mapped_column(String(128), nullable=True, comment="飞书企业内 user_id")
    display_name: Mapped[str | None] = mapped_column(String(100), nullable=True, comment="IM 显示姓名")
    bind_method: Mapped[str] = mapped_column(
        String(16), nullable=False, default="auto", comment="绑定来源: auto(自动匹配) | manual(管理员锁定，不被auto覆盖)"
    )
    bound_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, comment="操作管理员 ID"
    )
    notify_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, comment="个人是否开启 IM 私聊通知")
    preference_overrides: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, comment="个人事件开关覆盖 {defect_assign: true, daily_digest: true, ...}"
    )


class AIImEvent(BaseModel):
    """入站消息与卡片交互事件幂等去重日志"""

    __tablename__ = "ai_im_events"
    __table_args__ = (
        UniqueConstraint("tenant_id", "channel", "event_id", name="uq_ai_im_events_tenant_chan_evid"),
        Index("ix_ai_im_events_openid_time", "tenant_id", "open_id", "created_at"),
    )

    channel: Mapped[str] = mapped_column(String(24), nullable=False, default="feishu", comment="渠道")
    event_id: Mapped[str] = mapped_column(String(128), nullable=False, comment="飞书 header.event_id 或卡片 action token")
    event_type: Mapped[str] = mapped_column(
        String(64), nullable=False, comment="事件类型: im.message.receive_v1 | card.action.trigger"
    )
    open_id: Mapped[str | None] = mapped_column(String(128), nullable=True, comment="触发人 open_id")
    chat_id: Mapped[str | None] = mapped_column(String(128), nullable=True, comment="所在会话 chat_id")
    message_id: Mapped[str | None] = mapped_column(String(128), nullable=True, comment="关联飞书 message_id")
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, comment="映射到的本地用户 ID"
    )
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, comment="脱敏后的事件摘要")
    handled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, comment="是否已处理完成")
    result: Mapped[str | None] = mapped_column(String(300), nullable=True, comment="处理结果摘要")


class AIFeishuUserToken(BaseModel):
    """飞书文档个人身份 OAuth 令牌（AES-256-GCM + AAD 绑定 user_id 加密存储）"""

    __tablename__ = "ai_feishu_user_tokens"
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id", name="uq_ai_feishu_utok_tenant_user"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, comment="用户 ID"
    )
    open_id: Mapped[str | None] = mapped_column(String(128), nullable=True, comment="授权飞书 open_id")
    access_token_enc: Mapped[str] = mapped_column(Text, nullable=False, comment="加密 user_access_token")
    refresh_token_enc: Mapped[str] = mapped_column(Text, nullable=False, comment="加密 refresh_token")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, comment="access_token 过期时间")
    refresh_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="refresh_token 过期时间"
    )
    scopes: Mapped[str] = mapped_column(String(500), nullable=False, default="", comment="已授权 Scope 列表")


class AINotificationDelivery(BaseModel):
    """
    1v1 私聊卡片投递追踪、逾期/日报幂等去重与降噪聚合记录
    - `dedup_key` 示例：`due:defect:<id>:overdue` 或 `daily_digest:<user_id>:2026-12-22`
    - `message_id` 保存飞书返回的 `om_xxx`，供卡片回调后原地 `im.v1.message.patch` 刷新按钮状态
    """

    __tablename__ = "ai_notification_deliveries"
    __table_args__ = (
        UniqueConstraint("tenant_id", "dedup_key", name="uq_ai_notif_deliv_tenant_dedup"),
        Index("ix_ai_notif_deliv_msg_id", "message_id"),
        Index("ix_ai_notif_deliv_user_cat", "tenant_id", "user_id", "event_category", "created_at"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, comment="接收责任人用户 ID"
    )
    channel: Mapped[str] = mapped_column(String(24), nullable=False, default="feishu", comment="投递渠道")
    event_category: Mapped[str] = mapped_column(
        String(48),
        nullable=False,
        comment="类别: defect_assign | due_pre | due_overdue | daily_digest | self_healing_verify | exec_failed | claude_batch",
    )
    ref_type: Mapped[str | None] = mapped_column(String(32), nullable=True, comment="关联实体类型")
    ref_id: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="关联实体 ID")
    dedup_key: Mapped[str] = mapped_column(String(200), nullable=False, comment="幂等去重键")
    message_id: Mapped[str | None] = mapped_column(String(128), nullable=True, comment="飞书私聊消息 message_id(om_xxx)")
    aggregated_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1, comment="聚合窗口内合并次数")
    card_context: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, comment="卡片渲染上下文快照(用于回调原地Patch)")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="sent", comment="状态: sent | actioned | failed")
