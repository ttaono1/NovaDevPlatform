"""
AI 用例评审记录模型
"""

import uuid
from sqlalchemy import ForeignKey, String, Text, Integer, JSON, DateTime, Boolean
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from typing import TYPE_CHECKING
from datetime import datetime, timezone

from app.models.base import BaseModel, SoftDeleteMixin

if TYPE_CHECKING:
    from app.models.project import Project
    from app.models.user import User


class AIReviewRecord(BaseModel, SoftDeleteMixin):
    """
    AI 用例评审记录

    记录每次 AI 评审的配置、结果和采纳状态。
    支持任务状态管理和按模型队列控制。
    """
    __tablename__ = "ai_review_records"

    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
        comment="所属项目 ID",
    )

    # ============== 任务状态 ==============
    status: Mapped[str] = mapped_column(
        String(20),
        default="queuing",
        nullable=False,
        index=True,
        comment="任务状态: queuing / in_progress / completed / failed",
    )
    error_message: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="失败时的错误信息",
    )

    # ============== 用例来源 ==============
    case_source: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        comment="用例来源: ai_generated / case_library",
    )
    generation_record_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ai_generation_records.id", ondelete="SET NULL"),
        nullable=True,
        comment="AI 生成记录 ID（AI 用例来源时）",
    )
    case_ids: Mapped[list] = mapped_column(
        JSON,
        nullable=False,
        default=list,
        comment="评审的用例 ID 列表",
    )
    case_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
        comment="用例数",
    )

    # ============== 文档关联 ==============
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("requirement_documents.id", ondelete="SET NULL"),
        nullable=True,
        comment="选择的需求文档 ID",
    )
    document_name: Mapped[str | None] = mapped_column(
        String(300),
        nullable=True,
        comment="冗余存储文档名称",
    )
    uploaded_doc_name: Mapped[str | None] = mapped_column(
        String(300),
        nullable=True,
        comment="上传的临时文档名称",
    )
    # 上传文档内容不持久化，仅在评审时使用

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
        comment="冗余存储模型名称",
    )

    # ============== 评审结果 ==============
    score: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
        comment="评审评分 (0-100)",
    )
    summary: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="评审总结",
    )
    review_items: Mapped[list] = mapped_column(
        JSON,
        nullable=False,
        default=list,
        comment="评审明细 [{category, title, description}]",
    )

    # ============== 采纳状态 ==============
    adoption_status: Mapped[str] = mapped_column(
        String(20),
        default="pending",
        nullable=False,
        comment="采纳状态: pending / adopted / rejected",
    )

    review_type: Mapped[str] = mapped_column(
        String(50),
        default="functional",
        nullable=False,
        comment="评审类型: functional / security / performance等",
    )
    prompt_id: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        comment="使用的提示词模版 ID",
    )
    prompt_name: Mapped[str | None] = mapped_column(
        String(200),
        nullable=True,
        comment="使用的提示词模版名称",
    )
    case_set_name: Mapped[str | None] = mapped_column(
        String(200),
        nullable=True,
        comment="评审的用例集名称",
    )

    # ============== 删除标记 ==============
    document_deleted: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
        comment="关联文档是否已被删除",
    )
    cases_deleted: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
        comment="关联用例是否有被删除的",
    )

    # ============== 创建/评审时间 ==============
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="评审完成时间",
    )

    # ============== Relationships ==============
    project: Mapped["Project"] = relationship("Project")
    created_by: Mapped["User"] = relationship("User")
