"""
多项目组合路线图（Portfolio Roadmap）、成员负载热力图（Workload Heatmap）与自定义保存视图（Saved Views）API

架构红线（v2.4）：
- 组合路线图与负载热力图严格排除 archived / terminated 项目，避免历史项目拉爆热力图；
- 跨项目依赖统一经 work_items.facade 读写 WorkItemLink，不直查 work_items 内部表；
- 本路由须先于 projects_router 挂载，确保 `/portfolio/*` 与 `/saved-views` 不被 `/{project_id}` 抢占。
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_active_user
from app.core.database import get_async_session
from app.core.module_registry import module_registry
from app.models.project import Project, ProjectStatus
from app.models.user import User
from app.modules.projects.facade import apply_project_scope_filter, get_visible_project_ids
from app.modules.projects.models import ProjectMember, ProjectMilestone, ProjectSavedView
from app.modules.projects.service import compute_milestone_delay_days

router = APIRouter()

ACTIVE_PORTFOLIO_STATUSES = (ProjectStatus.NEW, ProjectStatus.PLANNED, ProjectStatus.IN_PROGRESS, ProjectStatus.SUSPENDED)


class SavedViewCreate(BaseModel):
    scope: str = Field(default="project_list", max_length=32)
    name: str = Field(..., min_length=1, max_length=80)
    is_shared: bool = False
    filters_json: dict[str, Any] = Field(default_factory=dict)
    columns_json: list[str] = Field(default_factory=list)


class CrossProjectDepCreate(BaseModel):
    source_project_id: uuid.UUID
    target_project_id: uuid.UUID
    relation_type: str = "blocks"


@router.get("/portfolio/roadmap")
async def get_portfolio_roadmap(
    include_suspended: bool = Query(False),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """多项目组合路线图（排除 archived/terminated；返回项目进度条、里程碑节点与跨项目依赖）"""
    allowed_statuses = (
        [ProjectStatus.NEW, ProjectStatus.PLANNED, ProjectStatus.IN_PROGRESS, ProjectStatus.SUSPENDED]
        if include_suspended
        else [ProjectStatus.NEW, ProjectStatus.PLANNED, ProjectStatus.IN_PROGRESS]
    )
    stmt = (
        select(Project)
        .where(
            Project.tenant_id == current_user.tenant_id,
            Project.is_deleted.is_(False),
            Project.status.in_(allowed_statuses),
        )
        .options(selectinload(Project.owner))
        .order_by(Project.planned_start_date.asc().nullslast(), Project.created_at.desc())
    )
    visible_pids = await get_visible_project_ids(db, current_user, module="projects", action="read")
    stmt = apply_project_scope_filter(stmt, Project.id, visible_pids)
    projects = list((await db.execute(stmt)).scalars().all())
    pids = [p.id for p in projects]

    ms_by_proj: dict[uuid.UUID, list[ProjectMilestone]] = {}
    if pids:
        all_ms = list(
            (
                await db.execute(
                    select(ProjectMilestone)
                    .where(
                        ProjectMilestone.tenant_id == current_user.tenant_id,
                        ProjectMilestone.project_id.in_(pids),
                        ProjectMilestone.is_deleted.is_(False),
                    )
                    .order_by(ProjectMilestone.sort_order.asc(), ProjectMilestone.planned_start.asc().nullslast())
                )
            )
            .scalars()
            .all()
        )
        for m in all_ms:
            ms_by_proj.setdefault(m.project_id, []).append(m)

    today = date.today()
    all_dates: list[date] = [today]
    items: list[dict[str, Any]] = []
    for p in projects:
        ms_list = ms_by_proj.get(p.id, [])
        starts = [d for d in [p.planned_start_date, *[m.planned_start for m in ms_list]] if d is not None]
        ends = [d for d in [p.planned_end_date, *[m.planned_end for m in ms_list]] if d is not None]
        p_start = min(starts) if starts else today
        p_end = max(ends) if ends else (p_start + timedelta(days=21))
        all_dates.extend([p_start, p_end])
        items.append(
            {
                "id": str(p.id),
                "name": p.name,
                "code": p.code,
                "status": p.status.value if hasattr(p.status, "value") else str(p.status),
                "priority": p.priority,
                "health_status": p.health_status,
                "progress_pct": int(p.progress_pct or 0),
                "owner_name": (p.owner.full_name or p.owner.username) if p.owner else None,
                "planned_start": p_start.isoformat(),
                "planned_end": p_end.isoformat(),
                "baseline_end": p.baseline_end_date.isoformat() if p.baseline_end_date else None,
                "health_reasons": p.health_reasons_json or [],
                "milestones": [
                    {
                        "id": str(m.id),
                        "name": m.name,
                        "stage_type": m.stage_type,
                        "status": "delayed"
                        if (m.status != "completed" and compute_milestone_delay_days(m, today) > 0)
                        else m.status,
                        "planned_start": m.planned_start.isoformat() if m.planned_start else None,
                        "planned_end": m.planned_end.isoformat() if m.planned_end else None,
                    }
                    for m in ms_list
                ],
            }
        )

    deps: list[dict[str, Any]] = []
    if pids and module_registry.is_enabled("work_items"):
        from app.modules.work_items.facade import list_cross_project_dependencies

        deps = await list_cross_project_dependencies(
            db, tenant_id=current_user.tenant_id, project_ids=pids
        )

    range_start = min(all_dates) - timedelta(days=5)
    range_end = max(all_dates) + timedelta(days=10)
    return {
        "today": today.isoformat(),
        "range_start": range_start.isoformat(),
        "range_end": range_end.isoformat(),
        "projects": items,
        "dependencies": deps,
    }


@router.post("/portfolio/dependencies", status_code=status.HTTP_201_CREATED)
async def create_cross_project_dependency(
    body: CrossProjectDepCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    from app.modules.projects.scope import assert_project_admin, assert_project_view

    if body.source_project_id == body.target_project_id:
        raise HTTPException(status_code=400, detail="不能创建项目指向自身的依赖")
    if not module_registry.is_enabled("work_items"):
        raise HTTPException(status_code=400, detail="工作项关联服务未启用")

    src_proj = (
        await db.execute(
            select(Project).where(
                Project.id == body.source_project_id,
                Project.tenant_id == current_user.tenant_id,
                Project.is_deleted.is_(False),
            )
        )
    ).scalars().first()
    tgt_proj = (
        await db.execute(
            select(Project).where(
                Project.id == body.target_project_id,
                Project.tenant_id == current_user.tenant_id,
                Project.is_deleted.is_(False),
            )
        )
    ).scalars().first()
    if not src_proj or not tgt_proj:
        raise HTTPException(status_code=404, detail="源项目或目标项目不存在")

    await assert_project_admin(db, current_user, src_proj)
    await assert_project_view(db, current_user, tgt_proj)

    from app.modules.work_items.facade import create_link

    lk = await create_link(
        db,
        tenant_id=current_user.tenant_id,
        source_type="project",
        source_id=src_proj.id,
        target_type="project",
        target_id=tgt_proj.id,
        relation_type=body.relation_type or "blocks",
        source_project_id=src_proj.id,
        target_project_id=tgt_proj.id,
        created_by_id=current_user.id,
        auto_commit=True,
    )
    return {"id": str(lk.id), "source_project_id": lk.source_id, "target_project_id": lk.target_id}


@router.get("/portfolio/workload")
async def get_portfolio_workload(
    project_id: uuid.UUID | None = Query(None, description="可选：限定单个项目（供综合计划「人员负载视图」复用）"),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """成员工作负载热力图（跨活跃项目或单项目聚合：未完成里程碑 + 任务 + 预估工时 + 开放需求 + 未关闭 P0/P1 缺陷）"""
    stmt = select(Project).where(
        Project.tenant_id == current_user.tenant_id,
        Project.is_deleted.is_(False),
        Project.status.in_([ProjectStatus.NEW, ProjectStatus.PLANNED, ProjectStatus.IN_PROGRESS]),
    )
    if project_id:
        stmt = stmt.where(Project.id == project_id)
    visible_pids = await get_visible_project_ids(db, current_user, module="projects", action="read")
    stmt = apply_project_scope_filter(stmt, Project.id, visible_pids)
    projects = list((await db.execute(stmt)).scalars().all())
    pids = [p.id for p in projects]
    proj_map = {str(p.id): {"id": str(p.id), "name": p.name, "code": p.code} for p in projects}

    if not pids:
        return {"projects": [], "members": [], "overload_count": 0}

    # 1. 拉取活跃项目成员
    members = list(
        (
            await db.execute(
                select(ProjectMember)
                .where(
                    ProjectMember.tenant_id == current_user.tenant_id,
                    ProjectMember.project_id.in_(pids),
                )
                .options(selectinload(ProjectMember.user))
            )
        )
        .scalars()
        .all()
    )
    user_info_map: dict[uuid.UUID, dict[str, Any]] = {}
    user_projects: dict[uuid.UUID, set[str]] = {}
    for m in members:
        if m.user:
            user_info_map[m.user_id] = {
                "id": str(m.user.id),
                "username": m.user.username,
                "full_name": m.user.full_name or m.user.username,
                "avatar_url": getattr(m.user, "avatar_url", None),
            }
            user_projects.setdefault(m.user_id, set()).add(str(m.project_id))

    # 2. 统计未完成里程碑节点
    ms_rows = list(
        (
            await db.execute(
                select(ProjectMilestone).where(
                    ProjectMilestone.tenant_id == current_user.tenant_id,
                    ProjectMilestone.project_id.in_(pids),
                    ProjectMilestone.is_deleted.is_(False),
                    ProjectMilestone.status != "completed",
                    ProjectMilestone.owner_id.is_not(None),
                )
            )
        )
        .scalars()
        .all()
    )
    ms_by_user: dict[uuid.UUID, dict[str, int]] = {}
    ms_planned_hours_by_user: dict[uuid.UUID, dict[str, float]] = {}
    for ms in ms_rows:
        if not ms.owner_id:
            continue
        pid_str = str(ms.project_id)
        b = ms_by_user.setdefault(ms.owner_id, {})
        b[pid_str] = b.get(pid_str, 0) + 1
        # 若规划节点填了预估工作量且尚未实例化具体测试轮次，计入规划期预估工时避免测试早期排期失真
        has_bound_suite = isinstance(ms.gate_binding_json, dict) and bool(ms.gate_binding_json.get("suite_id"))
        if getattr(ms, "planned_hours", None) and not has_bound_suite:
            hb = ms_planned_hours_by_user.setdefault(ms.owner_id, {})
            hb[pid_str] = round(hb.get(pid_str, 0.0) + float(ms.planned_hours), 1)

    # 3. 经 work_items.facade 聚合任务/工时/需求/缺陷负载
    wi_matrix: dict[uuid.UUID, dict[str, Any]] = {}
    if module_registry.is_enabled("work_items"):
        from app.modules.work_items.facade import get_member_workload_matrix

        wi_matrix = await get_member_workload_matrix(
            db, tenant_id=current_user.tenant_id, project_ids=pids
        )

    # 4. 经 test_management.facade 聚合待执行用例、折算测试工时与待验收自测单负载
    tm_matrix: dict[uuid.UUID, dict[str, Any]] = {}
    if module_registry.is_enabled("test_management"):
        try:
            from app.modules.test_management.facade import get_member_testing_workload_matrix

            tm_matrix = await get_member_testing_workload_matrix(
                db, tenant_id=current_user.tenant_id, project_ids=pids
            )
        except Exception:
            tm_matrix = {}

    all_uids = (
        set(user_info_map.keys())
        | set(ms_by_user.keys())
        | set(wi_matrix.keys())
        | set(tm_matrix.keys())
    )
    missing_uids = [u for u in all_uids if u not in user_info_map]
    if missing_uids:
        u_rows = (
            await db.execute(select(User).where(User.id.in_(missing_uids), User.tenant_id == current_user.tenant_id))
        ).scalars().all()
        for u in u_rows:
            user_info_map[u.id] = {
                "id": str(u.id),
                "username": u.username,
                "full_name": u.full_name or u.username,
                "avatar_url": getattr(u, "avatar_url", None),
            }

    member_loads: list[dict[str, Any]] = []
    overload_count = 0
    for uid in all_uids:
        u_info = user_info_map.get(uid)
        if not u_info:
            continue
        wi = wi_matrix.get(uid, {})
        tm = tm_matrix.get(uid, {})
        ms_map = ms_by_user.get(uid, {})
        ms_h_map = ms_planned_hours_by_user.get(uid, {})
        open_ms = sum(ms_map.values())
        open_tasks = int(wi.get("open_tasks", 0))
        pending_cases = int(tm.get("pending_cases", 0))
        pending_self_tests = int(tm.get("pending_self_tests", 0))
        testing_hours = round(float(tm.get("testing_hours", 0.0)) + sum(ms_h_map.values()), 1)
        est_hours = round(float(wi.get("estimate_hours", 0.0)) + testing_hours, 1)
        open_reqs = int(wi.get("open_reqs", 0))
        open_defects = int(wi.get("open_defects", 0))
        open_p0_p1 = int(wi.get("open_p0_p1", 0))
        # 综合负荷分：任务*2 + 里程碑*2 + 缺陷*1.5 + P0/P1额外*2 + 待测用例*0.15 + 待验自测*1.5
        load_score = round(
            open_tasks * 2
            + open_ms * 2
            + open_defects * 1.5
            + open_p0_p1 * 2
            + pending_cases * 0.15
            + pending_self_tests * 1.5,
            1,
        )
        load_level = "normal"
        if open_tasks >= 6 or est_hours >= 40 or open_p0_p1 >= 3 or pending_cases >= 80 or load_score >= 16:
            load_level = "overload"
            overload_count += 1
        elif open_tasks >= 4 or est_hours >= 24 or pending_cases >= 40 or load_score >= 9:
            load_level = "busy"

        # 合并每项目单元格
        by_proj_cells: dict[str, dict[str, Any]] = {}
        involved_pids = (
            set(user_projects.get(uid, set()))
            | set(ms_map.keys())
            | set((wi.get("by_project") or {}).keys())
            | set((tm.get("by_project") or {}).keys())
        )
        for pid_s in involved_pids:
            wp = (wi.get("by_project") or {}).get(pid_s, {})
            tp = (tm.get("by_project") or {}).get(pid_s, {})
            mc = ms_map.get(pid_s, 0)
            p_cases = int(tp.get("pending_cases", 0))
            p_st = int(tp.get("pending_self_tests", 0))
            p_test_h = round(float(tp.get("testing_hours", 0.0)) + ms_h_map.get(pid_s, 0.0), 1)
            by_proj_cells[pid_s] = {
                "open_milestones": mc,
                "open_tasks": int(wp.get("open_tasks", 0)),
                "pending_cases": p_cases,
                "pending_self_tests": p_st,
                "testing_hours": p_test_h,
                "estimate_hours": round(float(wp.get("estimate_hours", 0.0)) + p_test_h, 1),
                "open_reqs": int(wp.get("open_reqs", 0)),
                "open_defects": int(wp.get("open_defects", 0)),
                "open_p0_p1": int(wp.get("open_p0_p1", 0)),
                "total_items": mc + int(wp.get("open_tasks", 0)) + int(wp.get("open_defects", 0)) + (1 if p_cases > 0 else 0) + p_st,
            }

        member_loads.append(
            {
                "user": u_info,
                "open_milestones": open_ms,
                "open_tasks": open_tasks,
                "pending_cases": pending_cases,
                "pending_self_tests": pending_self_tests,
                "testing_hours": testing_hours,
                "estimate_hours": est_hours,
                "open_reqs": open_reqs,
                "open_defects": open_defects,
                "open_p0_p1": open_p0_p1,
                "load_score": load_score,
                "load_level": load_level,
                "by_project": by_proj_cells,
            }
        )

    member_loads.sort(key=lambda x: (-x["load_score"], x["user"]["full_name"]))
    return {
        "projects": list(proj_map.values()),
        "members": member_loads,
        "overload_count": overload_count,
    }


# ===================== 自定义保存视图（个人 / 团队共享） =====================

@router.get("/saved-views")
async def list_saved_views(
    scope: str = Query("project_list"),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> list[dict[str, Any]]:
    rows = list(
        (
            await db.execute(
                select(ProjectSavedView)
                .where(
                    ProjectSavedView.tenant_id == current_user.tenant_id,
                    ProjectSavedView.scope == scope,
                    or_(
                        ProjectSavedView.owner_id == current_user.id,
                        ProjectSavedView.is_shared.is_(True),
                    ),
                )
                .order_by(ProjectSavedView.is_shared.desc(), ProjectSavedView.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": str(v.id),
            "scope": v.scope,
            "name": v.name,
            "is_shared": bool(v.is_shared),
            "is_mine": v.owner_id == current_user.id,
            "filters_json": v.filters_json or {},
            "columns_json": v.columns_json or [],
            "created_at": v.created_at.isoformat() if v.created_at else None,
        }
        for v in rows
    ]


@router.post("/saved-views", status_code=status.HTTP_201_CREATED)
async def create_saved_view(
    body: SavedViewCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    view = ProjectSavedView(
        tenant_id=current_user.tenant_id,
        owner_id=current_user.id,
        scope=body.scope,
        name=body.name.strip(),
        is_shared=bool(body.is_shared),
        filters_json=dict(body.filters_json or {}),
        columns_json=list(body.columns_json or []),
    )
    db.add(view)
    await db.commit()
    await db.refresh(view)
    return {
        "id": str(view.id),
        "scope": view.scope,
        "name": view.name,
        "is_shared": view.is_shared,
        "is_mine": True,
        "filters_json": view.filters_json,
        "columns_json": view.columns_json,
    }


@router.delete("/saved-views/{view_id}")
async def delete_saved_view(
    view_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    view = (
        await db.execute(
            select(ProjectSavedView).where(
                ProjectSavedView.id == view_id,
                ProjectSavedView.tenant_id == current_user.tenant_id,
            )
        )
    ).scalars().first()
    if not view:
        raise HTTPException(status_code=404, detail="视图不存在")
    if view.owner_id != current_user.id and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="仅创建人或系统管理员可删除该保存视图")
    await db.delete(view)
    await db.commit()
    return {"status": "deleted", "id": str(view_id)}
