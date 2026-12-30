"""
工作项域「需求 (REQ) + 任务 (TASK, 最多 3 级) + 3 级评论 + 审计历史 + 工时日志 + 需求变更」Schemas 与共享助手
"""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from typing import Any, Iterable

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.module_registry import module_registry
from app.models.base import utc_now
from app.models.user import User
from app.modules.work_items.shared.east8_time import east8_today
from app.modules.work_items.shared.req_task_models import (
    MAX_TASK_DEPTH,
    REQ_BUSINESS_VALUES,
    REQ_CHANGE_STATUSES,
    REQ_CHANGE_TYPES,
    REQ_CLOSED_STATUSES,
    REQ_REVIEW_STATUSES,
    REQ_SOURCES,
    REQ_STATUSES,
    REQ_TYPES,
    TASK_CLOSED_STATUSES,
    TASK_STATUSES,
    WIComment,
    WIHistory,
    WIRequirement,
    WIRequirementChange,
    WITask,
    WIWorklog,
)

# ==============================================================================
# Pydantic Schemas
# ==============================================================================


class RequirementCreate(BaseModel):
    project_id: uuid.UUID | None = None
    version_id: uuid.UUID | None = None
    sprint_id: uuid.UUID | None = None
    milestone_id: uuid.UUID | None = None
    parent_id: uuid.UUID | None = None
    requirement_doc_id: uuid.UUID | None = None
    title: str = Field(..., min_length=1, max_length=240)
    description: str | None = None
    req_type: str = "feature"
    source: str = "product_plan"
    business_value: str = "medium"
    priority: str = "P1"
    status: str = "ready"
    owner_id: uuid.UUID | None = None
    dev_owner_id: uuid.UUID | None = None
    qa_owner_id: uuid.UUID | None = None
    story_points: float | None = 8.0
    estimate_hours: float | None = None
    planned_start: date | None = None
    planned_end: date | None = None
    platform_tags: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    attachments: list[dict[str, Any]] = Field(default_factory=list)
    watcher_ids: list[str] = Field(default_factory=list)
    acceptance_criteria: list[dict[str, Any]] = Field(default_factory=list)


class RequirementUpdate(BaseModel):
    project_id: uuid.UUID | None = None
    version_id: uuid.UUID | None = None
    sprint_id: uuid.UUID | None = None
    milestone_id: uuid.UUID | None = None
    parent_id: uuid.UUID | None = None
    requirement_doc_id: uuid.UUID | None = None
    title: str | None = Field(default=None, min_length=1, max_length=240)
    description: str | None = None
    req_type: str | None = None
    source: str | None = None
    business_value: str | None = None
    priority: str | None = None
    status: str | None = None
    owner_id: uuid.UUID | None = None
    dev_owner_id: uuid.UUID | None = None
    qa_owner_id: uuid.UUID | None = None
    story_points: float | None = None
    estimate_hours: float | None = None
    planned_start: date | None = None
    planned_end: date | None = None
    actual_end: date | None = None
    platform_tags: list[str] | None = None
    tags: list[str] | None = None
    attachments: list[dict[str, Any]] | None = None
    watcher_ids: list[str] | None = None
    acceptance_criteria: list[dict[str, Any]] | None = None
    is_scope_change: bool | None = None


class RequirementBatchUpdate(BaseModel):
    ids: list[uuid.UUID] = Field(..., min_length=1, max_length=100)
    project_id: uuid.UUID | None = None
    version_id: uuid.UUID | None = None
    sprint_id: uuid.UUID | None = None
    milestone_id: uuid.UUID | None = None
    planned_start: date | None = None
    planned_end: date | None = None
    status: str | None = None
    priority: str | None = None
    req_type: str | None = None
    source: str | None = None
    business_value: str | None = None
    review_status: str | None = None
    owner_id: uuid.UUID | None = None
    dev_owner_id: uuid.UUID | None = None
    qa_owner_id: uuid.UUID | None = None


class RequirementReviewRequest(BaseModel):
    review_status: str = Field(..., description="approved / changes_requested / rejected")
    review_note: str | None = None
    auto_transition: bool = True


