"""
研发 / 测试执行任务 API（/api/v1/tasks）

特性（v2.4 冻结定稿）：
- 自动生成 TASK-001 编号；
- 支持表格内联快建、多选批量排期/分配、看板拖拽改态（done 自动记录 completed_at，重开清空）；
- 评论独立存储在 wi_comments（严禁越界使用 project_comments）。
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_active_user
from app.core.database import get_async_session
from app.models.base import utc_now
from app.models.user import User
from app.modules.projects.facade import (
    apply_project_scope_filter,
    assert_project_access,
    assert_project_collaborate_by_id,
    assert_project_comment_by_id,
    get_visible_project_ids,
    notify_project_metrics_dirty,
)
from app.modules.work_items.shared.req_task_models import (
    TASK_DONE_STATUSES,
    TASK_STATUSES,
    WIComment,
    WIRequirement,
    WITask,
    next_wi_seq,
)
from app.modules.work_items.shared.req_task_schemas import (
    TaskBatchUpdate,
    TaskCreate,
    TaskUpdate,
    WICommentCreate,
    create_wi_comment_with_notify,
    serialize_task,
    serialize_wi_comment,
)

router = APIRouter()


async def _load_task(db: AsyncSession, tenant_id: uuid.UUID, task_id: uuid.UUID) -> WITask:
    row = (
        await db.execute(
            select(WITask)
            .where(
                WITask.id == task_id,
                WITask.tenant_id == tenant_id,
                WITask.is_deleted.is_(False),
            )
            .options(selectinload(WITask.assignee), selectinload(WITask.reporter))
        )
    ).scalars().first()
    if not row:
        raise HTTPException(status_code=404, detail="任务不存在")
    return row


@router.get("")
async def list_tasks(
    project_id: uuid.UUID | None = Query(None),
    requirement_id: uuid.UUID | None = Query(None),
    version_id: uuid.UUID | None = Query(None),
    sprint_id: uuid.UUID | None = Query(None),
    milestone_id: uuid.UUID | None = Query(None),
    unassigned_sprint: bool = Query(False, description="仅看未排入迭代的任务（Backlog）"),
    status_filter: str | None = Query(None, alias="status"),
    priority: str | None = Query(None),
    assignee_id: uuid.UUID | None = Query(None),
    platform_tag: str | None = Query(None),
    task_type: str | None = Query(None),
    keyword: str | None = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(150, ge=1, le=500),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    stmt = select(WITask).where(
        WITask.tenant_id == current_user.tenant_id,
        WITask.is_deleted.is_(False),
    )
    visible_pids = await get_visible_project_ids(db, current_user, module="work_items", action="read")
    stmt = apply_project_scope_filter(
        stmt,
        WITask.project_id,
        visible_pids,
        collaborator_clause=or_(
            WITask.assignee_id == current_user.id,
            WITask.reporter_id == current_user.id,
            WITask.created_by_id == current_user.id,
        ),
    )

    if project_id:
        stmt = stmt.where(WITask.project_id == project_id)
    if requirement_id:
        stmt = stmt.where(WITask.requirement_id == requirement_id)
    if version_id:
        stmt = stmt.where(WITask.version_id == version_id)
    if sprint_id:
        stmt = stmt.where(WITask.sprint_id == sprint_id)
    elif unassigned_sprint:
        stmt = stmt.where(WITask.sprint_id.is_(None))
    if milestone_id:
        stmt = stmt.where(WITask.milestone_id == milestone_id)
    if status_filter:
        statuses = [s.strip() for s in status_filter.split(",") if s.strip()]
        if statuses:
            stmt = stmt.where(WITask.status.in_(statuses))
    if priority:
        stmt = stmt.where(WITask.priority == priority)
    if assignee_id:
        stmt = stmt.where(WITask.assignee_id == assignee_id)
    if platform_tag:
        stmt = stmt.where(WITask.platform_tag == platform_tag)
    if task_type:
        stmt = stmt.where(WITask.task_type == task_type)
    if keyword and keyword.strip():
        kw = keyword.strip()
        conds = [WITask.title.ilike(f"%{kw}%")]
        if kw.upper().startswith("TASK-"):
            try:
                seq_num = int(kw.upper().replace("TASK-", "").strip())
                conds.append(WITask.seq == seq_num)
            except ValueError:
                pass
        stmt = stmt.where(or_(*conds))

    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = list(
        (
            await db.execute(
                stmt.options(selectinload(WITask.assignee), selectinload(WITask.reporter))
                .order_by(WITask.created_at.desc(), WITask.seq.desc())
                .offset(skip)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )

    req_ids = {t.requirement_id for t in rows if t.requirement_id}
    req_map: dict[uuid.UUID, tuple[str, str]] = {}
    if req_ids:
        r_rows = (
            await db.execute(
                select(WIRequirement.id, WIRequirement.seq, WIRequirement.title).where(
                    WIRequirement.id.in_(req_ids),
                    WIRequirement.tenant_id == current_user.tenant_id,
                    WIRequirement.is_deleted.is_(False),
                )
            )
        ).all()
        req_map = {rid: (f"REQ-{int(seq or 0):03d}", title) for rid, seq, title in r_rows}

    task_ids = [t.id for t in rows]
    comment_counts: dict[uuid.UUID, int] = {}
    if task_ids:
        cm_rows = (
            await db.execute(
                select(WIComment.entity_id, func.count(WIComment.id))
                .where(
                    WIComment.tenant_id == current_user.tenant_id,
                    WIComment.entity_type == "task",
                    WIComment.entity_id.in_(task_ids),
                    WIComment.is_deleted.is_(False),
                )
                .group_by(WIComment.entity_id)
            )
        ).all()
        comment_counts = {eid: int(cnt or 0) for eid, cnt in cm_rows}

    items = []
    for t in rows:
        rc, rt = req_map.get(t.requirement_id, (None, None)) if t.requirement_id else (None, None)
        items.append(
            serialize_task(
                t,
                requirement_code=rc,
                requirement_title=rt,
                comment_count=comment_counts.get(t.id, 0),
            )
        )
    return {"items": items, "total": total}


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_task(
    body: TaskCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    await assert_project_collaborate_by_id(db, current_user, body.project_id)
    if body.status not in TASK_STATUSES:
        raise HTTPException(status_code=400, detail=f"非法任务状态: {body.status}")

    if body.assignee_id:
        valid_u = (
            await db.execute(
                select(User.id).where(User.id == body.assignee_id, User.tenant_id == current_user.tenant_id)
            )
        ).scalar_one_or_none()
        if not valid_u:
            raise HTTPException(status_code=404, detail="指定的责任人不存在")

    version_id = body.version_id
    sprint_id = body.sprint_id
    milestone_id = body.milestone_id
    req_code = None
    req_title = None
    if body.requirement_id:
        parent_req = (
            await db.execute(
                select(WIRequirement).where(
                    WIRequirement.id == body.requirement_id,
                    WIRequirement.tenant_id == current_user.tenant_id,
                    WIRequirement.project_id == body.project_id,
                    WIRequirement.is_deleted.is_(False),
                )
            )
        ).scalars().first()
        if not parent_req:
            raise HTTPException(status_code=404, detail="关联需求不存在或不属于当前项目")
        req_code = parent_req.req_code
        req_title = parent_req.title
        version_id = version_id or parent_req.version_id
        sprint_id = sprint_id or parent_req.sprint_id
        milestone_id = milestone_id or parent_req.milestone_id

    seq = await next_wi_seq(db, "seq_wi_tasks_seq")
    task = WITask(
        tenant_id=current_user.tenant_id,
        seq=seq,
        project_id=body.project_id,
        requirement_id=body.requirement_id,
        version_id=version_id,
        sprint_id=sprint_id,
        milestone_id=milestone_id,
        title=body.title.strip(),
        description=body.description,
        task_type=body.task_type,
        priority=body.priority,
        status=body.status,
        platform_tag=body.platform_tag,
        assignee_id=body.assignee_id,
        reporter_id=current_user.id,
        estimate_hours=body.estimate_hours,
        actual_hours=body.actual_hours,
        story_points=body.story_points,
        planned_start=body.planned_start,
        planned_end=body.planned_end,
        completed_at=utc_now() if body.status in TASK_DONE_STATUSES else None,
        created_by_id=current_user.id,
        updated_by_id=current_user.id,
    )
    db.add(task)
    await db.commit()
    loaded = await _load_task(db, current_user.tenant_id, task.id)
    notify_project_metrics_dirty(current_user.tenant_id, task.project_id, "task_created")
    return serialize_task(loaded, requirement_code=req_code, requirement_title=req_title)


@router.post("/batch-update")
async def batch_update_tasks(
    body: TaskBatchUpdate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    rows = list(
        (
            await db.execute(
                select(WITask).where(
                    WITask.tenant_id == current_user.tenant_id,
                    WITask.is_deleted.is_(False),
                    WITask.id.in_(body.ids),
                )
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        return {"updated": 0}
    fields_set = body.model_fields_set
    if "status" in fields_set and body.status and body.status not in TASK_STATUSES:
        raise HTTPException(status_code=400, detail=f"非法任务状态: {body.status}")

    checked_pids: set[uuid.UUID] = set()
    for t in rows:
        if t.project_id not in checked_pids:
            await assert_project_collaborate_by_id(db, current_user, t.project_id)
            checked_pids.add(t.project_id)
        if "version_id" in fields_set:
            t.version_id = body.version_id
        if "sprint_id" in fields_set:
            t.sprint_id = body.sprint_id
        if "milestone_id" in fields_set:
            t.milestone_id = body.milestone_id
        if "status" in fields_set and body.status:
            t.status = body.status
            if body.status in TASK_DONE_STATUSES:
                t.completed_at = t.completed_at or utc_now()
            else:
                t.completed_at = None
        if "priority" in fields_set and body.priority:
            t.priority = body.priority
        if "assignee_id" in fields_set:
            t.assignee_id = body.assignee_id
        t.updated_by_id = current_user.id

    await db.commit()
    for pid in checked_pids:
        notify_project_metrics_dirty(current_user.tenant_id, pid, "task_batch_updated")
    return {"updated": len(rows)}


@router.get("/{task_id}")
async def get_task(
    task_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    task = await _load_task(db, current_user.tenant_id, task_id)
    is_collab = current_user.id in (task.assignee_id, task.reporter_id, task.created_by_id)
    if not is_collab:
        try:
            await assert_project_access(db, current_user, task.project_id, module="work_items", action="read")
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc))

    req_code = None
    req_title = None
    if task.requirement_id:
        pr = (
            await db.execute(
                select(WIRequirement.seq, WIRequirement.title).where(
                    WIRequirement.id == task.requirement_id,
                    WIRequirement.tenant_id == current_user.tenant_id,
                    WIRequirement.is_deleted.is_(False),
                )
            )
        ).first()
        if pr:
            req_code = f"REQ-{int(pr.seq or 0):03d}"
            req_title = pr.title
    c_cnt = int(
        (
            await db.scalar(
                select(func.count(WIComment.id)).where(
                    WIComment.tenant_id == current_user.tenant_id,
                    WIComment.entity_type == "task",
                    WIComment.entity_id == task.id,
                    WIComment.is_deleted.is_(False),
                )
            )
        )
        or 0
    )
    return serialize_task(task, requirement_code=req_code, requirement_title=req_title, comment_count=c_cnt)


@router.put("/{task_id}")
async def update_task(
    task_id: uuid.UUID,
    body: TaskUpdate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    task = await _load_task(db, current_user.tenant_id, task_id)
    await assert_project_collaborate_by_id(db, current_user, task.project_id)

    data = body.model_dump(exclude_unset=True)
    if "status" in data and data["status"] not in TASK_STATUSES:
        raise HTTPException(status_code=400, detail=f"非法任务状态: {data['status']}")
    if "requirement_id" in data and data["requirement_id"] is not None:
        valid_req = (
            await db.execute(
                select(WIRequirement.id).where(
                    WIRequirement.id == data["requirement_id"],
                    WIRequirement.tenant_id == current_user.tenant_id,
                    WIRequirement.project_id == task.project_id,
                    WIRequirement.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if not valid_req:
            raise HTTPException(status_code=404, detail="关联需求不存在或不属于当前项目")
    if "assignee_id" in data and data["assignee_id"] is not None:
        valid_u = (
            await db.execute(
                select(User.id).where(User.id == data["assignee_id"], User.tenant_id == current_user.tenant_id)
            )
        ).scalar_one_or_none()
        if not valid_u:
            raise HTTPException(status_code=404, detail="指定的责任人不存在")

    for k, v in data.items():
        if k == "title" and v is not None:
            setattr(task, k, v.strip())
        else:
            setattr(task, k, v)
    if "status" in data:
        if data["status"] in TASK_DONE_STATUSES:
            task.completed_at = task.completed_at or utc_now()
        else:
            task.completed_at = None
    task.updated_by_id = current_user.id
    await db.commit()
    loaded = await _load_task(db, current_user.tenant_id, task.id)
    notify_project_metrics_dirty(current_user.tenant_id, task.project_id, "task_updated")
    return serialize_task(loaded)


@router.delete("/{task_id}")
async def delete_task(
    task_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    task = await _load_task(db, current_user.tenant_id, task_id)
    await assert_project_collaborate_by_id(db, current_user, task.project_id)
    task.is_deleted = True
    task.deleted_at = utc_now()
    task.updated_by_id = current_user.id
    await db.commit()
    notify_project_metrics_dirty(current_user.tenant_id, task.project_id, "task_deleted")
    return {"status": "deleted", "id": str(task.id)}


@router.get("/{task_id}/comments")
async def list_task_comments(
    task_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> list[dict[str, Any]]:
    task = await _load_task(db, current_user.tenant_id, task_id)
    try:
        await assert_project_access(db, current_user, task.project_id, module="work_items", action="read")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))

    rows = list(
        (
            await db.execute(
                select(WIComment)
                .where(
                    WIComment.tenant_id == current_user.tenant_id,
                    WIComment.entity_type == "task",
                    WIComment.entity_id == task.id,
                    WIComment.is_deleted.is_(False),
                )
                .options(selectinload(WIComment.author))
                .order_by(WIComment.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    return [serialize_wi_comment(c) for c in rows]


@router.post("/{task_id}/comments", status_code=status.HTTP_201_CREATED)
async def create_task_comment(
    task_id: uuid.UUID,
    body: WICommentCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    task = await _load_task(db, current_user.tenant_id, task_id)
    await assert_project_comment_by_id(db, current_user, task.project_id)

    comment = await create_wi_comment_with_notify(
        db,
        actor=current_user,
        project_id=task.project_id,
        entity_type="task",
        entity_id=task.id,
        entity_code=task.task_code,
        entity_title=task.title,
        body=body,
    )
    await db.commit()
    reloaded = (
        await db.execute(
            select(WIComment).where(WIComment.id == comment.id).options(selectinload(WIComment.author))
        )
    ).scalars().first()
    return serialize_wi_comment(reloaded or comment)
