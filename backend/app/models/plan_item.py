"""
PlanItem 计划项模型

实现 TestPlan 中具体执行项的管理
"""

import uuid
from enum import Enum
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, ForeignKey, Integer, String
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel

if TYPE_CHECKING:
    from app.models.test_plan import TestPlan


class ItemType(str, Enum):
    """计划项类型"""
    SCENARIO = "scenario"
    SINGLE_API = "single_api"

class ExecutionMode(str, Enum):
    """执行模式"""
    INHERIT = "inherit"
    SERIAL = "serial"
    PARALLEL = "parallel"


class PlanItem(BaseModel):
    """
    计划项 (PlanItem)
    
    TestPlan 中包含的具体执行项，可能是完整场景或散接口
    """
    __tablename__ = "plan_items"
    
    plan_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("test_plans.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="所属测试计划 ID"
    )
    
    item_type: Mapped[ItemType] = mapped_column(
        String(20),
        nullable=False,
        comment="计划项类型: scenario/single_api"
    )
    
    item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
        index=True,
        comment="具体项 ID (ScenarioID 或 ApiAssetID)"
    )
    
    order_index: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
        comment="执行顺序"
    )
    
    is_enabled: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
        comment="是否启用"
    )
    
    override_variables: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        default=dict,
        comment="计划项级别的变量覆盖"
    )
    
    execution_mode: Mapped[ExecutionMode] = mapped_column(
        String(20),
        default=ExecutionMode.INHERIT,
        nullable=False,
        comment="执行模式: inherit/serial/parallel"
    )
    
    # 关联
    plan: Mapped["TestPlan"] = relationship("TestPlan", back_populates="items")
