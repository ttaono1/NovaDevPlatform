"""
Claude 会话台全能会话、事件流、审批、分享、Worktree、飞书双向绑定与批量派发模型
对应迁移：v71_ai_claude_sessions（扩展）与 v72_ai_batch_and_governance
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel


class AIClaudeSession(BaseModel):
    """Claude 会话台 常驻会话主表（支持配置隔离、稳定 config_session_id 与 Worktree 树）"""

    __tablename__ = "ai_claude_sessions"
    __table_args__ = (
        Index("ix_ai_cc_sess_owner_updated", "tenant_id", "owner_id", "updated_at"),
        Index("ix_ai_cc_sess_parent", "parent_session_id"),
    )

    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    server_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_servers.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="SET NULL"), nullable=True
    )
    linux_user: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False, default="新 Claude 会话")
    work_dir: Mapped[str] = mapped_column(String(500), nullable=False)
    repo_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    # 稳定目录键与 /clear 后的 CLI session ID 解耦
    config_session_id: Mapped[str] = mapped_column(String(64), nullable=False)
    current_cli_session_id: Mapped[str] = mapped_column(String(64), nullable=False)
    has_started_cli: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Worktree 隔离分支子会话
    parent_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_claude_sessions.id", ondelete="SET NULL"), nullable=True
    )
    worktree_branch: Mapped[str | None] = mapped_column(String(160), nullable=True)
    worktree_status: Mapped[str | None] = mapped_column(
        String(24), nullable=True, comment="active | merged | removed"
    )

    permission_mode: Mapped[str] = mapped_column(
        String(24), nullable=False, default="manual", comment="manual | accept_edits | auto"
    )
    writable_dirs: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, comment="manual 模式下允许自动写文件的相对目录白名单"
    )
    tool_master_allow: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    tool_policy_overrides: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    subagent_view: Mapped[str] = mapped_column(
        String(16), nullable=False, default="text", comment="off | lifecycle | text | full"
    )
    project_config_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="off", comment="off | default"
    )
    mcp_carrier_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="inherit", comment="inherit | main | agent"
    )
    custom_instructions: Mapped[str] = mapped_column(
        Text, nullable=False, default="", comment="当前会话专属自定义指令与上下文约束"
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="idle", comment="idle | running | waiting_approval | archived"
    )
    process_epoch: Mapped[str | None] = mapped_column(String(48), nullable=True)
    config_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    project_config_report: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    child_default_config: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    last_active_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AIClaudeRun(BaseModel):
    """Claude 会话台单轮提问执行记录"""

    __tablename__ = "ai_claude_runs"
    __table_args__ = (
        Index("ix_ai_cc_runs_session_created", "session_id", "created_at"),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_claude_sessions.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="web", comment="web | feishu | batch")
    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="queued",
        comment="queued | running | completed | failed | interrupted | unknown",
    )
    process_epoch: Mapped[str | None] = mapped_column(String(48), nullable=True)
    result_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolution: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
        comment="unknown 态人工确认结果：acknowledged | aborted | auto_recovered",
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AIClaudeRunEvent(BaseModel):
    """Claude Run 有序事件流持久化（支持刷新/断线 `after_seq` 回放）"""

    __tablename__ = "ai_claude_run_events"
    __table_args__ = (
        UniqueConstraint("run_id", "seq", name="uq_ai_cc_run_events_run_seq"),
    )

    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_claude_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(String(48), nullable=False)
    raw_event: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)


class AIClaudeApproval(BaseModel):
    """Claude 会话台工具执行与 AskUserQuestion 审批闭环记录"""

    __tablename__ = "ai_claude_approvals"
    __table_args__ = (
        UniqueConstraint("run_id", "request_id", name="uq_ai_cc_appr_run_req"),
        Index("ix_ai_cc_appr_session_status", "session_id", "status"),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_claude_sessions.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_claude_runs.id", ondelete="CASCADE"), nullable=False
    )
    request_id: Mapped[str] = mapped_column(String(80), nullable=False)
    process_epoch: Mapped[str | None] = mapped_column(String(48), nullable=True)
    tool_name: Mapped[str] = mapped_column(String(120), nullable=False)
    tool_input: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="pending",
        comment="pending | allow | allow_session | deny | expired",
    )
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_input: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    decision_note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AIClaudeQueueItem(BaseModel):
    """同一会话串行排队队列（上限 32 条）"""

    __tablename__ = "ai_claude_queue"
    __table_args__ = (
        Index("ix_ai_cc_queue_session_status", "session_id", "status", "created_at"),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_claude_sessions.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="web")
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="queued", comment="queued | dispatched | cancelled"
    )
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)


class AIClaudeSessionShare(BaseModel):
    """个人会话分享权限（view 只读 / operate 可发消息与答 AskUserQuestion，Linux 身份恒锁定 owner）"""

    __tablename__ = "ai_claude_session_shares"
    __table_args__ = (
        Index("ix_ai_cc_shares_session", "session_id"),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_claude_sessions.id", ondelete="CASCADE"), nullable=False
    )
    shared_with_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    shared_with_group_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sys_groups.id", ondelete="CASCADE"), nullable=True
    )
    permission: Mapped[str] = mapped_column(String(16), nullable=False, default="view", comment="view | operate")
    granted_by_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )


class AIClaudeSessionConfigItem(BaseModel):
    """会话级四源 Skill / Agent / Command 勾选配置项"""

    __tablename__ = "ai_claude_session_config_items"
    __table_args__ = (
        UniqueConstraint("session_id", "source", "category", "name", name="uq_ai_cc_cfg_item"),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_claude_sessions.id", ondelete="CASCADE"), nullable=False
    )
    source: Mapped[str] = mapped_column(String(24), nullable=False, comment="platform | personal | team | project")
    category: Mapped[str] = mapped_column(String(24), nullable=False, default="skills", comment="skills | agents | commands")
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class AIClaudeProjectPolicy(BaseModel):
    """项目级 Claude 执行安全策略与 MCP 载体偏好"""

    __tablename__ = "ai_claude_project_policies"
    __table_args__ = (
        UniqueConstraint("tenant_id", "project_id", name="uq_ai_cc_proj_policy"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    permission_mode_max: Mapped[str] = mapped_column(String(24), nullable=False, default="auto")
    mcp_carrier_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="main", comment="main | agent")
    project_config_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="off")
    tool_policy_overrides: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)


class AIClaudeFeishuBinding(BaseModel):
    """飞书私聊 / 群聊 / 话题 与Claude 会话台 会话的双向绑定"""

    __tablename__ = "ai_claude_feishu_bindings"
    __table_args__ = (
        Index("ix_ai_cc_fs_bind_chat", "tenant_id", "chat_id"),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_claude_sessions.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    bind_type: Mapped[str] = mapped_column(String(16), nullable=False, default="p2p", comment="p2p | group | thread")
    chat_id: Mapped[str] = mapped_column(String(120), nullable=False)
    root_message_id: Mapped[str | None] = mapped_column(String(120), nullable=True)


class AIClaudeFeishuApprovalCard(BaseModel):
    """飞书聚合审批卡片索引（每轮 1 张聚合卡，200ms 去抖合并并行审批）"""

    __tablename__ = "ai_claude_feishu_approval_cards"

    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_claude_sessions.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_claude_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    chat_id: Mapped[str] = mapped_column(String(120), nullable=False)
    message_id: Mapped[str] = mapped_column(String(120), nullable=False)
    approval_ids: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)


class AIClaudeBatchTask(BaseModel):
    """任务直派与批量派发主批次表（支持 merged 合并一轮 与 per_item 逐项串行）"""

    __tablename__ = "ai_claude_batch_tasks"
    __table_args__ = (
        Index("ix_ai_cc_batch_creator", "tenant_id", "creator_id", "created_at"),
    )

    creator_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_claude_sessions.id", ondelete="SET NULL"), nullable=True
    )
    strategy: Mapped[str] = mapped_column(
        String(16), nullable=False, default="merged", comment="merged | per_item"
    )
    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="queued",
        comment="queued | running | succeeded | partial | failed",
    )
    extra_prompt: Mapped[str] = mapped_column(Text, nullable=False, default="")
    total_items: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    succeeded_items: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_items: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    active_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)


class AIClaudeBatchItem(BaseModel):
    """批量派发明细项（支持 Defect / TestExecution / TestPlan / ExecutionSuite）"""

    __tablename__ = "ai_claude_batch_items"
    __table_args__ = (
        Index("ix_ai_cc_batch_items_task", "batch_task_id", "status"),
    )

    batch_task_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_claude_batch_tasks.id", ondelete="CASCADE"), nullable=False
    )
    entity_type: Mapped[str] = mapped_column(
        String(24), nullable=False, comment="defect | execution | plan | suite"
    )
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_title: Mapped[str] = mapped_column(String(240), nullable=False, default="")
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="queued", comment="queued | running | succeeded | failed"
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    commented: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    result_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
