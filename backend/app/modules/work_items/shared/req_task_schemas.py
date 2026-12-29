"""
工作项域「需求 (REQ) + 任务 (TASK) + 工作项评论 (WIComment)」Schemas 与共享序列化/评论助手
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.module_registry import module_registry
from app.models.user import User
from app.modules.work_items.shared.req_task_models import (
    REQ_STATUSES,
    TASK_STATUSES,
    WIComment,
    WIRequirement,
    WITask,
)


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
    acceptance_criteria: list[dict[str, Any]] | None = None
    is_scope_change: bool | None = None


class RequirementBatchUpdate(BaseModel):
    ids: list[uuid.UUID] = Field(..., min_length=1, max_length=100)
    project_id: uuid.UUID | None = None
    version_id: uuid.UUID | None = None
    sprint_id: uuid.UUID | None = None
    milestone_id: uuid.UUID | None = None
    status: str | None = None
    priority: str | None = None
    owner_id: uuid.UUID | None = None


class SplitTaskItem(BaseModel):
    title: str = Field(..., min_length=1, max_length=240)
    description: str | None = None
    task_type: str = "dev"
    platform_tag: str | None = None
    assignee_id: uuid.UUID | None = None
    estimate_hours: float | None = None
    story_points: float | None = 1.0
    planned_start: date | None = None
    planned_end: date | None = None


class SplitTasksRequest(BaseModel):
    platforms: list[str] = Field(default_factory=list)
    tasks: list[SplitTaskItem] = Field(default_factory=list)


class TaskCreate(BaseModel):
    project_id: uuid.UUID | None = None
    requirement_id: uuid.UUID | None = None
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
    story_points: float | None = 1.0
    planned_start: date | None = None
    planned_end: date | None = None


class TaskUpdate(BaseModel):
    project_id: uuid.UUID | None = None
    requirement_id: uuid.UUID | None = None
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
    estimate_hours: float | None = None
    planned_start: date | None = None
    planned_end: date | None = None


class TaskBatchUpdate(BaseModel):
    ids: list[uuid.UUID] = Field(..., min_length=1, max_length=100)
    project_id: uuid.UUID | None = None
    version_id: uuid.UUID | None = None
    sprint_id: uuid.UUID | None = None
    milestone_id: uuid.UUID | None = None
    task_type: str | None = None
    status: str | None = None
    priority: str | None = None
    assignee_id: uuid.UUID | None = None


class WICommentCreate(BaseModel):
    content: str = Field(..., min_length=1, max_length=4000)
    parent_id: uuid.UUID | None = None
    mentioned_user_ids: list[uuid.UUID] = Field(default_factory=list)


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
    tasks_preview: list[dict[str, Any]] | None = None,
    comment_count: int = 0,
) -> dict[str, Any]:
    est_h = float(req.story_points) if req.story_points is not None else 0.0
    return {
        "id": str(req.id),
        "seq": req.seq,
        "req_code": req.req_code,
        "project_id": str(req.project_id) if req.project_id else None,
        "version_id": str(req.version_id) if req.version_id else None,
        "sprint_id": str(req.sprint_id) if req.sprint_id else None,
        "milestone_id": str(req.milestone_id) if req.milestone_id else None,
        "parent_id": str(req.parent_id) if req.parent_id else None,
        "requirement_doc_id": str(req.requirement_doc_id) if req.requirement_doc_id else None,
        "title": req.title,
        "description": req.description,
        "req_type": req.req_type,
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
        "platform_tags": list(req.platform_tags or []),
        "acceptance_criteria": list(req.acceptance_criteria or []),
        "is_scope_change": bool(req.is_scope_change),
        "task_total": task_total,
        "task_done": task_done,
        "dev_task_total": dev_task_total,
        "dev_task_done": dev_task_done,
        "qa_task_total": qa_task_total,
        "qa_task_done": qa_task_done,
        "defect_total": defect_total,
        "open_defect_count": open_defect_count,
        "tasks_preview": tasks_preview if tasks_preview is not None else [],
        "comment_count": comment_count,
        "created_at": req.created_at.isoformat() if req.created_at else None,
        "updated_at": req.updated_at.isoformat() if req.updated_at else None,
    }


def serialize_task(
    task: WITask,
    *,
    requirement_code: str | None = None,
    requirement_title: str | None = None,
    comment_count: int = 0,
) -> dict[str, Any]:
    return {
        "id": str(task.id),
        "seq": task.seq,
        "task_code": task.task_code,
        "project_id": str(task.project_id) if task.project_id else None,
        "requirement_id": str(task.requirement_id) if task.requirement_id else None,
        "requirement_code": requirement_code,
        "requirement_title": requirement_title,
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
        "comment_count": comment_count,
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
        "content": c.content,
        "mentioned_user_ids": list(c.mentioned_user_ids or []),
        "author": _user_brief(c.author),
        "created_at": c.created_at.isoformat() if c.created_at else None,
    }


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
    """在 wi_comments 中落库工作项评论并推送 @提及 通知"""
    comment = WIComment(
        tenant_id=actor.tenant_id,
        project_id=project_id,
        entity_type=entity_type,
        entity_id=entity_id,
        parent_id=body.parent_id,
        author_id=actor.id,
        content=body.content.strip(),
        mentioned_user_ids=[str(uid) for uid in body.mentioned_user_ids],
    )
    db.add(comment)
    await db.flush()

    recipients = [uid for uid in body.mentioned_user_ids if uid != actor.id]
    if recipients and module_registry.is_enabled("notification_center"):
        valid_ids = list(
            (
                await db.execute(
                    select(User.id).where(User.tenant_id == actor.tenant_id, User.id.in_(recipients))
                )
            )
            .scalars()
            .all()
        )
        if valid_ids:
            from app.modules.notification_center.facade import notification_center
            from app.modules.notification_center.types import NotificationField, NotificationMessage

            label = "需求" if entity_type == "requirement" else "任务"
            action_url = (
                f"/management/projects/{project_id}?tab=work_items"
                if project_id
                else ("/requirements" if entity_type == "requirement" else "/tasks")
            )
            await notification_center.send(
                db,
                NotificationMessage(
                    tenant_id=actor.tenant_id,
                    source="work_items",
                    event_type=f"work_item.{entity_type}_mentioned",
                    title=f"{actor.full_name or actor.username} 在{label} {entity_code} 中 @了你",
                    summary=body.content.strip()[:260],
                    recipients=valid_ids,
                    actor_id=actor.id,
                    channels=("in_app", "feishu_dm"),
                    fields=[
                        NotificationField(label=label, value=f"{entity_code} {entity_title[:60]}"),
                    ],
                    link_type=entity_type,
                    link_id=str(entity_id),
                    action_url=action_url,
                ),
            )
    return comment


__all__ = [
    "REQ_STATUSES",
    "TASK_STATUSES",
    "RequirementCreate",
    "RequirementUpdate",
    "RequirementBatchUpdate",
    "SplitTaskItem",
    "SplitTasksRequest",
    "TaskCreate",
    "TaskUpdate",
    "TaskBatchUpdate",
    "WICommentCreate",
    "serialize_requirement",
    "serialize_task",
    "serialize_wi_comment",
    "create_wi_comment_with_notify",
]
