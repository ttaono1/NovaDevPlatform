"""
工作项域轻量「需求 (WIRequirement) + 研发任务 (WITask) + 工作项评论 (WIComment)」ORM 模型

设计原则（v2.4 冻结定稿）：
- 严守模块边界：需求与任务归属 work_items，不建跨 projects 模块的强级联删除外键（sprint_id / milestone_id 为弱列）；
- 评论归属 work_items（wi_comments），严禁借用 project_comments 越界存储；
- 使用 PG 原子序列生成人类可读编号 REQ-001 / TASK-001。
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel, SoftDeleteMixin

ALLOWED_WI_SEQUENCES = {"seq_wi_requirements_seq", "seq_wi_tasks_seq"}

REQ_STATUSES = ("draft", "reviewing", "ready", "in_progress", "testing", "accepted", "released", "rejected")
REQ_DONE_STATUSES = {"accepted", "released"}
REQ_CLOSED_STATUSES = {"accepted", "released", "rejected"}

TASK_STATUSES = ("todo", "in_progress", "in_review", "done", "cancelled")
TASK_DONE_STATUSES = {"done"}
TASK_CLOSED_STATUSES = {"done", "cancelled"}


async def next_wi_seq(db: AsyncSession, seq_name: str) -> int:
    if seq_name not in ALLOWED_WI_SEQUENCES:
        raise ValueError(f"非法工作项序列名: {seq_name}")
    val = await db.scalar(text("SELECT nextval(:seq)"), {"seq": seq_name})
    return int(val or 1)


class WIRequirement(BaseModel, SoftDeleteMixin):
    """轻量业务需求 / 用户故事（REQ-001）"""

    __tablename__ = "wi_requirements"

    seq: Mapped[int] = mapped_column(Integer, nullable=False, index=True, comment="REQ-001 自增序号")
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("versions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    # 跨模块弱引用（严禁建强级联删除外键，删除迭代/里程碑时经 EventBus/Facade 置空）
    sprint_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    milestone_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wi_requirements.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="父需求 ID（支持 Epic -> Story）",
    )
    requirement_doc_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("requirement_documents.id", ondelete="SET NULL"),
        nullable=True,
    )
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    req_type: Mapped[str] = mapped_column(
        String(24),
        default="feature",
        nullable=False,
        comment="feature / enhancement / tech_debt / epic",
    )
    priority: Mapped[str] = mapped_column(String(10), default="P1", nullable=False, comment="P0 / P1 / P2 / P3")
    status: Mapped[str] = mapped_column(
        String(24),
        default="ready",
        nullable=False,
        index=True,
        comment="draft / reviewing / ready / in_progress / testing / accepted / released / rejected",
    )
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    dev_owner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    qa_owner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    story_points: Mapped[float | None] = mapped_column(Float, nullable=True, default=1.0)
    planned_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    planned_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    actual_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    platform_tags: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    acceptance_criteria: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, nullable=False)
    is_scope_change: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
        comment="是否在项目锁定基线后新增的需求（范围蔓延标识）",
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    owner = relationship("User", foreign_keys=[owner_id], lazy="selectin")
    dev_owner = relationship("User", foreign_keys=[dev_owner_id], lazy="selectin")
    qa_owner = relationship("User", foreign_keys=[qa_owner_id], lazy="selectin")

    @property
    def req_code(self) -> str:
        return f"REQ-{int(self.seq or 0):03d}"

    __table_args__ = (
        Index("ix_wi_req_proj_status", "tenant_id", "project_id", "status"),
    )


class WITask(BaseModel, SoftDeleteMixin):
    """研发 / 测试 / 设计执行任务（TASK-001）"""

    __tablename__ = "wi_tasks"

    seq: Mapped[int] = mapped_column(Integer, nullable=False, index=True, comment="TASK-001 自增序号")
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    requirement_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wi_requirements.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("versions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    sprint_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    milestone_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    task_type: Mapped[str] = mapped_column(
        String(24),
        default="dev",
        nullable=False,
        comment="dev / test / design / ops / doc / other",
    )
    priority: Mapped[str] = mapped_column(String(10), default="P1", nullable=False)
    status: Mapped[str] = mapped_column(
        String(24),
        default="todo",
        nullable=False,
        index=True,
        comment="todo / in_progress / in_review / done / cancelled",
    )
    platform_tag: Mapped[str | None] = mapped_column(String(32), nullable=True, comment="web / android / ios / backend / api")
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    reporter_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    estimate_hours: Mapped[float | None] = mapped_column(Float, nullable=True)
    actual_hours: Mapped[float | None] = mapped_column(Float, nullable=True)
    story_points: Mapped[float | None] = mapped_column(Float, nullable=True, default=1.0)
    planned_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    planned_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    assignee = relationship("User", foreign_keys=[assignee_id], lazy="selectin")
    reporter = relationship("User", foreign_keys=[reporter_id], lazy="selectin")

    @property
    def task_code(self) -> str:
        return f"TASK-{int(self.seq or 0):03d}"

    __table_args__ = (
        Index("ix_wi_task_proj_sprint", "tenant_id", "project_id", "sprint_id"),
        Index("ix_wi_task_assignee", "tenant_id", "assignee_id", "status"),
    )


class WIComment(BaseModel, SoftDeleteMixin):
    """工作项域需求/任务协作评论表（归属 work_items，不与 project_comments 混淆）"""

    __tablename__ = "wi_comments"

    project_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    entity_type: Mapped[str] = mapped_column(String(24), nullable=False, comment="requirement / task")
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("wi_comments.id", ondelete="SET NULL"), nullable=True
    )
    author_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    mentioned_user_ids: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)

    author = relationship("User", foreign_keys=[author_id], lazy="selectin")

    __table_args__ = (
        Index("ix_wi_comments_entity", "tenant_id", "entity_type", "entity_id", "created_at"),
    )


__all__ = [
    "ALLOWED_WI_SEQUENCES",
    "REQ_STATUSES",
    "REQ_DONE_STATUSES",
    "REQ_CLOSED_STATUSES",
    "TASK_STATUSES",
    "TASK_DONE_STATUSES",
    "TASK_CLOSED_STATUSES",
    "next_wi_seq",
    "WIRequirement",
    "WITask",
    "WIComment",
]
