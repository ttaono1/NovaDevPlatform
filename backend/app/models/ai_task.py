"""
AI 测试用例生成记录模型
"""

import uuid
from enum import Enum
from sqlalchemy import ForeignKey, String, Text, Integer, JSON, DateTime
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from typing import TYPE_CHECKING, List
from datetime import datetime, timezone

from app.models.base import BaseModel, SoftDeleteMixin

if TYPE_CHECKING:
    from app.models.project import Project
    from app.models.user import User

class AITaskStatus(str, Enum):
    QUEUING = "queuing"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    PAUSED = "paused"
    TERMINATED = "terminated"

class AICaseGenerationRecord(BaseModel, SoftDeleteMixin):
    """
    AI 用例生成记录
    """
    __tablename__ = "ai_generation_records"

    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    
    # 关联的需求文档 ID 列表
    document_ids: Mapped[list] = mapped_column(
        JSON,
        nullable=False,
        default=list,
        comment="关联的需求文档 ID 列表",
    )

    status: Mapped[AITaskStatus] = mapped_column(
        String(20),
        default=AITaskStatus.QUEUING,
        nullable=False,
        comment="任务状态",
    )

    case_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
        comment="生成的用例总数",
    )

    created_by_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    # 存档时间：3个月、6个月、0（永久）
    archive_month: Mapped[int] = mapped_column(
        Integer,
        default=6,
        nullable=False,
        comment="存档展示时间（月），0表示永久",
    )

    extra_config: Mapped[dict] = mapped_column(
        JSON,
        nullable=True,
        comment="生成配置（模型、提示词等）",
    )

    # ============== XMind 测试分析附加功能 ==============
    xmind_requested: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
        comment="是否要求生成结构化数据/XMind",
    )
    
    xmind_status: Mapped[str | None] = mapped_column(
        String(20),
        nullable=True,
        comment="生成状态: pending/success/failed",
    )
    
    xmind_file_url: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
        comment="保存的XMind或结构化文档路径/URL",
    )

    # ============== AI 模型 ==============
    model_id: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        index=True,
        comment="使用的 AI 模型 ID",
    )
    model_name: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        comment="使用的 AI 模型名称",
    )
    prompt_id: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        comment="使用的提示词模板 ID",
    )
    prompt_name: Mapped[str | None] = mapped_column(
        String(200),
        nullable=True,
        comment="使用的提示词模板名称",
    )

    # Relationships
    project: Mapped["Project"] = relationship("Project")
    created_by: Mapped["User"] = relationship("User")
    generated_cases: Mapped[List["AIGeneratedCase"]] = relationship(
        "AIGeneratedCase",
        back_populates="record",
        cascade="all, delete-orphan",
    )

class AIGeneratedCase(BaseModel):
    """
    AI 生成的待审用例
    """
    __tablename__ = "ai_generated_cases"

    record_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ai_generation_records.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("requirement_documents.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="关联的需求文档 ID",
    )

    title: Mapped[str] = mapped_column(String(200), nullable=False)
    priority: Mapped[str] = mapped_column(String(10), default="P1")
    precondition: Mapped[str | None] = mapped_column(Text, nullable=True)
    steps: Mapped[str] = mapped_column(Text, nullable=False)
    expected: Mapped[str] = mapped_column(Text, nullable=False)
    
    status: Mapped[str] = mapped_column(
        String(20), 
        default="pending", # pending, accepted, rejected
        nullable=False
    )
    
    module: Mapped[str | None] = mapped_column(String(100), nullable=True)

    case_type: Mapped[str] = mapped_column(
        String(50), 
        default="功能测试", 
        nullable=True
    )

    sort_order: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
        comment="排序索引，保证列表顺序与生成顺序一致"
    )

    # Relationship
    record: Mapped["AICaseGenerationRecord"] = relationship(
        "AICaseGenerationRecord", 
        back_populates="generated_cases"
    )