class RequirementChangeCreate(BaseModel):
    change_type: str = Field("scope", description="scope / schedule / acceptance / design / priority / cancel")
    reason: str = Field(..., min_length=1, max_length=2000)
    impact_summary: str | None = Field(default=None, max_length=2000)
    impact_hours: float | None = None
    impact_days: int | None = None
    apply_immediately: bool = True
    # 建议修改后的字段快照（仅填需要变更的字段）
    title: str | None = Field(default=None, min_length=1, max_length=240)
    description: str | None = None
    priority: str | None = None
    estimate_hours: float | None = None
    planned_start: date | None = None
    planned_end: date | None = None
    platform_tags: list[str] | None = None
    acceptance_criteria: list[dict[str, Any]] | None = None


class RequirementChangeDecideRequest(BaseModel):
    decision: str = Field(..., description="approved / rejected")
    approve_note: str | None = None


class SplitTaskItem(BaseModel):
    title: str = Field(..., min_length=1, max_length=240)
    description: str | None = None
    task_type: str = "dev"
    platform_tag: str | None = None
    assignee_id: uuid.UUID | None = None
    estimate_hours: float | None = 8.0
    story_points: float | None = None
    planned_start: date | None = None
    planned_end: date | None = None


class SplitTasksRequest(BaseModel):
    platforms: list[str] = Field(default_factory=list)
    tasks: list[SplitTaskItem] = Field(default_factory=list)


class TaskCreate(BaseModel):
    project_id: uuid.UUID | None = None
    requirement_id: uuid.UUID | None = None
    parent_id: uuid.UUID | None = None
    version_id: uuid.UUID | None = None
    sprint_id: uuid.UUID | None = None
    milestone_id: uuid.UUID | None = None
    title: str = Field(..., min_length=1, max_length=240)
    description: str | None = None
    task_type: str = "dev"
    priority: str = "P1"
    status: str = "todo"
    platform_tag: str | None = None
    assignee_id: uuid.UUID | None = None
    estimate_hours: float | None = None
    actual_hours: float | None = None
    story_points: float | None = None
    planned_start: date | None = None
    planned_end: date | None = None
    tags: list[str] = Field(default_factory=list)
    attachments: list[dict[str, Any]] = Field(default_factory=list)
    watcher_ids: list[str] = Field(default_factory=list)
    checklist_json: list[dict[str, Any]] = Field(default_factory=list)
    is_blocked: bool = False
    blocked_reason: str | None = None
    branch_name: str | None = None
    pr_url: str | None = None
    commit_records: str | None = None


class TaskUpdate(BaseModel):
    project_id: uuid.UUID | None = None
    requirement_id: uuid.UUID | None = None
    parent_id: uuid.UUID | None = None
    version_id: uuid.UUID | None = None
    sprint_id: uuid.UUID | None = None
    milestone_id: uuid.UUID | None = None
    title: str | None = Field(default=None, min_length=1, max_length=240)
    description: str | None = None
    task_type: str | None = None
    priority: str | None = None
    status: str | None = None
    platform_tag: str | None = None
    assignee_id: uuid.UUID | None = None
    estimate_hours: float | None = None
    actual_hours: float | None = None
    story_points: float | None = None
    planned_start: date | None = None
    planned_end: date | None = None
    tags: list[str] | None = None
    attachments: list[dict[str, Any]] | None = None
    watcher_ids: list[str] | None = None
    checklist_json: list[dict[str, Any]] | None = None
    is_blocked: bool | None = None
    blocked_reason: str | None = None
    branch_name: str | None = None
    pr_url: str | None = None
    commit_records: str | None = None


class TaskBatchUpdate(BaseModel):
    ids: list[uuid.UUID] = Field(..., min_length=1, max_length=100)
    project_id: uuid.UUID | None = None
    version_id: uuid.UUID | None = None
    sprint_id: uuid.UUID | None = None
    milestone_id: uuid.UUID | None = None
    planned_start: date | None = None
    planned_end: date | None = None
    task_type: str | None = None
    status: str | None = None
    priority: str | None = None
    assignee_id: uuid.UUID | None = None
    is_blocked: bool | None = None


