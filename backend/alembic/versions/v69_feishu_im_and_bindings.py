"""扩展飞书自建应用配置、用户手机号与缺陷截止时间，新增 IM 1v1 私聊绑定、幂等事件、文档 OAuth 与投递追踪表。

Revision ID: v69_feishu_im_and_bindings
Revises: v68_ai_gateway_and_profiles
Create Date: 2026-12-22
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v69_feishu_im_and_bindings"
down_revision: Union[str, Sequence[str], None] = "v68_ai_gateway_and_profiles"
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


def _column_exists(conn, table_name: str, col_name: str) -> bool:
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

    if _table_exists(conn, "users") and not _column_exists(conn, "users", "mobile"):
        op.add_column("users", sa.Column("mobile", sa.String(length=32), nullable=True))
        op.create_index("ix_users_mobile", "users", ["mobile"])

    if _table_exists(conn, "defects") and not _column_exists(conn, "defects", "due_date"):
        op.add_column("defects", sa.Column("due_date", sa.DateTime(timezone=True), nullable=True))
        op.create_index("ix_defects_due_date", "defects", ["due_date"])

    if _table_exists(conn, "feishu_integration_configs"):
        new_cols = [
            ("enabled", sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("false"))),
            ("bot_name", sa.Column("bot_name", sa.String(length=100), nullable=True)),
            ("encrypt_key_enc", sa.Column("encrypt_key_enc", sa.Text(), nullable=True)),
            ("verification_token_enc", sa.Column("verification_token_enc", sa.Text(), nullable=True)),
            ("ws_enabled", sa.Column("ws_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true"))),
            ("daily_digest_time", sa.Column("daily_digest_time", sa.String(length=10), nullable=False, server_default="09:00")),
            ("due_reminder_enabled", sa.Column("due_reminder_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true"))),
            ("frontend_url", sa.Column("frontend_url", sa.String(length=500), nullable=True)),
        ]
        for cname, col_def in new_cols:
            if not _column_exists(conn, "feishu_integration_configs", cname):
                op.add_column("feishu_integration_configs", col_def)

    if not _table_exists(conn, "ai_user_im_bindings"):
        op.create_table(
            "ai_user_im_bindings",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("channel", sa.String(length=24), nullable=False, server_default="feishu"),
            sa.Column("open_id", sa.String(length=128), nullable=False),
            sa.Column("union_id", sa.String(length=128), nullable=True),
            sa.Column("external_user_id", sa.String(length=128), nullable=True),
            sa.Column("display_name", sa.String(length=100), nullable=True),
            sa.Column("bind_method", sa.String(length=16), nullable=False, server_default="auto"),
            sa.Column("bound_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("notify_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("preference_overrides", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("tenant_id", "channel", "user_id", name="uq_ai_im_bind_tenant_chan_user"),
            sa.UniqueConstraint("tenant_id", "channel", "open_id", name="uq_ai_im_bind_tenant_chan_openid"),
        )
        op.create_index("ix_ai_user_im_bindings_user_id", "ai_user_im_bindings", ["user_id"])
        op.create_index("ix_ai_user_im_bindings_open_id", "ai_user_im_bindings", ["open_id"])

    if not _table_exists(conn, "ai_im_events"):
        op.create_table(
            "ai_im_events",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("channel", sa.String(length=24), nullable=False, server_default="feishu"),
            sa.Column("event_id", sa.String(length=128), nullable=False),
            sa.Column("event_type", sa.String(length=64), nullable=False),
            sa.Column("open_id", sa.String(length=128), nullable=True),
            sa.Column("chat_id", sa.String(length=128), nullable=True),
            sa.Column("message_id", sa.String(length=128), nullable=True),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("handled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("result", sa.String(length=300), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("tenant_id", "channel", "event_id", name="uq_ai_im_events_tenant_chan_evid"),
        )
        op.create_index("ix_ai_im_events_openid_time", "ai_im_events", ["tenant_id", "open_id", "created_at"])

    if not _table_exists(conn, "ai_feishu_user_tokens"):
        op.create_table(
            "ai_feishu_user_tokens",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("open_id", sa.String(length=128), nullable=True),
            sa.Column("access_token_enc", sa.Text(), nullable=False),
            sa.Column("refresh_token_enc", sa.Text(), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("refresh_expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("scopes", sa.String(length=500), nullable=False, server_default=""),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("tenant_id", "user_id", name="uq_ai_feishu_utok_tenant_user"),
        )

    if not _table_exists(conn, "ai_notification_deliveries"):
        op.create_table(
            "ai_notification_deliveries",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("channel", sa.String(length=24), nullable=False, server_default="feishu"),
            sa.Column("event_category", sa.String(length=48), nullable=False),
            sa.Column("ref_type", sa.String(length=32), nullable=True),
            sa.Column("ref_id", sa.String(length=64), nullable=True),
            sa.Column("dedup_key", sa.String(length=200), nullable=False),
            sa.Column("message_id", sa.String(length=128), nullable=True),
            sa.Column("aggregated_count", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("card_context", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="sent"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("tenant_id", "dedup_key", name="uq_ai_notif_deliv_tenant_dedup"),
        )
        op.create_index("ix_ai_notif_deliv_msg_id", "ai_notification_deliveries", ["message_id"])
        op.create_index("ix_ai_notif_deliv_user_cat", "ai_notification_deliveries", ["tenant_id", "user_id", "event_category", "created_at"])


def downgrade() -> None:
    conn = op.get_bind()
    for tbl in (
        "ai_notification_deliveries",
        "ai_feishu_user_tokens",
        "ai_im_events",
        "ai_user_im_bindings",
    ):
        if _table_exists(conn, tbl):
            op.drop_table(tbl)
    if _table_exists(conn, "feishu_integration_configs"):
        for cname in (
            "frontend_url",
            "due_reminder_enabled",
            "daily_digest_time",
            "ws_enabled",
            "verification_token_enc",
            "encrypt_key_enc",
            "bot_name",
            "enabled",
        ):
            if _column_exists(conn, "feishu_integration_configs", cname):
                op.drop_column("feishu_integration_configs", cname)
    if _table_exists(conn, "defects") and _column_exists(conn, "defects", "due_date"):
        op.drop_index("ix_defects_due_date", table_name="defects")
        op.drop_column("defects", "due_date")
    if _table_exists(conn, "users") and _column_exists(conn, "users", "mobile"):
        op.drop_index("ix_users_mobile", table_name="users")
        op.drop_column("users", "mobile")
