"""
缺陷管理 Pydantic Schemas
"""

import uuid
from datetime import datetime
from typing import Any, Optional, List
from pydantic import BaseModel, Field
from app.schemas.user import UserSimple


# ---------------------------------------------------------------------------
# 配置管理 Schemas
# ---------------------------------------------------------------------------

class DefectModuleBase(BaseModel):
    name: str
    parent_id: Optional[uuid.UUID] = None
    sort_order: int = 0

class DefectModuleCreate(DefectModuleBase):
    pass

class DefectModuleUpdate(BaseModel):
    name: Optional[str] = None
    parent_id: Optional[uuid.UUID] = None
    sort_order: Optional[int] = None

class DefectModuleRead(DefectModuleBase):
    id: uuid.UUID
    tenant_id: uuid.UUID
    created_at: datetime
    updated_at: datetime
    parent: Optional["DefectModuleRead"] = None

    class Config:
        from_attributes = True

DefectModuleRead.model_rebuild()

class DefectModule(DefectModuleRead):
    children: list["DefectModule"] = []

DefectModule.model_rebuild()


class DefectFieldConfigBase(BaseModel):
    field_key: str
    field_name: str
    field_type: str = "input"  # input/select/multi_select/date/textarea
    options: Optional[list[str]] = None
    is_filterable: bool = False
    is_required: bool = False
    sort_order: int = 0

class DefectFieldConfigCreate(DefectFieldConfigBase):
    pass

class DefectFieldConfigUpdate(BaseModel):
    field_name: Optional[str] = None
    field_type: Optional[str] = None
    options: Optional[list[str]] = None
    is_filterable: Optional[bool] = None
    is_required: Optional[bool] = None
    sort_order: Optional[int] = None

class DefectFieldConfig(DefectFieldConfigBase):
    id: uuid.UUID
    tenant_id: uuid.UUID
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class DefectStateBase(BaseModel):
    name: str
    color: str = "#1890ff"
    is_default: bool = False
    is_closed: bool = False
    is_unsolved: bool = False
    weight: float = 0.0
    include_in_di: bool = True
    responsible_role: Optional[str] = None
    sort_order: int = 0

class DefectStateCreate(DefectStateBase):
    pass

class DefectStateUpdate(BaseModel):
    name: Optional[str] = None
    color: Optional[str] = None
    is_default: Optional[bool] = None
    is_closed: Optional[bool] = None
    is_unsolved: Optional[bool] = None
    weight: Optional[float] = None
    include_in_di: Optional[bool] = None
    responsible_role: Optional[str] = None
    sort_order: Optional[int] = None

class DefectState(DefectStateBase):
    id: uuid.UUID
    tenant_id: uuid.UUID
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class DefectWorkflowRuleBase(BaseModel):
    from_state: str
    to_state: str
    allowed_group_codes: list[str] = []

class DefectSeverityBase(BaseModel):
    name: str
    weight: float = 0.0
    color: str = "#1890ff"
    sort_order: int = 0

class DefectSeverityCreate(DefectSeverityBase):
    pass

class DefectSeverityUpdate(BaseModel):
    name: Optional[str] = None
    weight: Optional[float] = None
    color: Optional[str] = None
    sort_order: Optional[int] = None

class DefectSeverity(DefectSeverityBase):
    id: uuid.UUID
    tenant_id: uuid.UUID
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True

class DefectWorkflowRuleCreate(DefectWorkflowRuleBase):
    pass

class DefectWorkflowRuleUpdate(BaseModel):
    from_state: Optional[str] = None
    to_state: Optional[str] = None
    allowed_group_codes: Optional[list[str]] = None

class DefectWorkflowRule(DefectWorkflowRuleBase):
    id: uuid.UUID
    tenant_id: uuid.UUID
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class DefectTemplateBase(BaseModel):
    name: str
    content: str
    is_default: bool = False

class DefectTemplateCreate(DefectTemplateBase):
    pass

class DefectTemplateUpdate(BaseModel):
    name: Optional[str] = None
    content: Optional[str] = None
    is_default: Optional[bool] = None

class DefectTemplate(DefectTemplateBase):
    id: uuid.UUID
    tenant_id: uuid.UUID
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


# ---------------------------------------------------------------------------
# 缺陷主表 Schemas
# ---------------------------------------------------------------------------

class AttachmentInfo(BaseModel):
    url: str
    name: str
    exists: bool

class UserBrief(BaseModel):
    id: uuid.UUID
    username: str
    full_name: Optional[str] = None

    class Config:
        from_attributes = True


