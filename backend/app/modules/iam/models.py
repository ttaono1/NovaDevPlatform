"""
IAM 组织架构、外部身份联邦与安全审计模型（L0-A）
"""

from __future__ import annotations

import uuid

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel


class IAMDepartment(BaseModel):
    """树形部门表（支持组织架构管理与未来按部门数据权限扩展）"""

    __tablename__ = "iam_departments"
    __table_args__ = (
        Index("ix_iam_departments_tenant_parent", "tenant_id", "parent_id"),
    )

    name: Mapped[str] = mapped_column(String(100), nullable=False, comment="部门名称")
    code: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="部门编码")
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("iam_departments.id", ondelete="SET NULL"),
        nullable=True,
        comment="上级部门 ID",
    )
    leader_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="部门负责人 ID",
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="排序值")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, comment="是否启用")


class IAMUserIdentity(BaseModel):
    """
    统一外部身份联邦表（L0-A）
    收编飞书 open_id / 企微 / 钉钉 / SSO / OIDC / LDAP 身份映射，
    供通知中心私聊、扫码/SSO 登录与 AI 机器人共用。
    """

    __tablename__ = "iam_user_identities"
    __table_args__ = (
        UniqueConstraint("tenant_id", "provider", "external_id", name="uq_iam_ident_tenant_prov_ext"),
        UniqueConstraint("tenant_id", "provider", "user_id", name="uq_iam_ident_tenant_prov_user"),
        Index("ix_iam_ident_tenant_user", "tenant_id", "user_id"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        comment="平台用户 ID",
    )
    provider: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="feishu",
        comment="外部身份源: feishu | wechat | dingtalk | oidc | ldap",
    )
    external_id: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        comment="外部身份唯一标识（如飞书 open_id）",
    )
    union_id: Mapped[str | None] = mapped_column(String(128), nullable=True, comment="跨应用 union_id")
    external_user_id: Mapped[str | None] = mapped_column(String(128), nullable=True, comment="企业内员工 ID")
    display_name: Mapped[str | None] = mapped_column(String(100), nullable=True, comment="外部显示名称")
    bind_method: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="manual",
        comment="绑定方式: auto | manual | sso",
    )
    notify_enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        comment="是否允许该外部身份接收私聊通知",
    )
    extra_meta: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        comment="扩展元数据与通知偏好覆盖",
    )


class IAMLoginAudit(BaseModel):
    """登录与安全操作审计日志"""

    __tablename__ = "iam_login_audits"
    __table_args__ = (
        Index("ix_iam_audits_tenant_time", "tenant_id", "created_at"),
        Index("ix_iam_audits_user_time", "user_id", "created_at"),
    )

    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="关联用户 ID",
    )
    username: Mapped[str] = mapped_column(String(100), nullable=False, default="", comment="用户名")
    action: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
        comment="事件: login_success | login_failed | logout | refresh | force_logout | password_change | password_reset | offboard | register",
    )
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="客户端 IP")
    user_agent: Mapped[str | None] = mapped_column(String(300), nullable=True, comment="客户端 UA")
    success: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, comment="是否成功")
    detail: Mapped[str | None] = mapped_column(String(500), nullable=True, comment="补充说明")


__all__ = ["IAMDepartment", "IAMUserIdentity", "IAMLoginAudit"]
