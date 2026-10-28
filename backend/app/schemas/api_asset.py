"""
API资产及模块 Pydantic Schemas
"""

import uuid
from typing import Any, Optional
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field
from app.schemas.base import UserTrackingReadMixin

from app.models.api_asset import ProtocolType

# ==============================================================================
# 模块 (ApiModule) 相关的 Schemas
# ==============================================================================

class ApiModuleBase(BaseModel):
    name: str = Field(..., max_length=100, description="模块名称")
    parent_id: Optional[uuid.UUID] = Field(None, description="父模块ID")
    project_id: Optional[uuid.UUID] = Field(None, description="所属项目ID (可选)")
    sort_order: int = Field(0, description="排序索引")
    category: str = Field("api", description="模块类别: api/ui")

class ApiModuleCreate(ApiModuleBase):
    pass

class ApiModuleUpdate(BaseModel):
    name: Optional[str] = Field(None, max_length=100)
    parent_id: Optional[uuid.UUID] = Field(None)
    sort_order: Optional[int] = Field(None)
    category: Optional[str] = Field(None)

class ApiModuleResponse(ApiModuleBase):
    id: uuid.UUID
    created_at: datetime
    updated_at: datetime
    tenant_id: uuid.UUID
    
    model_config = ConfigDict(from_attributes=True)

class ApiModuleTreeResponse(ApiModuleResponse):
    children: list["ApiModuleTreeResponse"] = []

    model_config = ConfigDict(from_attributes=True)

# ==============================================================================
# 服务 (ApiService) 相关的 Schemas
# ==============================================================================

class ApiServiceBase(BaseModel):
    name: str = Field(..., max_length=100, description="服务名称")
    parent_id: Optional[uuid.UUID] = Field(None, description="父服务ID")
    sort_order: int = Field(0, description="排序索引")

class ApiServiceCreate(ApiServiceBase):
    pass

class ApiServiceUpdate(BaseModel):
    name: Optional[str] = Field(None, max_length=100)
    parent_id: Optional[uuid.UUID] = Field(None)
    sort_order: Optional[int] = Field(None)

class ApiServiceResponse(ApiServiceBase):
    id: uuid.UUID
    created_at: datetime
    updated_at: datetime
    tenant_id: uuid.UUID

    model_config = ConfigDict(from_attributes=True)

class ApiServiceTreeResponse(ApiServiceResponse):
    children: list["ApiServiceTreeResponse"] = []

    model_config = ConfigDict(from_attributes=True)

# ==============================================================================
# 接口资产 (ApiAsset) 相关的 Schemas
# ==============================================================================

class ApiAssetBase(BaseModel):
    name: str = Field(..., max_length=200, description="资产名称(接口名称)")
    case_name: Optional[str] = Field(None, max_length=255, description="用例名称,区分同一接口下的多条采纳用例")
    case_type: Optional[str] = Field(None, max_length=20, description="用例类型: positive/negative/boundary/exception")
    version: Optional[str] = Field(None, max_length=100, description="接口版本号(文本)")
    protocol_type: ProtocolType = Field(..., description="协议类型 (http/mqtt/websocket)")
    project_id: Optional[uuid.UUID] = Field(None, description="所属项目ID")
    module_id: Optional[uuid.UUID] = Field(None, description="所属模块ID")
    service_id: Optional[uuid.UUID] = Field(None, description="所属服务ID")
    config: dict[str, Any] = Field(default_factory=dict, description="接口配置")
    description: Optional[str] = Field(None, description="用例描述")
    remark: Optional[str] = Field(None, description="备注说明(依赖关系、调试注意事项等)")
    tags: Optional[list[str]] = Field(default_factory=list, description="标签列表")

class ApiAssetCreate(ApiAssetBase):
    pass

class ApiAssetUpdate(BaseModel):
    name: Optional[str] = Field(None, max_length=200)
    case_name: Optional[str] = Field(None, max_length=255)
    case_type: Optional[str] = Field(None, max_length=20)
    version: Optional[str] = Field(None, max_length=100, description="接口版本号(文本)")
    protocol_type: Optional[ProtocolType] = Field(None)
    project_id: Optional[uuid.UUID] = Field(None, description="所属项目ID,传 null 可改回全局接口")
    module_id: Optional[uuid.UUID] = Field(None)
    service_id: Optional[uuid.UUID] = Field(None)
    config: Optional[dict[str, Any]] = Field(None)
    description: Optional[str] = Field(None)
    remark: Optional[str] = Field(None)
    tags: Optional[list[str]] = Field(None)

