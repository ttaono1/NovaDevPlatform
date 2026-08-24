"""
配置中心模型
"""

import uuid
from sqlalchemy import String, Boolean, Float, Integer, Text, JSON, DateTime
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column
from datetime import datetime, timezone

from app.models.base import BaseModel

class AIModelConfig(BaseModel):
    """
    AI 模型配置
    """
    __tablename__ = "ai_model_configs"

    name: Mapped[str] = mapped_column(String(100), nullable=False, comment="配置名称")
    provider: Mapped[str] = mapped_column(String(50), nullable=False, comment="服务商 (openai/gemini等)")
    model: Mapped[str] = mapped_column(String(100), nullable=False, comment="模型标识")
    api_key: Mapped[str] = mapped_column(String(255), nullable=False, comment="API Key")
    base_url: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="API Base URL")
    temperature: Mapped[float] = mapped_column(Float, default=0.7, comment="温度参数")
    max_tokens: Mapped[int] = mapped_column(Integer, default=4096, comment="最大 Token")
    is_default_generate: Mapped[bool] = mapped_column(Boolean, default=False, comment="是否为默认生成模型")
    is_default_review: Mapped[bool] = mapped_column(Boolean, default=False, comment="是否为默认评审模型")
    is_default_ui_automation: Mapped[bool] = mapped_column(Boolean, default=False, comment="是否为默认UI自动化模型")
    is_default_global: Mapped[bool] = mapped_column(Boolean, default=False, comment="是否为全局默认模型(最后兜底)")
    status: Mapped[str] = mapped_column(String(20), default="unknown", comment="连接状态")



class NotificationChannel(BaseModel):
    """
    通知渠道配置
    """
    __tablename__ = "notification_channels"

    name: Mapped[str] = mapped_column(String(100), nullable=False, comment="渠道名称")
    type: Mapped[str] = mapped_column(String(50), nullable=False, comment="类型 (feishu/wechat/dingtalk)")
    webhook: Mapped[str] = mapped_column(String(500), nullable=False, comment="Webhook URL")
    secret: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="签名密钥")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, comment="是否启用")
    events: Mapped[list] = mapped_column(JSON, default=list, comment="订阅事件列表")