class WorklogCreate(BaseModel):
    work_date: date | None = None
    hours: float = Field(..., gt=0, le=24)
    note: str | None = Field(default=None, max_length=1000)


class WICommentCreate(BaseModel):
    content: str = Field(..., min_length=1, max_length=20000)
    parent_id: uuid.UUID | None = None
    mentioned_user_ids: list[uuid.UUID] = Field(default_factory=list)


class WICommentUpdate(BaseModel):
    content: str = Field(..., min_length=1, max_length=20000)


class WILinkCreate(BaseModel):
    target_type: str = Field(..., min_length=1, max_length=50)
    target_id: str = Field(..., min_length=1, max_length=128)
    relation_type: str = Field("relates_to", max_length=50)
    target_project_id: uuid.UUID | None = None
    target_meta: dict[str, Any] = Field(default_factory=dict)


# ==============================================================================
# 标签字典与序列化
# ==============================================================================

REQ_STATUS_LABELS = {
    "draft": "草稿",
    "reviewing": "评审中",
    "ready": "待研发",
    "in_progress": "研发中",
    "testing": "测试中",
    "accepted": "已验收",
    "released": "已上线",
    "rejected": "已拒绝",
}

REQ_TYPE_LABELS = {
    "feature": "新功能",
    "enhancement": "体验优化",
    "tech_debt": "技术债",
    "epic": "史诗 (Epic)",
}

REQ_SOURCE_LABELS = {
    "product_plan": "产品规划",
    "customer": "客户反馈",
    "internal": "内部优化",
    "defect_derived": "缺陷衍生",
    "tech_debt": "技术演进",
}

REQ_VALUE_LABELS = {"high": "高价值", "medium": "中价值", "low": "低价值"}

REQ_REVIEW_LABELS = {
    "pending": "待评审",
    "approved": "评审通过",
    "changes_requested": "需补充修改",
    "rejected": "评审不通过",
}

REQ_CHANGE_TYPE_LABELS = {
    "scope": "范围变更",
    "schedule": "排期调整",
    "acceptance": "验收标准变更",
    "design": "交互/方案变更",
    "priority": "优先级调整",
    "cancel": "需求裁剪/取消",
}

TASK_STATUS_LABELS = {
    "todo": "待开始",
    "in_progress": "进行中",
    "in_review": "评审/联调",
    "done": "已完成",
    "cancelled": "已取消",
}

TASK_TYPE_LABELS = {
    "dev": "研发任务",
    "test": "测试任务",
    "design": "设计任务",
    "ops": "运维/支持",
    "doc": "文档任务",
    "other": "其他",
}


def _user_brief(u: User | None) -> dict[str, Any] | None:
    if not u:
        return None
    return {
        "id": str(u.id),
        "username": u.username,
        "full_name": u.full_name,
        "avatar_url": getattr(u, "avatar_url", None),
    }


