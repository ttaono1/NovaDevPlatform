"""
工作项域「需求 (WIRequirement) + 研发/测试任务 (WITask，支持最多 3 级父子结构) + 评论 (WIComment) + 变更审计 (WIHistory) + 工时日志 (WIWorklog) + 需求变更单 (WIRequirementChange)」ORM 模型

设计原则：
- 严守模块边界：需求与任务归属 work_items，不建跨 projects / test_management 模块的强级联删除外键；
- 评论归属 work_items（wi_comments），支持 3 级回复树 + 编辑/软删审计；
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

REQ_TYPES = ("feature", "enhancement", "tech_debt", "epic")
REQ_SOURCES = ("product_plan", "customer", "internal", "defect_derived", "tech_debt")
REQ_BUSINESS_VALUES = ("high", "medium", "low")
REQ_REVIEW_STATUSES = ("pending", "approved", "changes_requested", "rejected")
REQ_CHANGE_TYPES = ("scope", "schedule", "acceptance", "design", "priority", "cancel")
REQ_CHANGE_STATUSES = ("pending", "approved", "rejected")

TASK_STATUSES = ("todo", "in_progress", "in_review", "done", "cancelled")
TASK_DONE_STATUSES = {"done"}
TASK_CLOSED_STATUSES = {"done", "cancelled"}
MAX_TASK_DEPTH = 3


async def next_wi_seq(db: AsyncSession, seq_name: str) -> int:
    if seq_name not in ALLOWED_WI_SEQUENCES:
        raise ValueError(f"非法工作项序列名: {seq_name}")
    val = await db.scalar(text("SELECT nextval(:seq)"), {"seq": seq_name})
    return int(val or 1)


class WIRequirement(BaseModel, SoftDeleteMixin):
    """业务需求 / 用户故事（REQ-001）"""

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
    source: Mapped[str] = mapped_column(
        String(32),
        default="product_plan",
        nullable=False,
        comment="product_plan / customer / internal / defect_derived / tech_debt",
    )
    business_value: Mapped[str] = mapped_column(
        String(24),
        default="medium",
        nullable=False,
        comment="high / medium / low",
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
    story_points: Mapped[float | None] = mapped_column(Float, nullable=True, default=8.0)
    planned_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    planned_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    actual_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    platform_tags: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    tags: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    attachments: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, nullable=False)
    watcher_ids: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    acceptance_criteria: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, nullable=False)
    is_scope_change: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
        comment="是否在项目锁定基线后新增的需求（范围蔓延标识）",
    )
    review_status: Mapped[str] = mapped_column(
        String(24),
        default="pending",
        nullable=False,
        comment="pending / approved / changes_requested / rejected",
    )
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    spec_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False, comment="需求规格版本号（每次变更生效 +1）")
    change_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False, comment="累计生效变更次数")

    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    owner = relationship("User", foreign_keys=[owner_id], lazy="selectin")
    dev_owner = relationship("User", foreign_keys=[dev_owner_id], lazy="selectin")
    qa_owner = relationship("User", foreign_keys=[qa_owner_id], lazy="selectin")
    reviewed_by = relationship("User", foreign_keys=[reviewed_by_id], lazy="selectin")

    @property
    def req_code(self) -> str:
        return f"REQ-{int(self.seq or 0):03d}"

    __table_args__ = (
        Index("ix_wi_req_proj_status", "tenant_id", "project_id", "status"),
    )


class WITask(BaseModel, SoftDeleteMixin):
    """研发 / 测试 / 设计执行任务（TASK-001，支持最多 3 级父子任务结构）"""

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
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wi_tasks.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="父任务 ID（支持 L1 -> L2 -> L3 最多 3 级）",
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
    tags: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    attachments: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, nullable=False)
    watcher_ids: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    checklist_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, nullable=False)
    is_blocked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    blocked_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    branch_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    pr_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    commit_records: Mapped[str | None] = mapped_column(Text, nullable=True)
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
    """工作项域需求/任务协作评论表（支持 3 级回复树 + 编辑/软删审计）"""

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
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    edited_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    deleted_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    author = relationship("User", foreign_keys=[author_id], lazy="selectin")
    edited_by = relationship("User", foreign_keys=[edited_by_id], lazy="selectin")
    deleted_by = relationship("User", foreign_keys=[deleted_by_id], lazy="selectin")

    __table_args__ = (
        Index("ix_wi_comments_entity", "tenant_id", "entity_type", "entity_id", "created_at"),
    )


class WIHistory(BaseModel):
    """工作项统一变更审计历史（需求与任务共用）"""

    __tablename__ = "wi_histories"

    project_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    entity_type: Mapped[str] = mapped_column(String(24), nullable=False, comment="requirement / task")
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    operator_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    action_type: Mapped[str] = mapped_column(
        String(32),
        default="field_update",
        nullable=False,
        comment="create / status_change / field_update / review / req_change / split_tasks / blocker / worklog / link",
    )
    field_changes: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, nullable=False)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)

    operator = relationship("User", foreign_keys=[operator_id], lazy="selectin")

    __table_args__ = (
        Index("ix_wi_histories_entity", "tenant_id", "entity_type", "entity_id", "created_at"),
    )


class WIWorklog(BaseModel, SoftDeleteMixin):
    """任务每日工时填报明细"""

    __tablename__ = "wi_worklogs"

    project_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    task_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("wi_tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    work_date: Mapped[date] = mapped_column(Date, nullable=False)
    hours: Mapped[float] = mapped_column(Float, nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    user = relationship("User", foreign_keys=[user_id], lazy="selectin")

    __table_args__ = (
        Index("ix_wi_worklogs_task", "tenant_id", "task_id", "work_date"),
    )


class WIRequirementChange(BaseModel):
    """需求变更管理记录（支持变更原因、影响评估、前后快照 Diff 与确认生效通知）"""

    __tablename__ = "wi_requirement_changes"

    project_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    requirement_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("wi_requirements.id", ondelete="CASCADE"), nullable=False, index=True
    )
    change_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    change_type: Mapped[str] = mapped_column(
        String(32),
        default="scope",
        nullable=False,
        comment="scope / schedule / acceptance / design / priority / cancel",
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    impact_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    impact_hours: Mapped[float | None] = mapped_column(Float, nullable=True)
    impact_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    before_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    after_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(
        String(24),
        default="pending",
        nullable=False,
        comment="pending / approved / rejected",
    )
    proposer_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approver_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approve_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    proposer = relationship("User", foreign_keys=[proposer_id], lazy="selectin")
    approver = relationship("User", foreign_keys=[approver_id], lazy="selectin")

    __table_args__ = (
        Index("ix_wi_req_changes_req", "tenant_id", "requirement_id", "change_version"),
    )


__all__ = [
    "ALLOWED_WI_SEQUENCES",
    "REQ_STATUSES",
    "REQ_DONE_STATUSES",
    "REQ_CLOSED_STATUSES",
    "REQ_TYPES",
    "REQ_SOURCES",
    "REQ_BUSINESS_VALUES",
    "REQ_REVIEW_STATUSES",
    "REQ_CHANGE_TYPES",
    "REQ_CHANGE_STATUSES",
    "TASK_STATUSES",
    "TASK_DONE_STATUSES",
    "TASK_CLOSED_STATUSES",
    "MAX_TASK_DEPTH",
    "next_wi_seq",
    "WIRequirement",
    "WITask",
    "WIComment",
    "WIHistory",
    "WIWorklog",
    "WIRequirementChange",
]
