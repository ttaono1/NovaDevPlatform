"""
测试计划 Schema (Phase 4 — project_id 可选)
"""

from uuid import UUID
from typing import Any

from pydantic import Field

from app.models.test_plan import PlanStatus, PlanType, TriggerType
from app.schemas.base import BaseSchema, IDMixin, TimestampMixin
from app.schemas.user import UserSimple


class PlanItemCreate(BaseSchema):
    """计划项创建"""
    item_type: str = Field(..., description="计划项类型: scenario / single_api")
    item_id: UUID = Field(..., description="场景 ID 或接口资产 ID")
    order_index: int = Field(default=0, description="执行顺序")
    is_enabled: bool = Field(default=True, description="是否启用")
    override_variables: dict | None = Field(None, description="变量覆盖")
    execution_mode: str = Field(default="inherit", description="执行模式: inherit/serial/parallel")


class PlanItemRead(IDMixin):
    """计划项读取"""
    plan_id: UUID
    item_type: str
    item_id: UUID
    order_index: int
    is_enabled: bool = True
    override_variables: dict | None = None
    execution_mode: str = "inherit"


class TestPlanBase(BaseSchema):
    """测试计划基础字段"""
    name: str = Field(..., min_length=1, max_length=200, description="计划名称")
    description: str | None = Field(None, description="计划描述")
    plan_type: PlanType = Field(..., description="计划类型")
    # 空间: baseline/dev/test
    space: str = Field("baseline", description="空间: baseline/dev/test")


class TestPlanCreate(TestPlanBase):
    """创建测试计划"""
    project_id: UUID | None = Field(None, description="所属项目 ID (可选, 为空则为全局计划)")
    trigger_type: TriggerType = Field(default=TriggerType.MANUAL, description="触发方式")
    cron_expression: str | None = Field(None, max_length=100, description="定时任务表达式")
    environment_id: UUID | None = Field(None, description="执行环境 ID")
    env_overrides: dict | None = Field(None, description="环境变量覆盖")
    notify_config: dict | None = Field(None, description="通知配置")
    concurrency: int = Field(default=1, ge=1, le=1000, description="并发数")
    duration_seconds: int | None = Field(None, ge=1, description="持续时间（秒）")
    enable_self_healing: bool = Field(default=False, description="是否启用执行自愈:计划内场景执行失败时是否级联触发场景级自愈")
    # 内联创建计划项
    items: list[PlanItemCreate] | None = Field(None, description="计划项列表 (可选, 也可后续单独添加)")


class TestPlanUpdate(BaseSchema):
    """更新测试计划"""
    name: str | None = Field(None, min_length=1, max_length=200)
    description: str | None = None
    project_id: UUID | None = None
    space: str | None = None
    status: PlanStatus | None = None
    trigger_type: TriggerType | None = None
    cron_expression: str | None = None
    is_active: bool | None = None
    environment_id: UUID | None = None
    env_overrides: dict | None = None
    notify_config: dict | None = None
    concurrency: int | None = Field(None, ge=1, le=1000)
    duration_seconds: int | None = None
    enable_self_healing: bool | None = None


class TestPlanRead(TestPlanBase, IDMixin, TimestampMixin):
    """测试计划读取"""
    project_id: UUID | None = None
    status: str | None = None
    trigger_type: TriggerType | None = None
    cron_expression: str | None = None
    is_active: bool | None = None
    environment_id: UUID | None = None
    environment_name: str | None = None
    env_overrides: dict | None = None
    notify_config: dict | None = None
    concurrency: int | None = None
    duration_seconds: int | None = None
    enable_self_healing: bool | None = None
    created_by: UserSimple | None = None
    updated_by: UserSimple | None = None
    owner_id: UUID | None = None
    owner_name: str | None = None
    source_plan_id: UUID | None = None
    can_edit: bool = False
    items: list[PlanItemRead] | None = None


class TestPlanCopyRequest(BaseSchema):
    """测试计划跨空间复制请求"""
    target_space: str = Field(..., description="目标空间: dev / test")
    name: str | None = Field(None, max_length=200, description="目标计划名称,留空自动生成")


class TestPlanMergeResponse(BaseSchema):
    """测试计划合入基线结果"""
    plan_id: UUID
    name: str
    action: str = Field(..., description="create / update")
    target_plan_id: UUID
    baseline_name: str
    reset_environment: bool = True
