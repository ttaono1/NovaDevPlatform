"""新增 api_assets.operation_key（原始接口指纹）与 api_assets.requirement_refs（多需求关联数组）。

Revision ID: v67_asset_opkey_requirements
Revises: v66_add_api_sync
Create Date: 2026-12-11
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v67_asset_opkey_requirements"
down_revision: Union[str, Sequence[str], None] = "v66_add_api_sync"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _column_exists(conn, table: str, column: str) -> bool:
    row = conn.execute(
        sa.text(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = :t AND column_name = :c"
        ),
        {"t": table, "c": column},
    ).first()
    return row is not None


def _index_exists(conn, index_name: str) -> bool:
    row = conn.execute(
        sa.text("SELECT 1 FROM pg_indexes WHERE schemaname = 'public' AND indexname = :i"),
        {"i": index_name},
    ).first()
    return row is not None


def upgrade() -> None:
    conn = op.get_bind()
    if not _column_exists(conn, "api_assets", "operation_key"):
        op.add_column(
            "api_assets",
            sa.Column(
                "operation_key",
                sa.String(length=300),
                nullable=True,
                comment="原始标准接口指纹(如 POST /api/v1/orders/{orderId})，不随 config.url 替换实际值改变",
            ),
        )
    if not _index_exists(conn, "ix_api_assets_operation_key"):
        op.create_index("ix_api_assets_operation_key", "api_assets", ["operation_key"], unique=False)

    if not _column_exists(conn, "api_assets", "requirement_refs"):
        op.add_column(
            "api_assets",
            sa.Column(
                "requirement_refs",
                postgresql.JSONB(astext_type=sa.Text()),
                nullable=True,
                server_default=sa.text("'[]'::jsonb"),
                comment="关联需求数组 [{id, title, change_type, source, archived}]",
            ),
        )

    if not _column_exists(conn, "api_assets", "project_ids"):
        op.add_column(
            "api_assets",
            sa.Column(
                "project_ids",
                postgresql.JSONB(astext_type=sa.Text()),
                nullable=True,
                server_default=sa.text("'[]'::jsonb"),
                comment="关联的多个项目ID列表(允许同一接口在不同项目视图下展示同一份数据)",
            ),
        )


def downgrade() -> None:
    conn = op.get_bind()
    if _index_exists(conn, "ix_api_assets_operation_key"):
        op.drop_index("ix_api_assets_operation_key", table_name="api_assets")
    if _column_exists(conn, "api_assets", "operation_key"):
        op.drop_column("api_assets", "operation_key")
    if _column_exists(conn, "api_assets", "project_ids"):
        op.drop_column("api_assets", "project_ids")
    if _column_exists(conn, "api_assets", "requirement_refs"):
        op.drop_column("api_assets", "requirement_refs")
