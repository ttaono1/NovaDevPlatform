"""
用户模型

实现用户认证与基本信息管理
"""

import uuid
from enum import Enum

from sqlalchemy import Boolean, ForeignKey, String, Text, DateTime
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from typing import TYPE_CHECKING

from datetime import datetime
from app.models.base import BaseModel, SoftDeleteMixin

if TYPE_CHECKING:
    from app.models.project import Project
    from app.models.sys_admin import Group, Permission


class UserRole(str, Enum):
    """
    用户角色枚举
    
    Attributes:
        SUPER_ADMIN: 超级管理员，拥有所有权限
        ADMIN: 项目管理员
        MEMBER: 普通成员
        VIEWER: 只读用户
    """
    SUPER_ADMIN = "super_admin"
    ADMIN = "admin"
    MEMBER = "member"
    VIEWER = "viewer"


class User(BaseModel, SoftDeleteMixin):
    """
    用户模型
    
    存储用户认证信息和基本资料，支持多租户隔离。
    
    Attributes:
        id: UUID 主键
        username: 用户名（唯一）
        email: 邮箱（唯一）
        hashed_password: 密码哈希
        full_name: 用户全名
        is_active: 是否激活
        is_superuser: 是否超级管理员
        avatar_url: 头像 URL
        tenant_id: 租户 ID（多租户隔离）
    
    Relationships:
        projects: 用户创建的项目列表
    """
    
    __tablename__ = "users"
    
    # ============== 认证信息 ==============
    username: Mapped[str] = mapped_column(
        String(50),
        unique=True,
        index=True,
        nullable=False,
        comment="用户名",
    )
    
    email: Mapped[str] = mapped_column(
        String(255),
        unique=True,
        index=True,
        nullable=False,
        comment="邮箱地址",
    )
    
    hashed_password: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        comment="密码哈希",
    )
    
    # ============== 用户资料 ==============
    full_name: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        comment="用户全名",
    )
    
    avatar_url: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
        comment="头像 URL",
    )

    mobile: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
        index=True,
        comment="手机号码（用于飞书/IM 独立通讯录自动匹配）",
    )
    
    # ============== 状态标志 ==============
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
        comment="是否激活",
    )
    
    is_superuser: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
        comment="是否超级管理员",
    )
    
    last_login: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="最后登录时间",
    )

    last_login_ip: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        comment="最后登录 IP",
    )

    status: Mapped[str] = mapped_column(
        String(20),
        default="active",
        nullable=False,
        comment="账号生命周期状态: active | disabled | locked | offboarded",
    )

    must_change_password: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
        comment="下次登录是否强制修改密码",
    )

    department_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("iam_departments.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="所属部门 ID",
    )

    job_title: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        comment="岗位/职衔",
    )

    offboarded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="离职处理时间",
    )

    # ============== 空间角色（兼容过渡列，推荐优先通过职能团队/配置中心管理） ==============
    role: Mapped[str | None] = mapped_column(
        String(20),
        nullable=True,
        comment="[Deprecated compat] 空间角色兜底: dev/test(职能团队判不出时用户自选)",
    )

    # ============== 关联关系 ==============
    # 注意：严禁使用 lazy="selectin"，避免每次鉴权查询 User 时隐式关联扫 projects 表
    projects: Mapped[list["Project"]] = relationship(
        "Project",
        back_populates="owner",
        foreign_keys="[Project.owner_id]",
        lazy="select",
    )
    
    # 用户所属组
    groups: Mapped[list["Group"]] = relationship(
        "Group", secondary="sys_user_groups", back_populates="users", lazy="selectin"
    )

    # 用户直接拥有的权限 (单独授权)
    direct_permissions: Mapped[list["Permission"]] = relationship(
        "Permission", secondary="sys_user_permissions", back_populates="users", lazy="selectin"
    )
    
    @property
    def all_permissions(self) -> list[str]:
        """
        聚合用户的所有权限代码 (组权限 + 直接权限)
        """
        try:
            # DEBUG
            perms = {p.code for g in self.groups for p in g.permissions}
            perms.update({p.code for p in self.direct_permissions})
            return list(perms)
        except Exception as e:
            print(f"ERROR in all_permissions: {e}")
            return []

    def __repr__(self) -> str:
        return f"<User(id={self.id}, username={self.username})>"



