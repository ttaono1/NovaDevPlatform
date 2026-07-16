"""
系统管理模型 (RBAC)

实现用户组、权限、以及相关的关联表。
"""

import uuid
from sqlalchemy import Column, ForeignKey, String, Table, Text, Boolean
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel

# ============== 关联表 ==============

# 用户与组的关联
user_groups = Table(
    "sys_user_groups",
    BaseModel.metadata,
    Column("user_id", UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("group_id", UUID(as_uuid=True), ForeignKey("sys_groups.id", ondelete="CASCADE"), primary_key=True),
)

# 组与权限的关联
group_permissions = Table(
    "sys_group_permissions",
    BaseModel.metadata,
    Column("group_id", UUID(as_uuid=True), ForeignKey("sys_groups.id", ondelete="CASCADE"), primary_key=True),
    Column("permission_id", UUID(as_uuid=True), ForeignKey("sys_permissions.id", ondelete="CASCADE"), primary_key=True),
)

# 用户与权限的直接关联 (单独授权)
user_permissions = Table(
    "sys_user_permissions",
    BaseModel.metadata,
    Column("user_id", UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("permission_id", UUID(as_uuid=True), ForeignKey("sys_permissions.id", ondelete="CASCADE"), primary_key=True),
)


# ============== 权限模型 ==============

class Permission(BaseModel):
    """
    权限项模型
    
    Attributes:
        module: 所属模块 (e.g., "配置中心")
        name: 权限名称 (e.g., "用户管理-编辑")
        code: 权限代码 (e.g., "sys:user:edit")
    """
    __tablename__ = "sys_permissions"

    module: Mapped[str] = mapped_column(String(100), index=True, nullable=False, comment="所属模块")
    name: Mapped[str] = mapped_column(String(100), nullable=False, comment="权限名称")
    code: Mapped[str] = mapped_column(String(100), unique=True, index=True, nullable=False, comment="权限代码")

    # 关联
    groups: Mapped[list["Group"]] = relationship(
        "Group", secondary=group_permissions, back_populates="permissions"
    )
    users: Mapped[list["User"]] = relationship(
        "User", secondary=user_permissions, back_populates="direct_permissions"
    )

    def __repr__(self) -> str:
        return f"<Permission(code={self.code}, name={self.name})>"


# ============== 用户组模型 ==============

class Group(BaseModel):
    """
    用户组模型
    
    Attributes:
        name: 组名称
        description: 组描述
    """
    __tablename__ = "sys_groups"

    name: Mapped[str] = mapped_column(String(100), unique=True, index=True, nullable=False, comment="组名称")
    group_code: Mapped[str | None] = mapped_column(String(50), index=True, nullable=True, comment="组编码")
    description: Mapped[str | None] = mapped_column(Text, nullable=True, comment="组描述")

    # 关联
    users: Mapped[list["User"]] = relationship(
        "User", secondary=user_groups, back_populates="groups"
    )
    permissions: Mapped[list["Permission"]] = relationship(
        "Permission", secondary=group_permissions, back_populates="groups", lazy="selectin"
    )

    def __repr__(self) -> str:
        return f"<Group(name={self.name})>"