def serialize_requirement(
    req: WIRequirement,
    *,
    task_total: int = 0,
    task_done: int = 0,
    dev_task_total: int = 0,
    dev_task_done: int = 0,
    qa_task_total: int = 0,
    qa_task_done: int = 0,
    tasks_hours_total: float = 0.0,
    defect_total: int = 0,
    open_defect_count: int = 0,
    case_total: int = 0,
    case_passed: int = 0,
    case_failed: int = 0,
    parent_code: str | None = None,
    parent_title: str | None = None,
    children_count: int = 0,
    pending_change_count: int = 0,
    tasks_preview: list[dict[str, Any]] | None = None,
    comment_count: int = 0,
    can_edit: bool = True,
) -> dict[str, Any]:
    est_h = float(req.story_points) if req.story_points is not None else 0.0
    ac_list = list(req.acceptance_criteria or [])
    ac_done = sum(1 for item in ac_list if isinstance(item, dict) and item.get("done"))
    today_e8 = east8_today()
    is_overdue = bool(
        req.planned_end
        and req.status not in REQ_CLOSED_STATUSES
        and req.planned_end < today_e8
    )
    return {
        "id": str(req.id),
        "seq": req.seq,
        "req_code": req.req_code,
        "project_id": str(req.project_id) if req.project_id else None,
        "version_id": str(req.version_id) if req.version_id else None,
        "sprint_id": str(req.sprint_id) if req.sprint_id else None,
        "milestone_id": str(req.milestone_id) if req.milestone_id else None,
        "parent_id": str(req.parent_id) if req.parent_id else None,
        "parent_code": parent_code,
        "parent_title": parent_title,
        "children_count": children_count,
        "requirement_doc_id": str(req.requirement_doc_id) if req.requirement_doc_id else None,
        "title": req.title,
        "description": req.description,
        "req_type": req.req_type,
        "source": req.source or "product_plan",
        "business_value": req.business_value or "medium",
        "priority": req.priority,
        "status": req.status,
        "owner_id": str(req.owner_id) if req.owner_id else None,
        "dev_owner_id": str(req.dev_owner_id) if req.dev_owner_id else None,
        "qa_owner_id": str(req.qa_owner_id) if req.qa_owner_id else None,
        "owner": _user_brief(req.owner),
        "dev_owner": _user_brief(req.dev_owner),
        "qa_owner": _user_brief(req.qa_owner),
        "story_points": est_h,
        "estimate_hours": est_h,
        "tasks_hours_total": round(tasks_hours_total, 1),
        "planned_start": req.planned_start.isoformat() if req.planned_start else None,
        "planned_end": req.planned_end.isoformat() if req.planned_end else None,
        "actual_end": req.actual_end.isoformat() if req.actual_end else None,
        "is_overdue": is_overdue,
        "platform_tags": list(req.platform_tags or []),
        "tags": list(req.tags or []),
        "attachments": list(req.attachments or []),
        "watcher_ids": list(req.watcher_ids or []),
        "acceptance_criteria": ac_list,
        "acceptance_total": len(ac_list),
        "acceptance_done": ac_done,
        "is_scope_change": bool(req.is_scope_change),
        "review_status": req.review_status or "pending",
        "review_note": req.review_note,
        "reviewed_by_id": str(req.reviewed_by_id) if req.reviewed_by_id else None,
        "reviewed_by": _user_brief(req.reviewed_by),
        "reviewed_at": req.reviewed_at.isoformat() if req.reviewed_at else None,
        "spec_version": int(req.spec_version or 1),
        "change_count": int(req.change_count or 0),
        "pending_change_count": pending_change_count,
        "task_total": task_total,
        "task_done": task_done,
        "dev_task_total": dev_task_total,
        "dev_task_done": dev_task_done,
        "qa_task_total": qa_task_total,
        "qa_task_done": qa_task_done,
        "defect_total": defect_total,
        "open_defect_count": open_defect_count,
        "case_total": case_total,
        "case_passed": case_passed,
        "case_failed": case_failed,
        "tasks_preview": tasks_preview if tasks_preview is not None else [],
        "comment_count": comment_count,
        "can_edit": bool(can_edit),
        "created_at": req.created_at.isoformat() if req.created_at else None,
        "updated_at": req.updated_at.isoformat() if req.updated_at else None,
    }