class VersionBrief(BaseModel):
    id: uuid.UUID
    version_number: str
    version_name: str

    class Config:
        from_attributes = True


class ProjectBrief(BaseModel):
    id: uuid.UUID
    name: str

    class Config:
        from_attributes = True


class DefectBase(BaseModel):
    title: str
    description: Optional[str] = None
    status: str = "新建"
    severity: str = "P1"
    module_id: Optional[uuid.UUID] = None
    assignee_ids: List[uuid.UUID] = Field(default_factory=list)
    tester_ids: List[uuid.UUID] = Field(default_factory=list)
    developer_ids: List[uuid.UUID] = Field(default_factory=list)
    affected_version_id: Optional[uuid.UUID] = None
    fix_version_id: Optional[uuid.UUID] = None
    sprint_id: Optional[uuid.UUID] = None
    milestone_id: Optional[uuid.UUID] = None
    requirement_id: Optional[uuid.UUID] = None
    project_manager_ids: List[uuid.UUID] = Field(default_factory=list)
    product_manager_ids: List[uuid.UUID] = Field(default_factory=list)
    root_cause: Optional[str] = None
    commit_records: Optional[str] = None
    fix_suggestion: Optional[str] = None
    due_date: Optional[datetime] = None
    attachments: list[str] = []
    custom_data: dict[str, Any] = {}

class DefectCreate(DefectBase):
    project_id: uuid.UUID

class DefectUpdate(BaseModel):
    project_id: Optional[uuid.UUID] = None
    title: Optional[str] = None
    description: Optional[str] = None
    severity: Optional[str] = None
    module_id: Optional[uuid.UUID] = None
    assignee_ids: Optional[List[uuid.UUID]] = None
    tester_ids: Optional[List[uuid.UUID]] = None
    developer_ids: Optional[List[uuid.UUID]] = None
    affected_version_id: Optional[uuid.UUID] = None
    fix_version_id: Optional[uuid.UUID] = None
    sprint_id: Optional[uuid.UUID] = None
    milestone_id: Optional[uuid.UUID] = None
    requirement_id: Optional[uuid.UUID] = None
    project_manager_ids: Optional[List[uuid.UUID]] = None
    product_manager_ids: Optional[List[uuid.UUID]] = None
    root_cause: Optional[str] = None
    commit_records: Optional[str] = None
    fix_suggestion: Optional[str] = None
    due_date: Optional[datetime] = None
    attachments: Optional[list[str]] = None
    custom_data: Optional[dict[str, Any]] = None


class DefectBatchUpdate(BaseModel):
    defect_ids: List[uuid.UUID] = Field(..., min_length=1, max_length=50)
    assignee_ids: Optional[List[uuid.UUID]] = None
    severity: Optional[str] = None
    status: Optional[str] = None
    comment: Optional[str] = None
    notify: bool = True


class DefectBatchFailedItem(BaseModel):
    id: uuid.UUID
    defect_num: Optional[str] = None
    reason: str


class DefectBatchUpdateResult(BaseModel):
    succeeded_ids: List[uuid.UUID] = Field(default_factory=list)
    failed: List[DefectBatchFailedItem] = Field(default_factory=list)

class DefectStatusTransition(BaseModel):
    to_status: str
    comment: Optional[str] = None
    notify: bool = True


class DefectHistoryRead(BaseModel):
    id: uuid.UUID
    from_status: Optional[str]
    to_status: str
    comment: Optional[str]
    operator: Optional[UserBrief]
    created_at: datetime

    class Config:
        from_attributes = True


class DefectCommentBase(BaseModel):
    content: str

class DefectCommentCreate(DefectCommentBase):
    parent_id: Optional[uuid.UUID] = None

class DefectCommentRead(DefectCommentBase):
    id: uuid.UUID
    defect_id: uuid.UUID
    user_id: Optional[uuid.UUID] = None
    parent_id: Optional[uuid.UUID] = None
    is_deleted: bool = False
    deleted_at: Optional[datetime] = None
    deleted_by: Optional[UserBrief] = None
    edited_at: Optional[datetime] = None
    edited_by: Optional[UserBrief] = None
    created_at: datetime
    updated_at: datetime
    user: Optional[UserBrief] = None

    class Config:
        from_attributes = True


