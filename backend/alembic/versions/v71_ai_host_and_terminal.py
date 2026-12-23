"""新增执行服务器、独立 Host Agent 注册、个人 Linux 目录隔离映射、Git 凭据与多标签 Web 终端表。

Revision ID: v71_ai_host_and_terminal
Revises: v70_ai_assistant_and_skills
Create Date: 2026-12-22
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v71_ai_host_and_terminal"
down_revision: Union[str, Sequence[str], None] = "v70_ai_assistant_and_skills"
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


def upgrade() -> None:
    conn = op.get_bind()

    if not _table_exists(conn, "ai_servers"):
        op.create_table(
            "ai_servers",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("name", sa.String(length=100), nullable=False),
            sa.Column("host", sa.String(length=200), nullable=False),
            sa.Column("description", sa.String(length=300), nullable=True),
            sa.Column("home_base_dir", sa.String(length=200), nullable=False, server_default="/archive/home"),
            sa.Column("team_config_dir", sa.String(length=200), nullable=False, server_default="/opt/claude-code-config"),
            sa.Column("agent_token_prefix", sa.String(length=24), nullable=False),
            sa.Column("agent_token_hash", sa.String(length=64), nullable=False),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="offline"),
            sa.Column("agent_version", sa.String(length=40), nullable=True),
            sa.Column("claude_cli_version", sa.String(length=40), nullable=True),
            sa.Column("capabilities", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("metrics_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("max_sessions_per_user", sa.Integer(), nullable=False, server_default="20"),
            sa.Column("is_personal_exempt", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("tenant_id", "name", name="uq_ai_servers_tenant_name"),
            sa.UniqueConstraint("agent_token_hash", name="uq_ai_servers_token_hash"),
        )

    if not _table_exists(conn, "ai_user_hosts"):
        op.create_table(
            "ai_user_hosts",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("server_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("ai_servers.id", ondelete="CASCADE"), nullable=False),
            sa.Column("linux_username", sa.String(length=64), nullable=False),
            sa.Column("home_dir", sa.String(length=300), nullable=False),
            sa.Column("default_work_dir", sa.String(length=300), nullable=False),
            sa.Column("provisioned_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="active"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("server_id", "linux_username", name="uq_ai_user_hosts_srv_linux"),
            sa.UniqueConstraint("tenant_id", "user_id", "server_id", name="uq_ai_user_hosts_user_srv"),
        )
        op.create_index("ix_ai_user_hosts_user_id", "ai_user_hosts", ["user_id"])
        op.create_index("ix_ai_user_hosts_server_id", "ai_user_hosts", ["server_id"])

    if not _table_exists(conn, "ai_user_git_credentials"):
        op.create_table(
            "ai_user_git_credentials",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("name", sa.String(length=100), nullable=False),
            sa.Column("host_domain", sa.String(length=150), nullable=False),
            sa.Column("auth_type", sa.String(length=16), nullable=False, server_default="pat"),
            sa.Column("git_username", sa.String(length=100), nullable=False, server_default="oauth2"),
            sa.Column("secret_enc", sa.Text(), nullable=False),
            sa.Column("secret_masked", sa.String(length=32), nullable=False, server_default="****"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("tenant_id", "user_id", "host_domain", name="uq_ai_git_cred_user_domain"),
        )
        op.create_index("ix_ai_user_git_credentials_user_id", "ai_user_git_credentials", ["user_id"])

    if not _table_exists(conn, "ai_terminal_sessions"):
        op.create_table(
            "ai_terminal_sessions",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("server_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("ai_servers.id", ondelete="CASCADE"), nullable=False),
            sa.Column("linux_username", sa.String(length=64), nullable=False),
            sa.Column("tmux_session_name", sa.String(length=80), nullable=False),
            sa.Column("title", sa.String(length=120), nullable=False, server_default="终端 1"),
            sa.Column("cwd", sa.String(length=300), nullable=False),
            sa.Column("cols", sa.Integer(), nullable=False, server_default="120"),
            sa.Column("rows", sa.Integer(), nullable=False, server_default="36"),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="active"),
            sa.Column("last_active_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )
        op.create_index("ix_ai_term_sess_user_srv", "ai_terminal_sessions", ["tenant_id", "user_id", "server_id"])


def downgrade() -> None:
    conn = op.get_bind()
    for tbl in (
        "ai_terminal_sessions",
        "ai_user_git_credentials",
        "ai_user_hosts",
        "ai_servers",
    ):
        if _table_exists(conn, tbl):
            op.drop_table(tbl)
