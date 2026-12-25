"""
系统管理相关 Pydantic Schemas (RBAC)
"""

from datetime import datetime
from typing import Optional, List
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field


# ============== Permission Schemas ==============

class PermissionBase(BaseModel):
    module: str
    name: str
    code: str

class PermissionCreate(PermissionBase):
    pass

class Permission(PermissionBase):
    id: UUID
    
    model_config = ConfigDict(from_attributes=True)


# ============== Group Schemas ==============

class GroupBase(BaseModel):
    name: str
    group_code: Optional[str] = None
    description: Optional[str] = None

class GroupCreate(GroupBase):
    permission_ids: List[UUID] = []

class GroupUpdate(BaseModel):
    name: Optional[str] = None
    group_code: Optional[str] = None
    description: Optional[str] = None
    permission_ids: Optional[List[UUID]] = None

class Group(GroupBase):
    id: UUID
    permissions: List[Permission] = []
    
    model_config = ConfigDict(from_attributes=True)


# ============== User Schemas (Extended for Admin) ==============

class UserBase(BaseModel):
    username: str
    email: str
    full_name: Optional[str] = None
    mobile: Optional[str] = None
    job_title: Optional[str] = None
    department_id: Optional[UUID] = None
    avatar_url: Optional[str] = None
    status: str = "active"
    must_change_password: bool = False
    is_active: bool = True
    is_superuser: bool = False

class UserCreate(UserBase):
    password: str
    group_ids: List[UUID] = []
    direct_permission_ids: List[UUID] = []

class UserUpdate(BaseModel):
    username: Optional[str] = None
    email: Optional[str] = None
    full_name: Optional[str] = None
    mobile: Optional[str] = None
    job_title: Optional[str] = None
    department_id: Optional[UUID] = None
    avatar_url: Optional[str] = None
    status: Optional[str] = None
    must_change_password: Optional[bool] = None
    is_active: Optional[bool] = None
    is_superuser: Optional[bool] = None
    password: Optional[str] = None
    group_ids: Optional[List[UUID]] = None
    direct_permission_ids: Optional[List[UUID]] = None

class User(UserBase):
    id: UUID
    last_login: Optional[datetime] = None
    last_login_ip: Optional[str] = None
    offboarded_at: Optional[datetime] = None
    groups: List[Group] = []
    direct_permissions: List[Permission] = []
    
    model_config = ConfigDict(from_attributes=True)

class UserWithPermissions(User):
    # 聚合后的权限列表
    all_permissions: List[str] = []
    # 接口测试空间的「有效角色」: admin/dev/test/None(由 get_user_role 计算)
    role: Optional[str] = None
