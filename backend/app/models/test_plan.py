"""
测试计划模型

实现测试计划（Test Plan）的管理
"""

import uuid
from enum import Enum
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel, SoftDeleteMixin, UserTrackingMixin

if TYPE_CHECKING:
    from app.models.project import Project
    from app.models.test_execution import TestExecution
    from app.models.plan_item import PlanItem


class PlanType(str, Enum):
    """
    测试计划类型枚举
    
    **重要规则**：一个 Plan 只能绑定一种测试类型
    
    Attributes:
        API: 接口自动化计划
        UI: UI 自动化计划
        LOAD: 性能/压力测试计划
        MANUAL: 手工测试计划
    """
    API = "api"
    UI = "ui"
    LOAD = "load"
    MANUAL = "manual"


class PlanStatus(str, Enum):
    """测试计划状态枚举"""
    DRAFT = "draft"
    SCHEDULED = "scheduled"
    RUNNING = "running"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class TriggerType(str, Enum):
    """触发方式枚举"""
    MANUAL = "manual"
    SCHEDULED = "scheduled"
    CI = "ci"


class TestPlan(BaseModel, SoftDeleteMixin, UserTrackingMixin):
    """
    测试计划（Test Plan）
    
    **核心设计理念**：
    测试计划是测试执行的入口，定义了：
    - 要执行哪些测试集合（Suite）
    - 执行的触发方式（手动/定时/CI）
    - 执行的环境配置
    
    **重要规则**：
    - 一个 Plan 只能绑定一种测试类型（API/UI/LOAD）
    - UI Plan 不能包含 API Suite，反之亦然
    
    Attributes:
        id: UUID 主键
        name: 计划名称
        description: 计划描述
        plan_type: 计划类型
        status: 计划状态
        trigger_type: 触发方式
        cron_expression: 定时任务表达式（仅 scheduled 有效）
        suite_ids: 关联的测试集合 ID 列表
        environment_id: 执行环境 ID
        notify_config: 通知配置
        project_id: 所属项目 ID
    
    Relationships:
        project: 所属项目
        executions: 执行记录列表
    """
    
    __tablename__ = "test_plans"
    
    # ============== 基本信息 ==============
    name: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
        comment="计划名称",
    )
    
    description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="计划描述",
    )
    
    # ============== 空间 ==============
    space: Mapped[str] = mapped_column(
        String(20),
        default="baseline",
        server_default="baseline",
        nullable=False,
        comment="空间: baseline/dev/test",
    )

    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="归属人ID(dev 空间=个人计划归属人;baseline/test 回填为创建人,仅作展示)",
    )

    source_plan_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("test_plans.id", ondelete="SET NULL"),
        nullable=True,
        comment="来源计划ID(baseline↔test 拷贝/合入溯源锚点,与 ApiAsset.source_asset_id 同构)",
    )

    # ============== 类型与状态 ==============
    plan_type: Mapped[PlanType] = mapped_column(
        String(20),
        nullable=False,
        comment="计划类型（api/ui/load/manual）",
    )
    
    status: Mapped[PlanStatus] = mapped_column(
        String(20),
        default=PlanStatus.DRAFT,
        nullable=False,
        comment="计划状态",
    )
    
    # ============== 触发配置 ==============
    trigger_type: Mapped[TriggerType] = mapped_column(
        String(20),
        default=TriggerType.MANUAL,
        nullable=False,
        comment="触发方式",
    )
    
    cron_expression: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        comment="定时任务表达式（Cron 格式）",
    )
    
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
        comment="是否启用",
    )

    enable_self_healing: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        nullable=False,
        comment="是否启用执行自愈: 计划内场景执行失败时是否级联触发场景级自愈,不单独实现算法",
    )

    # ============== 测试内容绑定 ==============
    # 原来是 suite_ids，现在改为关联 PlanItem，支持自由组合
    items: Mapped[list["PlanItem"]] = relationship(
        "PlanItem",
        back_populates="plan",
        order_by="PlanItem.order_index",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    
    # ============== 执行配置 ==============
    environment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        comment="执行环境 ID",
    )
    
    # 环境变量覆盖
    env_overrides: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        default=dict,
        comment="环境变量覆盖配置",
    )
    
    # 通知配置
    notify_config: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        default=dict,
        comment="通知配置（邮件/企业微信/钉钉/Webhook）",
    )
    
    # ============== 并发配置（仅 LOAD 类型） ==============
    concurrency: Mapped[int] = mapped_column(
        Integer,
        default=1,
        nullable=False,
        comment="并发数（VU 数量）",
    )
    
    duration_seconds: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="持续时间（秒，仅压测有效）",
    )
    
    # ============== 关联关系 ==============
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="所属项目 ID（可选，为空则为全局计划）",
    )

    
    project: Mapped["Project"] = relationship(
        "Project",
        back_populates="test_plans",
    )
    
    # 执行记录
    executions: Mapped[list["TestExecution"]] = relationship(
        "TestExecution",
        back_populates="plan",
        order_by="TestExecution.created_at.desc()",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    
    def __repr__(self) -> str:
        return f"<TestPlan(id={self.id}, name={self.name}, type={self.plan_type})>"
