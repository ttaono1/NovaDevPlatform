"""新增Claude 会话台完整会话表、批量派发表、个人策略、三层审批与安全审计表，并写入 8 个 AI RBAC 权限码。

Revision ID: v72_ai_batch_and_governance
Revises: v71_ai_host_and_terminal
Create Date: 2026-12-22
"""

from typing import Sequence, Union
import uuid

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v72_ai_batch_and_governance"
down_revision: Union[str, Sequence[str], None] = "v71_ai_host_and_terminal"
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

    if not _table_exists(conn, "ai_claude_sessions"):
        op.create_table(
            "ai_claude_sessions",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("owner_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("server_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("ai_servers.id", ondelete="CASCADE"), nullable=False),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True),
            sa.Column("linux_user", sa.String(length=64), nullable=False),
            sa.Column("title", sa.String(length=200), nullable=False, server_default="新 Claude 会话"),
            sa.Column("work_dir", sa.String(length=500), nullable=False),
            sa.Column("repo_url", sa.String(length=500), nullable=True),
            sa.Column("config_session_id", sa.String(length=64), nullable=False),
            sa.Column("current_cli_session_id", sa.String(length=64), nullable=False),
            sa.Column("has_started_cli", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("parent_session_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("ai_claude_sessions.id", ondelete="SET NULL"), nullable=True),
            sa.Column("worktree_branch", sa.String(length=160), nullable=True),
            sa.Column("worktree_status", sa.String(length=24), nullable=True),
            sa.Column("permission_mode", sa.String(length=24), nullable=False, server_default="manual"),
            sa.Column("tool_master_allow", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("tool_policy_overrides", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("model", sa.String(length=120), nullable=True),
            sa.Column("subagent_view", sa.String(length=16), nullable=False, server_default="text"),
            sa.Column("project_config_mode", sa.String(length=16), nullable=False, server_default="off"),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="idle"),
            sa.Column("process_epoch", sa.String(length=48), nullable=True),
            sa.Column("config_hash", sa.String(length=64), nullable=True),
            sa.Column("project_config_report", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("child_default_config", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("last_active_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )
        op.create_index("ix_ai_cc_sess_owner_updated", "ai_claude_sessions", ["tenant_id", "owner_id", "updated_at"])
        op.create_index("ix_ai_cc_sess_parent", "ai_claude_sessions", ["parent_session_id"])

    if not _table_exists(conn, "ai_claude_runs"):
        op.create_table(
            "ai_claude_runs",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("session_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("ai_claude_sessions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("prompt", sa.Text(), nullable=False),
            sa.Column("source", sa.String(length=32), nullable=False, server_default="web"),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="queued"),
            sa.Column("process_epoch", sa.String(length=48), nullable=True),
            sa.Column("result_text", sa.Text(), nullable=False, server_default=""),
            sa.Column("error_message", sa.String(length=500), nullable=True),
            sa.Column("input_tokens", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("output_tokens", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("cost_usd", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )
        op.create_index("ix_ai_cc_runs_session_created", "ai_claude_runs", ["session_id", "created_at"])

    if not _table_exists(conn, "ai_claude_run_events"):
        op.create_table(
            "ai_claude_run_events",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("run_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("ai_claude_runs.id", ondelete="CASCADE"), nullable=False),
            sa.Column("seq", sa.Integer(), nullable=False),
            sa.Column("event_type", sa.String(length=48), nullable=False),
            sa.Column("raw_event", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("run_id", "seq", name="uq_ai_cc_run_events_run_seq"),
        )

    if not _table_exists(conn, "ai_claude_approvals"):
        op.create_table(
            "ai_claude_approvals",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("session_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("ai_claude_sessions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("run_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("ai_claude_runs.id", ondelete="CASCADE"), nullable=False),
            sa.Column("request_id", sa.String(length=80), nullable=False),
            sa.Column("process_epoch", sa.String(length=48), nullable=True),
            sa.Column("tool_name", sa.String(length=120), nullable=False),
            sa.Column("tool_input", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="pending"),
            sa.Column("decided_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("updated_input", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
            sa.Column("decision_note", sa.String(length=300), nullable=True),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("run_id", "request_id", name="uq_ai_cc_appr_run_req"),
        )
        op.create_index("ix_ai_cc_appr_session_status", "ai_claude_approvals", ["session_id", "status"])

    if not _table_exists(conn, "ai_claude_queue"):
        op.create_table(
            "ai_claude_queue",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("session_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("ai_claude_sessions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("prompt", sa.Text(), nullable=False),
            sa.Column("source", sa.String(length=32), nullable=False, server_default="web"),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="queued"),
            sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )

    if not _table_exists(conn, "ai_claude_session_shares"):
        op.create_table(
            "ai_claude_session_shares",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("session_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("ai_claude_sessions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("shared_with_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
            sa.Column("shared_with_group_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("sys_groups.id", ondelete="CASCADE"), nullable=True),
            sa.Column("permission", sa.String(length=16), nullable=False, server_default="view"),
            sa.Column("granted_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )

    if not _table_exists(conn, "ai_claude_session_config_items"):
        op.create_table(
            "ai_claude_session_config_items",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("session_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("ai_claude_sessions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("source", sa.String(length=24), nullable=False),
            sa.Column("category", sa.String(length=24), nullable=False, server_default="skills"),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("session_id", "source", "category", "name", name="uq_ai_cc_cfg_item"),
        )

    if not _table_exists(conn, "ai_claude_project_policies"):
        op.create_table(
            "ai_claude_project_policies",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("permission_mode_max", sa.String(length=24), nullable=False, server_default="auto"),
            sa.Column("mcp_carrier_mode", sa.String(length=16), nullable=False, server_default="main"),
            sa.Column("project_config_mode", sa.String(length=16), nullable=False, server_default="off"),
            sa.Column("tool_policy_overrides", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("tenant_id", "project_id", name="uq_ai_cc_proj_policy"),
        )

    if not _table_exists(conn, "ai_claude_feishu_bindings"):
        op.create_table(
            "ai_claude_feishu_bindings",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("session_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("ai_claude_sessions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("owner_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("bind_type", sa.String(length=16), nullable=False, server_default="p2p"),
            sa.Column("chat_id", sa.String(length=120), nullable=False),
            sa.Column("root_message_id", sa.String(length=120), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )

    if not _table_exists(conn, "ai_claude_feishu_approval_cards"):
        op.create_table(
            "ai_claude_feishu_approval_cards",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("session_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("ai_claude_sessions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("run_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("ai_claude_runs.id", ondelete="CASCADE"), nullable=False),
            sa.Column("chat_id", sa.String(length=120), nullable=False),
            sa.Column("message_id", sa.String(length=120), nullable=False),
            sa.Column("approval_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )

    if not _table_exists(conn, "ai_claude_batch_tasks"):
        op.create_table(
            "ai_claude_batch_tasks",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("creator_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("session_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("ai_claude_sessions.id", ondelete="SET NULL"), nullable=True),
            sa.Column("strategy", sa.String(length=16), nullable=False, server_default="merged"),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="queued"),
            sa.Column("extra_prompt", sa.Text(), nullable=False, server_default=""),
            sa.Column("total_items", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("succeeded_items", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("failed_items", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("active_run_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )

    if not _table_exists(conn, "ai_claude_batch_items"):
        op.create_table(
            "ai_claude_batch_items",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("batch_task_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("ai_claude_batch_tasks.id", ondelete="CASCADE"), nullable=False),
            sa.Column("entity_type", sa.String(length=24), nullable=False),
            sa.Column("entity_id", sa.String(length=64), nullable=False),
            sa.Column("entity_title", sa.String(length=240), nullable=False, server_default=""),
            sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="queued"),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("commented", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("result_summary", sa.Text(), nullable=False, server_default=""),
            sa.Column("error_message", sa.String(length=500), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )

    if not _table_exists(conn, "ai_user_policies"):
        op.create_table(
            "ai_user_policies",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("permission_mode_max", sa.String(length=24), nullable=False, server_default="auto"),
            sa.Column("allowed_server_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("builtin_tool_policies", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("bash_prefix_policies", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("platform_mcp_policies", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("updated_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("tenant_id", "user_id", name="uq_ai_user_policies_tenant_user"),
        )

    if not _table_exists(conn, "ai_approvals"):
        op.create_table(
            "ai_approvals",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("category", sa.String(length=32), nullable=False),
            sa.Column("requester_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("approver_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("title", sa.String(length=240), nullable=False),
            sa.Column("detail", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("ref_type", sa.String(length=48), nullable=True),
            sa.Column("ref_id", sa.String(length=64), nullable=True),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="pending"),
            sa.Column("decision_comment", sa.String(length=500), nullable=True),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )
        op.create_index("ix_ai_approvals_tenant_status", "ai_approvals", ["tenant_id", "status", "created_at"])

    if not _table_exists(conn, "ai_audit_logs"):
        op.create_table(
            "ai_audit_logs",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("actor_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("actor_username", sa.String(length=100), nullable=False, server_default="system"),
            sa.Column("event_type", sa.String(length=64), nullable=False),
            sa.Column("target_type", sa.String(length=48), nullable=False, server_default=""),
            sa.Column("target_id", sa.String(length=64), nullable=False, server_default=""),
            sa.Column("action_result", sa.String(length=24), nullable=False, server_default="ok"),
            sa.Column("detail", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("summary", sa.Text(), nullable=False, server_default=""),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )
        op.create_index("ix_ai_audit_tenant_created", "ai_audit_logs", ["tenant_id", "created_at"])
        op.create_index("ix_ai_audit_actor_event", "ai_audit_logs", ["actor_id", "event_type"])

    # 幂等写入 V3 §8 定义的 8 个 RBAC 权限码
    if _table_exists(conn, "sys_permissions"):
        new_perms = [
            ("ai.chat", "AI 智能对话助手", "AI 工作台"),
            ("ai.claude", "Claude 会话台 会话", "AI 工作台"),
            ("ai.terminal", "个人隔离 Web 终端", "AI 工作台"),
            ("ai.batch", "Claude 批量任务派发", "AI 工作台"),
            ("ai.skill.manage", "AI Skill 与 Agent 管理", "统一配置中心"),
            ("ai.gateway.view", "查看 LLM 网关与个人用量", "AI 工作台"),
            ("ai.gateway.manage", "管理 LLM 网关与配额", "统一配置中心"),
            ("ai.admin", "AI 平台超级管理与审计", "统一配置中心"),
        ]
        for code, name, module in new_perms:
            exists = conn.execute(sa.text("SELECT 1 FROM sys_permissions WHERE code = :c"), {"c": code}).first()
            if not exists:
                conn.execute(
                    sa.text(
                        "INSERT INTO sys_permissions (id, tenant_id, code, name, module, created_at, updated_at) "
                        "VALUES (:id, :tenant_id, :code, :name, :module, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                    ),
                    {
                        "id": str(uuid.uuid4()),
                        "tenant_id": "00000000-0000-0000-0000-000000000000",
                        "code": code,
                        "name": name,
                        "module": module,
                    },
                )


def downgrade() -> None:
    for tbl in (
        "ai_audit_logs",
        "ai_approvals",
        "ai_user_policies",
        "ai_claude_batch_items",
        "ai_claude_batch_tasks",
        "ai_claude_feishu_approval_cards",
        "ai_claude_feishu_bindings",
        "ai_claude_project_policies",
        "ai_claude_session_config_items",
        "ai_claude_session_shares",
        "ai_claude_queue",
        "ai_claude_approvals",
        "ai_claude_run_events",
        "ai_claude_runs",
        "ai_claude_sessions",
    ):
        op.execute(sa.text(f"DROP TABLE IF EXISTS {tbl} CASCADE"))
