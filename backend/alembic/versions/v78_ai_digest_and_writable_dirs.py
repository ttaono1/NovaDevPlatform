"""长会话摘要精准游标与 Claude 会话可写目录白名单。

Revision ID: v78_ai_digest_writable_dirs
Revises: v77_ai_surfaces_carrier
Create Date: 2026-12-23
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v78_ai_digest_writable_dirs"
down_revision: Union[str, Sequence[str], None] = "v77_ai_surfaces_carrier"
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

    if not _col_exists(conn, "ai_conversation_digests", "upto_message_id"):
        op.add_column(
            "ai_conversation_digests",
            sa.Column("upto_message_id", postgresql.UUID(as_uuid=True), nullable=True),
        )

    if not _col_exists(conn, "ai_conversation_digests", "compacted_count"):
        op.add_column(
            "ai_conversation_digests",
            sa.Column("compacted_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        )

    if not _col_exists(conn, "ai_claude_sessions", "writable_dirs"):
        op.add_column(
            "ai_claude_sessions",
            sa.Column(
                "writable_dirs",
                postgresql.JSONB(astext_type=sa.Text()),
                nullable=False,
                server_default=sa.text("'[]'::jsonb"),
            ),
        )


def downgrade() -> None:
    conn = op.get_bind()
    if _col_exists(conn, "ai_claude_sessions", "writable_dirs"):
        op.drop_column("ai_claude_sessions", "writable_dirs")
    if _col_exists(conn, "ai_conversation_digests", "compacted_count"):
        op.drop_column("ai_conversation_digests", "compacted_count")
    if _col_exists(conn, "ai_conversation_digests", "upto_message_id"):
        op.drop_column("ai_conversation_digests", "upto_message_id")
