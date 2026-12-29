"""
测试用例相关的 Pydantic Schemas（v2.6 重构版）
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.user import UserSimple


class CaseStepItem(BaseModel):
    """结构化分步用例条目"""

    step_no: int = Field(default=1, ge=1)
    action: str = Field(default="")
    expected: str = Field(default="")


# ============== TestCase Schemas ==============
class TestCaseBase(BaseModel):
    """测试用例基础 Schema"""

    title: str = Field(..., min_length=1, max_length=200, description="用例标题")
    precondition: Optional[str] = Field(None, description="前置条件")
    steps: str = Field(default="", description="操作步骤 (支持富文本/HTML，与 steps_json 同步)")
    expected_result: str = Field(default="", description="期望结果 (支持富文本/HTML，与 steps_json 同步)")
    steps_json: Optional[list[dict[str, Any]]] = Field(None, description="结构化分步列表")
    priority: str = Field(default="P2", description="优先级 (P0/P1/P2/P3)")
    status: str = Field(default="active", description="用例生命周期状态 (active / deprecated)")
    review_status: str = Field(default="pending", description="评审状态 (pending / approved / rejected)")
    module: Optional[str] = Field(None, max_length=100, description="所属模块名称缓存")
    module_id: Optional[UUID] = Field(None, description="所属树形模块节点 ID")
    case_type: Optional[str] = Field("功能测试", max_length=50, description="用例类型")
    platforms: list[str] = Field(default_factory=lambda: ["web"], description="适用端标签: web/android/ios/api")
    tags: list[str] = Field(default_factory=list, description="标签列表")
    applicable_version: Optional[str] = Field(None, max_length=100, description="适用版本")
    source_defect_id: Optional[UUID] = Field(None, description="来源缺陷 ID")
    document_id: Optional[UUID] = Field(None, description="所属需求文档 ID（可选）")
    requirement_id: Optional[UUID] = Field(None, description="关联业务需求 REQ ID（可选）")


class TestCaseCreate(TestCaseBase):
    """创建测试用例 Schema（解除 document_id 必填限制，支持无项目公共用例）"""

    project_id: Optional[UUID] = Field(None, description="所属项目 ID（可空）")
    document_id: Optional[UUID] = Field(None, description="所属需求文档 ID（可空）")


class TestCaseUpdate(BaseModel):
    """更新测试用例 Schema（所有字段可选）"""

    title: Optional[str] = Field(None, min_length=1, max_length=200)
    precondition: Optional[str] = None
    steps: Optional[str] = None
    expected_result: Optional[str] = None
    steps_json: Optional[list[dict[str, Any]]] = None
    priority: Optional[str] = None
    status: Optional[str] = None
    review_status: Optional[str] = None
    review_comment: Optional[str] = None
    module: Optional[str] = Field(None, max_length=100)
    module_id: Optional[UUID] = None
    case_type: Optional[str] = None
    platforms: Optional[list[str]] = None
    tags: Optional[list[str]] = None
    applicable_version: Optional[str] = Field(None, max_length=100)
    project_id: Optional[UUID] = None
    document_id: Optional[UUID] = None
    requirement_id: Optional[UUID] = None


class TestCaseResponse(TestCaseBase):
    """测试用例响应 Schema"""

    id: UUID
    case_number: str = Field(..., description="用例编号")
    project_id: Optional[UUID] = None
    review_comment: Optional[str] = None
    reviewed_by_id: Optional[UUID] = None
    reviewed_at: Optional[datetime] = None
    created_by_id: Optional[UUID] = None
    updated_by_id: Optional[UUID] = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    created_by: Optional[UserSimple] = None
    updated_by: Optional[UserSimple] = None
    reviewed_by: Optional[UserSimple] = None

    class Config:
        from_attributes = True


class TestCaseResponseInList(BaseModel):
    """用于列表显示的测试用例响应 Schema"""

    id: UUID
    case_number: str
    title: str
    priority: str
    status: str
    review_status: str = "pending"
    review_comment: Optional[str] = None
    module: Optional[str] = None
    module_id: Optional[UUID] = None
    case_type: Optional[str] = None
    platforms: list[str] = Field(default_factory=lambda: ["web"])
    tags: list[str] = Field(default_factory=list)
    applicable_version: Optional[str] = None
    source_defect_id: Optional[UUID] = None
    project_id: Optional[UUID] = None
    document_id: Optional[UUID] = None
    requirement_id: Optional[UUID] = None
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

    project_id: Optional[UUID] = None


class CaseStatusConfigResponse(CaseStatusConfigBase):
    """用例状态配置响应 Schema"""

    id: UUID
    project_id: Optional[UUID] = None
    created_at: datetime | None = None

    class Config:
        from_attributes = True


class CaseModuleConfigBase(BaseModel):
    """用例模块配置基础 Schema"""

    module_name: str = Field(..., min_length=1, max_length=100, description="模块名称")
    parent_id: Optional[UUID] = Field(None, description="父模块 ID")
    sort_order: int = Field(default=0, description="排序顺序")


class CaseModuleConfigCreate(CaseModuleConfigBase):
    """创建用例模块配置 Schema（project_id 可空支持公共模块树）"""

    project_id: Optional[UUID] = None


class CaseModuleConfigUpdate(BaseModel):
    """更新模块配置（支持重命名、调整父节点及排序）"""

    module_name: Optional[str] = Field(None, min_length=1, max_length=100)
    parent_id: Optional[UUID] = None
    sort_order: Optional[int] = None


class CaseModuleConfigResponse(CaseModuleConfigBase):
    """用例模块配置响应 Schema"""

    id: UUID
    project_id: Optional[UUID] = None
    case_count: int = 0
    created_at: datetime | None = None

    class Config:
        from_attributes = True


# ============== List & Batch Schemas ==============
class TestCaseListResponse(BaseModel):
    """测试用例列表响应"""

    total: int
    items: list[TestCaseResponse]


class BatchOperation(BaseModel):
    """批量操作 Schema"""

    ids: list[UUID] = Field(..., description="要操作的 ID 列表")
    status: Optional[str] = Field(None, description="要更新的生命周期状态")
    review_status: Optional[str] = Field(None, description="要更新的评审状态")
    review_comment: Optional[str] = Field(None, description="批量评审意见")
    priority: Optional[str] = Field(None, description="批量更新优先级")
    module_id: Optional[UUID] = Field(None, description="批量移动模块节点 ID")
    platforms: Optional[list[str]] = Field(None, description="批量更新适用端")


class BatchPasteCaseItem(BaseModel):
    """Excel/飞书多行粘贴单条结构"""

    title: str = Field(..., min_length=1, max_length=200)
    priority: str = Field(default="P2")
    precondition: Optional[str] = None
    steps: str = Field(default="")
    expected_result: str = Field(default="")
    steps_json: Optional[list[dict[str, Any]]] = None
    module: Optional[str] = None
    case_type: Optional[str] = "功能测试"
    platforms: Optional[list[str]] = None


class BatchPasteCreateReq(BaseModel):
    """批量粘贴快录请求"""

    project_id: Optional[UUID] = None
    module_id: Optional[UUID] = None
    document_id: Optional[UUID] = None
    platforms: list[str] = Field(default_factory=lambda: ["web"])
    items: list[BatchPasteCaseItem] = Field(..., min_length=1, max_length=500)


class ContinuousReviewItemReq(BaseModel):
    """连续评审单条提交"""

    review_status: str = Field(..., pattern="^(approved|rejected|pending)$")
    review_comment: Optional[str] = None


class ReviewSummaryNotifyReq(BaseModel):
    """连续评审退场汇总通知作者请求"""

    approved_ids: list[UUID] = Field(default_factory=list)
    rejected_ids: list[UUID] = Field(default_factory=list)


class DefectToCaseReq(BaseModel):
    """从缺陷一键沉淀回归用例请求"""

    defect_id: UUID
    title: Optional[str] = Field(None, max_length=200)
    project_id: Optional[UUID] = None
    module_id: Optional[UUID] = None
    priority: Optional[str] = None
    precondition: Optional[str] = None
    steps: Optional[str] = None
    expected_result: Optional[str] = None
    steps_json: Optional[list[dict[str, Any]]] = None
    platforms: list[str] = Field(default_factory=lambda: ["web"])


class CaseSetCreateReq(BaseModel):
    """创建动态/静态回归用例集"""

    name: str = Field(..., min_length=1, max_length=160)
    project_id: Optional[UUID] = None
    kind: str = Field(default="filter", pattern="^(filter|snapshot)$")
    filter_json: dict[str, Any] = Field(default_factory=dict)
    case_ids_json: list[str] = Field(default_factory=list)
    scope: str = Field(default="shared", pattern="^(shared|personal)$")


class CaseSetUpdateReq(BaseModel):
    """更新回归用例集"""

    name: Optional[str] = Field(None, min_length=1, max_length=160)
    filter_json: Optional[dict[str, Any]] = None
    case_ids_json: Optional[list[str]] = None
    scope: Optional[str] = Field(None, pattern="^(shared|personal)$")