def serialize_task(
    task: WITask,
    *,
    requirement_code: str | None = None,
    requirement_title: str | None = None,
    parent_code: str | None = None,
    parent_title: str | None = None,
    depth: int = 1,
    subtask_total: int = 0,
    subtask_done: int = 0,
    subtask_hours_total: float = 0.0,
    worklog_count: int = 0,
    comment_count: int = 0,
    can_edit: bool = True,
) -> dict[str, Any]:
    chk = list(task.checklist_json or [])
    chk_done = sum(1 for item in chk if isinstance(item, dict) and item.get("done"))
    today_e8 = east8_today()
    is_overdue = bool(
        task.planned_end
        and task.status not in TASK_CLOSED_STATUSES
        and task.planned_end < today_e8
    )
    return {
        "id": str(task.id),
        "seq": task.seq,
        "task_code": task.task_code,
        "project_id": str(task.project_id) if task.project_id else None,
        "requirement_id": str(task.requirement_id) if task.requirement_id else None,
        "requirement_code": requirement_code,
        "requirement_title": requirement_title,
        "parent_id": str(task.parent_id) if task.parent_id else None,
        "parent_code": parent_code,
        "parent_title": parent_title,
        "depth": depth,
        "can_add_subtask": depth < MAX_TASK_DEPTH,
        "subtask_total": subtask_total,
        "subtask_done": subtask_done,
        "subtask_hours_total": round(subtask_hours_total, 1),
        "version_id": str(task.version_id) if task.version_id else None,
        "sprint_id": str(task.sprint_id) if task.sprint_id else None,
        "milestone_id": str(task.milestone_id) if task.milestone_id else None,
        "title": task.title,
        "description": task.description,
        "task_type": task.task_type,
        "priority": task.priority,
        "status": task.status,
        "platform_tag": task.platform_tag,
        "assignee_id": str(task.assignee_id) if task.assignee_id else None,
        "reporter_id": str(task.reporter_id) if task.reporter_id else None,
        "assignee": _user_brief(task.assignee),
        "reporter": _user_brief(task.reporter),
        "estimate_hours": float(task.estimate_hours) if task.estimate_hours is not None else None,
        "actual_hours": float(task.actual_hours) if task.actual_hours is not None else None,
        "story_points": float(task.story_points) if task.story_points is not None else 0.0,
        "planned_start": task.planned_start.isoformat() if task.planned_start else None,
        "planned_end": task.planned_end.isoformat() if task.planned_end else None,
        "completed_at": task.completed_at.isoformat() if task.completed_at else None,
        "is_overdue": is_overdue,
        "tags": list(task.tags or []),
        "attachments": list(task.attachments or []),
        "watcher_ids": list(task.watcher_ids or []),
        "checklist_json": chk,
        "checklist_total": len(chk),
        "checklist_done": chk_done,
        "is_blocked": bool(task.is_blocked),
        "blocked_reason": task.blocked_reason,
        "branch_name": task.branch_name,
        "pr_url": task.pr_url,
        "commit_records": task.commit_records,
        "worklog_count": worklog_count,
        "comment_count": comment_count,
        "can_edit": bool(can_edit),
        "created_at": task.created_at.isoformat() if task.created_at else None,
        "updated_at": task.updated_at.isoformat() if task.updated_at else None,
    }


def serialize_wi_comment(c: WIComment) -> dict[str, Any]:
    return {
        "id": str(c.id),
        "project_id": str(c.project_id) if c.project_id else None,
        "entity_type": c.entity_type,
        "entity_id": str(c.entity_id),
        "parent_id": str(c.parent_id) if c.parent_id else None,
        "content": "" if c.is_deleted else c.content,
        "mentioned_user_ids": list(c.mentioned_user_ids or []),
        "author_id": str(c.author_id) if c.author_id else None,
        "author": _user_brief(c.author),
        "is_deleted": bool(c.is_deleted),
        "deleted_at": c.deleted_at.isoformat() if c.deleted_at else None,
        "deleted_by": _user_brief(c.deleted_by),
        "edited_at": c.edited_at.isoformat() if c.edited_at else None,
        "edited_by": _user_brief(c.edited_by),
        "created_at": c.created_at.isoformat() if c.created_at else None,
        "updated_at": c.updated_at.isoformat() if c.updated_at else None,
    }


def serialize_wi_history(h: WIHistory) -> dict[str, Any]:
    return {
        "id": str(h.id),
        "entity_type": h.entity_type,
        "entity_id": str(h.entity_id),
        "action_type": h.action_type,
        "field_changes": list(h.field_changes or []),
        "summary": h.summary,
        "operator_id": str(h.operator_id) if h.operator_id else None,
        "operator": _user_brief(h.operator),
        "created_at": h.created_at.isoformat() if h.created_at else None,
    }


