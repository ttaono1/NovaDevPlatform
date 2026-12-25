"""config_center: hierarchical KV settings and base dictionaries

Revision ID: v84_config_center_kv_dict
Revises: v83_iam_governance_notify
Create Date: 2026-12-25 12:45:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v84_config_center_kv_dict"
down_revision: Union[str, None] = "v83_iam_governance_notify"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(name: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    return name in insp.get_table_names()


def upgrade() -> None:
    if not _table_exists("config_kv_settings"):
        op.create_table(
            "config_kv_settings",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column(
                "tenant_id",
                postgresql.UUID(as_uuid=True),
                nullable=False,
                server_default=sa.text("'00000000-0000-0000-0000-000000000000'::uuid"),
            ),
            sa.Column("scope_type", sa.String(length=20), nullable=False, comment="platform | tenant | project"),
            sa.Column("scope_id", sa.String(length=64), nullable=False, server_default="", comment="platform为空/tenant_id/project_id"),
            sa.Column("key", sa.String(length=128), nullable=False, comment="点分参数键如 iam.registration_mode"),
            sa.Column("value_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="非敏感 JSON 参数值"),
            sa.Column("is_secret", sa.Boolean(), nullable=False, server_default=sa.text("false"), comment="是否敏感加密参数"),
            sa.Column("encrypted_value", sa.Text(), nullable=True, comment="加密存储的敏感参数值"),
            sa.Column("description", sa.String(length=500), nullable=True, comment="参数说明"),
            sa.Column("updated_by_id", postgresql.UUID(as_uuid=True), nullable=True, comment="最近修改人 ID"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("scope_type", "scope_id", "key", name="uq_config_kv_scope_key"),
        )
        op.create_index("ix_config_kv_settings_key", "config_kv_settings", ["key"])
        op.create_index("ix_config_kv_settings_tenant", "config_kv_settings", ["tenant_id"])

    if not _table_exists("config_dictionaries"):
        op.create_table(
            "config_dictionaries",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column(
                "tenant_id",
                postgresql.UUID(as_uuid=True),
                nullable=False,
                server_default=sa.text("'00000000-0000-0000-0000-000000000000'::uuid"),
            ),
            sa.Column("dict_type", sa.String(length=64), nullable=False, comment="字典分组如 env_type/platform/tag"),
            sa.Column("code", sa.String(length=64), nullable=False, comment="字典项编码"),
            sa.Column("label", sa.String(length=128), nullable=False, comment="展示名称"),
            sa.Column("color", sa.String(length=32), nullable=True, comment="标签颜色"),
            sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0", comment="排序值"),
            sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true"), comment="是否启用"),
            sa.Column("is_system", sa.Boolean(), nullable=False, server_default=sa.text("false"), comment="是否内置字典项"),
            sa.Column("extra_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="扩展属性"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("tenant_id", "dict_type", "code", name="uq_config_dict_tenant_type_code"),
        )
        op.create_index("ix_config_dictionaries_type", "config_dictionaries", ["tenant_id", "dict_type"])


def downgrade() -> None:
    if _table_exists("config_dictionaries"):
        op.drop_table("config_dictionaries")
    if _table_exists("config_kv_settings"):
        op.drop_table("config_kv_settings")
