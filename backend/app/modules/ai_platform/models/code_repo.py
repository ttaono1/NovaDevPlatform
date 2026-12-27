"""
项目级只读代码仓库注册模型（供 P0-4 内置助手 6 个只读代码工具与 P1-4 知识库 README/docs 检索共用）
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel


class AICodeRepo(BaseModel):
    """只读代码仓库绑定记录（支持按项目可见性隔离 + 可选加密只读 PAT，未配时自动复用用户个人 Git 凭证或匿名）"""

    __tablename__ = "ai_code_repos"
    __table_args__ = (
        Index("ix_ai_code_repos_tenant_proj", "tenant_id", "project_id"),
    )

    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    git_url: Mapped[str] = mapped_column(String(500), nullable=False, comment="仅支持 http:// 或 https:// 仓库地址")
    branch: Mapped[str] = mapped_column(String(120), nullable=False, default="main")
    description: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    visibility: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="project",
        comment="project（关联项目成员可见） | tenant（全租户只读可见） | admin（仅管理员可见）",
    )
    auth_username: Mapped[str] = mapped_column(String(100), nullable=False, default="oauth2")
    auth_token_enc: Mapped[str | None] = mapped_column(Text, nullable=True, comment="AES-256-GCM 加密的仓库级只读 PAT")
    auth_token_masked: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_commit_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_sync_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    activity_snapshot_json: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        default=dict,
        comment="异步 Worker 缓存近 7 天提交活跃快照 {commits_7d, last_commit_at, active_authors_7d, recent_commits}",
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