def serialize_wi_worklog(w: WIWorklog) -> dict[str, Any]:
    return {
        "id": str(w.id),
        "task_id": str(w.task_id),
        "user_id": str(w.user_id) if w.user_id else None,
        "user": _user_brief(w.user),
        "work_date": w.work_date.isoformat() if w.work_date else None,
        "hours": float(w.hours or 0.0),
        "note": w.note,
        "created_at": w.created_at.isoformat() if w.created_at else None,
    }


def serialize_requirement_change(ch: WIRequirementChange) -> dict[str, Any]:
    return {
        "id": str(ch.id),
        "requirement_id": str(ch.requirement_id),
        "change_version": int(ch.change_version or 1),
        "change_code": f"CR-v{int(ch.change_version or 1)}",
        "change_type": ch.change_type,
        "change_type_label": REQ_CHANGE_TYPE_LABELS.get(ch.change_type, ch.change_type),
        "reason": ch.reason,
        "impact_summary": ch.impact_summary,
        "impact_hours": float(ch.impact_hours) if ch.impact_hours is not None else None,
        "impact_days": ch.impact_days,
        "before_snapshot": dict(ch.before_snapshot or {}),
        "after_snapshot": dict(ch.after_snapshot or {}),
        "status": ch.status,
        "proposer_id": str(ch.proposer_id) if ch.proposer_id else None,
        "proposer": _user_brief(ch.proposer),
        "approver_id": str(ch.approver_id) if ch.approver_id else None,
        "approver": _user_brief(ch.approver),
        "approved_at": ch.approved_at.isoformat() if ch.approved_at else None,
        "approve_note": ch.approve_note,
        "created_at": ch.created_at.isoformat() if ch.created_at else None,
    }


def serialize_wi_link(link: Any) -> dict[str, Any]:
    return {
        "id": str(link.id),
        "source_type": link.source_type,
        "source_id": link.source_id,
        "source_project_id": str(link.source_project_id) if link.source_project_id else None,
        "relation_type": link.relation_type,
        "target_type": link.target_type,
        "target_id": link.target_id,
        "target_project_id": str(link.target_project_id) if link.target_project_id else None,
        "target_meta": dict(link.target_meta or {}),
        "created_at": link.created_at.isoformat() if link.created_at else None,
    }


# ==============================================================================
# 共享服务助手：历史留痕、3 级评论、@提及解析、干系人通知
# ==============================================================================


async def record_wi_history(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID | None,
    entity_type: str,
    entity_id: uuid.UUID,
    operator_id: uuid.UUID | None,
    action_type: str,
    summary: str,
    field_changes: list[dict[str, Any]] | None = None,
) -> WIHistory:
    h = WIHistory(
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type=entity_type,
        entity_id=entity_id,
        operator_id=operator_id,
        action_type=action_type,
        field_changes=list(field_changes or []),
        summary=summary,
    )
    db.add(h)
    return h


def build_requirement_snapshot(req: WIRequirement) -> dict[str, Any]:
    return {
        "title": req.title,
        "description": req.description or "",
        "priority": req.priority,
        "estimate_hours": float(req.story_points) if req.story_points is not None else 0.0,
        "planned_start": req.planned_start.isoformat() if req.planned_start else None,
        "planned_end": req.planned_end.isoformat() if req.planned_end else None,
        "platform_tags": list(req.platform_tags or []),
        "acceptance_criteria": list(req.acceptance_criteria or []),
    }


def _strip_html(raw: str) -> str:
    txt = re.sub(r"<[^>]+>", " ", raw or "")
    return re.sub(r"\s+", " ", txt).strip()


async def _extract_mentioned_user_ids(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    content: str,
    explicit_ids: Iterable[uuid.UUID] | None = None,
) -> list[uuid.UUID]:
    out: set[uuid.UUID] = set(explicit_ids or [])
    plain = _strip_html(content)
    # 兼容 MentionEditor 嵌入的 data-user-id="..." / data-id="..." 与纯文本 @姓名 / @username
    for raw_uid in re.findall(r'data-(?:user-)?id=["\']([0-9a-fA-F-]{36})["\']', content or ""):
        try:
            out.add(uuid.UUID(raw_uid))
        except ValueError:
            pass
    tokens = set(re.findall(r"@([\w\u4e00-\u9fa5.-]{1,32})", plain))
    if tokens:
        users = (
            await db.execute(select(User).where(User.tenant_id == tenant_id, User.is_active.is_(True)))
        ).scalars().all()
        for u in users:
            if (u.username and u.username in tokens) or (u.full_name and u.full_name in tokens):
                out.add(u.id)
    if not out:
        return []
    valid = (
        await db.execute(select(User.id).where(User.tenant_id == tenant_id, User.id.in_(out)))
    ).scalars().all()
    return list(valid)


