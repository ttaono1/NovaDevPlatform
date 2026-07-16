"""
项目生成配置模型

不是项目名称/描述这类基础信息(Project 实体已有),是 AI 生成接口用例时需要的
项目级生成规则:错误码表/业务成功码/响应壳结构/公共请求头/签名规则。

project_id 不设强制外键约束,松散关联——按决定,同一项目内规范基本一致,
不为"同项目下多套规范"这种边缘情况提前做 module_id 细粒度拆分,
遇到实际冲突再加,不提前设计。
"""

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, String
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel


class ProjectGenerationConfig(BaseModel):
    """项目生成配置(一次性人工确认流程,类似DB探查器配置面板)"""

    __tablename__ = "project_generation_configs"

    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
        index=True,
        comment="所属项目ID,松散关联,不设外键约束",
    )
    success_code: Mapped[Optional[str]] = mapped_column(
        String(50), nullable=True, comment="业务成功码,如'0'或'200'"
    )
    error_code_rules: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, comment="错误码表")
    response_envelope: Mapped[Optional[dict]] = mapped_column(
        JSONB, nullable=True, comment="响应壳结构,如{code,data,message}"
    )
    common_headers: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, comment="公共请求头定义")
    signature_rule: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="签名规则")
    confirmed_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="确认人",
    )
    confirmed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="确认时间"
    )
