"""
L0-B 配置与数据中心核心模型（FeishuIntegrationConfig 从 api_test_integration_config 纠偏归位）
"""

from __future__ import annotations

from typing import Optional

from sqlalchemy import Boolean, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel


class FeishuIntegrationConfig(BaseModel):
    """飞书独立自建应用与集成配置（保留原表名 feishu_integration_configs 零破坏）"""

    __tablename__ = "feishu_integration_configs"

    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false", comment="是否启用飞书自建应用集成"
    )
    bot_name: Mapped[str | None] = mapped_column(
        String(100), nullable=True, default="NovaDev 智能研发助手", comment="飞书机器人显示名称"
    )
    bot_webhook: Mapped[Optional[str]] = mapped_column(
        String(500), nullable=True, comment="群机器人Webhook(仅用于公共大群广播)"
    )
    bot_secret: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True, comment="群机器人签名密钥,加密存储"
    )
    app_id: Mapped[Optional[str]] = mapped_column(
        String(100), nullable=True, comment="独立飞书自建应用 App ID"
    )
    app_secret: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True, comment="独立飞书自建应用密钥(AES-256-GCM加密)"
    )
    encrypt_key_enc: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="飞书事件订阅 Encrypt Key(AES-256-GCM加密)"
    )
    verification_token_enc: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="飞书回调 Verification Token(AES-256-GCM加密)"
    )
    ws_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true", comment="启用飞书长连接模式(内网免公网暴露)"
    )
    daily_digest_time: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
        default="09:00",
        server_default="09:00",
        comment="每日个人待办私聊推送时间(东八区 HH:MM)",
    )
    due_reminder_enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default="true",
        comment="是否启用临近到期与逾期1v1私聊提醒",
    )
    frontend_url: Mapped[str | None] = mapped_column(
        String(500), nullable=True, comment="卡片跳转前端基准地址"
    )
    bitable_app_token: Mapped[Optional[str]] = mapped_column(
        String(200), nullable=True, comment="多维表格app_token"
    )
    bitable_table_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    bitable_web_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    doc_folder_token: Mapped[Optional[str]] = mapped_column(
        String(200), nullable=True, comment="文档导入目标文件夹token"
    )


__all__ = ["FeishuIntegrationConfig"]
