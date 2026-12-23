"""
执行服务器、Host Agent 状态、个人 Linux 账号目录映射、Git 加密凭据与 Web 终端模型（对应迁移 v71）
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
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


class AIServer(BaseModel):
    """受管执行服务器与独立 Python Host Agent 注册表"""

    __tablename__ = "ai_servers"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_ai_servers_tenant_name"),
        UniqueConstraint("agent_token_hash", name="uq_ai_servers_token_hash"),
    )

    name: Mapped[str] = mapped_column(String(100), nullable=False, comment="服务器显示名称（如 开发服务器-01）")
    host: Mapped[str] = mapped_column(String(200), nullable=False, comment="主机 IP 或域名")
    description: Mapped[str | None] = mapped_column(String(300), nullable=True)
    home_base_dir: Mapped[str] = mapped_column(
        String(200), nullable=False, default="/archive/home", comment="个人隔离主目录根路径"
    )
    team_config_dir: Mapped[str] = mapped_column(
        String(200), nullable=False, default="/opt/claude-code-config", comment="团队共享 Skill/Agent 配置仓库目录"
    )
    agent_token_prefix: Mapped[str] = mapped_column(String(24), nullable=False)
    agent_token_hash: Mapped[str] = mapped_column(String(64), nullable=False, comment="Host Agent 连接令牌 SHA-256")
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="offline", comment="online | offline | degraded"
    )
    agent_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    claude_cli_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    capabilities: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, comment="Agent 上报的能力令牌列表"
    )
    metrics_snapshot: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, comment="CPU / 内存 / 活跃 PTY / 活跃 Claude 进程指标"
    )
    max_sessions_per_user: Mapped[int] = mapped_column(
        Integer, nullable=False, default=20, comment="单用户最大并发 Claude 会话上限"
    )
    scope: Mapped[str] = mapped_column(
        String(20), nullable=False, default="global", comment="global(全局共享) | personal(个人专属)"
    )
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True,
        comment="scope=personal 时的专属归属用户 ID"
    )
    shared_user_ids: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list,
        comment="scope=personal 时归属人或管理员授权可协同访问的成员 user_id 列表"
    )
    is_personal_exempt: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, comment="个人独占服务器是否豁免 cgroup 资源惩罚"
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AIUserHostMapping(BaseModel):
    """平台账号 ↔ 执行服务器 Linux 账号与个人隔离主目录映射"""

    __tablename__ = "ai_user_hosts"
    __table_args__ = (
        UniqueConstraint("server_id", "linux_username", name="uq_ai_user_hosts_srv_linux"),
        UniqueConstraint("tenant_id", "user_id", "server_id", name="uq_ai_user_hosts_user_srv"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    server_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_servers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    linux_username: Mapped[str] = mapped_column(String(64), nullable=False, comment="映射的 Linux 操作系统用户名")
    home_dir: Mapped[str] = mapped_column(String(300), nullable=False, comment="个人隔离主目录(0700)，如 /archive/home/tongtao")
    default_work_dir: Mapped[str] = mapped_column(String(300), nullable=False, comment="默认工作目录")
    provisioned_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active", comment="active | disabled")


class AIUserGitCredential(BaseModel):
    """个人 Git 仓库访问凭据（AES-256-GCM + AAD 加密，仅克隆时经鉴权 WS 瞬态传给 Host Agent，不落 Master 磁盘）"""

    __tablename__ = "ai_user_git_credentials"
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id", "host_domain", name="uq_ai_git_cred_user_domain"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    host_domain: Mapped[str] = mapped_column(String(150), nullable=False, comment="Git 域名，如 git.ugeecloud.com")
    auth_type: Mapped[str] = mapped_column(String(16), nullable=False, default="pat", comment="pat | ssh")
    git_username: Mapped[str] = mapped_column(String(100), nullable=False, default="oauth2")
    secret_enc: Mapped[str] = mapped_column(Text, nullable=False, comment="加密的 PAT 或 SSH 私钥")
    secret_masked: Mapped[str] = mapped_column(String(32), nullable=False, default="****")


class AITerminalSession(BaseModel):
    """个人多标签 Web 终端会话记录（底层绑定执行机 tmux session，刷新/断网可重连保持现场）"""

    __tablename__ = "ai_terminal_sessions"
    __table_args__ = (
        Index("ix_ai_term_sess_user_srv", "tenant_id", "user_id", "server_id"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    server_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_servers.id", ondelete="CASCADE"), nullable=False
    )
    linux_username: Mapped[str] = mapped_column(String(64), nullable=False)
    tmux_session_name: Mapped[str] = mapped_column(String(80), nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False, default="终端 1")
    cwd: Mapped[str] = mapped_column(String(300), nullable=False)
    cols: Mapped[int] = mapped_column(Integer, nullable=False, default=120)
    rows: Mapped[int] = mapped_column(Integer, nullable=False, default=36)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active", comment="active | closed")
    last_active_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AIFileShare(BaseModel):
    """个人隔离文件共享表：支持「部门共享」(share_type=department) 与「生成外链访问」(share_type=link)"""

    __tablename__ = "ai_file_shares"
    __table_args__ = (
        Index("ix_ai_file_shares_owner_type", "tenant_id", "owner_id", "share_type"),
        Index("ix_ai_file_shares_group", "tenant_id", "share_type", "group_id"),
        Index("ix_ai_file_shares_token", "share_token"),
    )

    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    server_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_servers.id", ondelete="CASCADE"), nullable=False
    )
    linux_username: Mapped[str] = mapped_column(String(64), nullable=False)
    home_dir: Mapped[str] = mapped_column(String(300), nullable=False)
    file_path: Mapped[str] = mapped_column(String(500), nullable=False)
    file_name: Mapped[str] = mapped_column(String(200), nullable=False)
    is_dir: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    file_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    share_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default="link", comment="department | link"
    )
    group_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sys_groups.id", ondelete="CASCADE"), nullable=True
    )
    share_token: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)
    permission: Mapped[str] = mapped_column(String(16), nullable=False, default="read", comment="read | write")
    description: Mapped[str | None] = mapped_column(String(300), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    access_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
