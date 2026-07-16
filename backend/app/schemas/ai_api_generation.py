"""接口用例生成 Pydantic Schemas"""

import uuid
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.services.ai.config import ai_settings


class ApiGenerationTaskCreate(BaseModel):
    document_id: uuid.UUID
    model_id: Optional[uuid.UUID] = None
    prompt_id: Optional[str] = None
    selected_interfaces: list[dict[str, Any]] = Field(default_factory=list, description="从文档解析结果里勾选的接口子集")
    case_type_filter: list[str] = Field(default_factory=lambda: ["positive", "negative", "boundary", "exception"])
    count_range: Optional[dict[str, Any]] = None
    project_id: Optional[uuid.UUID] = None
    include_public_rules: bool = False
    concurrency: int = Field(
        default_factory=lambda: min(5, max(1, ai_settings.api_generation_concurrency)),
        ge=1, le=5, description="本任务并发处理的接口数上限,默认取部署方在 .env 里配置的站点级默认值",
    )


class ApiGeneratedCaseRead(BaseModel):
    id: uuid.UUID
    task_id: uuid.UUID
    interface_name: str
    module: Optional[str] = None
    title: Optional[str] = None
    description: Optional[str] = None
    method: Optional[str] = None
    url: Optional[str] = None
    request: dict[str, Any] = Field(default_factory=dict)
    assertions: list[Any] = Field(default_factory=list)
    extractors: list[Any] = Field(default_factory=list)
    pre_script: Optional[str] = None
    case_type: str
    status: str
    debug_execution_ids: list[Any] = Field(default_factory=list)
    source_asset_id: Optional[uuid.UUID] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ApiGenerationTaskRead(BaseModel):
    id: uuid.UUID
    document_id: Optional[uuid.UUID] = None
    document_name: Optional[str] = None
    source_type: str
    model_id: Optional[uuid.UUID] = None
    model_name: Optional[str] = None
    prompt_name: Optional[str] = None
    status: str
    project_id: Optional[uuid.UUID] = None
    include_public_rules: bool = False
    concurrency: int = 3
    error_message: Optional[str] = None
    progress: Optional[dict[str, Any]] = None
    selected_interfaces: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime
    cases: list[ApiGeneratedCaseRead] = Field(default_factory=list)

    model_config = ConfigDict(from_attributes=True)


class ApiGenerationTaskListItem(BaseModel):
    id: uuid.UUID
    document_id: Optional[uuid.UUID] = None
    document_name: Optional[str] = None
    source_type: str
    model_name: Optional[str] = None
    prompt_name: Optional[str] = None
    status: str
    project_id: Optional[uuid.UUID] = None
    include_public_rules: bool = False
    concurrency: int = 3
    case_count: int = 0
    error_message: Optional[str] = None
    progress: Optional[dict[str, Any]] = None
    selected_interfaces: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ApiGenerationTaskListResponse(BaseModel):
    total: int
    items: list[ApiGenerationTaskListItem]


class ApiGeneratedCaseUpdate(BaseModel):
    interface_name: Optional[str] = None
    method: Optional[str] = None
    url: Optional[str] = None
    request: Optional[dict[str, Any]] = None
    assertions: Optional[list[Any]] = None
    extractors: Optional[list[Any]] = None
    pre_script: Optional[str] = None
    case_type: Optional[str] = None


class ApiGeneratedCaseDebugRequest(BaseModel):
    """调试试跑:阶段一用简化的直连HTTP请求,不接入完整场景执行引擎"""
    base_url: str = Field(..., description="目标环境的base_url,和request.url拼接")
    override_request: Optional[dict[str, Any]] = Field(default=None, description="可覆盖生成结果里的request内容")


class ApiGeneratedCaseDebugResult(BaseModel):
    status_code: Optional[int] = None
    response_headers: dict[str, str] = Field(default_factory=dict)
    response_body: Any = None
    error_message: Optional[str] = None
    elapsed_ms: Optional[float] = None


class ApiGeneratedCaseAdoptResult(BaseModel):
    asset_id: uuid.UUID
    is_new: bool
