"""
定时任务模型

实现基于 Cron 表达式的自动化触发机制
"""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel, SoftDeleteMixin, UserTrackingMixin

if TYPE_CHECKING:
    from app.models.test_plan import TestPlan
    from app.models.environment import Environment


class ScheduledTask(BaseModel, SoftDeleteMixin, UserTrackingMixin):
    """
    定时任务

    绑定测试计划 + 运行环境，按 Cron 表达式定时触发执行。

    Attributes:
        name: 任务名称
        plan_id: 绑定的测试计划
        environment_id: 运行环境
        cron_expression: Cron 表达式
        is_active: 是否启用
        last_run_at: 上次执行时间
        next_run_at: 下次执行时间
        notification_config: 通知配置 (钉钉/飞书/邮件)
        created_by_id: 创建人 ID
    """

    __tablename__ = "scheduled_tasks"

    # ============== 基本信息 ==============
    name: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
        comment="任务名称",
    )

    description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="任务描述",
    )

    # ============== 关联 ==============
    plan_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("test_plans.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="绑定的测试计划 ID",
    )

    environment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("environments.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="运行环境 ID",
    )

    # ============== 调度配置 ==============
    cron_expression: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        comment="Cron 表达式 (如 '0 22 * * *')",
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
        comment="是否启用",
    )

    # ============== 执行追踪 ==============
    last_run_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="上次执行时间",
    )
    
    last_run_env_name: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        comment="上次执行使用的环境名称",
    )

    next_run_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="下次执行时间",
    )

    # ============== 通知配置 ==============
    notification_config: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        default=dict,
        comment="通知配置: {on_success, on_failure, channels: [{type, webhook_url}]}",
    )


    # ============== 关联关系 ==============
    plan: Mapped["TestPlan"] = relationship(
        "TestPlan",
        lazy="selectin",
    )

    def __repr__(self) -> str:
        return f"<ScheduledTask(id={self.id}, name={self.name}, cron={self.cron_expression})>"
