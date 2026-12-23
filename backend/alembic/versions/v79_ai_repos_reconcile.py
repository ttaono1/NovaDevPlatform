"""只读代码仓库注册表（P0-4）与 Claude Run unknown 态人工对账确认字段（P2-2）。

Revision ID: v79_ai_repos_reconcile
Revises: v78_ai_digest_writable_dirs
Create Date: 2026-12-23
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v79_ai_repos_reconcile"
down_revision: Union[str, Sequence[str], None] = "v78_ai_digest_writable_dirs"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(conn, table_name: str) -> bool:
    return (
        conn.execute(
            sa.text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = :t"
            ),
            {"t": table_name},
        ).first()
        is not None
    )


def _col_exists(conn, table_name: str, col_name: str) -> bool:
    return (
        conn.execute(
            sa.text(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = :t AND column_name = :c"
            ),
            {"t": table_name, "c": col_name},
        ).first()
        is not None
    )


def upgrade() -> None:
    conn = op.get_bind()

    if not _table_exists(conn, "ai_code_repos"):
        op.create_table(
            "ai_code_repos",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False, index=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("git_url", sa.String(500), nullable=False),
            sa.Column("branch", sa.String(120), nullable=False, server_default=sa.text("'main'")),
            sa.Column("description", sa.String(500), nullable=False, server_default=sa.text("''")),
            sa.Column("visibility", sa.String(24), nullable=False, server_default=sa.text("'project'")),
            sa.Column("auth_username", sa.String(100), nullable=False, server_default=sa.text("'oauth2'")),
            sa.Column("auth_token_enc", sa.Text(), nullable=True),
            sa.Column("auth_token_masked", sa.String(32), nullable=False, server_default=sa.text("''")),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_commit_sha", sa.String(64), nullable=True),
            sa.Column("last_sync_error", sa.String(500), nullable=True),
            sa.Column("created_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        )
        op.create_index("ix_ai_code_repos_tenant_proj", "ai_code_repos", ["tenant_id", "project_id"])

    if not _col_exists(conn, "ai_claude_runs", "resolution"):
        op.add_column("ai_claude_runs", sa.Column("resolution", sa.String(32), nullable=True))

    if not _col_exists(conn, "ai_claude_runs", "resolved_at"):
        op.add_column("ai_claude_runs", sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    conn = op.get_bind()
    if _col_exists(conn, "ai_claude_runs", "resolved_at"):
        op.drop_column("ai_claude_runs", "resolved_at")
    if _col_exists(conn, "ai_claude_runs", "resolution"):
        op.drop_column("ai_claude_runs", "resolution")
    if _table_exists(conn, "ai_code_repos"):
        op.drop_index("ix_ai_code_repos_tenant_proj", table_name="ai_code_repos")
        op.drop_table("ai_code_repos")
