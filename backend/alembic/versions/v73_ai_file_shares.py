"""新增个人文件部门共享与外链分享表 ai_file_shares。

Revision ID: v73_ai_file_shares
Revises: v72_ai_batch_and_governance
Create Date: 2026-12-22
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v73_ai_file_shares"
down_revision: Union[str, Sequence[str], None] = "v72_ai_batch_and_governance"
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
    if not _table_exists(conn, "ai_file_shares"):
        op.create_table(
            "ai_file_shares",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False, index=True),
            sa.Column("owner_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("server_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("ai_servers.id", ondelete="CASCADE"), nullable=False),
            sa.Column("linux_username", sa.String(64), nullable=False),
            sa.Column("home_dir", sa.String(300), nullable=False),
            sa.Column("file_path", sa.String(500), nullable=False),
            sa.Column("file_name", sa.String(200), nullable=False),
            sa.Column("is_dir", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("file_size", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("share_type", sa.String(20), nullable=False, server_default="link"),
            sa.Column("group_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("sys_groups.id", ondelete="CASCADE"), nullable=True),
            sa.Column("share_token", sa.String(64), nullable=True, unique=True),
            sa.Column("permission", sa.String(16), nullable=False, server_default="read"),
            sa.Column("description", sa.String(300), nullable=True),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("access_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
        op.create_index("ix_ai_file_shares_owner_type", "ai_file_shares", ["tenant_id", "owner_id", "share_type"])
        op.create_index("ix_ai_file_shares_group", "ai_file_shares", ["tenant_id", "share_type", "group_id"])
        op.create_index("ix_ai_file_shares_token", "ai_file_shares", ["share_token"])


def downgrade() -> None:
    conn = op.get_bind()
    if _table_exists(conn, "ai_file_shares"):
        op.drop_table("ai_file_shares")
