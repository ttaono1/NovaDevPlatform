"""项目生成配置 Pydantic Schemas"""

import uuid
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _coerce_success_code(v: Any) -> Any:
    """不同AI模型返回的success_code类型不稳定(有的给数字200,有的给字符串"200"),统一转字符串再校验"""
    if isinstance(v, (int, float)):
        return str(v)
    return v


class ProjectGenerationConfigUpsert(BaseModel):
    success_code: Optional[str] = None
    error_code_rules: list[Any] = Field(default_factory=list)
    response_envelope: Optional[dict[str, Any]] = None
    common_headers: list[Any] = Field(default_factory=list)
    signature_rule: Optional[dict[str, Any]] = None

    _coerce_success_code = field_validator("success_code", mode="before")(_coerce_success_code)


class ProjectGenerationConfigExtractRequest(BaseModel):
    document_id: Optional[uuid.UUID] = Field(
        default=None, description="从接口文档管理库里选一份公共规范文档(如README);与raw_text二选一"
    )
    raw_text: Optional[str] = Field(default=None, description="直接粘贴文档内容;与document_id二选一")
    model_id: Optional[uuid.UUID] = None


class ProjectGenerationConfigExtractResult(BaseModel):
    """AI解析结果,仅用于预填表单,不直接落库;字段命名和 ProjectGenerationConfigUpsert 完全对齐,方便前端直接套用"""
    success_code: Optional[str] = None
    error_code_rules: list[Any] = Field(default_factory=list)
    response_envelope: Optional[dict[str, Any]] = None
    common_headers: list[Any] = Field(default_factory=list)
    signature_rule: Optional[dict[str, Any]] = None
    extract_error: Optional[str] = None

    _coerce_success_code = field_validator("success_code", mode="before")(_coerce_success_code)


class ProjectRuleExtractionAttemptRead(BaseModel):
    """异步AI解析任务的状态+结果,前端轮询这个拿结果"""
    id: uuid.UUID
    project_id: Optional[uuid.UUID] = None
    status: str
    result_json: Optional[dict[str, Any]] = None
    error_message: Optional[str] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ProjectGenerationConfigRead(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    success_code: Optional[str] = None
    error_code_rules: list[Any] = Field(default_factory=list)
    response_envelope: Optional[dict[str, Any]] = None
    common_headers: list[Any] = Field(default_factory=list)
    signature_rule: Optional[dict[str, Any]] = None
    confirmed_by_id: Optional[uuid.UUID] = None
    confirmed_at: Optional[datetime] = None
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)
