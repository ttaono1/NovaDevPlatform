"""
详细执行记录模型

四层下钻结构: Plan -> Scenario -> Iteration -> Step
"""

from datetime import datetime
import uuid
from typing import TYPE_CHECKING, Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel
from app.models.test_execution import ExecutionStatus

if TYPE_CHECKING:
    from app.models.test_execution import TestExecution
    from app.models.test_scenario import TestScenario
    from app.models.test_step import TestStep


class ScenarioExecution(BaseModel):
    """
    场景执行记录
    """
    __tablename__ = "scenario_executions"
    
    execution_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), 
        ForeignKey("test_executions.id", ondelete="CASCADE"), 
        nullable=False, 
        index=True
    )
    
    scenario_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), 
        ForeignKey("test_scenarios.id", ondelete="SET NULL"), 
        nullable=True, 
        index=True
    )
    
    status: Mapped[ExecutionStatus] = mapped_column(String(20), default=ExecutionStatus.PENDING, nullable=False)
    scenario_name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True, comment="记录执行时的场景名称 (适配单接口或动态场景)")
    order_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False, comment="执行顺序索引")
    duration_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    iteration_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False, comment="数据驱动循环次数")
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    
    # 关联
    plan_execution: Mapped["TestExecution"] = relationship("TestExecution")
    scenario: Mapped[Optional["TestScenario"]] = relationship("TestScenario")


class IterationExecution(BaseModel):
    """
    数据驱动循环执行记录
    """
    __tablename__ = "iteration_executions"
    
    scenario_execution_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), 
        ForeignKey("scenario_executions.id", ondelete="CASCADE"), 
        nullable=False, 
        index=True
    )
    
    iteration_index: Mapped[int] = mapped_column(Integer, nullable=False, comment="第几次循环 (0-based)")
    data_row: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="当前循环注入的数据行")
    
    status: Mapped[ExecutionStatus] = mapped_column(String(20), default=ExecutionStatus.PENDING, nullable=False)
    duration_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    
    # 关联
    scenario_execution: Mapped["ScenarioExecution"] = relationship("ScenarioExecution")


class StepExecution(BaseModel):
    """
    测试步骤执行记录
    """
    __tablename__ = "step_executions"
    
    iteration_execution_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), 
        ForeignKey("iteration_executions.id", ondelete="CASCADE"), 
        nullable=False, 
        index=True
    )
    
    step_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), 
        ForeignKey("test_steps.id", ondelete="SET NULL"), 
        nullable=True, 
        index=True
    )
    
    step_name: Mapped[str] = mapped_column(String(200), nullable=False)
    step_type: Mapped[str] = mapped_column(String(50), nullable=False)
    
    status: Mapped[ExecutionStatus] = mapped_column(String(20), default=ExecutionStatus.PENDING, nullable=False)
    duration_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    
    request_data: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="实际请求数据")
    response_data: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="实际响应数据")
    extracted_vars: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="本步提取的变量")
    assertions_result: Mapped[Optional[list[dict]]] = mapped_column(JSONB, nullable=True, comment="断言结果列表")
    
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # ============== 人工调试修正与原始失败快照 ==============
    manually_debugged: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        nullable=False,
        comment="是否经人工调试改写过结果",
    )
    debugged_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="人工调试修改人 ID",
    )
    debugged_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="人工调试修改时间",
    )
    original_status: Mapped[Optional[str]] = mapped_column(
        String(20),
        nullable=True,
        comment="首次人工修改前的原始状态快照",
    )
    original_duration_ms: Mapped[Optional[int]] = mapped_column(
        Integer,
        nullable=True,
        comment="首次人工修改前的原始耗时快照",
    )
    original_request_data: Mapped[Optional[dict]] = mapped_column(
        JSONB,
        nullable=True,
        comment="首次人工修改前的原始请求数据快照",
    )
    original_response_data: Mapped[Optional[dict]] = mapped_column(
        JSONB,
        nullable=True,
        comment="首次人工修改前的原始响应数据快照",
    )
    original_extracted_vars: Mapped[Optional[dict]] = mapped_column(
        JSONB,
        nullable=True,
        comment="首次人工修改前的原始提取变量快照",
    )
    original_assertions_result: Mapped[Optional[list[dict]]] = mapped_column(
        JSONB,
        nullable=True,
        comment="首次人工修改前的原始断言结果快照",
    )
    original_error_message: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        comment="首次人工修改前的原始错误信息快照",
    )
    
    # 关联
    iteration_execution: Mapped["IterationExecution"] = relationship("IterationExecution")
    step: Mapped[Optional["TestStep"]] = relationship("TestStep")
