"""受管执行服务器增加全局/个人归属字段（scope + owner_id）。

Revision ID: v75_ai_server_scope_owner
Revises: v74_ai_terminal_cli_audits
Create Date: 2026-12-23
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v75_ai_server_scope_owner"
down_revision: Union[str, Sequence[str], None] = "v74_ai_terminal_cli_audits"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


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
    if not _col_exists(conn, "ai_servers", "scope"):
        op.add_column(
            "ai_servers",
            sa.Column("scope", sa.String(20), nullable=False, server_default="global"),
        )
    if not _col_exists(conn, "ai_servers", "owner_id"):
        op.add_column(
            "ai_servers",
            sa.Column(
                "owner_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
        )
        op.create_index("ix_ai_servers_scope_owner", "ai_servers", ["tenant_id", "scope", "owner_id"])


def downgrade() -> None:
    conn = op.get_bind()
    if _col_exists(conn, "ai_servers", "owner_id"):
        op.drop_index("ix_ai_servers_scope_owner", table_name="ai_servers")
        op.drop_column("ai_servers", "owner_id")
    if _col_exists(conn, "ai_servers", "scope"):
        op.drop_column("ai_servers", "scope")
