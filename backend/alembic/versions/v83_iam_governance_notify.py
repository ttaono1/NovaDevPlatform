"""Phase 2A: IAM 组织/外部身份/登录审计 + 用户生命周期扩列 + 通知投递审计日志

Revision ID: v83_iam_governance_notify
Revises: v82_work_item_links
Create Date: 2026-12-25
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v83_iam_governance_notify"
down_revision: Union[str, None] = "v82_work_item_links"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(bind, name: str) -> bool:
    return name in sa.inspect(bind).get_table_names()


def _column_exists(bind, table: str, col: str) -> bool:
    return any(c["name"] == col for c in sa.inspect(bind).get_columns(table))


def upgrade() -> None:
    bind = op.get_bind()

    # 1. iam_departments（树形部门）
    if not _table_exists(bind, "iam_departments"):
        op.create_table(
            "iam_departments",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column(
                "tenant_id",
                postgresql.UUID(as_uuid=True),
                nullable=False,
                server_default=sa.text("'00000000-0000-0000-0000-000000000000'::uuid"),
            ),
            sa.Column("name", sa.String(100), nullable=False),
            sa.Column("code", sa.String(64), nullable=True),
            sa.Column(
                "parent_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("iam_departments.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "leader_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_iam_departments_tenant_parent", "iam_departments", ["tenant_id", "parent_id"])

    # 2. users 增量扩列（兼容存量零破坏）
    if _table_exists(bind, "users"):
        if not _column_exists(bind, "users", "status"):
            op.add_column(
                "users",
                sa.Column("status", sa.String(20), nullable=False, server_default="active"),
            )
            op.execute("UPDATE users SET status = 'disabled' WHERE is_active = false AND status = 'active'")
        if not _column_exists(bind, "users", "must_change_password"):
            op.add_column(
                "users",
                sa.Column("must_change_password", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            )
        if not _column_exists(bind, "users", "department_id"):
            op.add_column(
                "users",
                sa.Column(
                    "department_id",
                    postgresql.UUID(as_uuid=True),
                    sa.ForeignKey("iam_departments.id", ondelete="SET NULL"),
                    nullable=True,
                ),
            )
            op.create_index("ix_users_department_id", "users", ["department_id"])
        if not _column_exists(bind, "users", "job_title"):
            op.add_column("users", sa.Column("job_title", sa.String(100), nullable=True))
        if not _column_exists(bind, "users", "last_login_ip"):
            op.add_column("users", sa.Column("last_login_ip", sa.String(64), nullable=True))
        if not _column_exists(bind, "users", "offboarded_at"):
            op.add_column("users", sa.Column("offboarded_at", sa.DateTime(timezone=True), nullable=True))

    # 3. iam_user_identities（统一外部身份联邦）
    if not _table_exists(bind, "iam_user_identities"):
        op.create_table(
            "iam_user_identities",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column(
                "tenant_id",
                postgresql.UUID(as_uuid=True),
                nullable=False,
                server_default=sa.text("'00000000-0000-0000-0000-000000000000'::uuid"),
            ),
            sa.Column(
                "user_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("provider", sa.String(32), nullable=False, server_default="feishu"),
            sa.Column("external_id", sa.String(128), nullable=False),
            sa.Column("union_id", sa.String(128), nullable=True),
            sa.Column("external_user_id", sa.String(128), nullable=True),
            sa.Column("display_name", sa.String(100), nullable=True),
            sa.Column("bind_method", sa.String(16), nullable=False, server_default="manual"),
            sa.Column("notify_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("extra_meta", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("tenant_id", "provider", "external_id", name="uq_iam_ident_tenant_prov_ext"),
            sa.UniqueConstraint("tenant_id", "provider", "user_id", name="uq_iam_ident_tenant_prov_user"),
        )
        op.create_index("ix_iam_ident_tenant_user", "iam_user_identities", ["tenant_id", "user_id"])

        # 平滑回填存量 ai_user_im_bindings -> iam_user_identities（幂等，零丢失）
        if _table_exists(bind, "ai_user_im_bindings"):
            op.execute(
                """
                INSERT INTO iam_user_identities (
                    id, tenant_id, user_id, provider, external_id, union_id,
                    external_user_id, display_name, bind_method, notify_enabled,
                    extra_meta, created_at, updated_at
                )
                SELECT
                    id, tenant_id, user_id, channel, open_id, union_id,
                    external_user_id, display_name, bind_method, notify_enabled,
                    COALESCE(preference_overrides, '{}'::jsonb), created_at, updated_at
                FROM ai_user_im_bindings
                ON CONFLICT DO NOTHING
                """
            )

    # 4. iam_login_audits（登录与安全操作审计日志）
    if not _table_exists(bind, "iam_login_audits"):
        op.create_table(
            "iam_login_audits",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column(
                "tenant_id",
                postgresql.UUID(as_uuid=True),
                nullable=False,
                server_default=sa.text("'00000000-0000-0000-0000-000000000000'::uuid"),
            ),
            sa.Column(
                "user_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("username", sa.String(100), nullable=False, server_default=""),
            sa.Column("action", sa.String(40), nullable=False),
            sa.Column("ip_address", sa.String(64), nullable=True),
            sa.Column("user_agent", sa.String(300), nullable=True),
            sa.Column("success", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("detail", sa.String(500), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_iam_audits_tenant_time", "iam_login_audits", ["tenant_id", "created_at"])
        op.create_index("ix_iam_audits_user_time", "iam_login_audits", ["user_id", "created_at"])

    # 5. notification_delivery_logs（多通道统一投递审计日志）
    if not _table_exists(bind, "notification_delivery_logs"):
        op.create_table(
            "notification_delivery_logs",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column(
                "tenant_id",
                postgresql.UUID(as_uuid=True),
                nullable=False,
                server_default=sa.text("'00000000-0000-0000-0000-000000000000'::uuid"),
            ),
            sa.Column("channel", sa.String(32), nullable=False),
            sa.Column("source", sa.String(50), nullable=False, server_default="system"),
            sa.Column("event_type", sa.String(64), nullable=False, server_default="generic"),
            sa.Column("title", sa.String(200), nullable=False, server_default=""),
            sa.Column("recipient_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("status", sa.String(24), nullable=False, server_default="sent"),
            sa.Column("dedup_key", sa.String(200), nullable=True),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column("latency_ms", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("extra_meta", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_notif_delivery_tenant_time", "notification_delivery_logs", ["tenant_id", "created_at"])
        op.create_index(
            "ix_notif_delivery_channel_status",
            "notification_delivery_logs",
            ["tenant_id", "channel", "status"],
        )


def downgrade() -> None:
    bind = op.get_bind()
    if _table_exists(bind, "notification_delivery_logs"):
        op.drop_table("notification_delivery_logs")
    if _table_exists(bind, "iam_login_audits"):
        op.drop_table("iam_login_audits")
    if _table_exists(bind, "iam_user_identities"):
        op.drop_table("iam_user_identities")
    if _table_exists(bind, "users"):
        for col in ("offboarded_at", "last_login_ip", "job_title", "department_id", "must_change_password", "status"):
            if _column_exists(bind, "users", col):
                op.drop_column("users", col)
    if _table_exists(bind, "iam_departments"):
        op.drop_table("iam_departments")
