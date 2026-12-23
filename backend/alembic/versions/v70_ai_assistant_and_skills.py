"""新增内置多轮助手、分层 Agent、四源 Skill 版本管理、写意图确认卡、项目记忆与统一 MCP 令牌表。

Revision ID: v70_ai_assistant_and_skills
Revises: v69_feishu_im_and_bindings
Create Date: 2026-12-22
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v70_ai_assistant_and_skills"
down_revision: Union[str, Sequence[str], None] = "v69_feishu_im_and_bindings"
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

    if not _table_exists(conn, "ai_platform_settings"):
        op.create_table(
            "ai_platform_settings",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("setting_key", sa.String(length=80), nullable=False),
            sa.Column("setting_value", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("updated_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("tenant_id", "setting_key", name="uq_ai_plat_settings_tenant_key"),
        )

    if not _table_exists(conn, "ai_agents"):
        op.create_table(
            "ai_agents",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("code", sa.String(length=64), nullable=False),
            sa.Column("name", sa.String(length=100), nullable=False),
            sa.Column("layer", sa.String(length=16), nullable=False, server_default="sub"),
            sa.Column("route_alias", sa.String(length=120), nullable=True),
            sa.Column("system_prompt", sa.Text(), nullable=False, server_default=""),
            sa.Column("tools", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("delegate_roles", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("skills", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("max_tool_calls", sa.Integer(), nullable=False, server_default="12"),
            sa.Column("timeout_seconds", sa.Integer(), nullable=False, server_default="120"),
            sa.Column("thinking_budget", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("tenant_id", "code", name="uq_ai_agents_tenant_code"),
        )

    if not _table_exists(conn, "ai_skills"):
        op.create_table(
            "ai_skills",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("code", sa.String(length=80), nullable=False),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("scope", sa.String(length=20), nullable=False, server_default="system"),
            sa.Column("owner_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True),
            sa.Column("description", sa.String(length=240), nullable=False),
            sa.Column("when_to_use", sa.String(length=200), nullable=False, server_default=""),
            sa.Column("priority", sa.Integer(), nullable=False, server_default="80"),
            sa.Column("claude_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("triggers", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("triggers_all", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("gated_tools", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("body_md", sa.Text(), nullable=False, server_default=""),
            sa.Column("active_version", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("is_builtin", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("tenant_id", "scope", "code", "owner_id", "project_id", name="uq_ai_skills_scope_code"),
        )
        op.create_index("ix_ai_skills_tenant_code", "ai_skills", ["tenant_id", "code"])

    if not _table_exists(conn, "ai_skill_versions"):
        op.create_table(
            "ai_skill_versions",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("skill_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("ai_skills.id", ondelete="CASCADE"), nullable=False),
            sa.Column("version", sa.Integer(), nullable=False),
            sa.Column("description", sa.String(length=240), nullable=False),
            sa.Column("gated_tools", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("triggers", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("body_md", sa.Text(), nullable=False),
            sa.Column("editor_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("change_note", sa.String(length=200), nullable=False, server_default=""),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("skill_id", "version", name="uq_ai_skill_ver_id_ver"),
        )
        op.create_index("ix_ai_skill_versions_skill_id", "ai_skill_versions", ["skill_id"])

    if not _table_exists(conn, "ai_conversations"):
        op.create_table(
            "ai_conversations",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("owner_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("scope_type", sa.String(length=20), nullable=False, server_default="personal"),
            sa.Column("scope_id", sa.String(length=64), nullable=True),
            sa.Column("title", sa.String(length=200), nullable=False, server_default="新对话"),
            sa.Column("entry", sa.String(length=32), nullable=False, server_default="web"),
            sa.Column("pinned", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("message_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("last_active_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )
        op.create_index("ix_ai_conv_owner_updated", "ai_conversations", ["tenant_id", "owner_id", "updated_at"])
        op.create_index("ix_ai_conv_scope", "ai_conversations", ["tenant_id", "scope_type", "scope_id"])

    if not _table_exists(conn, "ai_messages"):
        op.create_table(
            "ai_messages",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("conversation_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("ai_conversations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("role", sa.String(length=20), nullable=False),
            sa.Column("content", sa.Text(), nullable=False, server_default=""),
            sa.Column("tool_traces", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("citations", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("page_context", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("input_tokens", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("output_tokens", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )
        op.create_index("ix_ai_msg_conv_created", "ai_messages", ["conversation_id", "created_at"])
        op.create_index("ix_ai_msg_job_id", "ai_messages", ["job_id"])

    if not _table_exists(conn, "ai_conversation_digests"):
        op.create_table(
            "ai_conversation_digests",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("conversation_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("ai_conversations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("upto_message_created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("summary_md", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )
        op.create_index("ix_ai_conv_digests_conv", "ai_conversation_digests", ["conversation_id"])

    if not _table_exists(conn, "ai_jobs"):
        op.create_table(
            "ai_jobs",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("conversation_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("ai_conversations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="running"),
            sa.Column("error_message", sa.String(length=500), nullable=True),
            sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )
        op.create_index("ix_ai_jobs_conv", "ai_jobs", ["conversation_id"])

    if not _table_exists(conn, "ai_job_events"):
        op.create_table(
            "ai_job_events",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("job_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("ai_jobs.id", ondelete="CASCADE"), nullable=False),
            sa.Column("seq", sa.Integer(), nullable=False),
            sa.Column("event_type", sa.String(length=40), nullable=False),
            sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("job_id", "seq", name="uq_ai_job_events_job_seq"),
        )
        op.create_index("ix_ai_job_events_job_id", "ai_job_events", ["job_id"])

    if not _table_exists(conn, "ai_intents"):
        op.create_table(
            "ai_intents",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("conversation_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("ai_conversations.id", ondelete="SET NULL"), nullable=True),
            sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("creator_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("intent_type", sa.String(length=48), nullable=False),
            sa.Column("title", sa.String(length=200), nullable=False),
            sa.Column("diff_preview", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("action_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
            sa.Column("confirmed_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("executed_result", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )
        op.create_index("ix_ai_intents_conv_status", "ai_intents", ["conversation_id", "status"])
        op.create_index("ix_ai_intents_creator_status", "ai_intents", ["tenant_id", "creator_id", "status"])

    if not _table_exists(conn, "ai_scope_memory"):
        op.create_table(
            "ai_scope_memory",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("category", sa.String(length=32), nullable=False, server_default="convention"),
            sa.Column("title", sa.String(length=150), nullable=False),
            sa.Column("content", sa.Text(), nullable=False),
            sa.Column("created_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )
        op.create_index("ix_ai_scope_mem_project", "ai_scope_memory", ["tenant_id", "project_id"])

    if not _table_exists(conn, "ai_mcp_tokens"):
        op.create_table(
            "ai_mcp_tokens",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("name", sa.String(length=100), nullable=False, server_default="MCP Token"),
            sa.Column("token_kind", sa.String(length=24), nullable=False, server_default="personal_terminal"),
            sa.Column("token_prefix", sa.String(length=24), nullable=False),
            sa.Column("token_hash", sa.String(length=64), nullable=False),
            sa.Column("bound_claude_session_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("tool_policy_overrides", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("token_hash", name="uq_ai_mcp_tokens_hash"),
        )
        op.create_index("ix_ai_mcp_tokens_user", "ai_mcp_tokens", ["tenant_id", "user_id"])
        op.create_index("ix_ai_mcp_tokens_claude_sess", "ai_mcp_tokens", ["bound_claude_session_id"])


def downgrade() -> None:
    conn = op.get_bind()
    for tbl in (
        "ai_mcp_tokens",
        "ai_scope_memory",
        "ai_intents",
        "ai_job_events",
        "ai_jobs",
        "ai_conversation_digests",
        "ai_messages",
        "ai_conversations",
        "ai_skill_versions",
        "ai_skills",
        "ai_agents",
        "ai_platform_settings",
    ):
        if _table_exists(conn, tbl):
            op.drop_table(tbl)
