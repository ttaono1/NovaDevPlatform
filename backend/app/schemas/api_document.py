"""
接口文档管理 Pydantic Schemas
"""

import uuid
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field


class ApiDocumentRead(BaseModel):
    id: uuid.UUID
    name: str
    filename: Optional[str] = None
    file_size: Optional[int] = 0
    file_type: str
    source_type: str
    doc_category: str = "api_document"
    source_url: Optional[str] = None
    project_id: Optional[uuid.UUID] = None
    status: str
    error_message: Optional[str] = Field(default=None, description="解析失败原因,status=failed时有值")
    parsed_interface_count: int = 0
    parsed_interfaces: list[Any] = Field(
        default_factory=list, description="解析结果缓存,已解析过的文档直接用这个,不用重新调/parse"
    )
    version: int = 1
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ApiDocumentListResponse(BaseModel):
    total: int
    items: list[ApiDocumentRead]


class ApiDocumentUpdate(BaseModel):
    """编辑接口文档,用于修改所属项目/名称/文档类别"""
    project_id: Optional[uuid.UUID] = Field(
        default=None, description="修改所属项目;显式传 null 表示清空归属"
    )
    name: Optional[str] = Field(default=None, max_length=200)
    doc_category: Optional[str] = Field(default=None, description="api_document(接口文档)/common_rule(规则文档)")


class ApiDocumentImportOnlineRequest(BaseModel):
    source_type: str = Field(..., description="apifox/feishu_url/url_import")
    source_url: str = Field(..., description="在线来源地址")
    name: Optional[str] = Field(default=None, description="文档名称,不填则从URL推断")
    project_id: Optional[uuid.UUID] = Field(default=None, description="可选,不传则不关联项目")
    doc_category: str = Field(default="api_document", description="api_document(接口文档,默认)/common_rule(规则文档)")


class ApiDocumentAiParseRequest(BaseModel):
    """规则解析失败后调用AI兜底解析,需要用户在弹窗里选AI模型(prompt_id可选,不传则用系统默认模板)"""
    model_id: uuid.UUID = Field(..., description="必选,AI解析必须指定使用哪个模型")
    prompt_id: Optional[uuid.UUID] = Field(default=None, description="可选,不传则用type=api_ai_parse_interface_list的系统默认模板")
    prompt_override: Optional[str] = Field(
        default=None,
        description="用户在弹窗里编辑过的提示词内容,若提供则优先级最高(高于prompt_id和系统默认模板),"
        "仅本次调用生效,不会保存回模板本身",
    )
