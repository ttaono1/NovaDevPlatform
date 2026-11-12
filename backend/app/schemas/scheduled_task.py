"""
定时任务 Schema
"""

from datetime import datetime
from uuid import UUID

from pydantic import Field

from app.schemas.base import BaseSchema, IDMixin, TimestampMixin, UserTrackingReadMixin


# ============== 创建 ==============

class ScheduledTaskCreate(BaseSchema):
    """创建定时任务"""
    name: str = Field(..., max_length=200, description="任务名称")
    description: str | None = None
    plan_id: UUID = Field(..., description="绑定的测试计划 ID")
    environment_id: UUID | None = Field(None, description="运行环境 ID")
    cron_expression: str = Field(..., max_length=100, description="Cron 表达式")
    is_active: bool = Field(default=True)
    notification_config: dict | None = Field(
        default=None,
        description="通知配置: {on_success, on_failure, channels: [{type, webhook_url}]}",
    )


# ============== 更新 ==============

class ScheduledTaskUpdate(BaseSchema):
    """更新定时任务"""
    name: str | None = Field(None, max_length=200)
    description: str | None = None
    plan_id: UUID | None = None
    environment_id: UUID | None = None
    cron_expression: str | None = Field(None, max_length=100)
    is_active: bool | None = None
    notification_config: dict | None = None


# ============== 读取 ==============

class ScheduledTaskRead(IDMixin, TimestampMixin, UserTrackingReadMixin):
    """定时任务详情"""
    name: str
    description: str | None = None
    plan_id: UUID
    plan_name: str | None = None
    plan_space: str | None = None
    environment_id: UUID | None = None
    environment_name: str | None = None
    cron_expression: str
    is_active: bool
    last_run_at: datetime | None = None
    last_run_env_name: str | None = None
    next_run_at: datetime | None = None
    notification_config: dict | None = None
    created_by_id: UUID | None = None
