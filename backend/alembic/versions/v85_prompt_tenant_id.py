"""prompt_templates: add nullable tenant_id for multi-tenant isolation

Revision ID: v85_prompt_tenant_id
Revises: v84_config_center_kv_dict
Create Date: 2026-12-25 14:20:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v85_prompt_tenant_id"
down_revision: Union[str, None] = "v84_config_center_kv_dict"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _column_exists(table_name: str, column_name: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if table_name not in insp.get_table_names():
        return False
    return any(col["name"] == column_name for col in insp.get_columns(table_name))


def _index_exists(table_name: str, index_name: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if table_name not in insp.get_table_names():
        return False
    return any(idx["name"] == index_name for idx in insp.get_indexes(table_name))


def upgrade() -> None:
    if not _column_exists("prompt_templates", "tenant_id"):
        op.add_column(
            "prompt_templates",
            sa.Column(
                "tenant_id",
                postgresql.UUID(as_uuid=True),
                nullable=True,
                comment="所属租户 ID（系统内置全局模板可为 NULL，自定义模板归属创建租户）",
            ),
        )
    if not _index_exists("prompt_templates", "ix_prompt_templates_tenant_id"):
        op.create_index("ix_prompt_templates_tenant_id", "prompt_templates", ["tenant_id"])

    # 将存量自定义提示词回填到默认租户，保留系统内置模板为全局共享（tenant_id IS NULL）
    op.execute(
        sa.text(
            "UPDATE prompt_templates "
            "SET tenant_id = '00000000-0000-0000-0000-000000000000'::uuid "
            "WHERE is_system = false AND tenant_id IS NULL"
        )
    )


def downgrade() -> None:
    if _index_exists("prompt_templates", "ix_prompt_templates_tenant_id"):
        op.drop_index("ix_prompt_templates_tenant_id", table_name="prompt_templates")
    if _column_exists("prompt_templates", "tenant_id"):
        op.drop_column("prompt_templates", "tenant_id")
