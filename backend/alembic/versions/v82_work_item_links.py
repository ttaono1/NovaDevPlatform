"""创建通用跨实体关联表 work_item_links（兼容 UUID 与 40 位 Commit SHA，含唯一约束与双向复合索引）。

Revision ID: v82_work_item_links
Revises: v81_defect_comment_audit
Create Date: 2026-12-25
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v82_work_item_links"
down_revision: Union[str, Sequence[str], None] = "v81_defect_comment_audit"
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


def _index_exists(conn, index_name: str) -> bool:
    return (
        conn.execute(
            sa.text("SELECT 1 FROM pg_indexes WHERE schemaname = 'public' AND indexname = :idx"),
            {"idx": index_name},
        ).first()
        is not None
    )


def upgrade() -> None:
    conn = op.get_bind()
    if not _table_exists(conn, "work_item_links"):
        op.create_table(
            "work_item_links",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "tenant_id",
                postgresql.UUID(as_uuid=True),
                nullable=False,
                server_default=sa.text("'00000000-0000-0000-0000-000000000000'::uuid"),
            ),
            sa.Column("source_type", sa.String(50), nullable=False),
            sa.Column("source_id", sa.String(128), nullable=False),
            sa.Column("source_project_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("relation_type", sa.String(50), nullable=False, server_default="relates_to"),
            sa.Column("target_type", sa.String(50), nullable=False),
            sa.Column("target_id", sa.String(128), nullable=False),
            sa.Column("target_project_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("target_meta", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
            sa.Column(
                "created_by_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint(
                "tenant_id",
                "source_type",
                "source_id",
                "relation_type",
                "target_type",
                "target_id",
                name="uq_work_item_links",
            ),
        )

    if not _index_exists(conn, "ix_work_item_links_source"):
        op.create_index("ix_work_item_links_source", "work_item_links", ["tenant_id", "source_type", "source_id"])
    if not _index_exists(conn, "ix_work_item_links_target"):
        op.create_index("ix_work_item_links_target", "work_item_links", ["tenant_id", "target_type", "target_id"])
    if not _index_exists(conn, "ix_work_item_links_source_project_id"):
        op.create_index("ix_work_item_links_source_project_id", "work_item_links", ["source_project_id"])
    if not _index_exists(conn, "ix_work_item_links_target_project_id"):
        op.create_index("ix_work_item_links_target_project_id", "work_item_links", ["target_project_id"])


def downgrade() -> None:
    conn = op.get_bind()
    if _table_exists(conn, "work_item_links"):
        op.drop_table("work_item_links")
