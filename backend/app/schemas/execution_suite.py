"""
执行套件相关的 Pydantic Schemas
"""
from datetime import datetime
from typing import Optional
from uuid import UUID
from pydantic import BaseModel, Field
from app.schemas.user import UserSimple


# ============== ExecutionSuite Schemas ==============
class ExecutionSuiteBase(BaseModel):
    """执行套件基础 Schema"""
    name: str = Field(..., min_length=1, max_length=200, description="套件名称")
    description: Optional[str] = Field(None, description="套件描述")
    status: str = Field(default="planned", description="套件状态")
    owner_id: Optional[UUID] = Field(None, description="版本负责人 ID")
    responsible_person_id: Optional[UUID] = Field(None, description="套件责任人 ID")


class ExecutionSuiteCreate(ExecutionSuiteBase):
    """创建执行套件 Schema"""
    project_id: UUID = Field(..., description="所属项目 ID")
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


class SuiteStatistics(BaseModel):
    """套件执行统计"""
    total: int = 0
    passed: int = 0
    failed: int = 0
    blocked: int = 0
    skipped: int = 0
    not_executed: int = 0
    next_version: int = 0
    pass_rate: float = 0.0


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
    project_id: UUID
    project: Optional[ProjectSimple] = None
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


class BatchSuiteCaseUpdate(BaseModel):
    """批量更新套件用例 Schema"""
    suite_case_ids: list[UUID]
    execution_status: Optional[str] = None
    assignee_id: Optional[UUID] = None


class BatchSuiteCaseAdd(BaseModel):
    """批量添加用例到套件 Schema"""
    case_ids: list[UUID]


from app.schemas.test_case import TestCaseResponse

class SuiteCaseResponse(SuiteCaseBase):
    """套件用例响应 Schema"""
    id: UUID
    suite_id: UUID
    case_id: UUID
    executed_at: Optional[datetime] = None
    bug_url: Optional[str] = None
    remarks: Optional[str] = None
    created_at: datetime | None = None
    
    case_info: Optional[TestCaseResponse] = Field(None, validation_alias="case")
    
    class Config:
        from_attributes = True


# ============== CaseExecutionRecord Schemas ==============
class CaseExecutionRecordBase(BaseModel):
    """用例执行记录基础 Schema"""
    result: str = Field(..., description="执行结果 (PASS/FAIL/BLOCKED/SKIP)")
    duration_ms: Optional[int] = Field(None, ge=0, description="执行耗时(毫秒)")
    comments: Optional[str] = Field(None, description="备注说明")
    attachments: Optional[dict] = Field(None, description="附件信息")


class CaseExecutionRecordCreate(CaseExecutionRecordBase):
    """创建执行记录 Schema"""
    suite_id: UUID
    case_id: UUID


class CaseExecutionRecordResponse(CaseExecutionRecordBase):
    """执行记录响应 Schema"""
    id: UUID
    suite_id: UUID
    case_id: UUID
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
