"""
用户 Schema
"""

from uuid import UUID
from typing import Any

from pydantic import EmailStr, Field

from app.schemas.base import BaseSchema, IDMixin, TimestampMixin


class UserBase(BaseSchema):
    """用户基础字段"""
    username: str = Field(..., min_length=2, max_length=50, description="用户名")
    email: EmailStr = Field(..., description="邮箱地址")
    full_name: str | None = Field(None, max_length=100, description="用户全名")


class UserCreate(UserBase):
    """创建用户"""
    password: str = Field(..., min_length=6, max_length=100, description="密码")


class PasswordUpdate(BaseSchema):
    """修改密码"""
    old_password: str = Field(..., description="原密码")
    new_password: str = Field(..., min_length=6, max_length=100, description="新密码")


class UserUpdate(BaseSchema):
    """更新用户"""
    email: EmailStr | None = None
    full_name: str | None = None
    password: str | None = Field(None, min_length=6, max_length=100)
    is_active: bool | None = None


class GroupSimple(BaseSchema):
    """简单的组信息"""
    id: UUID
    name: str
    group_code: str | None = None

class UserRead(UserBase, IDMixin, TimestampMixin):
    """用户读取"""
    is_active: bool
    is_superuser: bool
    status: str = "active"
    must_change_password: bool = False
    tenant_id: UUID | None = None
    department_id: UUID | None = None
    mobile: str | None = None
    job_title: str | None = None
    avatar_url: str | None = None
    groups: list[GroupSimple] = []  # Added for frontend role-based filtering

class UserSimple(BaseSchema):
    """简单用户信息"""
    id: UUID
    username: str
