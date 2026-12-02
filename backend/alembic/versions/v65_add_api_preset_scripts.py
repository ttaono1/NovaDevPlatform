"""新增接口预设脚本表 api_preset_scripts。

Revision ID: v65_add_api_preset_scripts
Revises: v64_step_execution_manual_fix
Create Date: 2026-12-02
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v65_add_api_preset_scripts"
down_revision: Union[str, Sequence[str], None] = "v64_step_execution_manual_fix"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(conn, table: str) -> bool:
    row = conn.execute(
        sa.text(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_name = :t"
        ),
        {"t": table},
    ).first()
    return row is not None


def upgrade() -> None:
    conn = op.get_bind()
    if _table_exists(conn, "api_preset_scripts"):
        return

    op.create_table(
        "api_preset_scripts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
            server_default=sa.text("'00000000-0000-0000-0000-000000000000'::uuid"),
        ),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("script_type", sa.String(20), nullable=False, server_default="pre"),
        sa.Column("language", sa.String(32), nullable=False, server_default="python"),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("content", sa.Text(), nullable=False, server_default=""),
        sa.Column("space", sa.String(20), nullable=False, server_default="dev"),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("updated_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_api_preset_scripts_space", "api_preset_scripts", ["space"])
    op.create_index("ix_api_preset_scripts_owner_id", "api_preset_scripts", ["owner_id"])
    op.create_index(
        "ix_api_preset_scripts_space_owner",
        "api_preset_scripts",
        ["space", "owner_id", "is_deleted"],
    )


def downgrade() -> None:
    conn = op.get_bind()
    if not _table_exists(conn, "api_preset_scripts"):
        return
    op.drop_index("ix_api_preset_scripts_space_owner", table_name="api_preset_scripts")
    op.drop_index("ix_api_preset_scripts_owner_id", table_name="api_preset_scripts")
    op.drop_index("ix_api_preset_scripts_space", table_name="api_preset_scripts")
    op.drop_table("api_preset_scripts")
