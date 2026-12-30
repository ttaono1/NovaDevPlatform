"""
项目敏捷迭代（Sprint / Cycle）API：规划、启动承诺冻结（Scope Creep）、每日燃尽与速率、结束结转复盘
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.core.database import get_async_session
from app.core.module_registry import module_registry
from app.models.base import utc_now
from app.models.project import Project
from app.models.user import User
from app.modules.projects.models import ProjectSprint
from app.modules.projects.scope import assert_project_admin, assert_project_view
from app.modules.projects.service import record_project_activity, refresh_project_metrics_cache

router = APIRouter()


class SprintCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=160)
    goal: str | None = None
    version_id: uuid.UUID | None = None
    start_date: date | None = None
    end_date: date | None = None
    capacity_points: int | None = 120


class SprintUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    goal: str | None = None
    version_id: uuid.UUID | None = None
    start_date: date | None = None
    end_date: date | None = None
    capacity_points: int | None = None


class SprintCompleteRequest(BaseModel):
    carryover_to_sprint_id: uuid.UUID | None = Field(
        default=None, description="未完成项结转目标迭代 ID；为空则退回需求池（Backlog）"
    )
    retrospective_note: str | None = Field(default=None, max_length=2000)


async def _get_project(db: AsyncSession, project_id: uuid.UUID, tenant_id: uuid.UUID) -> Project:
    proj = (
        await db.execute(
            select(Project).where(
                Project.id == project_id,
                Project.tenant_id == tenant_id,
                Project.is_deleted.is_(False),
            )
        )
    ).scalars().first()
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")
    return proj


async def _get_sprint(db: AsyncSession, project_id: uuid.UUID, sprint_id: uuid.UUID, tenant_id: uuid.UUID) -> ProjectSprint:
    sp = (
        await db.execute(
            select(ProjectSprint).where(
                ProjectSprint.id == sprint_id,
                ProjectSprint.project_id == project_id,
                ProjectSprint.tenant_id == tenant_id,
                ProjectSprint.is_deleted.is_(False),
            )
        )
    ).scalars().first()
    if not sp:
        raise HTTPException(status_code=404, detail="迭代不存在")
    return sp


def _build_burndown_series(
    sprint: ProjectSprint,
    stats: dict[str, Any],
) -> list[dict[str, Any]]:
    """根据迭代起止日、冻结承诺点数与各项完成日期构建理想线 / 实际剩余线 / 中途插单线"""
    today = date.today()
    s_start = sprint.start_date or (sprint.started_at.date() if sprint.started_at else today)
    s_end = sprint.end_date or (s_start + timedelta(days=13))
    if s_end < s_start:
        s_end = s_start + timedelta(days=6)

    total_days = max(1, (s_end - s_start).days)
    committed_pts = float(stats["committed_points"]) if stats.get("committed_points") is not None else float(stats.get("total_points") or 0.0)
    total_pts = float(stats.get("total_points") or 0.0)
    added_pts = float(stats.get("added_points") or 0.0)
    items = stats.get("items_for_burndown") or []
    persisted_by_date = {str(p.get("date")): p for p in (sprint.daily_burndown_json or []) if p.get("date")}

    # 按日统计已完成点数
    completed_by_date: dict[date, float] = {}
    undated_completed = 0.0
    for it in items:
        if it.get("done"):
            pts = float(it.get("points") or 0.0)
            cd = it.get("completed_date")
            if cd:
                try:
                    d_obj = date.fromisoformat(cd)
                    completed_by_date[d_obj] = completed_by_date.get(d_obj, 0.0) + pts
                except ValueError:
                    undated_completed += pts
            else:
                undated_completed += pts

    cutoff_day = sprint.closed_at.date() if sprint.closed_at else min(today, s_end)
    series: list[dict[str, Any]] = []
    cum_done = 0.0
    for offset in range(total_days + 1):
        cur = s_start + timedelta(days=offset)
        cur_iso = cur.isoformat()
        ideal = round(max(0.0, committed_pts * (1.0 - offset / total_days)), 1)
        if cur < today and cur_iso in persisted_by_date:
            p = persisted_by_date[cur_iso]
            series.append(
                {
                    "date": cur_iso,
                    "ideal": ideal,
                    "remaining": p.get("remaining"),
                    "completed": p.get("completed"),
                    "added": p.get("added", 0.0),
                }
            )
            continue
        if cur <= cutoff_day:
            # 截至 cur 当天（含早于开始日就完成的）
            if offset == 0:
                cum_done = sum(v for d, v in completed_by_date.items() if d <= cur) + undated_completed
            else:
                cum_done += completed_by_date.get(cur, 0.0)
            remaining = round(max(0.0, total_pts - cum_done), 1)
            series.append(
                {
                    "date": cur_iso,
                    "ideal": ideal,
                    "remaining": remaining,
                    "completed": round(cum_done, 1),
                    "added": round(added_pts, 1),
                }
            )
        else:
            series.append(
                {
                    "date": cur_iso,
                    "ideal": ideal,
                    "remaining": None,
                    "completed": None,
                    "added": round(added_pts, 1),
                }
            )
    return series


def _serialize_sprint(
    sp: ProjectSprint,
    stats: dict[str, Any] | None = None,
    test_rounds: list[dict[str, Any]] | None = None,
    version_number: str | None = None,
) -> dict[str, Any]:
    s = stats or {}
    if sp.status == "completed" and sp.summary_snapshot_json:
        snap = sp.summary_snapshot_json
        total_pts = float(snap.get("total_points", s.get("total_points", 0)))
        comp_pts = float(snap.get("completed_points", s.get("completed_points", 0)))
        comm_pts = float(snap.get("committed_points", total_pts))
        added_pts = float(snap.get("added_points", 0))
    else:
        total_pts = float(s.get("total_points", 0))
        comp_pts = float(s.get("completed_points", 0))
        comm_pts = float(s.get("committed_points", total_pts))
        added_pts = float(s.get("added_points", 0))
    return {
        "id": str(sp.id),
        "project_id": str(sp.project_id),
        "version_id": str(sp.version_id) if sp.version_id else None,
        "version_number": version_number,
        "name": sp.name,
        "goal": sp.goal,
        "status": sp.status,
        "start_date": sp.start_date.isoformat() if sp.start_date else None,
        "end_date": sp.end_date.isoformat() if sp.end_date else None,
        "started_at": sp.started_at.isoformat() if sp.started_at else None,
        "closed_at": sp.closed_at.isoformat() if sp.closed_at else None,
        "capacity_points": sp.capacity_points,
        "committed_scope_json": sp.committed_scope_json or {},
        "summary_snapshot_json": sp.summary_snapshot_json or {},
        "total_points": total_pts,
        "completed_points": comp_pts,
        "remaining_points": round(max(0.0, total_pts - comp_pts), 1),
        "committed_points": comm_pts,
        "added_points": added_pts,
        "added_items_count": int(s.get("added_items_count", 0)),
        "total_items_count": int(s.get("total_items_count", 0)),
        "completed_items_count": int(s.get("completed_items_count", 0)),
        "requirements": s.get("requirements", []),
        "tasks": s.get("tasks", []),
        "defects": s.get("defects", []),
        "test_rounds": test_rounds or [],
        "created_at": sp.created_at.isoformat() if sp.created_at else None,
    }


@router.get("/{project_id}/sprints")
async def list_project_sprints(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_view(db, current_user, proj)

    sprints = list(
        (
            await db.execute(
                select(ProjectSprint)
                .where(
                    ProjectSprint.tenant_id == current_user.tenant_id,
                    ProjectSprint.project_id == proj.id,
                    ProjectSprint.is_deleted.is_(False),
                )
                .order_by(ProjectSprint.start_date.desc().nullslast(), ProjectSprint.created_at.desc())
            )
        )
        .scalars()
        .all()
    )

    rounds_by_sprint: dict[uuid.UUID, list[dict[str, Any]]] = {}
    if sprints and module_registry.is_enabled("test_management"):
        try:
            from app.modules.test_management.facade import get_sprints_testing_rounds_batch

            rounds_by_sprint = await get_sprints_testing_rounds_batch(
                db, tenant_id=current_user.tenant_id, sprint_ids=[s.id for s in sprints]
            )
        except Exception:
            rounds_by_sprint = {}

    ver_num_map: dict[uuid.UUID, str] = {}
    vids = {s.version_id for s in sprints if s.version_id}
    if vids:
        from app.models.version import Version as VersionModel

        vrows = (
            await db.execute(
                select(VersionModel.id, VersionModel.version_number).where(
                    VersionModel.tenant_id == current_user.tenant_id,
                    VersionModel.id.in_(vids),
                )
            )
        ).all()
        ver_num_map = {vid: vnum for vid, vnum in vrows}

    items: list[dict[str, Any]] = []
    velocity: list[dict[str, Any]] = []
    for sp in sprints:
        stats: dict[str, Any] = {}
        if module_registry.is_enabled("work_items"):
            from app.modules.work_items.facade import get_sprint_work_items_stats

            stats = await get_sprint_work_items_stats(
                db,
                tenant_id=current_user.tenant_id,
                project_id=proj.id,
                sprint_id=sp.id,
                committed_scope=sp.committed_scope_json or None,
            )
        serialized = _serialize_sprint(
            sp,
            stats,
            test_rounds=rounds_by_sprint.get(sp.id),
            version_number=ver_num_map.get(sp.version_id) if sp.version_id else None,
        )
        items.append(serialized)
        if sp.status == "completed":
            snap = sp.summary_snapshot_json or {}
            velocity.append(
                {
                    "sprint_id": str(sp.id),
                    "name": sp.name,
                    "committed_points": float(snap.get("committed_points", serialized["committed_points"])),
                    "completed_points": float(snap.get("completed_points", serialized["completed_points"])),
                    "added_points": float(snap.get("added_points", serialized["added_points"])),
                    "closed_at": sp.closed_at.isoformat() if sp.closed_at else None,
                }
            )

    velocity.reverse()
    return {"items": items, "velocity": velocity}


@router.post("/{project_id}/sprints", status_code=status.HTTP_201_CREATED)
async def create_project_sprint(
    project_id: uuid.UUID,
    body: SprintCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_admin(db, current_user, proj)
    if body.start_date and body.end_date and body.end_date < body.start_date:
        raise HTTPException(status_code=400, detail="迭代结束日期不能早于开始日期")
    if body.version_id is not None:
        from app.models.version import Version as VersionModel

        valid_ver = (
            await db.execute(
                select(VersionModel.id).where(
                    VersionModel.id == body.version_id,
                    VersionModel.tenant_id == current_user.tenant_id,
                    VersionModel.project_id == proj.id,
                    VersionModel.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if not valid_ver:
            raise HTTPException(status_code=404, detail="关联版本不存在或不属于当前项目")

    sp = ProjectSprint(
        tenant_id=current_user.tenant_id,
        project_id=proj.id,
        version_id=body.version_id,
        name=body.name.strip(),
        goal=body.goal,
        status="planned",
        start_date=body.start_date or date.today(),
        end_date=body.end_date or (date.today() + timedelta(days=13)),
        capacity_points=body.capacity_points,
        created_by_id=current_user.id,
    )
    db.add(sp)
    await db.commit()
    await db.refresh(sp)
    return _serialize_sprint(sp)


@router.put("/{project_id}/sprints/{sprint_id}")
async def update_project_sprint(
    project_id: uuid.UUID,
    sprint_id: uuid.UUID,
    body: SprintUpdate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_admin(db, current_user, proj)
    sp = await _get_sprint(db, proj.id, sprint_id, current_user.tenant_id)
    if sp.status == "completed":
        raise HTTPException(status_code=409, detail="已结束迭代的复盘数据已冻结，不可修改")

    data = body.model_dump(exclude_unset=True)
    if "version_id" in data and data["version_id"] is not None:
        from app.models.version import Version as VersionModel

        valid_ver = (
            await db.execute(
                select(VersionModel.id).where(
                    VersionModel.id == data["version_id"],
                    VersionModel.tenant_id == current_user.tenant_id,
                    VersionModel.project_id == proj.id,
                    VersionModel.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if not valid_ver:
            raise HTTPException(status_code=404, detail="关联版本不存在或不属于当前项目")
    for k, v in data.items():
        if k == "name" and v is not None:
            setattr(sp, k, v.strip())
        else:
            setattr(sp, k, v)
    if sp.start_date and sp.end_date and sp.end_date < sp.start_date:
        raise HTTPException(status_code=400, detail="迭代结束日期不能早于开始日期")
    await db.commit()
    await db.refresh(sp)
    return _serialize_sprint(sp)


@router.delete("/{project_id}/sprints/{sprint_id}")
async def delete_project_sprint(
    project_id: uuid.UUID,
    sprint_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_admin(db, current_user, proj)
    sp = await _get_sprint(db, proj.id, sprint_id, current_user.tenant_id)
    sp.is_deleted = True
    sp.deleted_at = utc_now()
    if module_registry.is_enabled("work_items"):
        from app.modules.work_items.facade import clear_sprint_references

        await clear_sprint_references(db, tenant_id=current_user.tenant_id, sprint_id=sp.id)
    if module_registry.is_enabled("test_management"):
        from app.modules.test_management.facade import clear_sprint_testing_references

        await clear_sprint_testing_references(db, tenant_id=current_user.tenant_id, sprint_id=sp.id)
    await refresh_project_metrics_cache(db, tenant_id=current_user.tenant_id, project_id=proj.id)
    await db.commit()
    return {"status": "deleted", "id": str(sp.id)}


@router.post("/{project_id}/sprints/{sprint_id}/start")
async def start_project_sprint(
    project_id: uuid.UUID,
    sprint_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """启动迭代：冻结 committed_scope_json 承诺单据与点数，正式开启 Scope Creep 监测"""
    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_admin(db, current_user, proj)
    sp = await _get_sprint(db, proj.id, sprint_id, current_user.tenant_id)
    if sp.status != "planned":
        raise HTTPException(status_code=400, detail=f"仅 planned 状态迭代可启动，当前状态：{sp.status}")

    stats: dict[str, Any] = {}
    if module_registry.is_enabled("work_items"):
        from app.modules.work_items.facade import get_sprint_work_items_stats

        stats = await get_sprint_work_items_stats(
            db, tenant_id=current_user.tenant_id, project_id=proj.id, sprint_id=sp.id
        )
    scope_snap = stats.get("scope_snapshot") or {
        "item_keys": [],
        "committed_points": 0.0,
        "req_ids": [],
        "task_ids": [],
        "defect_ids": [],
    }
    scope_snap["frozen_at"] = utc_now().isoformat()
    sp.status = "active"
    sp.started_at = utc_now()
    if not sp.start_date:
        sp.start_date = date.today()
    if not sp.end_date:
        sp.end_date = sp.start_date + timedelta(days=13)
    sp.committed_scope_json = scope_snap
    sp.daily_burndown_json = _build_burndown_series(sp, stats)

    await record_project_activity(
        db,
        tenant_id=current_user.tenant_id,
        project_id=proj.id,
        actor_id=current_user.id,
        action_type="sprint_started",
        target_type="sprint",
        target_id=sp.id,
        summary=f"{current_user.full_name or current_user.username} 启动迭代【{sp.name}】，冻结承诺工时 {scope_snap['committed_points']}h（共 {len(scope_snap['item_keys'])} 项）",
        detail=scope_snap,
    )
    await refresh_project_metrics_cache(db, tenant_id=current_user.tenant_id, project_id=proj.id)
    await db.commit()
    return _serialize_sprint(sp, stats)


@router.get("/{project_id}/sprints/{sprint_id}/burndown")
async def get_sprint_burndown(
    project_id: uuid.UUID,
    sprint_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """获取迭代燃尽图数据（理想线 / 实际剩余线 / 中途插单 Scope Creep）及项目历史速率"""
    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_view(db, current_user, proj)
    sp = await _get_sprint(db, proj.id, sprint_id, current_user.tenant_id)

    stats: dict[str, Any] = {}
    if module_registry.is_enabled("work_items"):
        from app.modules.work_items.facade import get_sprint_work_items_stats

        stats = await get_sprint_work_items_stats(
            db,
            tenant_id=current_user.tenant_id,
            project_id=proj.id,
            sprint_id=sp.id,
            committed_scope=sp.committed_scope_json or None,
        )

    if sp.status == "completed" and sp.daily_burndown_json:
        series = list(sp.daily_burndown_json)
    else:
        series = _build_burndown_series(sp, stats)

    # 历史已完成迭代速率
    completed_sprints = list(
        (
            await db.execute(
                select(ProjectSprint)
                .where(
                    ProjectSprint.tenant_id == current_user.tenant_id,
                    ProjectSprint.project_id == proj.id,
                    ProjectSprint.is_deleted.is_(False),
                    ProjectSprint.status == "completed",
                )
                .order_by(ProjectSprint.closed_at.asc().nullslast())
                .limit(10)
            )
        )
        .scalars()
        .all()
    )
    velocity = [
        {
            "sprint_id": str(cs.id),
            "name": cs.name,
            "committed_points": float((cs.summary_snapshot_json or {}).get("committed_points", 0)),
            "completed_points": float((cs.summary_snapshot_json or {}).get("completed_points", 0)),
            "added_points": float((cs.summary_snapshot_json or {}).get("added_points", 0)),
        }
        for cs in completed_sprints
    ]

    if sp.status == "completed" and sp.summary_snapshot_json:
        snap = sp.summary_snapshot_json
        scope_creep_payload = {
            "committed_points": float(snap.get("committed_points", 0)),
            "added_points": float(snap.get("added_points", 0)),
            "added_items_count": int(snap.get("added_items_count", 0)),
            "added_item_codes": [],
        }
    else:
        scope_creep_payload = {
            "committed_points": float(stats.get("committed_points", 0)),
            "added_points": float(stats.get("added_points", 0)),
            "added_items_count": int(stats.get("added_items_count", 0)),
            "added_item_codes": stats.get("added_item_codes", []),
        }

    return {
        "sprint": _serialize_sprint(sp, stats),
        "series": series,
        "scope_creep": scope_creep_payload,
        "velocity": velocity,
    }


@router.post("/{project_id}/sprints/{sprint_id}/complete")
async def complete_project_sprint(
    project_id: uuid.UUID,
    sprint_id: uuid.UUID,
    body: SprintCompleteRequest,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """结束迭代：结转未完成项至目标迭代/需求池，冻结不可变 summary_snapshot_json 与每日燃尽曲线"""
    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_admin(db, current_user, proj)
    sp = await _get_sprint(db, proj.id, sprint_id, current_user.tenant_id)
    if sp.status == "completed":
        raise HTTPException(status_code=400, detail="迭代已完成，请勿重复结束")

    target_sp: ProjectSprint | None = None
    if body.carryover_to_sprint_id:
        if body.carryover_to_sprint_id == sp.id:
            raise HTTPException(status_code=400, detail="结转目标不能为当前迭代本身")
        target_sp = await _get_sprint(db, proj.id, body.carryover_to_sprint_id, current_user.tenant_id)
        if target_sp.status == "completed":
            raise HTTPException(status_code=400, detail="结转目标迭代已结束")

    stats: dict[str, Any] = {}
    carryover: dict[str, Any] = {
        "carried_requirements": [],
        "carried_tasks": [],
        "carried_defects": [],
        "total_carried": 0,
    }
    if module_registry.is_enabled("work_items"):
        from app.modules.work_items.facade import carryover_sprint_work_items, get_sprint_work_items_stats

        stats = await get_sprint_work_items_stats(
            db,
            tenant_id=current_user.tenant_id,
            project_id=proj.id,
            sprint_id=sp.id,
            committed_scope=sp.committed_scope_json or None,
        )
        carryover = await carryover_sprint_work_items(
            db,
            tenant_id=current_user.tenant_id,
            project_id=proj.id,
            from_sprint_id=sp.id,
            to_sprint_id=body.carryover_to_sprint_id,
            from_sprint_start=sp.start_date,
            from_sprint_end=sp.end_date,
            from_version_id=sp.version_id,
            to_sprint_start=target_sp.start_date if target_sp else None,
            to_sprint_end=target_sp.end_date if target_sp else None,
            to_version_id=target_sp.version_id if target_sp else None,
        )

    sp.status = "completed"
    sp.closed_at = utc_now()
    final_burndown = _build_burndown_series(sp, stats)
    sp.daily_burndown_json = final_burndown
    summary_snap = {
        "closed_at": sp.closed_at.isoformat(),
        "committed_points": float(stats.get("committed_points", stats.get("total_points", 0))),
        "total_points": float(stats.get("total_points", 0)),
        "completed_points": float(stats.get("completed_points", 0)),
        "added_points": float(stats.get("added_points", 0)),
        "added_items_count": int(stats.get("added_items_count", 0)),
        "completion_rate": round(
            (float(stats.get("completed_points", 0)) / float(stats.get("total_points", 0))) * 100, 1
        )
        if float(stats.get("total_points", 0)) > 0
        else 100.0,
        "carryover_to_sprint_id": str(body.carryover_to_sprint_id) if body.carryover_to_sprint_id else None,
        "carryover": carryover,
        "retrospective_note": body.retrospective_note,
    }
    sp.summary_snapshot_json = summary_snap

    await record_project_activity(
        db,
        tenant_id=current_user.tenant_id,
        project_id=proj.id,
        actor_id=current_user.id,
        action_type="sprint_completed",
        target_type="sprint",
        target_id=sp.id,
        summary=f"{current_user.full_name or current_user.username} 结束迭代【{sp.name}】：完成 {summary_snap['completed_points']}/{summary_snap['total_points']}h，结转未完成 {carryover['total_carried']} 项",
        detail=summary_snap,
    )
    await refresh_project_metrics_cache(db, tenant_id=current_user.tenant_id, project_id=proj.id)
    await db.commit()
    return {
        "sprint": _serialize_sprint(sp, stats),
        "summary_snapshot": summary_snap,
        "carryover": carryover,
    }
