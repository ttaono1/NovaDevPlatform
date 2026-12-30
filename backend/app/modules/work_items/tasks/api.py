"""
研发 / 测试执行任务 API（/api/v1/tasks）

完整能力：
- 自动生成 TASK-001 编号，支持 UUID 或 TASK-xxx 双格式访问；
- 支持最多 3 级父子任务结构（L1 -> L2 -> L3），后端强校验防环防超深，自动汇总子任务进度与工时且避免重复计数；
- 支持阻塞标记/原因上报（自动通知报告人与需求负责人）、检查清单 Checklist、代码分支/PR/Commit 留痕、附件；
- 支持每日工时填报明细（wi_worklogs），增删日志自动重算同步 actual_hours；
- 3 级评论树（编辑/软删审计留痕）+ 通用跨实体关联（work_item_links）+ 完整审计历史（wi_histories）。
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import case, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_active_user
from app.core.database import get_async_session
from app.models.base import utc_now
from app.models.user import User
from app.models.version import Version
from app.modules.projects.facade import (
    ScheduleContainerMeta,
    apply_project_scope_filter,
    assert_project_access,
    assert_project_collaborate_by_id,
    assert_project_comment_by_id,
    get_collaborate_project_ids,
    get_schedule_container_meta,
    get_visible_project_ids,
    invalidate_project_brief_cache,
    notify_project_metrics_dirty,
)
from app.modules.work_items.shared.east8_time import east8_today
from app.modules.work_items.shared.link_service import create_link, delete_link, list_links_for_entity
from app.modules.work_items.shared.req_task_models import (
    MAX_TASK_DEPTH,
    TASK_CLOSED_STATUSES,
    TASK_DONE_STATUSES,
    TASK_STATUSES,
    WIComment,
    WIHistory,
    WIRequirement,
    WITask,
    WIWorklog,
    next_wi_seq,
)
from app.modules.work_items.shared.req_task_schemas import (
    TASK_STATUS_LABELS,
    TASK_TYPE_LABELS,
    TaskBatchUpdate,
    TaskCreate,
    TaskUpdate,
    WICommentCreate,
    WICommentUpdate,
    WILinkCreate,
    WorklogCreate,
    create_wi_comment_with_notify,
    notify_wi_stakeholders,
    record_wi_history,
    serialize_task,
    serialize_wi_comment,
    serialize_wi_history,
    serialize_wi_link,
    serialize_wi_worklog,
    soft_delete_wi_comment_audited,
    update_wi_comment_audited,
)

router = APIRouter()


async def _load_task(db: AsyncSession, tenant_id: uuid.UUID, task_id_or_code: str | uuid.UUID) -> WITask:
    raw = str(task_id_or_code).strip()
    conds = [WITask.tenant_id == tenant_id, WITask.is_deleted.is_(False)]
    matched_uuid: uuid.UUID | None = None
    try:
        matched_uuid = uuid.UUID(raw)
    except ValueError:
        matched_uuid = None

    if matched_uuid is not None:
        conds.append(WITask.id == matched_uuid)
    elif raw.upper().startswith("TASK-"):
        try:
            seq_val = int(raw.upper().replace("TASK-", "").strip())
            conds.append(WITask.seq == seq_val)
        except ValueError:
            raise HTTPException(status_code=404, detail="任务不存在")
    else:
        raise HTTPException(status_code=404, detail="任务不存在")

    row = (
        await db.execute(
            select(WITask)
            .where(*conds)
            .options(selectinload(WITask.assignee), selectinload(WITask.reporter))
        )
    ).scalars().first()
    if not row:
        raise HTTPException(status_code=404, detail="任务不存在")
    return row


async def _validate_and_get_parent_task(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    parent_id: uuid.UUID | None,
    self_task_id: uuid.UUID | None = None,
) -> tuple[WITask | None, int]:
    """
    校验父任务合法性：防成环 + 严格限制最大层级 <= MAX_TASK_DEPTH (3)。
    返回 (parent_task_obj, new_task_depth)
    """
    if parent_id is None:
        return None, 1
    if self_task_id is not None and parent_id == self_task_id:
        raise HTTPException(status_code=400, detail="父任务不能指向自身")

    parent_obj = (
        await db.execute(
            select(WITask).where(
                WITask.id == parent_id,
                WITask.tenant_id == tenant_id,
                WITask.is_deleted.is_(False),
            )
        )
    ).scalars().first()
    if not parent_obj:
        raise HTTPException(status_code=404, detail="指定的父任务不存在")

    # 向上溯源计算 parent_obj 所在层级（根 = 1）并防成环
    ancestors_depth = 1
    cur_pid = parent_obj.parent_id
    visited: set[uuid.UUID] = {parent_obj.id}
    while cur_pid is not None:
        if self_task_id is not None and cur_pid == self_task_id:
            raise HTTPException(status_code=400, detail="不能形成父子任务循环依赖")
        if cur_pid in visited:
            raise HTTPException(status_code=400, detail="检测到异常的任务层级循环")
        visited.add(cur_pid)
        anc_pid = (
            await db.execute(
                select(WITask.parent_id).where(
                    WITask.id == cur_pid,
                    WITask.tenant_id == tenant_id,
                    WITask.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        ancestors_depth += 1
        cur_pid = anc_pid
        if ancestors_depth > MAX_TASK_DEPTH:
            break

    # 若修改已有任务的父任务，需额外计算其现有子树高度，保证总深度 <= 3
    subtree_height = 0
    if self_task_id is not None:
        frontier = {self_task_id}
        seen_down = {self_task_id}
        while frontier and subtree_height < MAX_TASK_DEPTH:
            child_ids = list(
                (
                    await db.execute(
                        select(WITask.id).where(
                            WITask.tenant_id == tenant_id,
                            WITask.is_deleted.is_(False),
                            WITask.parent_id.in_(frontier),
                        )
                    )
                )
                .scalars()
                .all()
            )
            next_frontier = set()
            for cid in child_ids:
                if cid == parent_id:
                    raise HTTPException(status_code=400, detail="不能将任务移动到自身的子孙任务下")
                if cid not in seen_down:
                    seen_down.add(cid)
                    next_frontier.add(cid)
            if not next_frontier:
                break
            subtree_height += 1
            frontier = next_frontier

    new_depth = ancestors_depth + 1
    if new_depth + subtree_height > MAX_TASK_DEPTH:
        raise HTTPException(
            status_code=400,
            detail=f"任务父子层级最多支持 {MAX_TASK_DEPTH} 级（L1 → L2 → L3），当前操作将超出层级上限",
        )
    return parent_obj, new_depth


async def _recompute_task_actual_hours(db: AsyncSession, tenant_id: uuid.UUID, task: WITask) -> float:
    total_h = float(
        (
            await db.scalar(
                select(func.coalesce(func.sum(WIWorklog.hours), 0.0)).where(
                    WIWorklog.tenant_id == tenant_id,
                    WIWorklog.task_id == task.id,
                    WIWorklog.is_deleted.is_(False),
                )
            )
        )
        or 0.0
    )
    task.actual_hours = round(total_h, 2)
    return task.actual_hours


async def _collect_descendant_tasks(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    root_ids: set[uuid.UUID],
) -> list[WITask]:
    """向下收集最多 MAX_TASK_DEPTH 层的未删除子孙任务，供父任务跨项目/改需求/改排期时级联对齐"""
    if not root_ids:
        return []
    descendants: list[WITask] = []
    frontier = set(root_ids)
    seen = set(root_ids)
    for _ in range(MAX_TASK_DEPTH):
        rows = list(
            (
                await db.execute(
                    select(WITask).where(
                        WITask.tenant_id == tenant_id,
                        WITask.is_deleted.is_(False),
                        WITask.parent_id.in_(frontier),
                    )
                )
            )
            .scalars()
            .all()
        )
        nxt: set[uuid.UUID] = set()
        for r in rows:
            if r.id not in seen:
                seen.add(r.id)
                descendants.append(r)
                nxt.add(r.id)
        if not nxt:
            break
        frontier = nxt
    return descendants


@router.get("")
async def list_tasks(
    project_id: uuid.UUID | None = Query(None),
    unassigned_project: bool = Query(False, description="仅看未归属项目的任务"),
    requirement_id: uuid.UUID | None = Query(None),
    parent_id: uuid.UUID | None = Query(None),
    root_only: bool = Query(False, description="仅看顶级任务（L1）"),
    version_id: uuid.UUID | None = Query(None),
    sprint_id: uuid.UUID | None = Query(None),
    milestone_id: uuid.UUID | None = Query(None),
    unassigned_sprint: bool = Query(False, description="仅看未排入迭代的任务（Backlog）"),
    status_filter: str | None = Query(None, alias="status"),
    priority: str | None = Query(None),
    assignee_id: uuid.UUID | None = Query(None),
    reporter_id: uuid.UUID | None = Query(None),
    platform_tag: str | None = Query(None),
    task_type: str | None = Query(None),
    is_blocked: bool | None = Query(None),
    overdue_only: bool = Query(False),
    mine_only: bool = Query(False),
    keyword: str | None = Query(None),
    sort_by: str = Query("created_desc", description="created_desc / updated_desc / priority_asc / planned_end_asc"),
    skip: int = Query(0, ge=0),
    limit: int = Query(200, ge=1, le=500),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    visible_pids = await get_visible_project_ids(db, current_user, module="work_items", action="read")

    def _base_scope_stmt() -> Any:
        s = select(WITask).where(
            WITask.tenant_id == current_user.tenant_id,
            WITask.is_deleted.is_(False),
        )
        return apply_project_scope_filter(
            s,
            WITask.project_id,
            visible_pids,
            collaborator_clause=or_(
                WITask.assignee_id == current_user.id,
                WITask.reporter_id == current_user.id,
                WITask.created_by_id == current_user.id,
            ),
        )

    stmt = _base_scope_stmt()
    if project_id:
        stmt = stmt.where(WITask.project_id == project_id)
    elif unassigned_project:
        stmt = stmt.where(WITask.project_id.is_(None))
    if requirement_id:
        stmt = stmt.where(WITask.requirement_id == requirement_id)
    if parent_id:
        stmt = stmt.where(WITask.parent_id == parent_id)
    elif root_only:
        stmt = stmt.where(WITask.parent_id.is_(None))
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
        prios = [p.strip() for p in priority.split(",") if p.strip()]
        if prios:
            stmt = stmt.where(WITask.priority.in_(prios))
    if assignee_id:
        stmt = stmt.where(WITask.assignee_id == assignee_id)
    if reporter_id:
        stmt = stmt.where(WITask.reporter_id == reporter_id)
    if mine_only:
        stmt = stmt.where(WITask.assignee_id == current_user.id, ~WITask.status.in_(list(TASK_CLOSED_STATUSES)))
    if platform_tag:
        stmt = stmt.where(WITask.platform_tag == platform_tag)
    if task_type:
        stmt = stmt.where(WITask.task_type == task_type)
    if is_blocked is not None:
        stmt = stmt.where(WITask.is_blocked.is_(is_blocked))
    if overdue_only:
        today_e8 = east8_today()
        stmt = stmt.where(
            WITask.planned_end.is_not(None),
            WITask.planned_end < today_e8,
            ~WITask.status.in_(list(TASK_CLOSED_STATUSES)),
        )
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

    if sort_by == "updated_desc":
        order_clauses = (WITask.updated_at.desc(), WITask.seq.desc())
    elif sort_by == "priority_asc":
        prio_rank = case(
            (WITask.priority == "P0", 0),
            (WITask.priority == "P1", 1),
            (WITask.priority == "P2", 2),
            (WITask.priority == "P3", 3),
            else_=9,
        )
        order_clauses = (prio_rank.asc(), WITask.seq.desc())
    elif sort_by == "planned_end_asc":
        order_clauses = (WITask.planned_end.asc().nullslast(), WITask.seq.desc())
    else:
        order_clauses = (WITask.created_at.desc(), WITask.seq.desc())

    rows = list(
        (
            await db.execute(
                stmt.options(selectinload(WITask.assignee), selectinload(WITask.reporter))
                .order_by(*order_clauses)
                .offset(skip)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )

    # 聚合关联需求、父任务信息、层级深度与子任务进度统计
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

    # 为计算准确层级（L1/L2/L3）和子任务汇总，按当前项目/可见域轻量拉取骨架（避免无界扫描全租户任务）
    skel_stmt = _base_scope_stmt().with_only_columns(
        WITask.id, WITask.seq, WITask.title, WITask.parent_id, WITask.status, WITask.estimate_hours
    )
    if project_id:
        skel_stmt = skel_stmt.where(WITask.project_id == project_id)
    elif unassigned_project:
        skel_stmt = skel_stmt.where(WITask.project_id.is_(None))
    skel_rows = (await db.execute(skel_stmt)).all()
    skel_by_id: dict[uuid.UUID, tuple[int, str, uuid.UUID | None, str, float | None]] = {}
    children_map: dict[uuid.UUID, list[uuid.UUID]] = {}
    for sid, sseq, stitle, spid, sst, shrs in skel_rows:
        skel_by_id[sid] = (sseq, stitle, spid, sst, shrs)
        if spid:
            children_map.setdefault(spid, []).append(sid)

    def _depth(tid: uuid.UUID) -> int:
        d = 1
        cur = skel_by_id.get(tid)
        seen = {tid}
        while cur and cur[2] and cur[2] not in seen and d < 5:
            seen.add(cur[2])
            d += 1
            cur = skel_by_id.get(cur[2])
        return d

    def _descendant_stats(tid: uuid.UUID) -> tuple[int, int, float]:
        stack = list(children_map.get(tid, []))
        tot, done, hrs = 0, 0, 0.0
        seen: set[uuid.UUID] = set()
        while stack:
            cid = stack.pop()
            if cid in seen:
                continue
            seen.add(cid)
            info = skel_by_id.get(cid)
            if not info or info[3] == "cancelled":
                continue
            tot += 1
            if info[3] in TASK_DONE_STATUSES:
                done += 1
            sub_kids = [k for k in children_map.get(cid, []) if skel_by_id.get(k, (0, "", None, "cancelled", 0))[3] != "cancelled"]
            if not sub_kids:
                hrs += float(info[4] or 0.0)
            stack.extend(sub_kids)
        return tot, done, hrs

    task_ids = [t.id for t in rows]
    comment_counts: dict[uuid.UUID, int] = {}
    worklog_counts: dict[uuid.UUID, int] = {}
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

        wl_rows = (
            await db.execute(
                select(WIWorklog.task_id, func.count(WIWorklog.id))
                .where(
                    WIWorklog.tenant_id == current_user.tenant_id,
                    WIWorklog.task_id.in_(task_ids),
                    WIWorklog.is_deleted.is_(False),
                )
                .group_by(WIWorklog.task_id)
            )
        ).all()
        worklog_counts = {tid: int(cnt or 0) for tid, cnt in wl_rows}

    items: list[dict[str, Any]] = []
    editable_pids = await get_collaborate_project_ids(db, current_user, [t.project_id for t in rows])
    for t in rows:
        rc, rt = req_map.get(t.requirement_id, (None, None)) if t.requirement_id else (None, None)
        pinfo = skel_by_id.get(t.parent_id) if t.parent_id else None
        pcode = f"TASK-{int(pinfo[0] or 0):03d}" if pinfo else None
        ptitle = pinfo[1] if pinfo else None
        st_tot, st_done, st_hrs = _descendant_stats(t.id)
        row_can_edit = True if t.project_id is None else (t.project_id in editable_pids)
        item = serialize_task(
            t,
            requirement_code=rc,
            requirement_title=rt,
            parent_code=pcode,
            parent_title=ptitle,
            depth=_depth(t.id),
            subtask_total=st_tot,
            subtask_done=st_done,
            subtask_hours_total=st_hrs,
            worklog_count=worklog_counts.get(t.id, 0),
            comment_count=comment_counts.get(t.id, 0),
            can_edit=row_can_edit,
        )
        items.append(item)

    # 全量筛选集汇总条（基于完整 stmt.with_only_columns 聚合，杜绝分页截断与 subquery 笛卡尔积）
    today_e8 = east8_today()
    sum_rows = (
        await db.execute(
            stmt.with_only_columns(
                WITask.id,
                WITask.parent_id,
                WITask.status,
                WITask.is_blocked,
                WITask.planned_end,
                WITask.estimate_hours,
                WITask.actual_hours,
            )
        )
    ).all()
    active_parent_ids = {spid for _, spid, sst, *_ in sum_rows if spid and sst != "cancelled"}
    est_sum, act_sum, blocked_cnt, overdue_cnt, done_cnt = 0.0, 0.0, 0, 0, 0
    for sid, _, sst, sblk, send, sest, sact in sum_rows:
        if sst == "cancelled":
            continue
        if sid not in active_parent_ids:
            est_sum += float(sest or 0.0)
            act_sum += float(sact or 0.0)
        if sblk and sst not in TASK_CLOSED_STATUSES:
            blocked_cnt += 1
        if send and sst not in TASK_CLOSED_STATUSES and send < today_e8:
            overdue_cnt += 1
        if sst in TASK_DONE_STATUSES:
            done_cnt += 1

    # 快捷视角 facets（使用 with_only_columns 杜绝笛卡尔积）
    f_stmt = _base_scope_stmt()
    if project_id:
        f_stmt = f_stmt.where(WITask.project_id == project_id)
    f_rows = (
        await db.execute(
            f_stmt.with_only_columns(
                WITask.assignee_id,
                WITask.status,
                WITask.is_blocked,
                WITask.planned_end,
                WITask.task_type,
            )
        )
    ).all()
    facets = {"all": len(f_rows), "mine": 0, "blocked": 0, "overdue": 0, "dev": 0, "test": 0}
    for fa, fst, fblk, fend, ftype in f_rows:
        if fa == current_user.id and fst not in TASK_CLOSED_STATUSES:
            facets["mine"] += 1
        if fblk and fst not in TASK_CLOSED_STATUSES:
            facets["blocked"] += 1
        if fend and fst not in TASK_CLOSED_STATUSES and fend < today_e8:
            facets["overdue"] += 1
        if (ftype or "dev") == "test":
            facets["test"] += 1
        elif (ftype or "dev") == "dev":
            facets["dev"] += 1

    return {
        "items": items,
        "total": total,
        "facets": facets,
        "summary": {
            "total": total,
            "done_count": done_cnt,
            "blocked_count": blocked_cnt,
            "overdue_count": overdue_cnt,
            "estimate_hours_total": round(est_sum, 1),
            "actual_hours_total": round(act_sum, 1),
        },
    }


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

    # 校验 3 级父子任务限制并严格校验父任务归属项目写权限与项目一致性
    parent_task, new_depth = await _validate_and_get_parent_task(
        db, tenant_id=current_user.tenant_id, parent_id=body.parent_id
    )
    if parent_task is not None:
        if parent_task.project_id is not None:
            await assert_project_collaborate_by_id(db, current_user, parent_task.project_id)
        if body.project_id is not None and parent_task.project_id != body.project_id:
            raise HTTPException(status_code=400, detail="父任务与所选项目不一致，禁止跨项目挂接子任务")

    eff_project_id = body.project_id or (parent_task.project_id if parent_task else None)
    if eff_project_id and eff_project_id != body.project_id:
        await assert_project_collaborate_by_id(db, current_user, eff_project_id)
    eff_req_id = body.requirement_id or (parent_task.requirement_id if parent_task else None)
    version_id = body.version_id or (parent_task.version_id if parent_task else None)
    sprint_id = body.sprint_id or (parent_task.sprint_id if parent_task else None)
    milestone_id = body.milestone_id or (parent_task.milestone_id if parent_task else None)
    eff_task_type = body.task_type or (parent_task.task_type if parent_task else "dev")
    eff_platform = body.platform_tag or (parent_task.platform_tag if parent_task else None)

    req_code = None
    req_title = None
    parent_req: WIRequirement | None = None
    if eff_req_id:
        req_conds = [
            WIRequirement.id == eff_req_id,
            WIRequirement.tenant_id == current_user.tenant_id,
            WIRequirement.is_deleted.is_(False),
        ]
        if eff_project_id is not None:
            req_conds.append(or_(WIRequirement.project_id == eff_project_id, WIRequirement.project_id.is_(None)))
        parent_req = (await db.execute(select(WIRequirement).where(*req_conds))).scalars().first()
        if not parent_req:
            raise HTTPException(status_code=404, detail="关联需求不存在或不属于当前项目")
        if eff_project_id is None and parent_req.project_id is not None:
            eff_project_id = parent_req.project_id
            await assert_project_collaborate_by_id(db, current_user, eff_project_id)
        req_code = parent_req.req_code
        req_title = parent_req.title
        version_id = version_id or parent_req.version_id
        sprint_id = sprint_id or parent_req.sprint_id
        milestone_id = milestone_id or parent_req.milestone_id
        if body.status == "in_progress" and parent_req.status in ("draft", "reviewing", "ready"):
            parent_req.status = "in_progress"

    eff_start = body.planned_start or (parent_task.planned_start if parent_task else (parent_req.planned_start if parent_req else None))
    eff_end = body.planned_end or (parent_task.planned_end if parent_task else (parent_req.planned_end if parent_req else None))
    if sprint_id or milestone_id:
        c_meta = await get_schedule_container_meta(
            db,
            tenant_id=current_user.tenant_id,
            project_id=eff_project_id,
            sprint_id=sprint_id,
            milestone_id=milestone_id,
        )
        if eff_project_id is None and c_meta.project_id is not None:
            eff_project_id = c_meta.project_id
            await assert_project_collaborate_by_id(db, current_user, eff_project_id)
        if version_id is None and c_meta.version_id is not None:
            version_id = c_meta.version_id
        if eff_start is None and c_meta.start_date is not None:
            eff_start = c_meta.start_date
        if eff_end is None and c_meta.end_date is not None:
            eff_end = c_meta.end_date

    if version_id is not None:
        v_conds = [
            Version.id == version_id,
            Version.tenant_id == current_user.tenant_id,
            Version.is_deleted.is_(False),
        ]
        if eff_project_id is not None:
            v_conds.append(Version.project_id == eff_project_id)
        valid_v = (await db.execute(select(Version.id).where(*v_conds))).scalar_one_or_none()
        if not valid_v:
            raise HTTPException(status_code=404, detail="关联版本不存在或不属于当前项目")

    seq = await next_wi_seq(db, "seq_wi_tasks_seq")
    est_h = body.estimate_hours if body.estimate_hours is not None else body.story_points
    task = WITask(
        tenant_id=current_user.tenant_id,
        seq=seq,
        project_id=eff_project_id,
        requirement_id=eff_req_id,
        parent_id=parent_task.id if parent_task else None,
        version_id=version_id,
        sprint_id=sprint_id,
        milestone_id=milestone_id,
        title=body.title.strip(),
        description=body.description,
        task_type=eff_task_type,
        priority=body.priority,
        status=body.status,
        platform_tag=eff_platform,
        assignee_id=body.assignee_id,
        reporter_id=current_user.id,
        estimate_hours=est_h,
        actual_hours=body.actual_hours,
        story_points=est_h if est_h is not None else 0.0,
        planned_start=eff_start,
        planned_end=eff_end,
        completed_at=utc_now() if body.status in TASK_DONE_STATUSES else None,
        tags=list(body.tags or []),
        attachments=list(body.attachments or []),
        watcher_ids=list(body.watcher_ids or []),
        checklist_json=list(body.checklist_json or []),
        is_blocked=bool(body.is_blocked),
        blocked_reason=body.blocked_reason,
        branch_name=body.branch_name,
        pr_url=body.pr_url,
        commit_records=body.commit_records,
        created_by_id=current_user.id,
        updated_by_id=current_user.id,
    )
    db.add(task)
    await db.flush()
    await record_wi_history(
        db,
        tenant_id=current_user.tenant_id,
        project_id=task.project_id,
        entity_type="task",
        entity_id=task.id,
        operator_id=current_user.id,
        action_type="create",
        summary=f"创建任务 {task.task_code}「{task.title}」" + (f"（隶属父任务 {parent_task.task_code}，L{new_depth}）" if parent_task else ""),
    )
    if parent_task:
        await record_wi_history(
            db,
            tenant_id=current_user.tenant_id,
            project_id=parent_task.project_id,
            entity_type="task",
            entity_id=parent_task.id,
            operator_id=current_user.id,
            action_type="field_update",
            summary=f"新增子任务 {task.task_code}「{task.title}」",
        )
    if task.assignee_id and task.assignee_id != current_user.id:
        await notify_wi_stakeholders(
            db,
            tenant_id=current_user.tenant_id,
            actor=current_user,
            recipients=[task.assignee_id],
            entity_type="task",
            entity_id=task.id,
            entity_code=task.task_code,
            entity_title=task.title,
            event_type="work_item.task_assigned",
            title=f"{current_user.full_name or current_user.username} 指派给你新任务 {task.task_code}",
            summary=f"类型 {TASK_TYPE_LABELS.get(task.task_type, task.task_type)} · 预估 {task.estimate_hours or 0}h",
        )
    await db.commit()
    loaded = await _load_task(db, current_user.tenant_id, task.id)
    await invalidate_project_brief_cache(current_user.tenant_id, task.project_id)
    notify_project_metrics_dirty(current_user.tenant_id, task.project_id, "task_created")
    return serialize_task(
        loaded,
        requirement_code=req_code,
        requirement_title=req_title,
        parent_code=parent_task.task_code if parent_task else None,
        parent_title=parent_task.title if parent_task else None,
        depth=new_depth,
    )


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
    if "assignee_id" in fields_set and body.assignee_id is not None:
        valid_u = (
            await db.execute(
                select(User.id).where(User.id == body.assignee_id, User.tenant_id == current_user.tenant_id)
            )
        ).scalar_one_or_none()
        if not valid_u:
            raise HTTPException(status_code=404, detail="指定的责任人不存在")
    if "version_id" in fields_set and body.version_id is not None:
        v_conds_b = [
            Version.id == body.version_id,
            Version.tenant_id == current_user.tenant_id,
            Version.is_deleted.is_(False),
        ]
        if "project_id" in fields_set and body.project_id is not None:
            v_conds_b.append(Version.project_id == body.project_id)
        valid_vb = (await db.execute(select(Version.id).where(*v_conds_b))).scalar_one_or_none()
        if not valid_vb:
            raise HTTPException(status_code=404, detail="关联版本不存在或不属于当前项目")

    checked_pids: set[uuid.UUID] = set()
    if "project_id" in fields_set and body.project_id is not None:
        await assert_project_collaborate_by_id(db, current_user, body.project_id)
        checked_pids.add(body.project_id)
    for t in rows:
        old_t_pid = t.project_id
        old_t_sid = t.sprint_id
        old_t_mid = t.milestone_id
        if t.project_id and t.project_id not in checked_pids:
            await assert_project_collaborate_by_id(db, current_user, t.project_id)
            checked_pids.add(t.project_id)
        changes: list[dict[str, Any]] = []
        if "project_id" in fields_set:
            if t.project_id != body.project_id:
                t.project_id = body.project_id
                t.requirement_id = None
                if t.parent_id and t.parent_id not in {x.id for x in rows}:
                    t.parent_id = None
                if body.project_id is None:
                    t.version_id = None
                    t.sprint_id = None
                    t.milestone_id = None
                else:
                    if "version_id" not in fields_set:
                        t.version_id = None
                    if "sprint_id" not in fields_set:
                        t.sprint_id = None
                    if "milestone_id" not in fields_set:
                        t.milestone_id = None
        if "version_id" in fields_set:
            t.version_id = body.version_id
        if "sprint_id" in fields_set:
            t.sprint_id = body.sprint_id
        if "milestone_id" in fields_set:
            t.milestone_id = body.milestone_id
        if "planned_start" in fields_set:
            t.planned_start = body.planned_start
        if "planned_end" in fields_set:
            t.planned_end = body.planned_end
        if ("sprint_id" in fields_set or "milestone_id" in fields_set) and (t.sprint_id or t.milestone_id):
            new_m = await get_schedule_container_meta(
                db,
                tenant_id=current_user.tenant_id,
                project_id=t.project_id,
                sprint_id=t.sprint_id,
                milestone_id=t.milestone_id,
            )
            old_m: ScheduleContainerMeta | None = None
            if (old_t_sid and old_t_sid != t.sprint_id) or (old_t_mid and old_t_mid != t.milestone_id):
                try:
                    old_m = await get_schedule_container_meta(
                        db,
                        tenant_id=current_user.tenant_id,
                        project_id=old_t_pid,
                        sprint_id=old_t_sid,
                        milestone_id=old_t_mid,
                    )
                except Exception:
                    old_m = None
            if new_m.project_id and t.project_id is None:
                if new_m.project_id not in checked_pids:
                    await assert_project_collaborate_by_id(db, current_user, new_m.project_id)
                    checked_pids.add(new_m.project_id)
                t.project_id = new_m.project_id
            if not ("version_id" in fields_set and body.version_id is not None) and new_m.version_id is not None:
                if t.version_id is None or (old_m and old_m.version_id and t.version_id == old_m.version_id):
                    t.version_id = new_m.version_id
            was_f_end = t.planned_end is None or (old_m is not None and old_m.end_date is not None and t.planned_end == old_m.end_date)
            if not ("planned_end" in fields_set and body.planned_end is not None) and was_f_end and new_m.end_date is not None:
                t.planned_end = new_m.end_date
            if not ("planned_start" in fields_set and body.planned_start is not None) and new_m.start_date is not None:
                if t.planned_start is None or (was_f_end and old_m is not None and old_m.start_date is not None and t.planned_start == old_m.start_date):
                    t.planned_start = new_m.start_date
        if "task_type" in fields_set and body.task_type:
            t.task_type = body.task_type
        if "status" in fields_set and body.status and t.status != body.status:
            old_st = t.status
            t.status = body.status
            if body.status in TASK_DONE_STATUSES:
                t.completed_at = t.completed_at or utc_now()
            else:
                t.completed_at = None
            changes.append({"field": "status", "label": "状态", "old": TASK_STATUS_LABELS.get(old_st, old_st), "new": TASK_STATUS_LABELS.get(body.status, body.status)})
        if "priority" in fields_set and body.priority and t.priority != body.priority:
            changes.append({"field": "priority", "label": "优先级", "old": t.priority, "new": body.priority})
            t.priority = body.priority
        if "assignee_id" in fields_set:
            t.assignee_id = body.assignee_id
        if "is_blocked" in fields_set and body.is_blocked is not None:
            t.is_blocked = bool(body.is_blocked)
        t.updated_by_id = current_user.id
        if changes:
            await record_wi_history(
                db,
                tenant_id=current_user.tenant_id,
                project_id=t.project_id,
                entity_type="task",
                entity_id=t.id,
                operator_id=current_user.id,
                action_type="status_change" if any(c["field"] == "status" for c in changes) else "field_update",
                summary="批量更新：" + "；".join(f"{c['label']} → {c['new']}" for c in changes),
                field_changes=changes,
            )

    # 若批量变更了父任务的项目或排期，级联同步未被显式勾选的子孙任务
    if any(k in fields_set for k in ("project_id", "version_id", "sprint_id", "milestone_id")):
        explicit_ids = {t.id for t in rows}
        row_map = {t.id: t for t in rows}
        desc_tasks = await _collect_descendant_tasks(db, tenant_id=current_user.tenant_id, root_ids=explicit_ids)
        for dt in desc_tasks:
            if dt.id in explicit_ids:
                continue
            anc_cur = dt.parent_id
            anc_src: WITask | None = None
            for _ in range(MAX_TASK_DEPTH):
                if anc_cur in row_map:
                    anc_src = row_map[anc_cur]
                    break
                anc_obj = next((x for x in desc_tasks if x.id == anc_cur), None)
                if not anc_obj:
                    break
                anc_cur = anc_obj.parent_id
            if anc_src is not None:
                if "project_id" in fields_set:
                    orig_proj_id = dt.project_id
                    dt.project_id = anc_src.project_id
                    if dt.requirement_id and orig_proj_id != anc_src.project_id:
                        dt.requirement_id = anc_src.requirement_id
                    dt.version_id = anc_src.version_id
                    dt.sprint_id = anc_src.sprint_id
                    dt.milestone_id = anc_src.milestone_id
                else:
                    if "version_id" in fields_set:
                        dt.version_id = anc_src.version_id
                    if "sprint_id" in fields_set:
                        dt.sprint_id = anc_src.sprint_id
                    if "milestone_id" in fields_set:
                        dt.milestone_id = anc_src.milestone_id

    if "status" in fields_set and body.status == "in_progress":
        req_ids_in_prog = {t.requirement_id for t in rows if t.requirement_id}
        if req_ids_in_prog:
            p_reqs = list(
                (
                    await db.execute(
                        select(WIRequirement).where(
                            WIRequirement.tenant_id == current_user.tenant_id,
                            WIRequirement.is_deleted.is_(False),
                            WIRequirement.id.in_(req_ids_in_prog),
                        )
                    )
                )
                .scalars()
                .all()
            )
            for pr in p_reqs:
                if pr.status in ("draft", "reviewing", "ready"):
                    pr.status = "in_progress"

    await db.commit()
    for pid in checked_pids:
        await invalidate_project_brief_cache(current_user.tenant_id, pid)
        notify_project_metrics_dirty(current_user.tenant_id, pid, "task_batch_updated")
    return {"updated": len(rows)}


@router.get("/{task_id}")
async def get_task(
    task_id: str,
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

    # 1. 关联需求摘要
    req_code, req_title, parent_req_brief = None, None, None
    if task.requirement_id:
        pr = (
            await db.execute(
                select(WIRequirement).where(
                    WIRequirement.id == task.requirement_id,
                    WIRequirement.tenant_id == current_user.tenant_id,
                    WIRequirement.is_deleted.is_(False),
                )
            )
        ).scalars().first()
        if pr:
            req_code, req_title = pr.req_code, pr.title
            parent_req_brief = {
                "id": str(pr.id),
                "req_code": pr.req_code,
                "title": pr.title,
                "status": pr.status,
                "priority": pr.priority,
                "spec_version": int(pr.spec_version or 1),
            }

    # 2. 向上面包屑 ancestors（最多 2 层）与向下 2 级子孙树 subtasks
    ancestors: list[dict[str, Any]] = []
    cur_pid = task.parent_id
    seen_up = {task.id}
    while cur_pid and cur_pid not in seen_up and len(ancestors) < MAX_TASK_DEPTH:
        seen_up.add(cur_pid)
        anc = (
            await db.execute(
                select(WITask).where(
                    WITask.id == cur_pid,
                    WITask.tenant_id == current_user.tenant_id,
                    WITask.is_deleted.is_(False),
                )
            )
        ).scalars().first()
        if not anc:
            break
        ancestors.insert(0, {"id": str(anc.id), "task_code": anc.task_code, "title": anc.title, "status": anc.status})
        cur_pid = anc.parent_id

    depth = len(ancestors) + 1
    parent_code = ancestors[-1]["task_code"] if ancestors else None
    parent_title = ancestors[-1]["title"] if ancestors else None

    # 加载直接子任务（L2）和孙任务（L3）
    lvl_children = list(
        (
            await db.execute(
                select(WITask)
                .where(
                    WITask.tenant_id == current_user.tenant_id,
                    WITask.is_deleted.is_(False),
                    WITask.parent_id == task.id,
                )
                .options(selectinload(WITask.assignee), selectinload(WITask.reporter))
                .order_by(WITask.seq.asc())
            )
        )
        .scalars()
        .all()
    )
    grand_by_parent: dict[uuid.UUID, list[WITask]] = {}
    if lvl_children:
        cids = [c.id for c in lvl_children]
        grand_rows = list(
            (
                await db.execute(
                    select(WITask)
                    .where(
                        WITask.tenant_id == current_user.tenant_id,
                        WITask.is_deleted.is_(False),
                        WITask.parent_id.in_(cids),
                    )
                    .options(selectinload(WITask.assignee), selectinload(WITask.reporter))
                    .order_by(WITask.seq.asc())
                )
            )
            .scalars()
            .all()
        )
        for g in grand_rows:
            if g.parent_id:
                grand_by_parent.setdefault(g.parent_id, []).append(g)

    editable_pids = await get_collaborate_project_ids(db, current_user, [task.project_id])
    task_can_edit = True if task.project_id is None else (task.project_id in editable_pids)

    subtasks_out: list[dict[str, Any]] = []
    sub_tot, sub_done, sub_hrs = 0, 0, 0.0
    for c in lvl_children:
        g_list = grand_by_parent.get(c.id, [])
        active_g = [g for g in g_list if g.status != "cancelled"]
        c_dict = serialize_task(
            c,
            requirement_code=req_code,
            requirement_title=req_title,
            parent_code=task.task_code,
            parent_title=task.title,
            depth=depth + 1,
            subtask_total=len(active_g),
            subtask_done=sum(1 for g in active_g if g.status in TASK_DONE_STATUSES),
            subtask_hours_total=sum(float(g.estimate_hours or 0.0) for g in active_g),
            can_edit=task_can_edit,
        )
        c_dict["children"] = [
            serialize_task(
                g,
                requirement_code=req_code,
                requirement_title=req_title,
                parent_code=c.task_code,
                parent_title=c.title,
                depth=depth + 2,
                can_edit=task_can_edit,
            )
            for g in g_list
        ]
        subtasks_out.append(c_dict)
        if c.status != "cancelled":
            sub_tot += 1
            if c.status in TASK_DONE_STATUSES:
                sub_done += 1
            if not active_g:
                sub_hrs += float(c.estimate_hours or 0.0)
        for g in active_g:
            sub_tot += 1
            if g.status in TASK_DONE_STATUSES:
                sub_done += 1
            sub_hrs += float(g.estimate_hours or 0.0)

    # 3. 工时日志、历史、通用关联、评论数
    wl_rows = list(
        (
            await db.execute(
                select(WIWorklog)
                .where(
                    WIWorklog.tenant_id == current_user.tenant_id,
                    WIWorklog.task_id == task.id,
                    WIWorklog.is_deleted.is_(False),
                )
                .options(selectinload(WIWorklog.user))
                .order_by(WIWorklog.work_date.desc(), WIWorklog.created_at.desc())
                .limit(100)
            )
        )
        .scalars()
        .all()
    )
    hist_rows = list(
        (
            await db.execute(
                select(WIHistory)
                .where(
                    WIHistory.tenant_id == current_user.tenant_id,
                    WIHistory.entity_type == "task",
                    WIHistory.entity_id == task.id,
                )
                .options(selectinload(WIHistory.operator))
                .order_by(WIHistory.created_at.asc())
                .limit(200)
            )
        )
        .scalars()
        .all()
    )
    visible_pids = await get_visible_project_ids(db, current_user, module="work_items", action="read")
    link_rows = await list_links_for_entity(
        db, tenant_id=current_user.tenant_id, entity_type="task", entity_id=task.id, visible_project_ids=visible_pids
    )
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

    out = serialize_task(
        task,
        requirement_code=req_code,
        requirement_title=req_title,
        parent_code=parent_code,
        parent_title=parent_title,
        depth=depth,
        subtask_total=sub_tot,
        subtask_done=sub_done,
        subtask_hours_total=sub_hrs,
        worklog_count=len(wl_rows),
        comment_count=c_cnt,
        can_edit=task_can_edit,
    )
    out["ancestors"] = ancestors
    out["subtasks"] = subtasks_out
    out["parent_requirement"] = parent_req_brief
    out["worklogs"] = [serialize_wi_worklog(w) for w in wl_rows]
    out["links"] = [serialize_wi_link(lk) for lk in link_rows]
    out["histories"] = [serialize_wi_history(h) for h in hist_rows]
    return out


@router.put("/{task_id}")
async def update_task(
    task_id: str,
    body: TaskUpdate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    task = await _load_task(db, current_user.tenant_id, task_id)
    old_project_id = task.project_id
    old_req_id = task.requirement_id
    old_version_id = task.version_id
    old_sprint_id = task.sprint_id
    old_milestone_id = task.milestone_id
    await assert_project_collaborate_by_id(db, current_user, old_project_id)

    data = body.model_dump(exclude_unset=True)
    if "actual_hours" in data and data["actual_hours"] != task.actual_hours:
        wl_cnt = int(
            (
                await db.scalar(
                    select(func.count(WIWorklog.id)).where(
                        WIWorklog.tenant_id == current_user.tenant_id,
                        WIWorklog.task_id == task.id,
                        WIWorklog.is_deleted.is_(False),
                    )
                )
            )
            or 0
        )
        if wl_cnt > 0:
            raise HTTPException(
                status_code=400,
                detail="该任务已有工时填报明细，实际耗时由明细自动汇总，请直接新增或删除工时记录",
            )
    if "project_id" in data and data["project_id"] != old_project_id:
        await assert_project_collaborate_by_id(db, current_user, data["project_id"])
        if data["project_id"] is None:
            data.setdefault("version_id", None)
            data.setdefault("sprint_id", None)
            data.setdefault("milestone_id", None)
        elif old_project_id is not None:
            data.setdefault("version_id", None)
            data.setdefault("sprint_id", None)
            data.setdefault("milestone_id", None)
    if "status" in data and data["status"] not in TASK_STATUSES:
        raise HTTPException(status_code=400, detail=f"非法任务状态: {data['status']}")
    new_parent_obj: WITask | None = None
    if "parent_id" in data and data["parent_id"] != task.parent_id:
        new_parent_obj, _ = await _validate_and_get_parent_task(
            db, tenant_id=current_user.tenant_id, parent_id=data["parent_id"], self_task_id=task.id
        )
        if new_parent_obj is not None:
            if new_parent_obj.project_id is not None:
                await assert_project_collaborate_by_id(db, current_user, new_parent_obj.project_id)
            if "project_id" in data and data["project_id"] != new_parent_obj.project_id:
                raise HTTPException(status_code=400, detail="父任务不属于目标项目，禁止跨项目挂接")
            if "project_id" not in data and task.project_id != new_parent_obj.project_id:
                data["project_id"] = new_parent_obj.project_id
                data.setdefault("version_id", new_parent_obj.version_id)
                data.setdefault("sprint_id", new_parent_obj.sprint_id)
                data.setdefault("milestone_id", new_parent_obj.milestone_id)
            if "requirement_id" not in data and task.requirement_id is None and new_parent_obj.requirement_id is not None:
                data["requirement_id"] = new_parent_obj.requirement_id
    target_proj_id = data.get("project_id", task.project_id)
    cand_t_sid = data.get("sprint_id", task.sprint_id)
    cand_t_mid = data.get("milestone_id", task.milestone_id)
    if ("sprint_id" in data or "milestone_id" in data) and (cand_t_sid or cand_t_mid):
        new_tm = await get_schedule_container_meta(
            db,
            tenant_id=current_user.tenant_id,
            project_id=target_proj_id,
            sprint_id=cand_t_sid,
            milestone_id=cand_t_mid,
        )
        old_tm: ScheduleContainerMeta | None = None
        if (old_sprint_id and old_sprint_id != cand_t_sid) or (old_milestone_id and old_milestone_id != cand_t_mid):
            try:
                old_tm = await get_schedule_container_meta(
                    db,
                    tenant_id=current_user.tenant_id,
                    project_id=old_project_id,
                    sprint_id=old_sprint_id,
                    milestone_id=old_milestone_id,
                )
            except Exception:
                old_tm = None
        if new_tm.project_id and target_proj_id is None:
            await assert_project_collaborate_by_id(db, current_user, new_tm.project_id)
            data["project_id"] = new_tm.project_id
            target_proj_id = new_tm.project_id
        cur_vid_t = data.get("version_id", task.version_id)
        if not ("version_id" in data and data["version_id"] is not None) and new_tm.version_id is not None:
            if cur_vid_t is None or (old_tm and old_tm.version_id and cur_vid_t == old_tm.version_id):
                data["version_id"] = new_tm.version_id
        cur_end_t = data.get("planned_end", task.planned_end)
        cur_st_t = data.get("planned_start", task.planned_start)
        was_f_t = cur_end_t is None or (old_tm is not None and old_tm.end_date is not None and cur_end_t == old_tm.end_date)
        if not ("planned_end" in data and data["planned_end"] is not None) and was_f_t and new_tm.end_date is not None:
            data["planned_end"] = new_tm.end_date
        if not ("planned_start" in data and data["planned_start"] is not None) and new_tm.start_date is not None:
            if cur_st_t is None or (was_f_t and old_tm is not None and old_tm.start_date is not None and cur_st_t == old_tm.start_date):
                data["planned_start"] = new_tm.start_date
    if "requirement_id" in data and data["requirement_id"] is not None:
        r_conds = [
            WIRequirement.id == data["requirement_id"],
            WIRequirement.tenant_id == current_user.tenant_id,
            WIRequirement.is_deleted.is_(False),
        ]
        if target_proj_id is not None:
            r_conds.append(or_(WIRequirement.project_id == target_proj_id, WIRequirement.project_id.is_(None)))
        req_match = (
            await db.execute(select(WIRequirement.id, WIRequirement.project_id).where(*r_conds))
        ).first()
        if not req_match:
            raise HTTPException(status_code=404, detail="关联需求不存在或不属于当前项目")
        if target_proj_id is None and req_match[1] is not None:
            raise HTTPException(status_code=400, detail="无归属独立任务不能直接关联其他项目下的需求，请先归入对应项目")
    if "version_id" in data and data["version_id"] is not None:
        v_conds_u = [
            Version.id == data["version_id"],
            Version.tenant_id == current_user.tenant_id,
            Version.is_deleted.is_(False),
        ]
        if target_proj_id is not None:
            v_conds_u.append(Version.project_id == target_proj_id)
        valid_vu = (await db.execute(select(Version.id).where(*v_conds_u))).scalar_one_or_none()
        if not valid_vu:
            raise HTTPException(status_code=404, detail="关联版本不存在或不属于当前项目")
    assignee_name_new: str | None = None
    if "assignee_id" in data and data["assignee_id"] is not None:
        u_obj = (
            await db.execute(
                select(User).where(User.id == data["assignee_id"], User.tenant_id == current_user.tenant_id)
            )
        ).scalars().first()
        if not u_obj:
            raise HTTPException(status_code=404, detail="指定的责任人不存在")
        assignee_name_new = u_obj.full_name or u_obj.username

    old_status = task.status
    old_assignee = task.assignee_id
    old_blocked = bool(task.is_blocked)
    field_changes: list[dict[str, Any]] = []

    if "estimate_hours" in data and "story_points" not in data:
        data["story_points"] = data["estimate_hours"] or 0.0

    tracked = {
        "title": "标题",
        "status": "状态",
        "priority": "优先级",
        "task_type": "任务类型",
        "platform_tag": "端侧",
        "estimate_hours": "预估工时(h)",
        "actual_hours": "实际耗时(h)",
        "planned_start": "计划开始",
        "planned_end": "计划截止",
        "branch_name": "Git 分支",
        "pr_url": "PR 链接",
    }
    for k, label in tracked.items():
        if k in data:
            old_v = getattr(task, k)
            new_v = data[k].strip() if k == "title" and isinstance(data[k], str) else data[k]
            if old_v != new_v:
                ov_s = TASK_STATUS_LABELS.get(str(old_v), str(old_v)) if k == "status" else (old_v.isoformat() if isinstance(old_v, date) else (str(old_v) if old_v is not None else "未设置"))
                nv_s = TASK_STATUS_LABELS.get(str(new_v), str(new_v)) if k == "status" else (new_v.isoformat() if isinstance(new_v, date) else (str(new_v) if new_v is not None else "未设置"))
                field_changes.append({"field": k, "label": label, "old": ov_s, "new": nv_s})
    if "assignee_id" in data and data["assignee_id"] != old_assignee:
        old_aname = (task.assignee.full_name or task.assignee.username) if task.assignee else "未指派"
        field_changes.append({"field": "assignee_id", "label": "责任人", "old": old_aname, "new": assignee_name_new or "未指派"})
    if "is_blocked" in data and bool(data["is_blocked"]) != old_blocked:
        field_changes.append({
            "field": "is_blocked",
            "label": "阻塞状态",
            "old": "阻塞中" if old_blocked else "正常",
            "new": f"🚧 阻塞中（{data.get('blocked_reason') or task.blocked_reason or '未填原因'}）" if data["is_blocked"] else "✅ 已解除阻塞",
        })
    if "checklist_json" in data and data["checklist_json"] != task.checklist_json:
        ck_new = data["checklist_json"] or []
        ck_done = sum(1 for x in ck_new if isinstance(x, dict) and x.get("done"))
        field_changes.append({"field": "checklist_json", "label": "检查清单", "new": f"已完成 {ck_done}/{len(ck_new)}"})
    if "attachments" in data and len(data["attachments"] or []) != len(task.attachments or []):
        field_changes.append({"field": "attachments", "label": "附件数", "old": str(len(task.attachments or [])), "new": str(len(data["attachments"] or []))})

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

    # 父任务跨项目 / 改关联需求 / 改排期时，级联对齐 L2/L3 子孙任务，防止树形层级跨项目撕裂
    proj_changed = task.project_id != old_project_id
    req_changed = task.requirement_id != old_req_id
    sched_changed = (
        task.version_id != old_version_id
        or task.sprint_id != old_sprint_id
        or task.milestone_id != old_milestone_id
    )
    if proj_changed or req_changed or sched_changed:
        desc_tasks = await _collect_descendant_tasks(db, tenant_id=current_user.tenant_id, root_ids={task.id})
        for dt in desc_tasks:
            if proj_changed:
                dt.project_id = task.project_id
                dt.requirement_id = task.requirement_id
                dt.version_id = task.version_id
                dt.sprint_id = task.sprint_id
                dt.milestone_id = task.milestone_id
            else:
                if req_changed and dt.requirement_id in (None, old_req_id):
                    dt.requirement_id = task.requirement_id
                if task.version_id != old_version_id and dt.version_id in (None, old_version_id):
                    dt.version_id = task.version_id
                if task.sprint_id != old_sprint_id and dt.sprint_id in (None, old_sprint_id):
                    dt.sprint_id = task.sprint_id
                if task.milestone_id != old_milestone_id and dt.milestone_id in (None, old_milestone_id):
                    dt.milestone_id = task.milestone_id

    all_dev_tasks_done = False
    parent_req: WIRequirement | None = None
    if task.requirement_id:
        parent_req = (
            await db.execute(
                select(WIRequirement).where(
                    WIRequirement.id == task.requirement_id,
                    WIRequirement.tenant_id == current_user.tenant_id,
                    WIRequirement.is_deleted.is_(False),
                )
            )
        ).scalars().first()
        if parent_req and "status" in data:
            if task.status == "in_progress" and parent_req.status in ("draft", "reviewing", "ready"):
                parent_req.status = "in_progress"
            elif task.status in TASK_DONE_STATUSES:
                await db.flush()
                siblings = list(
                    (
                        await db.execute(
                            select(WITask).where(
                                WITask.tenant_id == current_user.tenant_id,
                                WITask.requirement_id == parent_req.id,
                                WITask.is_deleted.is_(False),
                                WITask.status != "cancelled",
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                dev_sibs = [s for s in siblings if (s.task_type or "dev") != "test"]
                if dev_sibs and all(s.status in TASK_DONE_STATUSES for s in dev_sibs):
                    all_dev_tasks_done = True
                    if parent_req.status in ("draft", "reviewing", "ready"):
                        parent_req.status = "in_progress"

    task.updated_by_id = current_user.id

    if field_changes:
        act_type = "blocker" if ("is_blocked" in data and bool(data["is_blocked"]) != old_blocked) else (
            "status_change" if ("status" in data and data["status"] != old_status) else "field_update"
        )
        await record_wi_history(
            db,
            tenant_id=current_user.tenant_id,
            project_id=task.project_id,
            entity_type="task",
            entity_id=task.id,
            operator_id=current_user.id,
            action_type=act_type,
            summary="；".join(
                f"{c['label']}：{c['old']} → {c['new']}" if "old" in c else f"{c['label']}：{c['new']}"
                for c in field_changes
            ),
            field_changes=field_changes,
        )

    # 自动通知：转派责任人 / 触发阻塞预警
    if "assignee_id" in data and task.assignee_id and task.assignee_id != old_assignee:
        await notify_wi_stakeholders(
            db,
            tenant_id=current_user.tenant_id,
            actor=current_user,
            recipients=[task.assignee_id],
            entity_type="task",
            entity_id=task.id,
            entity_code=task.task_code,
            entity_title=task.title,
            event_type="work_item.task_assigned",
            title=f"{current_user.full_name or current_user.username} 将任务 {task.task_code} 转派给你",
            summary=f"状态：{TASK_STATUS_LABELS.get(task.status, task.status)} · 预估 {task.estimate_hours or 0}h",
        )
    if "is_blocked" in data and task.is_blocked and not old_blocked:
        recs = [task.reporter_id]
        if parent_req:
            recs.extend([parent_req.owner_id, parent_req.dev_owner_id])
        await notify_wi_stakeholders(
            db,
            tenant_id=current_user.tenant_id,
            actor=current_user,
            recipients=recs,
            entity_type="task",
            entity_id=task.id,
            entity_code=task.task_code,
            entity_title=task.title,
            event_type="work_item.task_blocked",
            title=f"🚧 任务阻塞预警：{task.task_code} {task.title[:40]}",
            summary=f"阻塞原因：{task.blocked_reason or '未说明，请尽快协同排查'}",
        )

    await db.commit()
    loaded = await _load_task(db, current_user.tenant_id, task.id)
    if old_project_id and old_project_id != task.project_id:
        await invalidate_project_brief_cache(current_user.tenant_id, old_project_id)
        notify_project_metrics_dirty(current_user.tenant_id, old_project_id, "task_moved_out")
    await invalidate_project_brief_cache(current_user.tenant_id, task.project_id)
    notify_project_metrics_dirty(current_user.tenant_id, task.project_id, "task_updated")

    # 补全内联更新后的关联需求/父子层级/工时日志与评论计数，避免前端列表回写丢失徽章
    u_req_code = parent_req.req_code if parent_req else None
    u_req_title = parent_req.title if parent_req else None
    u_parent_code, u_parent_title, u_depth = None, None, 1
    if loaded.parent_id:
        cur_p_id: uuid.UUID | None = loaded.parent_id
        seen_p: set[uuid.UUID] = {loaded.id}
        while cur_p_id and cur_p_id not in seen_p and u_depth < 5:
            seen_p.add(cur_p_id)
            p_row = (
                await db.execute(
                    select(WITask.seq, WITask.title, WITask.parent_id).where(
                        WITask.id == cur_p_id,
                        WITask.tenant_id == current_user.tenant_id,
                        WITask.is_deleted.is_(False),
                    )
                )
            ).first()
            if not p_row:
                break
            if u_parent_code is None:
                u_parent_code = f"TASK-{int(p_row[0] or 0):03d}"
                u_parent_title = p_row[1]
            u_depth += 1
            cur_p_id = p_row[2]
    u_desc = await _collect_descendant_tasks(db, tenant_id=current_user.tenant_id, root_ids={loaded.id})
    u_active_desc = [d for d in u_desc if d.status != "cancelled"]
    u_desc_parents = {d.parent_id for d in u_active_desc if d.parent_id}
    u_sub_tot = len(u_active_desc)
    u_sub_done = sum(1 for d in u_active_desc if d.status in TASK_DONE_STATUSES)
    u_sub_hrs = sum(float(d.estimate_hours or 0.0) for d in u_active_desc if d.id not in u_desc_parents)
    u_wl_cnt = int(
        (
            await db.scalar(
                select(func.count(WIWorklog.id)).where(
                    WIWorklog.tenant_id == current_user.tenant_id,
                    WIWorklog.task_id == loaded.id,
                    WIWorklog.is_deleted.is_(False),
                )
            )
        )
        or 0
    )
    u_cm_cnt = int(
        (
            await db.scalar(
                select(func.count(WIComment.id)).where(
                    WIComment.tenant_id == current_user.tenant_id,
                    WIComment.entity_type == "task",
                    WIComment.entity_id == loaded.id,
                    WIComment.is_deleted.is_(False),
                )
            )
        )
        or 0
    )
    res = serialize_task(
        loaded,
        requirement_code=u_req_code,
        requirement_title=u_req_title,
        parent_code=u_parent_code,
        parent_title=u_parent_title,
        depth=u_depth,
        subtask_total=u_sub_tot,
        subtask_done=u_sub_done,
        subtask_hours_total=u_sub_hrs,
        worklog_count=u_wl_cnt,
        comment_count=u_cm_cnt,
        can_edit=True,
    )
    res["all_dev_tasks_done"] = all_dev_tasks_done
    return res


@router.delete("/{task_id}")
async def delete_task(
    task_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    task = await _load_task(db, current_user.tenant_id, task_id)
    await assert_project_collaborate_by_id(db, current_user, task.project_id)
    # 若该任务有下级子任务，安全平滑上移一层（挂到 task.parent_id），不产生断链悬空
    await db.execute(
        update(WITask)
        .where(
            WITask.tenant_id == current_user.tenant_id,
            WITask.parent_id == task.id,
            WITask.is_deleted.is_(False),
        )
        .values(parent_id=task.parent_id)
    )
    task.is_deleted = True
    task.deleted_at = utc_now()
    task.updated_by_id = current_user.id
    await db.commit()
    await invalidate_project_brief_cache(current_user.tenant_id, task.project_id)
    notify_project_metrics_dirty(current_user.tenant_id, task.project_id, "task_deleted")
    return {"status": "deleted", "id": str(task.id)}


# ==============================================================================
# 任务工时登记明细（wi_worklogs）
# ==============================================================================


@router.get("/{task_id}/worklogs")
async def list_task_worklogs(
    task_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> list[dict[str, Any]]:
    task = await _load_task(db, current_user.tenant_id, task_id)
    is_collab = current_user.id in (task.assignee_id, task.reporter_id, task.created_by_id)
    if not is_collab:
        try:
            await assert_project_access(db, current_user, task.project_id, module="work_items", action="read")
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc))

    rows = list(
        (
            await db.execute(
                select(WIWorklog)
                .where(
                    WIWorklog.tenant_id == current_user.tenant_id,
                    WIWorklog.task_id == task.id,
                    WIWorklog.is_deleted.is_(False),
                )
                .options(selectinload(WIWorklog.user))
                .order_by(WIWorklog.work_date.desc(), WIWorklog.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [serialize_wi_worklog(w) for w in rows]


@router.post("/{task_id}/worklogs", status_code=status.HTTP_201_CREATED)
async def create_task_worklog(
    task_id: str,
    body: WorklogCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    task = await _load_task(db, current_user.tenant_id, task_id)
    await assert_project_collaborate_by_id(db, current_user, task.project_id)

    w_date = body.work_date or east8_today()
    # 若该任务此前无工时明细但手填过 actual_hours > 0，首次登记明细时自动结转原手填工时，防止原工时静默被覆盖清零
    existing_wl_cnt = int(
        (
            await db.scalar(
                select(func.count(WIWorklog.id)).where(
                    WIWorklog.tenant_id == current_user.tenant_id,
                    WIWorklog.task_id == task.id,
                    WIWorklog.is_deleted.is_(False),
                )
            )
        )
        or 0
    )
    carry_hours = round(float(task.actual_hours), 2) if (existing_wl_cnt == 0 and task.actual_hours and float(task.actual_hours) > 0) else 0.0
    if carry_hours > 0:
        carry_date = task.created_at.date() if task.created_at else w_date
        db.add(
            WIWorklog(
                tenant_id=current_user.tenant_id,
                project_id=task.project_id,
                task_id=task.id,
                user_id=task.assignee_id or current_user.id,
                work_date=carry_date,
                hours=carry_hours,
                note="历史手填实际耗时自动结转",
            )
        )
    wl = WIWorklog(
        tenant_id=current_user.tenant_id,
        project_id=task.project_id,
        task_id=task.id,
        user_id=current_user.id,
        work_date=w_date,
        hours=round(float(body.hours), 2),
        note=(body.note or "").strip() or None,
    )
    db.add(wl)
    await db.flush()
    new_total = await _recompute_task_actual_hours(db, current_user.tenant_id, task)
    await record_wi_history(
        db,
        tenant_id=current_user.tenant_id,
        project_id=task.project_id,
        entity_type="task",
        entity_id=task.id,
        operator_id=current_user.id,
        action_type="worklog",
        summary=f"登记工时 +{wl.hours}h（{w_date.isoformat()}，累计实际 {new_total}h）" + (f"：{wl.note}" if wl.note else ""),
    )
    await db.commit()
    await invalidate_project_brief_cache(current_user.tenant_id, task.project_id)
    loaded = (
        await db.execute(select(WIWorklog).where(WIWorklog.id == wl.id).options(selectinload(WIWorklog.user)))
    ).scalars().first()
    res = serialize_wi_worklog(loaded or wl)
    res["task_actual_hours"] = new_total
    return res


@router.delete("/{task_id}/worklogs/{log_id}")
async def delete_task_worklog(
    task_id: str,
    log_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    task = await _load_task(db, current_user.tenant_id, task_id)
    await assert_project_collaborate_by_id(db, current_user, task.project_id)
    wl = (
        await db.execute(
            select(WIWorklog).where(
                WIWorklog.id == log_id,
                WIWorklog.tenant_id == current_user.tenant_id,
                WIWorklog.task_id == task.id,
                WIWorklog.is_deleted.is_(False),
            )
        )
    ).scalars().first()
    if not wl:
        raise HTTPException(status_code=404, detail="工时记录不存在")
    if wl.user_id != current_user.id and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="仅本人或管理员可删除工时记录")

    wl.is_deleted = True
    wl.deleted_at = utc_now()
    await db.flush()
    new_total = await _recompute_task_actual_hours(db, current_user.tenant_id, task)
    await record_wi_history(
        db,
        tenant_id=current_user.tenant_id,
        project_id=task.project_id,
        entity_type="task",
        entity_id=task.id,
        operator_id=current_user.id,
        action_type="worklog",
        summary=f"删除工时记录 -{wl.hours}h（{wl.work_date.isoformat()}，累计实际 {new_total}h）",
    )
    await db.commit()
    await invalidate_project_brief_cache(current_user.tenant_id, task.project_id)
    return {"status": "deleted", "id": str(wl.id), "task_actual_hours": new_total}


# ==============================================================================
# 任务历史、通用关联、3 级评论
# ==============================================================================


@router.get("/{task_id}/histories")
async def list_task_histories(
    task_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> list[dict[str, Any]]:
    task = await _load_task(db, current_user.tenant_id, task_id)
    is_collab = current_user.id in (task.assignee_id, task.reporter_id, task.created_by_id)
    if not is_collab:
        try:
            await assert_project_access(db, current_user, task.project_id, module="work_items", action="read")
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc))

    rows = list(
        (
            await db.execute(
                select(WIHistory)
                .where(
                    WIHistory.tenant_id == current_user.tenant_id,
                    WIHistory.entity_type == "task",
                    WIHistory.entity_id == task.id,
                )
                .options(selectinload(WIHistory.operator))
                .order_by(WIHistory.created_at.asc())
                .limit(200)
            )
        )
        .scalars()
        .all()
    )
    return [serialize_wi_history(h) for h in rows]


@router.get("/{task_id}/links")
async def list_task_links(
    task_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> list[dict[str, Any]]:
    task = await _load_task(db, current_user.tenant_id, task_id)
    is_collab = current_user.id in (task.assignee_id, task.reporter_id, task.created_by_id)
    if not is_collab:
        try:
            await assert_project_access(db, current_user, task.project_id, module="work_items", action="read")
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc))
    visible_pids = await get_visible_project_ids(db, current_user, module="work_items", action="read")
    links = await list_links_for_entity(
        db, tenant_id=current_user.tenant_id, entity_type="task", entity_id=task.id, visible_project_ids=visible_pids
    )
    return [serialize_wi_link(lk) for lk in links]


@router.post("/{task_id}/links", status_code=status.HTTP_201_CREATED)
async def create_task_link(
    task_id: str,
    body: WILinkCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    task = await _load_task(db, current_user.tenant_id, task_id)
    await assert_project_collaborate_by_id(db, current_user, task.project_id)
    try:
        lk = await create_link(
            db,
            tenant_id=current_user.tenant_id,
            source_type="task",
            source_id=task.id,
            source_project_id=task.project_id,
            target_type=body.target_type,
            target_id=body.target_id,
            relation_type=body.relation_type,
            target_project_id=body.target_project_id,
            target_meta=body.target_meta,
            created_by_id=current_user.id,
            auto_commit=False,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    await record_wi_history(
        db,
        tenant_id=current_user.tenant_id,
        project_id=task.project_id,
        entity_type="task",
        entity_id=task.id,
        operator_id=current_user.id,
        action_type="link",
        summary=f"添加关联：{body.target_meta.get('title') or body.target_id} ({body.relation_type})",
    )
    await db.commit()
    return serialize_wi_link(lk)


@router.delete("/{task_id}/links/{link_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_task_link(
    task_id: str,
    link_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> None:
    task = await _load_task(db, current_user.tenant_id, task_id)
    await assert_project_collaborate_by_id(db, current_user, task.project_id)
    deleted = await delete_link(
        db, tenant_id=current_user.tenant_id, link_id=link_id, entity_type="task", entity_id=task.id, auto_commit=True
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="关联记录不存在")


@router.get("/{task_id}/comments")
async def list_task_comments(
    task_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> list[dict[str, Any]]:
    task = await _load_task(db, current_user.tenant_id, task_id)
    is_collab = current_user.id in (task.assignee_id, task.reporter_id, task.created_by_id)
    if not is_collab:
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
                )
                .options(
                    selectinload(WIComment.author),
                    selectinload(WIComment.edited_by),
                    selectinload(WIComment.deleted_by),
                )
                .order_by(WIComment.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    return [serialize_wi_comment(c) for c in rows]


@router.post("/{task_id}/comments", status_code=status.HTTP_201_CREATED)
async def create_task_comment(
    task_id: str,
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
            select(WIComment)
            .where(WIComment.id == comment.id)
            .options(selectinload(WIComment.author), selectinload(WIComment.edited_by), selectinload(WIComment.deleted_by))
        )
    ).scalars().first()
    return serialize_wi_comment(reloaded or comment)


@router.put("/{task_id}/comments/{comment_id}")
async def update_task_comment(
    task_id: str,
    comment_id: uuid.UUID,
    body: WICommentUpdate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    task = await _load_task(db, current_user.tenant_id, task_id)
    await assert_project_comment_by_id(db, current_user, task.project_id)
    cm = (
        await db.execute(
            select(WIComment).where(
                WIComment.id == comment_id,
                WIComment.tenant_id == current_user.tenant_id,
                WIComment.entity_type == "task",
                WIComment.entity_id == task.id,
            )
        )
    ).scalars().first()
    if not cm:
        raise HTTPException(status_code=404, detail="评论不存在")
    if cm.is_deleted:
        raise HTTPException(status_code=400, detail="已删除的评论不可编辑")
    if cm.author_id != current_user.id and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="仅评论作者或管理员可编辑评论")
    await update_wi_comment_audited(db, actor=current_user, comment=cm, content=body.content)
    await db.commit()
    reloaded = (
        await db.execute(
            select(WIComment)
            .where(WIComment.id == cm.id)
            .options(selectinload(WIComment.author), selectinload(WIComment.edited_by), selectinload(WIComment.deleted_by))
        )
    ).scalars().first()
    return serialize_wi_comment(reloaded or cm)


@router.delete("/{task_id}/comments/{comment_id}")
async def delete_task_comment(
    task_id: str,
    comment_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    task = await _load_task(db, current_user.tenant_id, task_id)
    await assert_project_comment_by_id(db, current_user, task.project_id)
    cm = (
        await db.execute(
            select(WIComment).where(
                WIComment.id == comment_id,
                WIComment.tenant_id == current_user.tenant_id,
                WIComment.entity_type == "task",
                WIComment.entity_id == task.id,
            )
        )
    ).scalars().first()
    if not cm:
        raise HTTPException(status_code=404, detail="评论不存在")
    if cm.author_id != current_user.id and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="仅评论作者或管理员可删除评论")
    await soft_delete_wi_comment_audited(db, actor=current_user, comment=cm)
    await db.commit()
    reloaded = (
        await db.execute(
            select(WIComment)
            .where(WIComment.id == cm.id)
            .options(selectinload(WIComment.author), selectinload(WIComment.edited_by), selectinload(WIComment.deleted_by))
        )
    ).scalars().first()
    return serialize_wi_comment(reloaded or cm)