async def normalize_wi_comment_parent(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    entity_type: str,
    entity_id: uuid.UUID,
    parent_id: uuid.UUID | None,
) -> tuple[uuid.UUID | None, uuid.UUID | None]:
    """限制评论树最多 3 级（L1 -> L2 -> L3）：若回复 L3，自动挂到其 L2 父评论下；返回 (normalized_parent_id, replied_author_id)"""
    if not parent_id:
        return None, None
    parent = (
        await db.execute(
            select(WIComment).where(
                WIComment.id == parent_id,
                WIComment.tenant_id == tenant_id,
                WIComment.entity_type == entity_type,
                WIComment.entity_id == entity_id,
            )
        )
    ).scalars().first()
    if not parent:
        return None, None
    replied_author_id = parent.author_id
    # 检查层级深度
    if parent.parent_id:
        grand = (
            await db.execute(
                select(WIComment).where(
                    WIComment.id == parent.parent_id,
                    WIComment.tenant_id == tenant_id,
                )
            )
        ).scalars().first()
        if grand and grand.parent_id:
            # parent 已是 L3，归并挂到 L2 (parent.parent_id) 下
            return parent.parent_id, replied_author_id
    return parent.id, replied_author_id


async def notify_wi_stakeholders(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    actor: User,
    recipients: Iterable[uuid.UUID | None],
    entity_type: str,
    entity_id: uuid.UUID,
    entity_code: str,
    entity_title: str,
    event_type: str,
    title: str,
    summary: str,
    extra_fields: list[tuple[str, str]] | None = None,
) -> None:
    if not module_registry.is_enabled("notification_center"):
        return
    rec_set = {uid for uid in recipients if uid and uid != actor.id}
    if not rec_set:
        return
    valid_ids = list(
        (await db.execute(select(User.id).where(User.tenant_id == tenant_id, User.id.in_(rec_set)))).scalars().all()
    )
    if not valid_ids:
        return
    from app.modules.notification_center.facade import notification_center
    from app.modules.notification_center.types import NotificationField, NotificationMessage

    label = "需求" if entity_type == "requirement" else "任务"
    action_url = f"/requirements/{entity_id}" if entity_type == "requirement" else f"/tasks/{entity_id}"
    fields = [NotificationField(label=label, value=f"{entity_code} {entity_title[:60]}")]
    for k, v in (extra_fields or []):
        fields.append(NotificationField(label=k, value=v[:120]))

    await notification_center.send(
        db,
        NotificationMessage(
            tenant_id=tenant_id,
            source="work_items",
            event_type=event_type,
            title=title[:120],
            summary=summary[:260],
            recipients=valid_ids,
            actor_id=actor.id,
            channels=("in_app", "feishu_dm"),
            fields=fields,
            link_type=entity_type,
            link_id=str(entity_id),
            action_url=action_url,
        ),
    )


