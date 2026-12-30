"""
项目节点流里程碑（Milestone DAG）API

权限规则（v2.4 冻结定稿）：
- 创建/删除/排序/修改计划排期与前置依赖：仅 project_owner / project_admin / 系统超管；
- 节点负责人例外：普通 member 若是某节点 owner_id，可更新本节点状态、勾选 Checklist 并自动回写实际时间，但不可改计划排期与基线；
- 一键飞书催办：内置 4 小时冷却防骚扰，经 notification_center 发送站内信 + 飞书卡片直达。
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_active_user
from app.core.database import get_async_session
from app.core.event_bus import event_bus
from app.core.module_registry import module_registry
from app.models.base import utc_now
from app.models.project import Project
from app.models.user import User
from app.modules.projects.events import ProjectMetricsDirtyEvent
from app.modules.projects.models import PROJECT_ROLE_RANK, ProjectMilestone
from app.modules.projects.schemas import (
    MilestoneChecklistToggle,
    MilestoneCreate,
    MilestoneInstantiateTestRequest,
    MilestoneNudgeRequest,
    MilestoneReorderRequest,
    MilestoneUpdate,
)
from app.modules.projects.scope import (
    assert_project_admin,
    assert_project_collaborate,
    assert_project_view,
    get_user_project_role,
)
from app.modules.projects.service import (
    compute_milestone_delay_days,
    compute_milestone_progress,
    compute_milestone_stay_days,
    load_milestones_linked_progress,
    record_project_activity,
    refresh_project_metrics_cache,
    validate_milestone_dag,
)

router = APIRouter()

NUDGE_COOLDOWN_HOURS = 4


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


def _serialize_milestone(
    m: ProjectMilestone,
    *,
    bound_test: dict[str, Any] | None = None,
    wi_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    today = date.today()
    delay = compute_milestone_delay_days(m, today)
    eff_status = (
        "completed"
        if (m.status == "completed" or bool(bound_test and bound_test.get("all_closed")))
        else ("delayed" if delay > 0 else ("in_progress" if (m.status == "pending" and bound_test and bound_test.get("instantiated")) else m.status))
    )
    return {
        "id": str(m.id),
        "project_id": str(m.project_id),
        "version_id": str(m.version_id) if m.version_id else None,
        "name": m.name,
        "description": m.description,
        "stage_type": m.stage_type,
        "parallel_group": m.parallel_group,
        "platform_tags": list(m.platform_tags or []),
        "depends_on_ids": [str(x) for x in (m.depends_on_ids or [])],
        "status": eff_status,
        "raw_status": m.status,
        "progress_pct": compute_milestone_progress(m, bound_test_info=bound_test, wi_info=wi_info),
        "delay_days": delay,
        "stay_days": compute_milestone_stay_days(m, today),
        "owner_id": str(m.owner_id) if m.owner_id else None,
        "owner_name": (m.owner.full_name or m.owner.username) if m.owner else None,
        "planned_start": m.planned_start.isoformat() if m.planned_start else None,
        "planned_end": m.planned_end.isoformat() if m.planned_end else None,
        "planned_hours": float(m.planned_hours) if getattr(m, "planned_hours", None) is not None else None,
        "baseline_end": m.baseline_end.isoformat() if m.baseline_end else None,
        "actual_start": m.actual_start.isoformat() if m.actual_start else None,
        "actual_end": m.actual_end.isoformat() if m.actual_end else None,
        "sort_order": m.sort_order,
        "checklist_json": list(m.checklist_json or []),
        "deliverables_json": list(m.deliverables_json or []),
        "gate_binding_json": m.gate_binding_json,
        "bound_test": bound_test,
        "linked_work_items": wi_info,
        "last_nudged_at": m.last_nudged_at.isoformat() if m.last_nudged_at else None,
    }


@router.get("/{project_id}/milestones")
async def list_milestones(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> list[dict[str, Any]]:
    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_view(db, current_user, proj)
    rows = list(
        (
            await db.execute(
                select(ProjectMilestone)
                .where(
                    ProjectMilestone.tenant_id == current_user.tenant_id,
                    ProjectMilestone.project_id == proj.id,
                    ProjectMilestone.is_deleted.is_(False),
                )
                .options(selectinload(ProjectMilestone.owner))
                .order_by(ProjectMilestone.sort_order.asc(), ProjectMilestone.planned_start.asc().nullslast())
            )
        )
        .scalars()
        .all()
    )
    bound_test_map, wi_progress_map = await load_milestones_linked_progress(
        db, tenant_id=current_user.tenant_id, project_id=proj.id, milestones=rows
    )
    return [
        _serialize_milestone(m, bound_test=bound_test_map.get(m.id), wi_info=wi_progress_map.get(m.id))
        for m in rows
    ]


@router.post("/{project_id}/milestones", status_code=status.HTTP_201_CREATED)
async def create_milestone(
    project_id: uuid.UUID,
    body: MilestoneCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_admin(db, current_user, proj)

    existing = list(
        (
            await db.execute(
                select(ProjectMilestone)
                .where(
                    ProjectMilestone.project_id == proj.id,
                    ProjectMilestone.is_deleted.is_(False),
                )
                .order_by(ProjectMilestone.sort_order.asc(), ProjectMilestone.planned_start.asc().nullslast())
            )
        )
        .scalars()
        .all()
    )
    next_sort = body.sort_order if body.sort_order is not None else (max((m.sort_order for m in existing), default=-10) + 10)

    chk_list = []
    for idx, c in enumerate(body.checklist_json or []):
        chk_list.append(
            {
                "id": c.get("id") or f"chk_{idx}_{uuid.uuid4().hex[:6]}",
                "title": c.get("title") or "交付物检查项",
                "required": bool(c.get("required", True)),
                "done": bool(c.get("done", False)),
                "link_url": c.get("link_url"),
                "checked_by": c.get("checked_by"),
                "checked_at": c.get("checked_at"),
            }
        )

    ms = ProjectMilestone(
        tenant_id=current_user.tenant_id,
        project_id=proj.id,
        version_id=body.version_id,
        name=body.name.strip(),
        description=body.description,
        stage_type=body.stage_type or "custom",
        parallel_group=body.parallel_group,
        platform_tags=body.platform_tags or ["all"],
        depends_on_ids=body.depends_on_ids or [],
        status=body.status or "pending",
        owner_id=body.owner_id or current_user.id,
        planned_start=body.planned_start,
        planned_end=body.planned_end,
        planned_hours=body.planned_hours,
        actual_start=date.today() if body.status == "in_progress" else None,
        actual_end=date.today() if body.status == "completed" else None,
        sort_order=next_sort,
        checklist_json=chk_list,
        deliverables_json=body.deliverables_json or [],
        gate_binding_json=body.gate_binding_json,
        created_by_id=current_user.id,
        status_changed_at=utc_now(),
    )
    db.add(ms)
    await db.flush()
    validate_milestone_dag(existing + [ms])

    if body.insert_at_start:
        ordered = [ms, *existing]
        for idx, item in enumerate(ordered):
            item.sort_order = idx * 10
    elif body.insert_after_id is not None:
        ordered = []
        inserted = False
        for item in existing:
            ordered.append(item)
            if item.id == body.insert_after_id:
                ordered.append(ms)
                inserted = True
        if not inserted:
            ordered.append(ms)
        for idx, item in enumerate(ordered):
            item.sort_order = idx * 10

    await refresh_project_metrics_cache(db, tenant_id=current_user.tenant_id, project_id=proj.id)
    await db.commit()
    reloaded = (
        await db.execute(
            select(ProjectMilestone).where(ProjectMilestone.id == ms.id).options(selectinload(ProjectMilestone.owner))
        )
    ).scalars().first()
    bt_map, wi_map = await load_milestones_linked_progress(
        db, tenant_id=current_user.tenant_id, project_id=proj.id, milestones=[reloaded] if reloaded else []
    )
    return _serialize_milestone(
        reloaded,
        bound_test=bt_map.get(reloaded.id) if reloaded else None,
        wi_info=wi_map.get(reloaded.id) if reloaded else None,
    )


@router.put("/{project_id}/milestones/{milestone_id}")
async def update_milestone(
    project_id: uuid.UUID,
    milestone_id: uuid.UUID,
    body: MilestoneUpdate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """
    更新里程碑：
    - project_owner / project_admin / 超管：全字段可编辑（超基线调期强制写原因）；
    - 节点负责人例外（owner_id == current_user.id）：允许更新 status / checklist_json / deliverables_json / actual_*，不可改计划与基线。
    """
    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_collaborate(db, current_user, proj)

    ms = (
        await db.execute(
            select(ProjectMilestone)
            .where(
                ProjectMilestone.id == milestone_id,
                ProjectMilestone.project_id == proj.id,
                ProjectMilestone.tenant_id == current_user.tenant_id,
                ProjectMilestone.is_deleted.is_(False),
            )
            .options(selectinload(ProjectMilestone.owner))
        )
    ).scalars().first()
    if not ms:
        raise HTTPException(status_code=404, detail="里程碑节点不存在")

    update_data = body.model_dump(exclude_unset=True)
    schedule_reason = update_data.pop("schedule_change_reason", None)
    role = await get_user_project_role(db, current_user, proj)
    is_admin = role == "superuser" or PROJECT_ROLE_RANK.get(role or "", 0) >= PROJECT_ROLE_RANK["project_admin"]

    if not is_admin:
        # 校验是否为本节点负责人例外
        if ms.owner_id != current_user.id:
            raise HTTPException(status_code=403, detail="仅项目管理员或该节点负责人可更新此节点")
        admin_only_fields = {
            "name",
            "version_id",
            "stage_type",
            "parallel_group",
            "platform_tags",
            "depends_on_ids",
            "owner_id",
            "planned_start",
            "planned_end",
            "planned_hours",
            "sort_order",
            "gate_binding_json",
        }
        attempted = admin_only_fields & set(update_data.keys())
        if attempted:
            raise HTTPException(
                status_code=403,
                detail="节点负责人仅可更新状态、实际时间与交付物清单，修改计划排期与基线需项目管理员操作",
            )

    # 若调整计划结束日晚于锁定基线，强制要求原因并记审计
    old_planned_end = ms.planned_end
    old_planned_start = ms.planned_start
    new_planned_end = update_data.get("planned_end")
    if (
        new_planned_end
        and ms.baseline_end
        and new_planned_end > ms.baseline_end
        and new_planned_end != old_planned_end
    ):
        if not (schedule_reason or "").strip():
            raise HTTPException(status_code=400, detail="调整后的计划结束日已超过锁定基线，请填写变更原因")
        slip = (new_planned_end - ms.baseline_end).days
        await record_project_activity(
            db,
            tenant_id=current_user.tenant_id,
            project_id=proj.id,
            actor_id=current_user.id,
            action_type="schedule_changed",
            target_type="milestone",
            target_id=ms.id,
            summary=f"{current_user.full_name or current_user.username} 将节点【{ms.name}】计划结束日从 {old_planned_end} 调至 {new_planned_end}（超基线 {slip} 天），原因：{schedule_reason.strip()}",
            detail={
                "before": {"planned_start": str(old_planned_start), "planned_end": str(old_planned_end)},
                "after": {"planned_start": str(update_data.get("planned_start", old_planned_start)), "planned_end": str(new_planned_end)},
                "baseline_end": ms.baseline_end.isoformat(),
                "slip_days": slip,
                "reason": schedule_reason.strip(),
            },
        )
    elif ("planned_start" in update_data or "planned_end" in update_data) and (
        update_data.get("planned_start", old_planned_start) != old_planned_start
        or update_data.get("planned_end", old_planned_end) != old_planned_end
    ):
        await record_project_activity(
            db,
            tenant_id=current_user.tenant_id,
            project_id=proj.id,
            actor_id=current_user.id,
            action_type="schedule_changed",
            target_type="milestone",
            target_id=ms.id,
            summary=f"{current_user.full_name or current_user.username} 调整节点【{ms.name}】排期为 {update_data.get('planned_start', old_planned_start)} ~ {update_data.get('planned_end', old_planned_end)}",
            detail={"reason": schedule_reason},
        )

    if "status" in update_data and update_data["status"] not in ("pending", "in_progress", "completed", "delayed"):
        raise HTTPException(status_code=400, detail=f"无效节点状态: {update_data['status']}")
    if "owner_id" in update_data and update_data["owner_id"] is not None:
        valid_owner = (
            await db.execute(
                select(User.id).where(User.id == update_data["owner_id"], User.tenant_id == current_user.tenant_id)
            )
        ).scalar_one_or_none()
        if not valid_owner:
            raise HTTPException(status_code=404, detail="指定的节点负责人不存在")
    old_status = ms.status
    for k, v in update_data.items():
        setattr(ms, k, v)

    # 状态变更自动回写实际时间与停留起始时间，并记审计
    status_changed_to: str | None = None
    if "status" in update_data and update_data["status"] != old_status:
        status_changed_to = ms.status
        ms.status_changed_at = utc_now()
        auto_dates = (proj.automation_config_json or {}).get("milestone_auto_actual_dates", True)
        if auto_dates:
            if ms.status == "in_progress" and not ms.actual_start:
                ms.actual_start = date.today()
            elif ms.status == "completed":
                if not ms.actual_start:
                    ms.actual_start = date.today()
                if not ms.actual_end:
                    ms.actual_end = date.today()
            elif old_status == "completed" and ms.status != "completed":
                ms.actual_end = None
        await record_project_activity(
            db,
            tenant_id=current_user.tenant_id,
            project_id=proj.id,
            actor_id=current_user.id,
            action_type="milestone_status_changed",
            target_type="milestone",
            target_id=ms.id,
            summary=f"{current_user.full_name or current_user.username} 将节点【{ms.name}】状态从 {old_status} 更新为 {ms.status}",
            detail={"before": old_status, "after": ms.status},
        )

    await db.flush()
    if "depends_on_ids" in update_data:
        all_ms = list(
            (
                await db.execute(
                    select(ProjectMilestone).where(
                        ProjectMilestone.project_id == proj.id,
                        ProjectMilestone.is_deleted.is_(False),
                    )
                )
            )
            .scalars()
            .all()
        )
        validate_milestone_dag(all_ms)

    await refresh_project_metrics_cache(db, tenant_id=current_user.tenant_id, project_id=proj.id)
    await db.commit()
    if status_changed_to is not None:
        from app.core.event_bus import event_bus
        from app.modules.projects.events import MilestoneStatusChangedEvent

        event_bus.publish_background(
            MilestoneStatusChangedEvent(
                tenant_id=current_user.tenant_id,
                project_id=proj.id,
                milestone_id=ms.id,
                milestone_name=ms.name,
                stage_type=ms.stage_type,
                old_status=old_status,
                new_status=status_changed_to,
                actor_id=current_user.id,
                actor_name=current_user.full_name or current_user.username,
            )
        )
    reloaded = (
        await db.execute(
            select(ProjectMilestone).where(ProjectMilestone.id == ms.id).options(selectinload(ProjectMilestone.owner))
        )
    ).scalars().first()
    bt_map, wi_map = await load_milestones_linked_progress(
        db, tenant_id=current_user.tenant_id, project_id=proj.id, milestones=[reloaded] if reloaded else []
    )
    return _serialize_milestone(
        reloaded,
        bound_test=bt_map.get(reloaded.id) if reloaded else None,
        wi_info=wi_map.get(reloaded.id) if reloaded else None,
    )


@router.post("/{project_id}/milestones/{milestone_id}/checklist")
async def toggle_milestone_checklist(
    project_id: uuid.UUID,
    milestone_id: uuid.UUID,
    body: MilestoneChecklistToggle,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """勾选/取消节点交付物 Checklist（项目管理员或该节点负责人可操作）"""
    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_collaborate(db, current_user, proj)
    ms = (
        await db.execute(
            select(ProjectMilestone)
            .where(
                ProjectMilestone.id == milestone_id,
                ProjectMilestone.project_id == proj.id,
                ProjectMilestone.tenant_id == current_user.tenant_id,
                ProjectMilestone.is_deleted.is_(False),
            )
            .options(selectinload(ProjectMilestone.owner))
        )
    ).scalars().first()
    if not ms:
        raise HTTPException(status_code=404, detail="里程碑节点不存在")

    role = await get_user_project_role(db, current_user, proj)
    is_admin = role == "superuser" or PROJECT_ROLE_RANK.get(role or "", 0) >= PROJECT_ROLE_RANK["project_admin"]
    if not is_admin and ms.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="仅项目管理员或该节点负责人可勾选交付物清单")

    items = [dict(x) for x in (ms.checklist_json or [])]
    matched = False
    for it in items:
        if str(it.get("id")) == body.item_id:
            it["done"] = body.done
            if body.link_url is not None:
                it["link_url"] = body.link_url
            it["checked_by"] = (current_user.full_name or current_user.username) if body.done else None
            it["checked_at"] = utc_now().isoformat() if body.done else None
            matched = True
            break
    if not matched:
        raise HTTPException(status_code=404, detail="检查项不存在")

    ms.checklist_json = items
    if body.done and ms.status == "pending":
        ms.status = "in_progress"
        ms.status_changed_at = utc_now()
        if not ms.actual_start:
            ms.actual_start = date.today()
    await refresh_project_metrics_cache(db, tenant_id=current_user.tenant_id, project_id=proj.id)
    await db.commit()
    bt_map, wi_map = await load_milestones_linked_progress(
        db, tenant_id=current_user.tenant_id, project_id=proj.id, milestones=[ms]
    )
    return _serialize_milestone(ms, bound_test=bt_map.get(ms.id), wi_info=wi_map.get(ms.id))


@router.post("/{project_id}/milestones/reorder")
async def reorder_milestones(
    project_id: uuid.UUID,
    body: MilestoneReorderRequest,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, str]:
    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_admin(db, current_user, proj)
    rows = {
        m.id: m
        for m in (
            await db.execute(
                select(ProjectMilestone).where(
                    ProjectMilestone.project_id == proj.id,
                    ProjectMilestone.is_deleted.is_(False),
                )
            )
        )
        .scalars()
        .all()
    }
    for idx, mid in enumerate(body.ordered_ids):
        if mid in rows:
            rows[mid].sort_order = idx * 10
    await db.commit()
    return {"status": "success"}


@router.post("/{project_id}/milestones/{milestone_id}/nudge")
async def nudge_milestone_owner(
    project_id: uuid.UUID,
    milestone_id: uuid.UUID,
    body: MilestoneNudgeRequest,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """飞书一键催办当前节点负责人（带 4 小时防骚扰冷却）"""
    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_collaborate(db, current_user, proj)
    ms = (
        await db.execute(
            select(ProjectMilestone)
            .where(
                ProjectMilestone.id == milestone_id,
                ProjectMilestone.project_id == proj.id,
                ProjectMilestone.tenant_id == current_user.tenant_id,
                ProjectMilestone.is_deleted.is_(False),
            )
            .options(selectinload(ProjectMilestone.owner))
        )
    ).scalars().first()
    if not ms:
        raise HTTPException(status_code=404, detail="里程碑节点不存在")
    if not ms.owner_id:
        raise HTTPException(status_code=400, detail="该节点尚未指定负责人，无法催办")

    now = utc_now()
    if ms.last_nudged_at:
        last_dt = ms.last_nudged_at if ms.last_nudged_at.tzinfo else ms.last_nudged_at.replace(tzinfo=now.tzinfo)
        if now - last_dt < timedelta(hours=NUDGE_COOLDOWN_HOURS):
            remain_min = int((timedelta(hours=NUDGE_COOLDOWN_HOURS) - (now - last_dt)).total_seconds() // 60) + 1
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"该节点近期已催办过，为防骚扰请在 {remain_min} 分钟后再试",
            )

    ms.last_nudged_at = now
    await db.commit()

    if module_registry.is_enabled("notification_center"):
        from app.modules.notification_center.facade import notification_center
        from app.modules.notification_center.types import NotificationField, NotificationMessage

        delay = compute_milestone_delay_days(ms)
        stay = compute_milestone_stay_days(ms)
        extra = (body.message or "").strip()
        summary = extra or f"{current_user.full_name or current_user.username} 催办您推进节点【{ms.name}】"
        await notification_center.send(
            db,
            NotificationMessage(
                tenant_id=current_user.tenant_id,
                source="projects",
                event_type="project.milestone_nudge",
                title=f"[进度催办] {proj.name} · {ms.name}",
                summary=summary,
                recipients=[ms.owner_id],
                actor_id=current_user.id,
                channels=("in_app", "feishu_dm"),
                fields=[
                    NotificationField(label="项目", value=proj.name),
                    NotificationField(label="节点", value=ms.name),
                    NotificationField(label="计划截止", value=ms.planned_end.isoformat() if ms.planned_end else "未设"),
                    NotificationField(label="状态/停留", value=f"已停留 {stay} 天" + (f"（逾期 {delay} 天）" if delay > 0 else "")),
                ],
                link_type="project",
                link_id=str(proj.id),
                action_url=f"/management/projects/{proj.id}?tab=plan&milestone={ms.id}",
            ),
        )
    return {
        "status": "sent",
        "nudged_user_id": str(ms.owner_id),
        "last_nudged_at": now.isoformat(),
    }


@router.delete("/{project_id}/milestones/{milestone_id}")
async def delete_milestone(
    project_id: uuid.UUID,
    milestone_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, str]:
    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_admin(db, current_user, proj)
    ms = (
        await db.execute(
            select(ProjectMilestone).where(
                ProjectMilestone.id == milestone_id,
                ProjectMilestone.project_id == proj.id,
                ProjectMilestone.tenant_id == current_user.tenant_id,
                ProjectMilestone.is_deleted.is_(False),
            )
        )
    ).scalars().first()
    if not ms:
        raise HTTPException(status_code=404, detail="里程碑节点不存在")

    ms.soft_delete()
    if module_registry.is_enabled("work_items"):
        from app.modules.work_items.facade import clear_milestone_references

        await clear_milestone_references(db, tenant_id=current_user.tenant_id, milestone_id=ms.id)
    if module_registry.is_enabled("test_management"):
        from app.modules.test_management.facade import clear_milestone_testing_references

        await clear_milestone_testing_references(db, tenant_id=current_user.tenant_id, milestone_id=ms.id)
    # 清理其他节点对已删节点的依赖引用
    others = list(
        (
            await db.execute(
                select(ProjectMilestone).where(
                    ProjectMilestone.project_id == proj.id,
                    ProjectMilestone.is_deleted.is_(False),
                )
            )
        )
        .scalars()
        .all()
    )
    mid_str = str(ms.id)
    for o in others:
        deps = list(o.depends_on_ids or [])
        if mid_str in deps:
            o.depends_on_ids = [d for d in deps if d != mid_str]

    await record_project_activity(
        db,
        tenant_id=current_user.tenant_id,
        project_id=proj.id,
        actor_id=current_user.id,
        action_type="milestone_status_changed",
        target_type="milestone",
        target_id=ms.id,
        summary=f"{current_user.full_name or current_user.username} 删除了里程碑节点【{ms.name}】",
    )
    await refresh_project_metrics_cache(db, tenant_id=current_user.tenant_id, project_id=proj.id)
    await db.commit()
    return {"status": "success"}


@router.post("/{project_id}/milestones/{milestone_id}/instantiate-test")
async def instantiate_milestone_test(
    project_id: uuid.UUID,
    milestone_id: uuid.UUID,
    body: MilestoneInstantiateTestRequest,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """
    将规划期测试阶段节点（如「第一轮测试」「第二轮回归」）一键延迟实例化为测试管理模块的测试计划与执行轮次：
    - 支持自动新建 TMTestPlan + 第 1 轮、在已有 TMTestPlan 下新增第 N 轮，或绑定已有计划/轮次；
    - 自动回写 gate_binding_json 并将节点推进至进行中，后续甘特图与总览实时展示该轮用例执行率与通过率。
    """
    if not module_registry.is_enabled("test_management"):
        raise HTTPException(status_code=400, detail="测试管理模块未启用")

    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_collaborate(db, current_user, proj)

    ms = (
        await db.execute(
            select(ProjectMilestone)
            .where(
                ProjectMilestone.id == milestone_id,
                ProjectMilestone.project_id == proj.id,
                ProjectMilestone.tenant_id == current_user.tenant_id,
                ProjectMilestone.is_deleted.is_(False),
            )
            .options(selectinload(ProjectMilestone.owner))
        )
    ).scalars().first()
    if not ms:
        raise HTTPException(status_code=404, detail="里程碑节点不存在")

    from app.modules.test_management.facade import instantiate_test_from_milestone

    est_hours = (
        body.estimated_hours
        if body.estimated_hours is not None
        else (float(ms.planned_hours) if ms.planned_hours is not None else None)
    )
    try:
        inst = await instantiate_test_from_milestone(
            db,
            actor=current_user,
            project_id=proj.id,
            milestone_id=ms.id,
            milestone_name=ms.name,
            version_id=ms.version_id,
            owner_id=body.owner_id or ms.owner_id or current_user.id,
            planned_start=ms.planned_start,
            planned_end=ms.planned_end,
            planned_hours=est_hours,
            mode=body.mode,
            plan_id=body.plan_id,
            suite_id=body.suite_id,
            name=body.name,
            suite_kind=body.suite_kind,
            platforms=body.platforms,
            requirement_ids=[str(r) for r in (body.requirement_ids or [])],
            case_set_id=body.case_set_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    binding = dict(ms.gate_binding_json or {})
    binding.update(
        {
            "test_plan_id": inst.get("test_plan_id"),
            "test_plan_code": inst.get("test_plan_code"),
            "suite_id": inst.get("suite_id"),
            "suite_name": inst.get("suite_name"),
            "round_no": inst.get("round_no"),
            "instantiated_at": utc_now().isoformat(),
        }
    )
    ms.gate_binding_json = binding
    if ms.status == "pending":
        ms.status = "in_progress"
        ms.status_changed_at = utc_now()
        ms.actual_start = ms.actual_start or date.today()

    await record_project_activity(
        db,
        tenant_id=current_user.tenant_id,
        project_id=proj.id,
        actor_id=current_user.id,
        action_type="milestone_status_changed",
        target_type="milestone",
        target_id=ms.id,
        summary=(
            f"{current_user.full_name or current_user.username} 将测试阶段节点【{ms.name}】实例化绑定至 "
            f"{inst.get('test_plan_code') or '测试计划'} / {inst.get('suite_name') or '执行轮次'}"
        ),
        detail=inst,
    )
    await refresh_project_metrics_cache(db, tenant_id=current_user.tenant_id, project_id=proj.id)
    await db.commit()

    bt_map, wi_map = await load_milestones_linked_progress(
        db, tenant_id=current_user.tenant_id, project_id=proj.id, milestones=[ms]
    )
    return {
        "milestone": _serialize_milestone(ms, bound_test=bt_map.get(ms.id), wi_info=wi_map.get(ms.id)),
        "instantiated": inst,
    }
