"""新增终端 CLI 轻量对话审计表 ai_terminal_cli_audits（增量游标 + 严格截断防膨胀）。

Revision ID: v74_ai_terminal_cli_audits
Revises: v73_ai_file_shares
Create Date: 2026-12-22
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v74_ai_terminal_cli_audits"
down_revision: Union[str, Sequence[str], None] = "v73_ai_file_shares"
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


def upgrade() -> None:
    conn = op.get_bind()
    if not _table_exists(conn, "ai_terminal_cli_audits"):
        op.create_table(
            "ai_terminal_cli_audits",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False, index=True),
            sa.Column("server_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("ai_servers.id", ondelete="CASCADE"), nullable=False),
            sa.Column("owner_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("linux_username", sa.String(64), nullable=False),
            sa.Column("cli_session_id", sa.String(128), nullable=False),
            sa.Column("project_dir", sa.String(300), nullable=False, server_default=""),
            sa.Column("title", sa.String(240), nullable=False, server_default="终端 CLI 会话"),
            sa.Column("model", sa.String(100), nullable=False, server_default=""),
            sa.Column("turns_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("last_byte_offset", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
            sa.Column("file_mtime", sa.Float(), nullable=False, server_default=sa.text("0")),
            sa.Column("turns_summary", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("last_active_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint(
                "tenant_id",
                "server_id",
                "linux_username",
                "cli_session_id",
                name="uq_ai_terminal_cli_audits_session",
            ),
        )
        op.create_index(
            "ix_ai_terminal_cli_audits_tenant_active",
            "ai_terminal_cli_audits",
            ["tenant_id", "last_active_at"],
        )
        op.create_index(
            "ix_ai_terminal_cli_audits_owner",
            "ai_terminal_cli_audits",
            ["tenant_id", "owner_id", "last_active_at"],
        )


def downgrade() -> None:
    conn = op.get_bind()
    if _table_exists(conn, "ai_terminal_cli_audits"):
        op.drop_table("ai_terminal_cli_audits")
