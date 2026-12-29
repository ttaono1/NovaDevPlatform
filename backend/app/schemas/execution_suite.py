"""
执行套件与轮次相关的 Pydantic Schemas（v2.6 重构版）
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.test_case import TestCaseResponse
from app.schemas.user import UserSimple


# ============== ExecutionSuite Schemas ==============
class ExecutionSuiteBase(BaseModel):
    """执行套件/轮次基础 Schema"""

    name: str = Field(..., min_length=1, max_length=200, description="套件/轮次名称")
    description: Optional[str] = Field(None, description="套件/轮次描述")
    status: str = Field(default="pending", description="状态: waiting_build / pending / in_progress / closed")
    owner_id: Optional[UUID] = Field(None, description="负责人 ID")
    responsible_person_id: Optional[UUID] = Field(None, description="责任人 ID")
    plan_id: Optional[UUID] = Field(None, description="所属测试计划 ID（为空表示独立套件）")
    milestone_id: Optional[UUID] = Field(None, description="关联项目规划测试节点 ID")
    sprint_id: Optional[UUID] = Field(None, description="关联开发迭代 ID")
    requirement_ids: list[str] = Field(default_factory=list, description="本轮覆盖的需求 ID 列表")
    estimated_hours: Optional[float] = Field(None, description="预计执行工时(h)")
    round_no: int = Field(default=1, ge=1, description="计划下轮次号")
    suite_kind: str = Field(default="standalone", description="smoke / full / regression / standalone")
    platform_type: str = Field(default="web", description="web / android / ios / api / mixed")
    target_context_json: Optional[dict[str, Any]] = Field(None, description="三端测试靶标上下文")
    parent_suite_id: Optional[UUID] = Field(None, description="复测来源轮次 ID")
    start_at: Optional[datetime] = None
    end_at: Optional[datetime] = None
    actual_start_at: Optional[datetime] = None
    actual_end_at: Optional[datetime] = None


class ExecutionSuiteCreate(ExecutionSuiteBase):
    """创建执行套件 Schema（project_id 可空支持公共/跨项目套件）"""

    project_id: Optional[UUID] = Field(None, description="所属项目 ID（可空）")
    version_ids: list[UUID] = Field(default_factory=list, description="关联版本 ID 列表")
    case_ids: list[UUID] = Field(default_factory=list, description="测试用例 ID 列表")


class ExecutionSuiteUpdate(BaseModel):
    """更新执行套件 Schema"""

    name: Optional[str] = Field(None, min_length=1, max_length=200)
    description: Optional[str] = None
    status: Optional[str] = None
    version_ids: Optional[list[UUID]] = None
    responsible_person_id: Optional[UUID] = None
    owner_id: Optional[UUID] = None
    project_id: Optional[UUID] = None
    plan_id: Optional[UUID] = None
    milestone_id: Optional[UUID] = None
    sprint_id: Optional[UUID] = None
    requirement_ids: Optional[list[str]] = None
    estimated_hours: Optional[float] = None
    suite_kind: Optional[str] = None
    platform_type: Optional[str] = None
    target_context_json: Optional[dict[str, Any]] = None
    start_at: Optional[datetime] = None
    end_at: Optional[datetime] = None
    actual_start_at: Optional[datetime] = None
    actual_end_at: Optional[datetime] = None


class SuiteStatistics(BaseModel):
    """套件执行统计（严格区分执行率与真实有效通过率）"""

    total: int = 0
    passed: int = 0
    ai_pending_passed: int = 0
    failed: int = 0
    blocked: int = 0
    skipped: int = 0
    na: int = 0
    deprecated: int = 0
    not_executed: int = 0
    next_version: int = 0
    execution_rate: float = 0.0
    pass_rate: float = 0.0
    ai_pending_pass_rate: float = 0.0


class VersionSimple(BaseModel):
    """简单版本信息"""

    id: UUID
    version_number: str
    version_name: str

    class Config:
        from_attributes = True


class ProjectSimple(BaseModel):
    """简单项目信息"""

    id: UUID
    name: str
    code: str

    class Config:
        from_attributes = True


class ExecutionSuiteResponse(ExecutionSuiteBase):
    """执行套件响应 Schema"""

    id: UUID
    suite_id: Optional[int] = None
    project_id: Optional[UUID] = None
    project: Optional[ProjectSimple] = None
    ai_session_id: Optional[UUID] = None
    ai_batch_task_id: Optional[UUID] = None
    ai_dispatch_generation: int = 0
    closed_at: Optional[datetime] = None
    created_by_id: UUID | None = None
    updated_by_id: Optional[UUID] = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    is_deleted: bool | None = False
    statistics: Optional[SuiteStatistics] = None

    versions: list[VersionSimple] = []
    created_by: Optional[UserSimple] = None
    updated_by: Optional[UserSimple] = None

    class Config:
        from_attributes = True


# ============== SuiteCase Schemas ==============
class SuiteCaseBase(BaseModel):
    """套件用例关联基础 Schema"""

    execution_status: str = Field(default="not_executed", description="执行状态")
    assignee_id: Optional[UUID] = Field(None, description="执行责任人 ID")
    bug_url: Optional[str] = Field(None, description="关联 Bug 地址")
    remarks: Optional[str] = Field(None, description="执行备注")


class SuiteCaseCreate(SuiteCaseBase):
    """添加用例到套件 Schema"""

    suite_id: UUID
    case_id: UUID


class SuiteCaseUpdate(BaseModel):
    """更新套件用例 Schema"""

    execution_status: Optional[str] = None
    assignee_id: Optional[UUID] = None
    bug_url: Optional[str] = None
    remarks: Optional[str] = None
    step_results_json: Optional[list[dict[str, Any]]] = None
    attachments: Optional[list[Any]] = None
    expected_updated_at: Optional[datetime] = None


class BatchSuiteCaseUpdate(BaseModel):
    """批量更新套件用例 Schema"""

    suite_case_ids: list[UUID]
    execution_status: Optional[str] = None
    assignee_id: Optional[UUID] = None


class BatchSuiteCaseAdd(BaseModel):
    """批量添加用例到套件 Schema"""

    case_ids: list[UUID]
    assignee_id: Optional[UUID] = None


class SuiteCaseResponse(SuiteCaseBase):
    """套件用例响应 Schema"""

    id: UUID
    suite_id: UUID
    case_id: Optional[UUID] = None
    snap_case_number: Optional[str] = None
    snap_title: Optional[str] = None
    snap_module: Optional[str] = None
    snap_priority: Optional[str] = None
    snap_precondition: Optional[str] = None
    snap_steps: Optional[str] = None
    snap_steps_json: Optional[list[dict[str, Any]]] = None
    snap_expected: Optional[str] = None
    executor_id: Optional[UUID] = None
    prev_result: Optional[str] = None
    step_results_json: Optional[list[dict[str, Any]]] = None
    attachments: list[Any] = Field(default_factory=list)
    env_label: Optional[str] = None
    needs_retest: bool = False
    source: str = "manual"
    ai_exec_status: str = "none"
    ai_skip_reason: Optional[str] = None
    review_status: str = "none"
    ai_session_id: Optional[UUID] = None
    ai_run_id: Optional[UUID] = None
    executed_at: Optional[datetime] = None
    bug_url: Optional[str] = None
    remarks: Optional[str] = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    case_info: Optional[TestCaseResponse] = Field(None, validation_alias="case")

    class Config:
        from_attributes = True


# ============== CaseExecutionRecord Schemas ==============
class CaseExecutionRecordBase(BaseModel):
    """用例执行记录基础 Schema"""

    result: str = Field(..., description="执行结果 (pass/fail/blocked/na/deprecated)")
    duration_ms: Optional[int] = Field(None, ge=0, description="执行耗时(毫秒)")
    comments: Optional[str] = Field(None, description="备注说明")
    attachments: Optional[list[Any] | dict[str, Any]] = Field(None, description="附件信息")


class CaseExecutionRecordCreate(CaseExecutionRecordBase):
    """创建执行记录 Schema"""

    suite_id: UUID
    case_id: UUID


class CaseExecutionRecordResponse(CaseExecutionRecordBase):
    """执行记录响应 Schema"""

    id: UUID
    suite_id: UUID
    case_id: Optional[UUID] = None
    suite_case_id: Optional[UUID] = None
    snap_case_number: Optional[str] = None
    snap_title: Optional[str] = None
    from_status: Optional[str] = None
    to_status: Optional[str] = None
    executor_id: UUID
    executed_at: datetime
    created_at: datetime

    case_title: str
    executor_name: str

    class Config:
        from_attributes = True


# ============== List Responses ==============
class ExecutionSuiteListResponse(BaseModel):
    """执行套件列表响应"""

    total: int
    items: list[ExecutionSuiteResponse]


class SuiteCaseListResponse(BaseModel):
    """套件用例列表响应"""

    total: int
    items: list[SuiteCaseResponse]


class CaseExecutionRecordListResponse(BaseModel):
    """执行记录列表响应"""

    total: int
    items: list[CaseExecutionRecordResponse]
