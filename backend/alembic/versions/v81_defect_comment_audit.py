"""缺陷评论增加软删除与编辑留痕字段（is_deleted/deleted_at/deleted_by_id/edited_at/edited_by_id）。

Revision ID: v81_defect_comment_audit
Revises: v80_defect_comment_parent
Create Date: 2026-12-24
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v81_defect_comment_audit"
down_revision: Union[str, Sequence[str], None] = "v80_defect_comment_parent"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _column_exists(conn, table_name: str, column_name: str) -> bool:
    return (
        conn.execute(
            sa.text(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = :t AND column_name = :c"
            ),
            {"t": table_name, "c": column_name},
        ).first()
        is not None
    )


def upgrade() -> None:
    conn = op.get_bind()
    if not _column_exists(conn, "defect_comments", "is_deleted"):
        op.add_column(
            "defect_comments",
            sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.text("false"), comment="是否已软删除"),
        )
    if not _column_exists(conn, "defect_comments", "deleted_at"):
        op.add_column(
            "defect_comments",
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True, comment="删除时间"),
        )
    if not _column_exists(conn, "defect_comments", "deleted_by_id"):
        op.add_column(
            "defect_comments",
            sa.Column(
                "deleted_by_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
                comment="删除人",
            ),
        )
    if not _column_exists(conn, "defect_comments", "edited_at"):
        op.add_column(
            "defect_comments",
            sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True, comment="最后修改时间"),
        )
    if not _column_exists(conn, "defect_comments", "edited_by_id"):
        op.add_column(
            "defect_comments",
            sa.Column(
                "edited_by_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
                comment="最后修改人",
            ),
        )


def downgrade() -> None:
    conn = op.get_bind()
    for col in ("edited_by_id", "edited_at", "deleted_by_id", "deleted_at", "is_deleted"):
        if _column_exists(conn, "defect_comments", col):
            op.drop_column("defect_comments", col)