class ApiAssetResponse(ApiAssetBase, UserTrackingReadMixin):
    id: uuid.UUID
    created_at: datetime
    updated_at: datetime
    tenant_id: uuid.UUID
    source_generation_id: Optional[uuid.UUID] = Field(
        None, description="AI生成采纳溯源:回指生成记录(api_generated_cases),只读,不接受用户创建/更新时传入"
    )
    debug_status: Optional[str] = Field(None, description="调试状态: success/failed,只读")
    last_debug_at: Optional[datetime] = Field(None, description="最近一次调试时间,只读")
    debug_error: Optional[str] = Field(None, description="调试失败原因,只读")

    model_config = ConfigDict(from_attributes=True)


class ApiAssetDebugResultUpdate(BaseModel):
    status: str = Field(..., description="调试状态: success/failed")
    error: Optional[str] = Field(None, description="调试失败原因")
    result: Optional[dict[str, Any]] = Field(None, description="完整调试结果快照(前端 debugResponse 8 字段)")


class ApiAssetDebugResultListItem(BaseModel):
    id: uuid.UUID
    status: Optional[str] = Field(None, description="调试状态: success/failed")
    error: Optional[str] = Field(None, description="调试失败原因")
    created_at: Optional[datetime] = Field(None, description="执行时间")

    model_config = ConfigDict(from_attributes=True)


class ApiAssetDebugResultDetail(ApiAssetDebugResultListItem):
    result: Optional[dict[str, Any]] = Field(None, description="完整调试结果快照(前端 debugResponse 8 字段)")

# ==============================================================================
# 批量同步相关的 Schemas
# ==============================================================================

class ApiAssetSyncOptions(BaseModel):
    sync_method_url: bool = Field(True, description="是否同步方法和 URL")
    sync_headers: bool = Field(True, description="是否同步请求头")
    sync_params: bool = Field(True, description="是否同步查询参数")
    sync_body: bool = Field(True, description="是否同步请求体")
    sync_scripts: bool = Field(True, description="是否同步前置/后置脚本")
    sync_assertions: bool = Field(True, description="是否同步断言")
    sync_extractors: bool = Field(True, description="是否同步变量提取器")

class ApiAssetSyncRequest(BaseModel):
    step_ids: list[uuid.UUID] = Field(..., description="要同步的步骤 ID 列表")
    options: ApiAssetSyncOptions = Field(default_factory=ApiAssetSyncOptions, description="同步选项")


class ApiAssetBatchDeleteRequest(BaseModel):
    asset_ids: list[uuid.UUID] = Field(..., min_length=1, description="要批量删除的接口资产 ID 列表")


class ApiAssetMoveRequest(BaseModel):
    before_id: Optional[uuid.UUID] = Field(None, description="移动到该资产之前(与 after_id 二选一)")
    after_id: Optional[uuid.UUID] = Field(None, description="移动到该资产之后(与 before_id 二选一)")


class ApiAssetExportRequest(BaseModel):
    asset_ids: list[uuid.UUID] = Field(..., min_length=1, description="要导出的接口资产 ID 列表")


class ApiAssetImportItem(BaseModel):
    """导出/导入文件中单条接口资产的可移植定义(不含 id/时间戳/调试状态/归属维度)"""
    name: str = Field(..., max_length=200)
    case_name: Optional[str] = Field(None, max_length=255)
    case_type: Optional[str] = Field(None, max_length=20)
    version: Optional[str] = Field(None, max_length=100)
    protocol_type: ProtocolType = Field(..., description="协议类型 (http/mqtt/websocket)")
    config: dict[str, Any] = Field(default_factory=dict)
    description: Optional[str] = Field(None)
    remark: Optional[str] = Field(None)
    tags: Optional[list[str]] = Field(default_factory=list)


# 处理递归类型所需
ApiModuleTreeResponse.model_rebuild()
ApiServiceTreeResponse.model_rebuild()
