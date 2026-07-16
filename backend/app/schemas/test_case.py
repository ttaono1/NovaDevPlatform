"""
测试用例相关的 Pydantic Schemas
"""
from datetime import datetime
from typing import Optional
from uuid import UUID
from pydantic import BaseModel, Field
from app.schemas.user import UserSimple


# ============== TestCase Schemas ==============
class TestCaseBase(BaseModel):
    """测试用例基础 Schema"""
    title: str = Field(..., min_length=1, max_length=200, description="用例标题")
    precondition: Optional[str] = Field(None, description="前置条件")
    steps: str = Field(default="", description="操作步骤 (支持富文本/HTML)")
    expected_result: str = Field(default="", description="期望结果 (支持富文本/HTML)")
    priority: str = Field(default="P2", description="优先级 (P0/P1/P2/P3)")
    status: str = Field(default="待评审", description="用例状态")
    module: Optional[str] = Field(None, max_length=100, description="所属模块")
    case_type: Optional[str] = Field("功能测试", max_length=50, description="用例类型")
    document_id: Optional[UUID] = Field(None, description="所属需求文档 ID")


class TestCaseCreate(TestCaseBase):
    """创建测试用例 Schema"""
    project_id: Optional[UUID] = Field(None, description="所属项目 ID")
    document_id: UUID = Field(..., description="所属需求文档 ID")


class TestCaseUpdate(BaseModel):
    """更新测试用例 Schema（所有字段可选）"""
    title: Optional[str] = Field(None, min_length=1, max_length=200)
    precondition: Optional[str] = None
    steps: Optional[str] = None
    expected_result: Optional[str] = None
    priority: Optional[str] = None
    status: Optional[str] = None
    module: Optional[str] = Field(None, max_length=100)
    case_type: Optional[str] = None
    document_id: Optional[UUID] = None


class TestCaseResponse(TestCaseBase):
    """测试用例响应 Schema"""
    id: UUID
    case_number: str = Field(..., description="用例编号 (6位)")
    project_id: Optional[UUID]
    created_by_id: Optional[UUID] = None
    updated_by_id: Optional[UUID] = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    created_by: Optional[UserSimple] = None
    updated_by: Optional[UserSimple] = None
    
    class Config:
        from_attributes = True


# UserSimple is now imported from app.schemas.user


class TestCaseResponseInList(BaseModel):
    """用于列表显示的测试用例响应 Schema"""
    id: UUID
    case_number: str
    title: str
    priority: str
    status: str
    status: str
    module: Optional[str] = None
    case_type: Optional[str] = None
    document_id: Optional[UUID] = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    created_by_id: Optional[UUID] = None
    updated_by_id: Optional[UUID] = None
    created_by: Optional[UserSimple] = None
    updated_by: Optional[UserSimple] = None
    
    class Config:
        from_attributes = True


# ============== Case Config Schemas ==============
class CaseStatusConfigBase(BaseModel):
    """用例状态配置基础 Schema"""
    status_name: str = Field(..., min_length=1, max_length=50, description="状态名称")
    color: Optional[str] = Field(None, max_length=20, description="状态颜色")
    is_default: bool = Field(default=False, description="是否为默认状态")
    sort_order: int = Field(default=0, description="排序顺序")


class CaseStatusConfigCreate(CaseStatusConfigBase):
    """创建用例状态配置 Schema"""
    project_id: UUID


class CaseStatusConfigResponse(CaseStatusConfigBase):
    """用例状态配置响应 Schema"""
    id: UUID
    project_id: UUID
    created_at: datetime | None = None
    
    class Config:
        from_attributes = True


class CaseModuleConfigBase(BaseModel):
    """用例模块配置基础 Schema"""
    module_name: str = Field(..., min_length=1, max_length=100, description="模块名称")
    parent_id: Optional[UUID] = Field(None, description="父模块 ID")
    sort_order: int = Field(default=0, description="排序顺序")


class CaseModuleConfigCreate(CaseModuleConfigBase):
    """创建用例模块配置 Schema"""
    project_id: UUID


class CaseModuleConfigResponse(CaseModuleConfigBase):
    """用例模块配置响应 Schema"""
    id: UUID
    project_id: UUID
    created_at: datetime | None = None
    
    class Config:
        from_attributes = True


# ============== List Response ==============
class TestCaseListResponse(BaseModel):
    """测试用例列表响应"""
    total: int
    items: list[TestCaseResponse]
# ============== Batch Schemas ==============
class BatchOperation(BaseModel):
    """批量操作 Schema"""
    ids: list[UUID] = Field(..., description="要操作的 ID 列表")
    status: Optional[str] = Field(None, description="要更新的状态")
