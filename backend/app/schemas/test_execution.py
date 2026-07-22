"""
测试执行 Schema (Phase 4 — 四级下钻报告支持)
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import Field

from app.models.test_execution import ExecutionStatus
from app.schemas.base import BaseSchema, IDMixin, TimestampMixin


# ============== 创建 ==============

class TestExecutionCreate(BaseSchema):
    """创建测试执行"""
    plan_id: UUID = Field(..., description="测试计划 ID")
    environment_id: UUID | None = Field(None, description="执行环境 ID")
    trigger_by: str | None = Field(None, description="触发者")
    trigger_source: str | None = Field(None, description="触发来源 (manual/scheduled/ci)")
    environment_snapshot: dict | None = Field(None, description="环境配置快照")


# ============== 四级下钻读取 Schema ==============

class StepExecutionRead(IDMixin):
    """步骤执行记录 (第 4 级)"""
    step_id: UUID | None = None
    step_name: str
    step_type: str
    status: str
    duration_ms: int | None = None
    request_data: dict | None = None
    response_data: dict | None = None
    extracted_vars: dict | None = None
    assertions_result: list[dict] | None = None
    error_message: str | None = None


class IterationExecutionRead(IDMixin):
    """迭代执行记录 (第 3 级 — 数据驱动核心)"""
    scenario_execution_id: UUID
    iteration_index: int
    data_row: dict | None = None
    status: str
    duration_ms: int | None = None
    error_message: str | None = None
    steps: list[StepExecutionRead] | None = None


class ScenarioExecutionRead(IDMixin):
    """场景执行记录 (第 2 级)"""
    execution_id: UUID
    scenario_id: UUID | None = None
    status: str
    duration_ms: int | None = None
    iteration_count: int = 1
    error_message: str | None = None
    iterations: list[IterationExecutionRead] | None = None


class TestExecutionRead(IDMixin, TimestampMixin):
    """测试执行记录 (第 1 级 — Plan 维度)"""
    plan_id: UUID | None = None
    execution_number: int | None = None
    status: str
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_ms: int | None = None
    agent_id: UUID | None = None
    agent_name: str | None = None
    trigger_by: str | None = None
    trigger_source: str | None = None
    total_steps: int = 0
    passed_steps: int = 0
    failed_steps: int = 0
    skipped_steps: int = 0
    report_data: dict | None = None
    error_message: str | None = None
    scheduled_task_id: UUID | None = Field(None, description="关联的定时任务 ID")
    # 嵌套的场景执行列表 (按需加载)
    scenarios: list[ScenarioExecutionRead] | None = None


# ============== 报告摘要 ==============

class ExecutionReportSummary(BaseSchema):
    """执行报告摘要"""
    execution_id: UUID
    plan_name: str | None = None
    scheduled_task_id: UUID | None = None
    status: str
    total_scenarios: int = 0
    total_iterations: int = 0
    total_steps: int = 0
    passed_steps: int = 0
    failed_steps: int = 0
    skipped_steps: int = 0
    pass_rate: float = 0.0
    duration_ms: int | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
