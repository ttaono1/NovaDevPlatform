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
    code: str | None = Field(None, min_length=2, max_length=50, pattern=r"^[a-zA-Z][a-zA-Z0-9_-]*$", description="项目编码")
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
    # webtmux 影子同步的项目 code 是从 webtmux 原样同步过来的（见
    # app/services/webtmux_sync.py），可能包含 ProjectBase.code 那个
    # pattern=^[a-zA-Z][a-zA-Z0-9_-]*$ 校验不允许的字符——真实事故复盘：webtmux 项目
    # code 里带点号（notes-v2.2）、中文（AI-美育），数据已经正确落库，但 FastAPI 用
    # ProjectRead（从 ProjectBase 继承来的这条本来是给"本地新建项目"输入校验用的
    # 规则）序列化响应时重新校验了一遍，直接 ResponseValidationError 500——把
    # list_projects 这个所有人共用的接口打挂了，包括完全没碰 widget-token 的独立
    # 部署 JWT 用户。输出不应该因为已落库数据不满足输入校验规则就报错，这里放宽。
    code: str = Field(..., description="项目编码")
    status: ProjectStatus | None = None
    owner_id: UUID | None = None  # 改为可空，支持无认证模式
    # webtmux 影子同步的项目此列非空,本地自建项目为 None(见 app/models/project.py 同名字段)
    webtmux_project_id: str | None = None
    tenant_id: UUID | None = None
    created_by_id: UUID | None = None
    updated_by_id: UUID | None = None
    created_by: UserSimple | None = None
    updated_by: UserSimple | None = None
    project_managers: List[UserSimple] = []
    product_owners: List[UserSimple] = []
    dev_leads: List[UserSimple] = []
    test_leads: List[UserSimple] = []
