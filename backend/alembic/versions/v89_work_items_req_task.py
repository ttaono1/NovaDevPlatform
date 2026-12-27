"""add work_items requirements, tasks, wi_comments and defect weak links (Phase B1)

Revision ID: v89_work_items_req_task
Revises: v88_project_modern_core
Create Date: 2026-12-26 16:40:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v89_work_items_req_task"
down_revision: Union[str, None] = "v88_project_modern_core"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(name: str) -> bool:
    return name in sa.inspect(op.get_bind()).get_table_names()


def _column_exists(tbl: str, col: str) -> bool:
    insp = sa.inspect(op.get_bind())
    if tbl not in insp.get_table_names():
        return False
    return any(c["name"] == col for c in insp.get_columns(tbl))


def upgrade() -> None:
    op.execute(sa.text("CREATE SEQUENCE IF NOT EXISTS seq_wi_requirements_seq START 1"))
    op.execute(sa.text("CREATE SEQUENCE IF NOT EXISTS seq_wi_tasks_seq START 1"))

    if not _table_exists("wi_requirements"):
        op.create_table(
            "wi_requirements",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False, index=True),
            sa.Column("seq", sa.Integer, nullable=False, index=True),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("version_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("versions.id", ondelete="SET NULL"), nullable=True),
            sa.Column("sprint_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("milestone_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("parent_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("wi_requirements.id", ondelete="SET NULL"), nullable=True),
            sa.Column("requirement_doc_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("requirement_documents.id", ondelete="SET NULL"), nullable=True),
            sa.Column("title", sa.String(240), nullable=False),
            sa.Column("description", sa.Text, nullable=True),
            sa.Column("req_type", sa.String(24), nullable=False, server_default="feature"),
            sa.Column("priority", sa.String(10), nullable=False, server_default="P1"),
            sa.Column("status", sa.String(24), nullable=False, server_default="ready"),
            sa.Column("owner_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("dev_owner_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("qa_owner_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("story_points", sa.Float, nullable=True, server_default="1"),
            sa.Column("planned_start", sa.Date, nullable=True),
            sa.Column("planned_end", sa.Date, nullable=True),
            sa.Column("actual_end", sa.Date, nullable=True),
            sa.Column("platform_tags", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("acceptance_criteria", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("is_scope_change", sa.Boolean, nullable=False, server_default=sa.text("false")),
            sa.Column("created_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("updated_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("is_deleted", sa.Boolean, nullable=False, server_default=sa.text("false")),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_wi_req_proj_status", "wi_requirements", ["tenant_id", "project_id", "status"])
        op.create_index("ix_wi_req_sprint", "wi_requirements", ["sprint_id"])
        op.create_index("ix_wi_req_milestone", "wi_requirements", ["milestone_id"])

    if not _table_exists("wi_tasks"):
        op.create_table(
            "wi_tasks",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False, index=True),
            sa.Column("seq", sa.Integer, nullable=False, index=True),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("requirement_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("wi_requirements.id", ondelete="SET NULL"), nullable=True),
            sa.Column("version_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("versions.id", ondelete="SET NULL"), nullable=True),
            sa.Column("sprint_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("milestone_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("title", sa.String(240), nullable=False),
            sa.Column("description", sa.Text, nullable=True),
            sa.Column("task_type", sa.String(24), nullable=False, server_default="dev"),
            sa.Column("priority", sa.String(10), nullable=False, server_default="P1"),
            sa.Column("status", sa.String(24), nullable=False, server_default="todo"),
            sa.Column("platform_tag", sa.String(32), nullable=True),
            sa.Column("assignee_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("reporter_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("estimate_hours", sa.Float, nullable=True),
            sa.Column("actual_hours", sa.Float, nullable=True),
            sa.Column("story_points", sa.Float, nullable=True, server_default="1"),
            sa.Column("planned_start", sa.Date, nullable=True),
            sa.Column("planned_end", sa.Date, nullable=True),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("updated_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("is_deleted", sa.Boolean, nullable=False, server_default=sa.text("false")),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_wi_task_proj_sprint", "wi_tasks", ["tenant_id", "project_id", "sprint_id"])
        op.create_index("ix_wi_task_assignee", "wi_tasks", ["tenant_id", "assignee_id", "status"])
        op.create_index("ix_wi_task_req", "wi_tasks", ["requirement_id"])

    if not _table_exists("wi_comments"):
        op.create_table(
            "wi_comments",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False, index=True),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=True, index=True),
            sa.Column("entity_type", sa.String(24), nullable=False),
            sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=False, index=True),
            sa.Column("parent_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("wi_comments.id", ondelete="SET NULL"), nullable=True),
            sa.Column("author_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("content", sa.Text, nullable=False),
            sa.Column("mentioned_user_ids", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("is_deleted", sa.Boolean, nullable=False, server_default=sa.text("false")),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_wi_comments_entity", "wi_comments", ["tenant_id", "entity_type", "entity_id", "created_at"])

    # defects 轻量弱列（严禁建跨模块强级联外键）
    for col_name in ("sprint_id", "milestone_id", "requirement_id"):
        if not _column_exists("defects", col_name):
            op.add_column("defects", sa.Column(col_name, postgresql.UUID(as_uuid=True), nullable=True))
            op.create_index(f"ix_defects_{col_name}", "defects", [col_name])


def downgrade() -> None:
    for col_name in ("requirement_id", "milestone_id", "sprint_id"):
        if _column_exists("defects", col_name):
            op.drop_column("defects", col_name)
    for tbl in ("wi_comments", "wi_tasks", "wi_requirements"):
        if _table_exists(tbl):
            op.drop_table(tbl)
    op.execute(sa.text("DROP SEQUENCE IF EXISTS seq_wi_tasks_seq"))
    op.execute(sa.text("DROP SEQUENCE IF EXISTS seq_wi_requirements_seq"))
