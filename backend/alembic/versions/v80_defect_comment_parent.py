"""缺陷评论增加 parent_id 支持父子层级回复线程。

Revision ID: v80_defect_comment_parent
Revises: v79_ai_repos_reconcile
Create Date: 2026-12-24
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v80_defect_comment_parent"
down_revision: Union[str, Sequence[str], None] = "v79_ai_repos_reconcile"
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
    if not _column_exists(conn, "defect_comments", "parent_id"):
        op.add_column(
            "defect_comments",
            sa.Column(
                "parent_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("defect_comments.id", ondelete="CASCADE"),
                nullable=True,
                comment="父评论 ID（支持评论回复线程层级）",
            ),
        )
        op.create_index("ix_defect_comments_parent_id", "defect_comments", ["parent_id"], unique=False)


def downgrade() -> None:
    conn = op.get_bind()
    if _column_exists(conn, "defect_comments", "parent_id"):
        op.drop_index("ix_defect_comments_parent_id", table_name="defect_comments")
        op.drop_column("defect_comments", "parent_id")
