"""add project sprints, risks, saved_views and code_repo activity_snapshot (Phase B2 & C)

Revision ID: v90_project_sprints_risks
Revises: v89_work_items_req_task
Create Date: 2026-12-26 16:45:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v90_project_sprints_risks"
down_revision: Union[str, None] = "v89_work_items_req_task"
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
    if not _table_exists("project_sprints"):
        op.create_table(
            "project_sprints",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False, index=True),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("version_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("versions.id", ondelete="SET NULL"), nullable=True),
            sa.Column("name", sa.String(160), nullable=False),
            sa.Column("goal", sa.Text, nullable=True),
            sa.Column("status", sa.String(20), nullable=False, server_default="planned"),
            sa.Column("start_date", sa.Date, nullable=True),
            sa.Column("end_date", sa.Date, nullable=True),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("capacity_points", sa.Integer, nullable=True, server_default="40"),
            sa.Column("committed_scope_json", postgresql.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("daily_burndown_json", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("summary_snapshot_json", postgresql.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("created_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("is_deleted", sa.Boolean, nullable=False, server_default=sa.text("false")),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_project_sprints_proj_status", "project_sprints", ["project_id", "status"])

    if not _table_exists("project_risks"):
        op.create_table(
            "project_risks",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False, index=True),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("milestone_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("project_milestones.id", ondelete="SET NULL"), nullable=True),
            sa.Column("sprint_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("project_sprints.id", ondelete="SET NULL"), nullable=True),
            sa.Column("item_type", sa.String(20), nullable=False, server_default="risk"),
            sa.Column("title", sa.String(240), nullable=False),
            sa.Column("description", sa.Text, nullable=True),
            sa.Column("level", sa.String(16), nullable=False, server_default="medium"),
            sa.Column("status", sa.String(20), nullable=False, server_default="open"),
            sa.Column("owner_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("due_date", sa.Date, nullable=True),
            sa.Column("mitigation_plan", sa.Text, nullable=True),
            sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_nudged_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("is_deleted", sa.Boolean, nullable=False, server_default=sa.text("false")),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_project_risks_proj_status", "project_risks", ["project_id", "status"])

    if not _table_exists("project_saved_views"):
        op.create_table(
            "project_saved_views",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False, index=True),
            sa.Column("owner_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("scope", sa.String(32), nullable=False, server_default="project_list"),
            sa.Column("name", sa.String(80), nullable=False),
            sa.Column("is_shared", sa.Boolean, nullable=False, server_default=sa.text("false")),
            sa.Column("filters_json", postgresql.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("columns_json", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("sort_order", sa.Integer, nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_project_saved_views_tenant", "project_saved_views", ["tenant_id", "scope"])

    if _table_exists("ai_code_repos") and not _column_exists("ai_code_repos", "activity_snapshot_json"):
        op.add_column(
            "ai_code_repos",
            sa.Column("activity_snapshot_json", postgresql.JSONB, nullable=True, server_default=sa.text("'{}'::jsonb")),
        )


def downgrade() -> None:
    if _table_exists("ai_code_repos") and _column_exists("ai_code_repos", "activity_snapshot_json"):
        op.drop_column("ai_code_repos", "activity_snapshot_json")
    for tbl in ("project_saved_views", "project_risks", "project_sprints"):
        if _table_exists(tbl):
            op.drop_table(tbl)
