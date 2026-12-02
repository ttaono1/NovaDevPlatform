"""
接口预设脚本数据模型

用于在开发空间（个人私有）与测试空间（团队公共）维护可复用的前置/后置 Python 脚本模板，
供接口资产批量注入及单接口编辑时多选按序注入。
"""

import uuid
from typing import Optional

from sqlalchemy import Boolean, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel


class ApiPresetScript(BaseModel):
    __tablename__ = "api_preset_scripts"

    name: Mapped[str] = mapped_column(String(120), nullable=False, comment="预设脚本名称")
    script_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default="pre", comment="脚本阶段: pre(前置) / post(后置)"
    )
    language: Mapped[str] = mapped_column(
        String(32), nullable=False, default="python", server_default="python", comment="脚本语言: python / javascript / java 等"
    )
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="用途说明")
    content: Mapped[str] = mapped_column(Text, nullable=False, default="", comment="脚本正文")
    space: Mapped[str] = mapped_column(
        String(20), nullable=False, default="dev", index=True, comment="空间: dev(开发个人) / test(测试公共)"
    )
    owner_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="归属人 ID（dev 空间为本人，test 空间为 NULL）",
    )
    created_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="创建人 ID",
    )
    updated_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="最后更新人 ID",
    )
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, comment="软删除标记")

    __table_args__ = (
        Index("ix_api_preset_scripts_space_owner", "space", "owner_id", "is_deleted"),
    )
