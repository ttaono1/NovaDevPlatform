"""
AI 平台治理、个人三态权限策略、三层审批中心与全链路审计日志模型（对应迁移 v72）
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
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


class AIUserPolicy(BaseModel):
    """
    管理员个人执行策略（生效优先级：系统硬禁止 > 管理员个人策略 > 项目策略 > 个人偏好）
    """

    __tablename__ = "ai_user_policies"
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id", name="uq_ai_user_policies_tenant_user"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    permission_mode_max: Mapped[str] = mapped_column(
        String(24), nullable=False, default="auto", comment="manual | accept_edits | auto"
    )
    allowed_server_ids: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, comment="允许访问的执行服务器 ID 白名单(空表示不额外限制)"
    )
    builtin_tool_policies: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, comment="内置工具三态策略 {Bash/Edit/Write: allow|ask|deny}"
    )
    bash_prefix_policies: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, comment="Bash 命令前缀策略 {'rm -rf': 'deny', 'pytest': 'allow'}"
    )
    platform_mcp_policies: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, comment="平台 MCP 工具三态策略 {tool_name: allow|ask|deny}"
    )
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class AIApprovalRecord(BaseModel):
    """
    统一三层审批中心（汇总高危操作、AI 测试结果人工复核、自愈补丁合并、超额预算申请）
    """

    __tablename__ = "ai_approvals"
    __table_args__ = (
        Index("ix_ai_approvals_tenant_status", "tenant_id", "status", "created_at"),
    )

    category: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        comment="claude_tool | ai_intent | test_review | self_healing | quota_request | high_risk_batch",
    )
    requester_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    approver_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    detail: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    ref_type: Mapped[str | None] = mapped_column(String(48), nullable=True)
    ref_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="pending", comment="pending | approved | rejected | expired"
    )
    decision_comment: Mapped[str | None] = mapped_column(String(500), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AIAuditLog(BaseModel):
    """AI 平台全链路安全审计日志（所有密钥/策略/审批/终端/Claude 会话台关键动作脱敏落盘）"""

    __tablename__ = "ai_audit_logs"
    __table_args__ = (
        Index("ix_ai_audit_tenant_created", "tenant_id", "created_at"),
        Index("ix_ai_audit_actor_event", "actor_id", "event_type"),
    )

    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    actor_username: Mapped[str] = mapped_column(String(100), nullable=False, default="system")
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target_type: Mapped[str] = mapped_column(String(48), nullable=False, default="")
    target_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    action_result: Mapped[str] = mapped_column(String(24), nullable=False, default="ok")
    detail: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")


class AITerminalCliAudit(BaseModel):
    """
    终端直接运行 `claude` CLI 的轻量对话审计摘要表。
    采用 byte offset 增量采集 + 丢弃 tool_result/thinking/图片 + 单条严格截断 + 最多保留 100 轮 + 90 天自动清理，
    防止原生大 JSONL 导致数据库膨胀。
    """

    __tablename__ = "ai_terminal_cli_audits"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "server_id",
            "linux_username",
            "cli_session_id",
            name="uq_ai_terminal_cli_audits_session",
        ),
        Index("ix_ai_terminal_cli_audits_tenant_active", "tenant_id", "last_active_at"),
        Index("ix_ai_terminal_cli_audits_owner", "tenant_id", "owner_id", "last_active_at"),
    )

    server_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_servers.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    linux_username: Mapped[str] = mapped_column(String(64), nullable=False)
    cli_session_id: Mapped[str] = mapped_column(String(128), nullable=False)
    project_dir: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    title: Mapped[str] = mapped_column(String(240), nullable=False, default="终端 CLI 会话")
    model: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    turns_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_byte_offset: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    file_mtime: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    turns_summary: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    last_active_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
