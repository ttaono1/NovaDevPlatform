"""
现代项目管理域 Pydantic 请求与响应契约
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, Field


# ===================== 成员与权限 =====================

class ProjectMemberCreate(BaseModel):
    user_id: uuid.UUID
    role: str = Field("member", description="project_owner / project_admin / member / viewer")
    titles: list[str] = Field(default_factory=list, description="pm / po / dev_lead / test_lead")


class ProjectMemberBatchImport(BaseModel):
    user_ids: list[uuid.UUID] = Field(default_factory=list)
    department_id: uuid.UUID | None = None
    group_id: uuid.UUID | None = None
    role: str = Field("member")


class ProjectMemberUpdate(BaseModel):
    role: str | None = None
    titles: list[str] | None = None


class ProjectVisibilityUpdate(BaseModel):
    visibility: str = Field(..., description="open / members_only")


class ProjectTransferOwnerRequest(BaseModel):
    new_owner_user_id: uuid.UUID


# ===================== 里程碑 / 节点流 =====================

class MilestoneCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    description: str | None = None
    version_id: uuid.UUID | None = None
    stage_type: str = Field("custom")
    parallel_group: str | None = None
    platform_tags: list[str] = Field(default_factory=list)
    depends_on_ids: list[str] = Field(default_factory=list)
    status: str = Field("pending")
    owner_id: uuid.UUID | None = None
    planned_start: date | None = None
    planned_end: date | None = None
    planned_hours: float | None = None
    sort_order: int | None = None
    insert_after_id: uuid.UUID | None = Field(default=None, description="可选：插入到指定里程碑节点之后")
    insert_at_start: bool = Field(default=False, description="可选：插入到最顶部首位")
    checklist_json: list[dict[str, Any]] = Field(default_factory=list)
    deliverables_json: list[dict[str, Any]] = Field(default_factory=list)
    gate_binding_json: dict[str, Any] | None = None


class MilestoneUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    description: str | None = None
    version_id: uuid.UUID | None = None
    stage_type: str | None = None
    parallel_group: str | None = None
    platform_tags: list[str] | None = None
    depends_on_ids: list[str] | None = None
    status: str | None = None
    owner_id: uuid.UUID | None = None
    planned_start: date | None = None
    planned_end: date | None = None
    actual_start: date | None = None
    actual_end: date | None = None
    planned_hours: float | None = None
    sort_order: int | None = None
    checklist_json: list[dict[str, Any]] | None = None
    deliverables_json: list[dict[str, Any]] | None = None
    gate_binding_json: dict[str, Any] | None = None
    schedule_change_reason: str | None = None


class MilestoneReorderRequest(BaseModel):
    ordered_ids: list[uuid.UUID]


class MilestoneChecklistToggle(BaseModel):
    item_id: str
    done: bool
    link_url: str | None = None


class MilestoneNudgeRequest(BaseModel):
    message: str | None = None


class MilestoneInstantiateTestRequest(BaseModel):
    """从项目规划测试节点（如第一轮测试 / 第二轮测试）延迟实例化具体测试计划或新增测试轮次"""

    mode: str = Field(
        default="auto",
        description="auto(无计划则建计划+R1，已有计划则建新轮次) / new_plan / new_round / bind_existing",
    )
    plan_id: uuid.UUID | None = Field(default=None, description="已有测试计划 ID（new_round / bind_existing 时可选指定）")
    suite_id: uuid.UUID | None = Field(default=None, description="bind_existing 时可选直接绑定已有测试轮次 ID")
    name: str | None = Field(default=None, max_length=200)
    suite_kind: str = Field(default="full", description="smoke / full / regression")
    platforms: list[str] = Field(default_factory=lambda: ["web"])
    requirement_ids: list[str] = Field(default_factory=list, description="本轮测试覆盖的需求 ID 列表（留空自动带入本项目/版本需求）")
    case_set_id: uuid.UUID | None = None
    estimated_hours: float | None = None
    owner_id: uuid.UUID | None = Field(default=None, description="测试负责人（留空取节点负责人，再取当前用户）")


# ===================== 基线 / 健康度 / 模板 / 门禁 =====================

class ProjectBaselineLockRequest(BaseModel):
    reason: str | None = Field(None, max_length=500)
    reset_existing: bool = Field(False, description="是否重设已锁定基线（重设时 reason 必填）")
    planned_end_date: date | None = None


class ProjectHealthOverrideRequest(BaseModel):
    mode: str = Field(..., description="auto / manual")
    health_status: str | None = Field(None, description="green / yellow / red")
    reason: str | None = Field(None, max_length=500)


class ProjectTemplateCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    description: str | None = None
    management_mode: str = Field("scrum")
    default_milestones_json: list[dict[str, Any]] = Field(default_factory=list)
    default_gate_config_json: dict[str, Any] = Field(default_factory=dict)
    default_checklist_json: list[dict[str, Any]] = Field(default_factory=list)
    default_automation_json: dict[str, Any] = Field(default_factory=dict)


class ProjectSaveAsTemplateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    description: str | None = None


class ProjectQualityGateUpdate(BaseModel):
    config: dict[str, Any] = Field(default_factory=dict)
    bound_automation_json: dict[str, Any] | None = None


# ===================== 健康脉冲与评论 =====================

class ProjectPulseCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    health_status: str = Field("green", description="green / yellow / red")
    content_md: str = Field(..., min_length=1)
    push_feishu: bool = Field(False)


class ProjectCommentCreate(BaseModel):
    entity_type: str = Field(..., description="milestone / pulse / risk")
    entity_id: uuid.UUID
    parent_id: uuid.UUID | None = None
    content: str = Field(..., min_length=1, max_length=4000)
    mentioned_user_ids: list[str] = Field(default_factory=list)


# ===================== 版本发布门禁 =====================

class VersionPublishRequest(BaseModel):
    force_override: bool = Field(False, description="质量门禁未通过时，管理员特批放行")
    override_reason: str | None = Field(None, description="特批放行原因（至少 10 字）")
    actual_release_date: date | None = None
    git_tag: str | None = None
    release_notes: str | None = None
    notify_feishu: bool = Field(True)


class VersionReleaseNotesRequest(BaseModel):
    include_known_risks: bool = True
    use_ai: bool = True