class DefectRead(DefectBase):
    id: uuid.UUID
    defect_num: Optional[str] = None
    tenant_id: uuid.UUID
    project_id: uuid.UUID
    reporter_id: Optional[uuid.UUID]
    resolved_at: Optional[datetime]
    created_at: datetime
    project: Optional[ProjectBrief] = None
    updated_at: datetime
    module: Optional[DefectModuleRead] = None
    assignees: List[UserBrief] = []
    testers: List[UserBrief] = []
    developers: List[UserBrief] = []
    reporter: Optional[UserBrief] = None
    project_managers: List[UserBrief] = []
    product_managers: List[UserBrief] = []
    affected_version: Optional[VersionBrief] = None
    fix_version: Optional[VersionBrief] = None
    histories: list[DefectHistoryRead] = []
    comments: list[DefectCommentRead] = []
    comment_count: int = 0
    attachment_details: list[AttachmentInfo] = []

    class Config:
        from_attributes = True


# ---------------------------------------------------------------------------
# 度量 Schemas
# ---------------------------------------------------------------------------

class DailyTrendPoint(BaseModel):
    date: str
    created_count: int = 0
    resolved_count: int = 0

class ModuleDistribution(BaseModel):
    module_id: Optional[uuid.UUID]
    module_name: str
    count: int

class VersionStatusDistribution(BaseModel):
    version_name: str
    status_data: dict[str, int]  # {status: count}

class UserStatusDistribution(BaseModel):
    name: str
    status_data: dict[str, int]  # {status: count}

class MetricsSummary(BaseModel):
    total: int = 0
    unclosed: int = 0
    serious: int = 0
    resolved: int = 0
    closed: int = 0
    di_value: float = 0.0

class SimpleDistributionItem(BaseModel):
    name: str
    value: int

class DefectListRead(BaseModel):
    """缺陷列表响应"""
    items: List[DefectRead]
    total: int

# ---------------------------------------------------------------------------
# 通知配置 Schemas
# ---------------------------------------------------------------------------

class DefectNotificationConfigBase(BaseModel):
    event_type: str
    template_content: Optional[str] = None
    enabled: bool = True
    extra_config: Optional[dict] = None

class DefectNotificationConfigCreate(DefectNotificationConfigBase):
    pass

class DefectNotificationConfigUpdate(BaseModel):
    template_content: Optional[str] = None
    enabled: Optional[bool] = None
    extra_config: Optional[dict] = None

class DefectNotificationConfig(DefectNotificationConfigBase):
    id: uuid.UUID
    tenant_id: uuid.UUID
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True

# ---------------------------------------------------------------------------
# 个人偏好 Schemas
# ---------------------------------------------------------------------------

class UserDefectPreferenceBase(BaseModel):
    todo_reminder_enabled: bool = True
    custom_views_config: dict | None = None

class UserDefectPreferenceUpdate(UserDefectPreferenceBase):
    pass

class UserDefectPreferenceRead(UserDefectPreferenceBase):
    user_id: uuid.UUID
    tenant_id: uuid.UUID
    
    class Config:
        from_attributes = True


# ---------------------------------------------------------------------------
# 自定义视图 Schemas
# ---------------------------------------------------------------------------

class UserDefectViewBase(BaseModel):
    name: str
    filter_query: dict = {}
    is_public: bool = False

class UserDefectViewCreate(UserDefectViewBase):
    pass

class UserDefectViewUpdate(UserDefectViewBase):
    pass

class UserDefectViewRead(UserDefectViewBase):
    id: uuid.UUID
    user_id: uuid.UUID
    tenant_id: uuid.UUID
    created_at: datetime
    updated_at: datetime
    creator_name: str | None = None

    class Config:
        from_attributes = True


# ---------------------------------------------------------------------------
# 通用跨实体关联 Schemas（work_item_links）
# ---------------------------------------------------------------------------

class WorkItemLinkCreate(BaseModel):
    target_type: str = Field(..., min_length=1, max_length=50)
    target_id: str = Field(..., min_length=1, max_length=128)
    relation_type: str = Field("relates_to", min_length=1, max_length=50)
    target_project_id: Optional[uuid.UUID] = None
    target_meta: dict[str, Any] = Field(default_factory=dict)


class WorkItemLinkRead(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    source_type: str
    source_id: str
    source_project_id: Optional[uuid.UUID] = None
    relation_type: str
    target_type: str
    target_id: str
    target_project_id: Optional[uuid.UUID] = None
    target_meta: Optional[dict[str, Any]] = None
    created_by_id: Optional[uuid.UUID] = None
    created_at: datetime

    class Config:
        from_attributes = True

