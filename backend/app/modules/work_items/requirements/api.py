"""
轻量业务需求 API（/api/v1/requirements）

特性（v2.4 冻结定稿）：
- 自动生成 REQ-001 编号；
- 所属项目若已锁定基线（baseline_locked_at != None），自动打标 is_scope_change=True；
- 列表聚合子任务进度（task_total / task_done / tasks_preview）与关联缺陷数；
- 支持一键多端拆分研发任务（POST /{id}/split-tasks）与多选批量编排（POST /batch-update）；
- 评论独立存储在 wi_comments（严禁越界使用 project_comments）。
"""

from __future__ import annotations

import uuid
from datetime import date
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
    is_project_baseline_locked,
    notify_project_metrics_dirty,
)
from app.modules.work_items.defects.models import Defect, DefectState
from app.modules.work_items.shared.req_task_models import (
    REQ_DONE_STATUSES,
    REQ_STATUSES,
    TASK_DONE_STATUSES,
    WIComment,
    WIRequirement,
    WITask,
    next_wi_seq,
)
from app.modules.work_items.shared.req_task_schemas import (
    RequirementBatchUpdate,
    RequirementCreate,
    RequirementUpdate,
    SplitTasksRequest,
    WICommentCreate,
    create_wi_comment_with_notify,
    serialize_requirement,
    serialize_task,
    serialize_wi_comment,
)

router = APIRouter()

CLOSED_DEFECT_FALLBACK = {"已关闭", "关闭", "closed", "已拒绝", "rejected", "已取消", "cancelled"}

PLATFORM_LABEL_MAP = {
    "web": "Web 前端",
    "android": "Android 端",
    "ios": "iOS 端",
    "backend": "后端服务",
    "api": "接口联调",
    "qa": "测试验证",
}


async def _load_req(db: AsyncSession, tenant_id: uuid.UUID, req_id: uuid.UUID) -> WIRequirement:
    row = (
        await db.execute(
            select(WIRequirement)
            .where(
                WIRequirement.id == req_id,
                WIRequirement.tenant_id == tenant_id,
                WIRequirement.is_deleted.is_(False),
            )
            .options(
                selectinload(WIRequirement.owner),
                selectinload(WIRequirement.dev_owner),
                selectinload(WIRequirement.qa_owner),
            )
        )
    ).scalars().first()
    if not row:
        raise HTTPException(status_code=404, detail="需求不存在")
    return row


