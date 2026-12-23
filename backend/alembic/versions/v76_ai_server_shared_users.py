"""个人专属服务器增加授权协作成员列表 shared_user_ids。

Revision ID: v76_ai_server_shared_users
Revises: v75_ai_server_scope_owner
Create Date: 2026-12-23
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v76_ai_server_shared_users"
down_revision: Union[str, Sequence[str], None] = "v75_ai_server_scope_owner"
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
    if not _col_exists(conn, "ai_servers", "shared_user_ids"):
        op.add_column(
            "ai_servers",
            sa.Column(
                "shared_user_ids",
                postgresql.JSONB(astext_type=sa.Text()),
                nullable=False,
                server_default=sa.text("'[]'::jsonb"),
            ),
        )


def downgrade() -> None:
    conn = op.get_bind()
    if _col_exists(conn, "ai_servers", "shared_user_ids"):
        op.drop_column("ai_servers", "shared_user_ids")
