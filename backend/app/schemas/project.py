"""
项目 Schema
"""

from datetime import date, datetime
from typing import Any, List, Optional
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
    start_date: str | None = Field(None, description="开始时间（兼容旧字段）")
    end_date: str | None = Field(None, description="结束时间（兼容旧字段）")
    is_reviewed: bool = Field(True, description="是否已通过评审")
    management_mode: str = Field("scrum", description="管理模式: scrum / milestone / kanban")
    visibility: str = Field("open", description="可见性: open / members_only")
    planned_start_date: date | None = Field(None, description="计划开始日期")
    planned_end_date: date | None = Field(None, description="计划结束日期")
    progress_mode: str = Field("auto_milestone", description="进度计算模式")
    progress_pct: int = Field(0, ge=0, le=100, description="项目进度")
    template_id: UUID | None = Field(None, description="来源模板 ID")


class ProjectCreate(ProjectBase):
    """创建项目"""
    apply_template_milestones: bool = Field(True, description="按模板自动初始化阶段里程碑")
    init_default_containers: bool = Field(
        False, description="套用模板时同步初始化默认首发版本 v1.0.0 与首期迭代 Sprint 1"
    )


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
    management_mode: str | None = None
    planned_start_date: date | None = None
    planned_end_date: date | None = None
    actual_start_date: date | None = None
    actual_end_date: date | None = None
    progress_mode: str | None = None
    progress_pct: int | None = Field(None, ge=0, le=100)
    health_status: str | None = None
    health_override_mode: str | None = None
    health_summary: str | None = None
    bound_automation_json: dict[str, Any] | None = None
    automation_config_json: dict[str, Any] | None = None
    schedule_change_reason: str | None = Field(None, description="超出基线调期原因")


class ProjectRead(ProjectBase, IDMixin, TimestampMixin):
    """项目读取"""
    code: str = Field(..., description="项目编码")
    status: ProjectStatus | None = None
    owner_id: UUID | None = None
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
    health_status: str = "green"
    health_override_mode: str = "auto"
    health_reasons_json: List[dict[str, Any]] = Field(default_factory=list)
    health_summary: str | None = None
    metrics_cache_json: dict[str, Any] = Field(default_factory=dict)
    metrics_refreshed_at: datetime | None = None
    baseline_end_date: date | None = None
    baseline_locked_at: datetime | None = None
    actual_start_date: date | None = None
    actual_end_date: date | None = None
    bound_automation_json: dict[str, Any] = Field(default_factory=dict)
    automation_config_json: dict[str, Any] = Field(default_factory=dict)
    is_favorite: bool = False
    current_user_role: str | None = None