@router.get("")
async def list_requirements(
    project_id: uuid.UUID | None = Query(None),
    unassigned_project: bool = Query(False, description="仅看未归属项目的全局需求池"),
    version_id: uuid.UUID | None = Query(None),
    sprint_id: uuid.UUID | None = Query(None),
    milestone_id: uuid.UUID | None = Query(None),
    unassigned_sprint: bool = Query(False, description="仅看未排期需求（Backlog）"),
    status_filter: str | None = Query(None, alias="status"),
    priority: str | None = Query(None),
    owner_id: uuid.UUID | None = Query(None),
    req_type: str | None = Query(None),
    scope_change_only: bool = Query(False),
    keyword: str | None = Query(None),
    include_tasks: bool = Query(True, description="是否附带子任务树形预览"),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    stmt = select(WIRequirement).where(
        WIRequirement.tenant_id == current_user.tenant_id,
        WIRequirement.is_deleted.is_(False),
    )
    visible_pids = await get_visible_project_ids(db, current_user, module="work_items", action="read")
    stmt = apply_project_scope_filter(
        stmt,
        WIRequirement.project_id,
        visible_pids,
        collaborator_clause=or_(
            WIRequirement.owner_id == current_user.id,
            WIRequirement.dev_owner_id == current_user.id,
            WIRequirement.qa_owner_id == current_user.id,
            WIRequirement.created_by_id == current_user.id,
        ),
    )

    if project_id:
        stmt = stmt.where(WIRequirement.project_id == project_id)
    elif unassigned_project:
        stmt = stmt.where(WIRequirement.project_id.is_(None))
    if version_id:
        stmt = stmt.where(WIRequirement.version_id == version_id)
    if sprint_id:
        stmt = stmt.where(WIRequirement.sprint_id == sprint_id)
    elif unassigned_sprint:
        stmt = stmt.where(WIRequirement.sprint_id.is_(None))
    if milestone_id:
        stmt = stmt.where(WIRequirement.milestone_id == milestone_id)
    if status_filter:
        statuses = [s.strip() for s in status_filter.split(",") if s.strip()]
        if statuses:
            stmt = stmt.where(WIRequirement.status.in_(statuses))
    if priority:
        stmt = stmt.where(WIRequirement.priority == priority)
    if owner_id:
        stmt = stmt.where(
            or_(
                WIRequirement.owner_id == owner_id,
                WIRequirement.dev_owner_id == owner_id,
                WIRequirement.qa_owner_id == owner_id,
            )
        )
    if req_type:
        stmt = stmt.where(WIRequirement.req_type == req_type)
    if scope_change_only:
        stmt = stmt.where(WIRequirement.is_scope_change.is_(True))
    if keyword and keyword.strip():
        kw = keyword.strip()
        conds = [WIRequirement.title.ilike(f"%{kw}%")]
        if kw.upper().startswith("REQ-"):
            try:
                seq_num = int(kw.upper().replace("REQ-", "").strip())
                conds.append(WIRequirement.seq == seq_num)
            except ValueError:
                pass
        stmt = stmt.where(or_(*conds))

    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = list(
        (
            await db.execute(
                stmt.options(
                    selectinload(WIRequirement.owner),
                    selectinload(WIRequirement.dev_owner),
                    selectinload(WIRequirement.qa_owner),
                )
                .order_by(WIRequirement.created_at.desc(), WIRequirement.seq.desc())
                .offset(skip)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )

    req_ids = [r.id for r in rows]
    tasks_by_req: dict[uuid.UUID, list[WITask]] = {}
    defect_counts: dict[uuid.UUID, tuple[int, int]] = {}
    comment_counts: dict[uuid.UUID, int] = {}

    if req_ids:
        child_tasks = list(
            (
                await db.execute(
                    select(WITask)
                    .where(
                        WITask.tenant_id == current_user.tenant_id,
                        WITask.is_deleted.is_(False),
                        WITask.requirement_id.in_(req_ids),
                    )
                    .options(selectinload(WITask.assignee), selectinload(WITask.reporter))
                    .order_by(WITask.seq.asc())
                )
            )
            .scalars()
            .all()
        )
        for t in child_tasks:
            if t.requirement_id:
                tasks_by_req.setdefault(t.requirement_id, []).append(t)

        closed_states = set(
            (
                await db.execute(
                    select(DefectState.name).where(
                        DefectState.tenant_id == current_user.tenant_id,
                        DefectState.is_closed.is_(True),
                    )
                )
            )
            .scalars()
            .all()
        )
        def_rows = (
            await db.execute(
                select(Defect.requirement_id, Defect.status, func.count(Defect.id))
                .where(
                    Defect.tenant_id == current_user.tenant_id,
                    Defect.requirement_id.in_(req_ids),
                )
                .group_by(Defect.requirement_id, Defect.status)
            )
        ).all()
        for rid, st, cnt in def_rows:
            if not rid:
                continue
            tot, opn = defect_counts.get(rid, (0, 0))
            n = int(cnt or 0)
            tot += n
            st_c = (st or "").strip()
            if st_c not in closed_states and st_c.lower() not in CLOSED_DEFECT_FALLBACK:
                opn += n
            defect_counts[rid] = (tot, opn)

        cm_rows = (
            await db.execute(
                select(WIComment.entity_id, func.count(WIComment.id))
                .where(
                    WIComment.tenant_id == current_user.tenant_id,
                    WIComment.entity_type == "requirement",
                    WIComment.entity_id.in_(req_ids),
                    WIComment.is_deleted.is_(False),
                )
                .group_by(WIComment.entity_id)
            )
        ).all()
        comment_counts = {eid: int(cnt or 0) for eid, cnt in cm_rows}

    items = []
    for r in rows:
        tlist = tasks_by_req.get(r.id, [])
        active_t = [t for t in tlist if t.status != "cancelled"]
        dev_t = [t for t in active_t if (t.task_type or "dev") != "test"]
        qa_t = [t for t in active_t if (t.task_type or "dev") == "test"]
        t_done = sum(1 for t in active_t if t.status in TASK_DONE_STATUSES)
        t_hrs_sum = sum(float(t.estimate_hours or 0.0) for t in active_t)
        d_tot, d_open = defect_counts.get(r.id, (0, 0))
        preview = [
            serialize_task(t, requirement_code=r.req_code, requirement_title=r.title)
            for t in tlist
        ] if include_tasks else []
        items.append(
            serialize_requirement(
                r,
                task_total=len(active_t),
                task_done=t_done,
                dev_task_total=len(dev_t),
                dev_task_done=sum(1 for t in dev_t if t.status in TASK_DONE_STATUSES),
                qa_task_total=len(qa_t),
                qa_task_done=sum(1 for t in qa_t if t.status in TASK_DONE_STATUSES),
                tasks_hours_total=t_hrs_sum,
                defect_total=d_tot,
                open_defect_count=d_open,
                tasks_preview=preview,
                comment_count=comment_counts.get(r.id, 0),
            )
        )
    return {"items": items, "total": total}


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_requirement(
    body: RequirementCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    await assert_project_collaborate_by_id(db, current_user, body.project_id)
    if body.status not in REQ_STATUSES:
        raise HTTPException(status_code=400, detail=f"非法需求状态: {body.status}")

    seq = await next_wi_seq(db, "seq_wi_requirements_seq")
    baseline_locked = (
        await is_project_baseline_locked(
            db, tenant_id=current_user.tenant_id, project_id=body.project_id
        )
        if body.project_id
        else False
    )
    req = WIRequirement(
        tenant_id=current_user.tenant_id,
        seq=seq,
        project_id=body.project_id,
        version_id=body.version_id,
        sprint_id=body.sprint_id,
        milestone_id=body.milestone_id,
        parent_id=body.parent_id,
        requirement_doc_id=body.requirement_doc_id,
        title=body.title.strip(),
        description=body.description,
        req_type=body.req_type,
        priority=body.priority,
        status=body.status,
        owner_id=body.owner_id or current_user.id,
        dev_owner_id=body.dev_owner_id,
        qa_owner_id=body.qa_owner_id,
        story_points=body.estimate_hours if body.estimate_hours is not None else body.story_points,
        planned_start=body.planned_start,
        planned_end=body.planned_end,
        platform_tags=list(body.platform_tags or []),
        acceptance_criteria=list(body.acceptance_criteria or []),
        is_scope_change=baseline_locked,
        created_by_id=current_user.id,
        updated_by_id=current_user.id,
    )
    db.add(req)
    await db.commit()
    loaded = await _load_req(db, current_user.tenant_id, req.id)
    notify_project_metrics_dirty(current_user.tenant_id, req.project_id, "requirement_created")
    return serialize_requirement(loaded)


@router.post("/batch-update")
async def batch_update_requirements(
    body: RequirementBatchUpdate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    rows = list(
        (
            await db.execute(
                select(WIRequirement).where(
                    WIRequirement.tenant_id == current_user.tenant_id,
                    WIRequirement.is_deleted.is_(False),
                    WIRequirement.id.in_(body.ids),
                )
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        return {"updated": 0}
    fields_set = body.model_fields_set
    if "status" in fields_set and body.status and body.status not in REQ_STATUSES:
        raise HTTPException(status_code=400, detail=f"非法需求状态: {body.status}")

    checked_pids: set[uuid.UUID] = set()
    if "project_id" in fields_set and body.project_id is not None:
        await assert_project_collaborate_by_id(db, current_user, body.project_id)
        checked_pids.add(body.project_id)
    for r in rows:
        if r.project_id and r.project_id not in checked_pids:
            await assert_project_collaborate_by_id(db, current_user, r.project_id)
            checked_pids.add(r.project_id)
        if "project_id" in fields_set:
            r.project_id = body.project_id
        if "version_id" in fields_set:
            r.version_id = body.version_id
        if "sprint_id" in fields_set:
            r.sprint_id = body.sprint_id
        if "milestone_id" in fields_set:
            r.milestone_id = body.milestone_id
        if "status" in fields_set and body.status:
            r.status = body.status
            if body.status in REQ_DONE_STATUSES and not r.actual_end:
                r.actual_end = date.today()
        if "priority" in fields_set and body.priority:
            r.priority = body.priority
        if "owner_id" in fields_set:
            r.owner_id = body.owner_id
        r.updated_by_id = current_user.id

    await db.commit()
    for pid in checked_pids:
        notify_project_metrics_dirty(current_user.tenant_id, pid, "requirement_batch_updated")
    return {"updated": len(rows)}


@router.get("/{req_id}")
async def get_requirement(
    req_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    req = await _load_req(db, current_user.tenant_id, req_id)
    is_collab = current_user.id in (req.owner_id, req.dev_owner_id, req.qa_owner_id, req.created_by_id)
    if not is_collab:
        try:
            await assert_project_access(db, current_user, req.project_id, module="work_items", action="read")
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc))

    tasks = list(
        (
            await db.execute(
                select(WITask)
                .where(
                    WITask.tenant_id == current_user.tenant_id,
                    WITask.is_deleted.is_(False),
                    WITask.requirement_id == req.id,
                )
                .options(selectinload(WITask.assignee), selectinload(WITask.reporter))
                .order_by(WITask.seq.asc())
            )
        )
        .scalars()
        .all()
    )
    defects = list(
        (
            await db.execute(
                select(Defect)
                .where(
                    Defect.tenant_id == current_user.tenant_id,
                    Defect.requirement_id == req.id,
                )
                .order_by(Defect.created_at.desc())
                .limit(50)
            )
        )
        .scalars()
        .all()
    )
    c_cnt = int(
        (
            await db.scalar(
                select(func.count(WIComment.id)).where(
                    WIComment.tenant_id == current_user.tenant_id,
                    WIComment.entity_type == "requirement",
                    WIComment.entity_id == req.id,
                    WIComment.is_deleted.is_(False),
                )
            )
        )
        or 0
    )

    active_t = [t for t in tasks if t.status != "cancelled"]
    dev_t = [t for t in active_t if (t.task_type or "dev") != "test"]
    qa_t = [t for t in active_t if (t.task_type or "dev") == "test"]
    data = serialize_requirement(
        req,
        task_total=len(active_t),
        task_done=sum(1 for t in active_t if t.status in TASK_DONE_STATUSES),
        dev_task_total=len(dev_t),
        dev_task_done=sum(1 for t in dev_t if t.status in TASK_DONE_STATUSES),
        qa_task_total=len(qa_t),
        qa_task_done=sum(1 for t in qa_t if t.status in TASK_DONE_STATUSES),
        tasks_hours_total=sum(float(t.estimate_hours or 0.0) for t in active_t),
        defect_total=len(defects),
        open_defect_count=sum(
            1 for d in defects if (d.status or "").strip().lower() not in CLOSED_DEFECT_FALLBACK
        ),
        tasks_preview=[
            serialize_task(t, requirement_code=req.req_code, requirement_title=req.title) for t in tasks
        ],
        comment_count=c_cnt,
    )
    data["linked_defects"] = [
        {
            "id": str(d.id),
            "defect_num": d.defect_num or str(d.id)[:8],
            "title": d.title,
            "severity": d.severity,
            "status": d.status,
        }
        for d in defects
    ]
    return data


@router.put("/{req_id}")
async def update_requirement(
    req_id: uuid.UUID,
    body: RequirementUpdate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    req = await _load_req(db, current_user.tenant_id, req_id)
    old_project_id = req.project_id
    await assert_project_collaborate_by_id(db, current_user, old_project_id)

    data = body.model_dump(exclude_unset=True)
    if "estimate_hours" in data:
        est_val = data.pop("estimate_hours")
        if est_val is not None:
            data["story_points"] = est_val
    if "project_id" in data and data["project_id"] != old_project_id:
        await assert_project_collaborate_by_id(db, current_user, data["project_id"])
    if "status" in data and data["status"] not in REQ_STATUSES:
        raise HTTPException(status_code=400, detail=f"非法需求状态: {data['status']}")
    if "parent_id" in data and data["parent_id"] == req.id:
        raise HTTPException(status_code=400, detail="父需求不能指向自身")
    for uid_field in ("owner_id", "dev_owner_id", "qa_owner_id"):
        if uid_field in data and data[uid_field] is not None:
            valid_u = (
                await db.execute(
                    select(User.id).where(User.id == data[uid_field], User.tenant_id == current_user.tenant_id)
                )
            ).scalar_one_or_none()
            if not valid_u:
                raise HTTPException(status_code=404, detail="指定负责人不存在")

    for k, v in data.items():
        if k == "title" and v is not None:
            setattr(req, k, v.strip())
        else:
            setattr(req, k, v)
    if "status" in data:
        if data["status"] in REQ_DONE_STATUSES:
            req.actual_end = req.actual_end or date.today()
        else:
            req.actual_end = None
    req.updated_by_id = current_user.id
    await db.commit()
    loaded = await _load_req(db, current_user.tenant_id, req.id)
    if old_project_id and old_project_id != req.project_id:
        notify_project_metrics_dirty(current_user.tenant_id, old_project_id, "requirement_moved_out")
    notify_project_metrics_dirty(current_user.tenant_id, req.project_id, "requirement_updated")
    return serialize_requirement(loaded)


@router.delete("/{req_id}")
async def delete_requirement(
    req_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    req = await _load_req(db, current_user.tenant_id, req_id)
    await assert_project_collaborate_by_id(db, current_user, req.project_id)
    req.is_deleted = True
    req.deleted_at = utc_now()
    req.updated_by_id = current_user.id
    await db.commit()
    notify_project_metrics_dirty(current_user.tenant_id, req.project_id, "requirement_deleted")
    return {"status": "deleted", "id": str(req.id)}


@router.post("/{req_id}/split-tasks", status_code=status.HTTP_201_CREATED)
async def split_requirement_tasks(
    req_id: uuid.UUID,
    body: SplitTasksRequest,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """一键按多端或自定义清单将需求拆分为多个研发/测试子任务（TASK-xxx）"""
    req = await _load_req(db, current_user.tenant_id, req_id)
    await assert_project_collaborate_by_id(db, current_user, req.project_id)

    specs: list[dict[str, Any]] = []
    if body.tasks:
        for item in body.tasks:
            specs.append(item.model_dump())
    else:
        platforms = body.platforms or list(req.platform_tags or []) or ["backend", "web"]
        for p in platforms:
            p_key = p.strip().lower()
            label = PLATFORM_LABEL_MAP.get(p_key, p.strip().upper())
            specs.append(
                {
                    "title": f"[{label}] {req.title}",
                    "description": f"由需求 {req.req_code} 自动拆分（端侧：{label}）",
                    "task_type": "test" if p_key == "qa" else "dev",
                    "platform_tag": p_key,
                    "assignee_id": req.qa_owner_id if p_key == "qa" else req.dev_owner_id,
                    "estimate_hours": 8.0,
                    "story_points": 1.0,
                    "planned_start": req.planned_start,
                    "planned_end": req.planned_end,
                }
            )

    created_ids: list[uuid.UUID] = []
    for sp in specs:
        seq = await next_wi_seq(db, "seq_wi_tasks_seq")
        t = WITask(
            tenant_id=current_user.tenant_id,
            seq=seq,
            project_id=req.project_id,
            requirement_id=req.id,
            version_id=req.version_id,
            sprint_id=req.sprint_id,
            milestone_id=req.milestone_id,
            title=sp["title"].strip(),
            description=sp.get("description"),
            task_type=sp.get("task_type") or "dev",
            priority=req.priority,
            status="todo",
            platform_tag=sp.get("platform_tag"),
            assignee_id=sp.get("assignee_id"),
            reporter_id=current_user.id,
            estimate_hours=sp.get("estimate_hours"),
            story_points=sp.get("story_points") if sp.get("story_points") is not None else 1.0,
            planned_start=sp.get("planned_start") or req.planned_start,
            planned_end=sp.get("planned_end") or req.planned_end,
            created_by_id=current_user.id,
            updated_by_id=current_user.id,
        )
        db.add(t)
        await db.flush()
        created_ids.append(t.id)

    if req.status in ("draft", "reviewing", "ready") and created_ids:
        req.status = "in_progress"
    await db.commit()

    loaded_tasks = list(
        (
            await db.execute(
                select(WITask)
                .where(WITask.id.in_(created_ids))
                .options(selectinload(WITask.assignee), selectinload(WITask.reporter))
                .order_by(WITask.seq.asc())
            )
        )
        .scalars()
        .all()
    )
    notify_project_metrics_dirty(current_user.tenant_id, req.project_id, "requirement_split_tasks")
    return {
        "requirement_id": str(req.id),
        "created_count": len(loaded_tasks),
        "tasks": [
            serialize_task(t, requirement_code=req.req_code, requirement_title=req.title)
            for t in loaded_tasks
        ],
    }


@router.get("/{req_id}/comments")
async def list_requirement_comments(
    req_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> list[dict[str, Any]]:
    req = await _load_req(db, current_user.tenant_id, req_id)
    try:
        await assert_project_access(db, current_user, req.project_id, module="work_items", action="read")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))

    rows = list(
        (
            await db.execute(
                select(WIComment)
                .where(
                    WIComment.tenant_id == current_user.tenant_id,
                    WIComment.entity_type == "requirement",
                    WIComment.entity_id == req.id,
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


@router.post("/{req_id}/comments", status_code=status.HTTP_201_CREATED)
async def create_requirement_comment(
    req_id: uuid.UUID,
    body: WICommentCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    req = await _load_req(db, current_user.tenant_id, req_id)
    await assert_project_comment_by_id(db, current_user, req.project_id)

    comment = await create_wi_comment_with_notify(
        db,
        actor=current_user,
        project_id=req.project_id,
        entity_type="requirement",
        entity_id=req.id,
        entity_code=req.req_code,
        entity_title=req.title,
        body=body,
    )
    await db.commit()
    reloaded = (
        await db.execute(
            select(WIComment).where(WIComment.id == comment.id).options(selectinload(WIComment.author))
        )
    ).scalars().first()
    return serialize_wi_comment(reloaded or comment)
