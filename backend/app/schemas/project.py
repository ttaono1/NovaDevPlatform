"""
项目 Schema
"""

from typing import List, Optional
from uuid import UUID

from pydantic import Field

from app.models.project import ProjectPriority, ProjectStatus
from app.schemas.base import BaseSchema, IDMixin, TimestampMixin
from app.schemas.user import UserSimple


class ProjectBase(BaseSchema):
    """项目基础字段"""
    name: str = Field(..., min_length=1, max_length=100, description="项目名称")
    code: str = Field(..., min_length=2, max_length=50, pattern=r"^[a-zA-Z][a-zA-Z0-9_-]*$", description="项目编码")
    description: str | None = Field(None, description="项目描述")
    priority: ProjectPriority = Field(ProjectPriority.P2, description="项目优先级")
    product_module: str | None = Field(None, max_length=100, description="关联产品")
    product_category: str | None = Field(None, max_length=100, description="产品分类")
    related_requirements: str | None = Field(None, description="相关需求")
    status: ProjectStatus = Field(ProjectStatus.NEW, description="项目状态")
    project_manager_ids: List[UUID] = Field(default_factory=list, description="项目经理 IDs")
    product_owner_ids: List[UUID] = Field(default_factory=list, description="产品责任人 IDs")
    dev_lead_ids: List[UUID] = Field(default_factory=list, description="开发责任人 IDs")
    test_lead_ids: List[UUID] = Field(default_factory=list, description="测试责任人 IDs")
    duration: int | None = Field(None, description="工期 (天)")
    start_date: str | None = Field(None, description="开始时间")
    end_date: str | None = Field(None, description="结束时间")
    is_reviewed: bool = Field(True, description="是否已通过评审")


class ProjectCreate(ProjectBase):
    """创建项目"""
    pass


class ProjectUpdate(BaseSchema):
    """更新项目"""
    name: str | None = Field(None, min_length=1, max_length=100)
    description: str | None = None
    status: ProjectStatus | None = None
    priority: ProjectPriority | None = None
    product_module: str | None = None
    product_category: str | None = None
    related_requirements: str | None = None
    project_manager_ids: Optional[List[UUID]] = None
    product_owner_ids: Optional[List[UUID]] = None
    dev_lead_ids: Optional[List[UUID]] = None
    test_lead_ids: Optional[List[UUID]] = None
    duration: int | None = None
    start_date: str | None = None
    end_date: str | None = None
    is_reviewed: bool | None = None


class ProjectRead(ProjectBase, IDMixin, TimestampMixin):
    """项目读取"""
    status: ProjectStatus | None = None
    owner_id: UUID | None = None  # 改为可空，支持无认证模式
    tenant_id: UUID | None = None
    created_by_id: UUID | None = None
    updated_by_id: UUID | None = None
    created_by: UserSimple | None = None
    updated_by: UserSimple | None = None
    project_managers: List[UserSimple] = []
    product_owners: List[UserSimple] = []
    dev_leads: List[UserSimple] = []
    test_leads: List[UserSimple] = []
