"""rich work items: 3-level tasks, requirement changes, histories, worklogs, comments audit

Revision ID: v92_req_task_rich_work_items
Revises: v91_project_dev_qa_alignment
Create Date: 2026-12-29 14:48:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v92_req_task_rich_work_items"
down_revision: Union[str, None] = "v91_project_dev_qa_alignment"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(name: str) -> bool:
    return name in sa.inspect(op.get_bind()).get_table_names()


def _column_exists(tbl: str, col: str) -> bool:
    insp = sa.inspect(op.get_bind())
    if tbl not in insp.get_table_names():
        return False
    return any(c["name"] == col for c in insp.get_columns(tbl))


def _index_exists(tbl: str, idx_name: str) -> bool:
    insp = sa.inspect(op.get_bind())
    if tbl not in insp.get_table_names():
        return False
    return any(ix["name"] == idx_name for ix in insp.get_indexes(tbl))


def upgrade() -> None:
    # 1. wi_requirements: 来源/业务价值/标签/附件/关注人/评审结论/规格版本与变更计数
    if _table_exists("wi_requirements"):
        req_cols = [
            ("source", sa.Column("source", sa.String(32), nullable=False, server_default="product_plan")),
            ("business_value", sa.Column("business_value", sa.String(24), nullable=False, server_default="medium")),
            ("tags", sa.Column("tags", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb"))),
            ("attachments", sa.Column("attachments", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb"))),
            ("watcher_ids", sa.Column("watcher_ids", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb"))),
            ("review_status", sa.Column("review_status", sa.String(24), nullable=False, server_default="pending")),
            ("review_note", sa.Column("review_note", sa.Text(), nullable=True)),
            (
                "reviewed_by_id",
                sa.Column("reviewed_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            ),
            ("reviewed_at", sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True)),
            ("spec_version", sa.Column("spec_version", sa.Integer(), nullable=False, server_default="1")),
            ("change_count", sa.Column("change_count", sa.Integer(), nullable=False, server_default="0")),
        ]
        for cname, col in req_cols:
            if not _column_exists("wi_requirements", cname):
                op.add_column("wi_requirements", col)

    # 2. wi_tasks: 3级父子任务 parent_id + 标签/附件/关注人/检查清单/阻塞/代码交付
    if _table_exists("wi_tasks"):
        task_cols = [
            (
                "parent_id",
                sa.Column("parent_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("wi_tasks.id", ondelete="SET NULL"), nullable=True),
            ),
            ("tags", sa.Column("tags", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb"))),
            ("attachments", sa.Column("attachments", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb"))),
            ("watcher_ids", sa.Column("watcher_ids", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb"))),
            ("checklist_json", sa.Column("checklist_json", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb"))),
            ("is_blocked", sa.Column("is_blocked", sa.Boolean(), nullable=False, server_default=sa.text("false"))),
            ("blocked_reason", sa.Column("blocked_reason", sa.Text(), nullable=True)),
            ("branch_name", sa.Column("branch_name", sa.String(160), nullable=True)),
            ("pr_url", sa.Column("pr_url", sa.String(500), nullable=True)),
            ("commit_records", sa.Column("commit_records", sa.Text(), nullable=True)),
        ]
        for cname, col in task_cols:
            if not _column_exists("wi_tasks", cname):
                op.add_column("wi_tasks", col)
        if not _index_exists("wi_tasks", "ix_wi_tasks_parent_id"):
            op.create_index("ix_wi_tasks_parent_id", "wi_tasks", ["parent_id"])

    # 3. wi_comments: 3 级评论编辑/删除审计字段
    if _table_exists("wi_comments"):
        cm_cols = [
            ("edited_at", sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True)),
            (
                "edited_by_id",
                sa.Column("edited_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            ),
            (
                "deleted_by_id",
                sa.Column("deleted_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            ),
        ]
        for cname, col in cm_cols:
            if not _column_exists("wi_comments", cname):
                op.add_column("wi_comments", col)

    # 4. wi_histories: 需求/任务统一变更审计历史表
    if not _table_exists("wi_histories"):
        op.create_table(
            "wi_histories",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False, index=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=True, index=True),
            sa.Column("entity_type", sa.String(24), nullable=False),
            sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=False, index=True),
            sa.Column("operator_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("action_type", sa.String(32), nullable=False, server_default="field_update"),
            sa.Column("field_changes", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("summary", sa.Text(), nullable=True),
        )
    if _table_exists("wi_histories") and not _index_exists("wi_histories", "ix_wi_histories_entity"):
        op.create_index("ix_wi_histories_entity", "wi_histories", ["tenant_id", "entity_type", "entity_id", "created_at"])

    # 5. wi_worklogs: 任务每日工时填报明细表
    if not _table_exists("wi_worklogs"):
        op.create_table(
            "wi_worklogs",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False, index=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=True, index=True),
            sa.Column("task_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("wi_tasks.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("work_date", sa.Date(), nullable=False),
            sa.Column("hours", sa.Float(), nullable=False),
            sa.Column("note", sa.Text(), nullable=True),
        )
    if _table_exists("wi_worklogs") and not _index_exists("wi_worklogs", "ix_wi_worklogs_task"):
        op.create_index("ix_wi_worklogs_task", "wi_worklogs", ["tenant_id", "task_id", "work_date"])

    # 6. wi_requirement_changes: 需求变更管理表（前后快照 Diff + 影响评估 + 确认生效）
    if not _table_exists("wi_requirement_changes"):
        op.create_table(
            "wi_requirement_changes",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False, index=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=True, index=True),
            sa.Column(
                "requirement_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("wi_requirements.id", ondelete="CASCADE"),
                nullable=False,
                index=True,
            ),
            sa.Column("change_version", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("change_type", sa.String(32), nullable=False, server_default="scope"),
            sa.Column("reason", sa.Text(), nullable=False),
            sa.Column("impact_summary", sa.Text(), nullable=True),
            sa.Column("impact_hours", sa.Float(), nullable=True),
            sa.Column("impact_days", sa.Integer(), nullable=True),
            sa.Column("before_snapshot", postgresql.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("after_snapshot", postgresql.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
            sa.Column("proposer_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("approver_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("approve_note", sa.Text(), nullable=True),
        )
    if _table_exists("wi_requirement_changes") and not _index_exists("wi_requirement_changes", "ix_wi_req_changes_req"):
        op.create_index("ix_wi_req_changes_req", "wi_requirement_changes", ["tenant_id", "requirement_id", "change_version"])


def downgrade() -> None:
    if _table_exists("wi_requirement_changes"):
        op.drop_table("wi_requirement_changes")
    if _table_exists("wi_worklogs"):
        op.drop_table("wi_worklogs")
    if _table_exists("wi_histories"):
        op.drop_table("wi_histories")
    if _table_exists("wi_comments"):
        for col in ("deleted_by_id", "edited_by_id", "edited_at"):
            if _column_exists("wi_comments", col):
                op.drop_column("wi_comments", col)
    if _table_exists("wi_tasks"):
        if _index_exists("wi_tasks", "ix_wi_tasks_parent_id"):
            op.drop_index("ix_wi_tasks_parent_id", table_name="wi_tasks")
        for col in (
            "commit_records",
            "pr_url",
            "branch_name",
            "blocked_reason",
            "is_blocked",
            "checklist_json",
            "watcher_ids",
            "attachments",
            "tags",
            "parent_id",
        ):
            if _column_exists("wi_tasks", col):
                op.drop_column("wi_tasks", col)
    if _table_exists("wi_requirements"):
        for col in (
            "change_count",
            "spec_version",
            "reviewed_at",
            "reviewed_by_id",
            "review_note",
            "review_status",
            "watcher_ids",
            "attachments",
            "tags",
            "business_value",
            "source",
        ):
            if _column_exists("wi_requirements", col):
                op.drop_column("wi_requirements", col)