async def create_wi_comment_with_notify(
    db: AsyncSession,
    *,
    actor: User,
    project_id: uuid.UUID | None,
    entity_type: str,
    entity_id: uuid.UUID,
    entity_code: str,
    entity_title: str,
    body: WICommentCreate,
) -> WIComment:
    """在 wi_comments 中落库 3 级线程评论并防重复推送回复 + @提及 通知"""
    norm_parent_id, replied_author_id = await normalize_wi_comment_parent(
        db,
        tenant_id=actor.tenant_id,
        entity_type=entity_type,
        entity_id=entity_id,
        parent_id=body.parent_id,
    )
    mentioned_uids = await _extract_mentioned_user_ids(db, actor.tenant_id, body.content, body.mentioned_user_ids)

    comment = WIComment(
        tenant_id=actor.tenant_id,
        project_id=project_id,
        entity_type=entity_type,
        entity_id=entity_id,
        parent_id=norm_parent_id,
        author_id=actor.id,
        content=body.content.strip(),
        mentioned_user_ids=[str(uid) for uid in mentioned_uids],
    )
    db.add(comment)
    await db.flush()

    plain_preview = _strip_html(body.content)[:220]
    label = "需求" if entity_type == "requirement" else "任务"
    actor_name = actor.full_name or actor.username

    notified: set[uuid.UUID] = set()
    if replied_author_id and replied_author_id != actor.id:
        notified.add(replied_author_id)
        await notify_wi_stakeholders(
            db,
            tenant_id=actor.tenant_id,
            actor=actor,
            recipients=[replied_author_id],
            entity_type=entity_type,
            entity_id=entity_id,
            entity_code=entity_code,
            entity_title=entity_title,
            event_type=f"work_item.{entity_type}_replied",
            title=f"{actor_name} 回复了你在{label} {entity_code} 中的评论",
            summary=plain_preview,
        )

    mention_targets = [uid for uid in mentioned_uids if uid != actor.id and uid not in notified]
    if mention_targets:
        await notify_wi_stakeholders(
            db,
            tenant_id=actor.tenant_id,
            actor=actor,
            recipients=mention_targets,
            entity_type=entity_type,
            entity_id=entity_id,
            entity_code=entity_code,
            entity_title=entity_title,
            event_type=f"work_item.{entity_type}_mentioned",
            title=f"{actor_name} 在{label} {entity_code} 中 @了你",
            summary=plain_preview,
        )
    return comment


async def update_wi_comment_audited(
    db: AsyncSession,
    *,
    actor: User,
    comment: WIComment,
    content: str,
) -> WIComment:
    mentioned_uids = await _extract_mentioned_user_ids(db, actor.tenant_id, content)
    comment.content = content.strip()
    comment.mentioned_user_ids = [str(uid) for uid in mentioned_uids]
    comment.edited_at = utc_now()
    comment.edited_by_id = actor.id
    await db.flush()
    return comment


async def soft_delete_wi_comment_audited(
    db: AsyncSession,
    *,
    actor: User,
    comment: WIComment,
) -> WIComment:
    comment.is_deleted = True
    comment.deleted_at = utc_now()
    comment.deleted_by_id = actor.id
    await db.flush()
    return comment


__all__ = [
    "MAX_TASK_DEPTH",
    "REQ_STATUSES",
    "REQ_TYPES",
    "REQ_SOURCES",
    "REQ_BUSINESS_VALUES",
    "REQ_REVIEW_STATUSES",
    "REQ_CHANGE_TYPES",
    "REQ_CHANGE_STATUSES",
    "TASK_STATUSES",
    "REQ_STATUS_LABELS",
    "REQ_TYPE_LABELS",
    "REQ_SOURCE_LABELS",
    "REQ_VALUE_LABELS",
    "REQ_REVIEW_LABELS",
    "REQ_CHANGE_TYPE_LABELS",
    "TASK_STATUS_LABELS",
    "TASK_TYPE_LABELS",
    "RequirementCreate",
    "RequirementUpdate",
    "RequirementBatchUpdate",
    "RequirementReviewRequest",
    "RequirementChangeCreate",
    "RequirementChangeDecideRequest",
    "SplitTaskItem",
    "SplitTasksRequest",
    "TaskCreate",
    "TaskUpdate",
    "TaskBatchUpdate",
    "WorklogCreate",
    "WICommentCreate",
    "WICommentUpdate",
    "WILinkCreate",
    "serialize_requirement",
    "serialize_task",
    "serialize_wi_comment",
    "serialize_wi_history",
    "serialize_wi_worklog",
    "serialize_requirement_change",
    "serialize_wi_link",
    "record_wi_history",
    "build_requirement_snapshot",
    "notify_wi_stakeholders",
    "create_wi_comment_with_notify",
    "update_wi_comment_audited",
    "soft_delete_wi_comment_audited",
]
