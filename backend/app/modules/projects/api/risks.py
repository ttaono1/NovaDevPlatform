"""
项目 RAID 风险 / 阻塞 / 决策台账 API（含停留/逾期天数与 4 小时冷却一键飞书催办）
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_active_user
from app.core.database import get_async_session
from app.core.module_registry import module_registry
from app.models.base import utc_now
from app.models.project import Project
from app.models.user import User
from app.modules.projects.models import PROJECT_ROLE_RANK, ProjectRisk
from app.modules.projects.scope import (
    assert_project_collaborate,
    assert_project_view,
    get_user_project_role,
)
from app.modules.projects.service import record_project_activity, refresh_project_metrics_cache

router = APIRouter()

VALID_RISK_TYPES = ("risk", "blocker", "action", "decision")
VALID_RISK_LEVELS = ("high", "medium", "low")
VALID_RISK_STATUSES = ("open", "mitigating", "resolved", "closed")
NUDGE_COOLDOWN_HOURS = 4


class RiskCreate(BaseModel):
    item_type: str = "risk"
    title: str = Field(..., min_length=1, max_length=240)
    description: str | None = None
    level: str = "medium"
    status: str = "open"
    owner_id: uuid.UUID | None = None
    milestone_id: uuid.UUID | None = None
    sprint_id: uuid.UUID | None = None
    due_date: date | None = None
    mitigation_plan: str | None = None


class RiskUpdate(BaseModel):
    item_type: str | None = None
    title: str | None = Field(default=None, min_length=1, max_length=240)
    description: str | None = None
    level: str | None = None
    status: str | None = None
    owner_id: uuid.UUID | None = None
    milestone_id: uuid.UUID | None = None
    sprint_id: uuid.UUID | None = None
    due_date: date | None = None
    mitigation_plan: str | None = None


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


async def _get_risk(db: AsyncSession, project_id: uuid.UUID, risk_id: uuid.UUID, tenant_id: uuid.UUID) -> ProjectRisk:
    row = (
        await db.execute(
            select(ProjectRisk)
            .where(
                ProjectRisk.id == risk_id,
                ProjectRisk.project_id == project_id,
                ProjectRisk.tenant_id == tenant_id,
                ProjectRisk.is_deleted.is_(False),
            )
            .options(selectinload(ProjectRisk.owner))
        )
    ).scalars().first()
    if not row:
        raise HTTPException(status_code=404, detail="风险/阻塞记录不存在")
    return row


def _serialize_risk(r: ProjectRisk) -> dict[str, Any]:
    now = utc_now()
    today = date.today()
    ref_dt = r.created_at or now
    if ref_dt.tzinfo is None:
        ref_dt = ref_dt.replace(tzinfo=timezone.utc)
    end_dt = r.resolved_at or now
    if end_dt.tzinfo is None:
        end_dt = end_dt.replace(tzinfo=timezone.utc)
    stay_days = max(0, (end_dt - ref_dt).days)
    overdue_days = 0
    if r.status not in ("resolved", "closed") and r.due_date and today > r.due_date:
        overdue_days = (today - r.due_date).days
    return {
        "id": str(r.id),
        "project_id": str(r.project_id),
        "milestone_id": str(r.milestone_id) if r.milestone_id else None,
        "sprint_id": str(r.sprint_id) if r.sprint_id else None,
        "item_type": r.item_type,
        "title": r.title,
        "description": r.description,
        "level": r.level,
        "status": r.status,
        "owner_id": str(r.owner_id) if r.owner_id else None,
        "owner": {
            "id": str(r.owner.id),
            "username": r.owner.username,
            "full_name": r.owner.full_name,
            "avatar_url": getattr(r.owner, "avatar_url", None),
        }
        if r.owner
        else None,
        "due_date": r.due_date.isoformat() if r.due_date else None,
        "mitigation_plan": r.mitigation_plan,
        "resolved_at": r.resolved_at.isoformat() if r.resolved_at else None,
        "last_nudged_at": r.last_nudged_at.isoformat() if r.last_nudged_at else None,
        "stay_days": stay_days,
        "overdue_days": overdue_days,
        "created_at": r.created_at.isoformat() if r.created_at else None,
        "updated_at": r.updated_at.isoformat() if r.updated_at else None,
    }


@router.get("/{project_id}/risks")
async def list_project_risks(
    project_id: uuid.UUID,
    item_type: str | None = Query(None),
    status_filter: str | None = Query(None, alias="status"),
    level: str | None = Query(None),
    only_mine: bool = Query(False),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> list[dict[str, Any]]:
    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_view(db, current_user, proj)

    stmt = (
        select(ProjectRisk)
        .where(
            ProjectRisk.tenant_id == current_user.tenant_id,
            ProjectRisk.project_id == proj.id,
            ProjectRisk.is_deleted.is_(False),
        )
        .options(selectinload(ProjectRisk.owner))
    )
    if item_type:
        stmt = stmt.where(ProjectRisk.item_type == item_type)
    if status_filter:
        stmt = stmt.where(ProjectRisk.status == status_filter)
    if level:
        stmt = stmt.where(ProjectRisk.level == level)
    if only_mine:
        stmt = stmt.where(ProjectRisk.owner_id == current_user.id)
    rows = list((await db.execute(stmt.order_by(ProjectRisk.created_at.desc()))).scalars().all())
    return [_serialize_risk(r) for r in rows]


@router.get("/{project_id}/intrinsic-blockers")
async def get_project_intrinsic_blockers(
    project_id: uuid.UUID,
    only_mine: bool = Query(False),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """聚合项目实时内生阻塞（阻塞任务 + 未关 P0/P1 缺陷 + 待确认需求变更 + 排期挤压冲突）"""
    from app.modules.projects.service import build_project_master_plan

    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_view(db, current_user, proj)

    intr: dict[str, list[dict[str, Any]]] = {"blocked_tasks": [], "high_defects": [], "pending_changes": []}
    if module_registry.is_enabled("work_items"):
        try:
            from app.modules.work_items.facade import list_project_intrinsic_blockers

            intr = await list_project_intrinsic_blockers(
                db, tenant_id=current_user.tenant_id, project_id=proj.id
            )
        except Exception:
            pass

    master = await build_project_master_plan(db, project=proj)
    collisions = list(master.get("collisions") or [])

    uid_str = str(current_user.id)
    blocked_tasks = intr.get("blocked_tasks", [])
    high_defects = intr.get("high_defects", [])
    pending_changes = intr.get("pending_changes", [])
    if only_mine:
        blocked_tasks = [t for t in blocked_tasks if t.get("assignee_id") == uid_str]
        high_defects = [d for d in high_defects if uid_str in (d.get("assignee_ids") or [])]
        pending_changes = [c for c in pending_changes if c.get("owner_id") == uid_str]

    return {
        "blocked_tasks": blocked_tasks,
        "high_defects": high_defects,
        "pending_changes": pending_changes,
        "collisions": collisions,
        "total_count": len(blocked_tasks) + len(high_defects) + len(pending_changes) + len(collisions),
    }


@router.post("/{project_id}/risks", status_code=status.HTTP_201_CREATED)
async def create_project_risk(
    project_id: uuid.UUID,
    body: RiskCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_collaborate(db, current_user, proj)
    if body.item_type not in VALID_RISK_TYPES:
        raise HTTPException(status_code=400, detail="item_type 必须是 risk / blocker / action / decision")
    if body.level not in VALID_RISK_LEVELS:
        raise HTTPException(status_code=400, detail="level 必须是 high / medium / low")
    if body.status not in VALID_RISK_STATUSES:
        raise HTTPException(status_code=400, detail="status 必须是 open / mitigating / resolved / closed")

    owner_id = current_user.id
    if body.owner_id:
        valid_owner = (
            await db.execute(select(User.id).where(User.id == body.owner_id, User.tenant_id == current_user.tenant_id))
        ).scalar_one_or_none()
        if not valid_owner:
            raise HTTPException(status_code=404, detail="指定的风险责任人不存在")
        owner_id = valid_owner

    risk = ProjectRisk(
        tenant_id=current_user.tenant_id,
        project_id=proj.id,
        milestone_id=body.milestone_id,
        sprint_id=body.sprint_id,
        item_type=body.item_type,
        title=body.title.strip(),
        description=body.description,
        level=body.level,
        status=body.status,
        owner_id=owner_id,
        due_date=body.due_date,
        mitigation_plan=body.mitigation_plan,
        resolved_at=utc_now() if body.status in ("resolved", "closed") else None,
        created_by_id=current_user.id,
    )
    db.add(risk)
    await db.flush()
    await record_project_activity(
        db,
        tenant_id=current_user.tenant_id,
        project_id=proj.id,
        actor_id=current_user.id,
        action_type="risk_updated",
        target_type="risk",
        target_id=risk.id,
        summary=f"{current_user.full_name or current_user.username} 登记了 {risk.level.upper()} {risk.item_type}：【{risk.title}】",
        detail={"action": "created", "level": risk.level, "status": risk.status},
    )
    await refresh_project_metrics_cache(db, tenant_id=current_user.tenant_id, project_id=proj.id)
    await db.commit()
    loaded = await _get_risk(db, proj.id, risk.id, current_user.tenant_id)
    return _serialize_risk(loaded)


@router.put("/{project_id}/risks/{risk_id}")
async def update_project_risk(
    project_id: uuid.UUID,
    risk_id: uuid.UUID,
    body: RiskUpdate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_collaborate(db, current_user, proj)
    risk = await _get_risk(db, proj.id, risk_id, current_user.tenant_id)

    data = body.model_dump(exclude_unset=True)
    if "item_type" in data and data["item_type"] not in VALID_RISK_TYPES:
        raise HTTPException(status_code=400, detail="非法 item_type")
    if "level" in data and data["level"] not in VALID_RISK_LEVELS:
        raise HTTPException(status_code=400, detail="非法 level")
    if "status" in data and data["status"] not in VALID_RISK_STATUSES:
        raise HTTPException(status_code=400, detail="非法 status")
    if "owner_id" in data and data["owner_id"] is not None:
        valid_owner = (
            await db.execute(select(User.id).where(User.id == data["owner_id"], User.tenant_id == current_user.tenant_id))
        ).scalar_one_or_none()
        if not valid_owner:
            raise HTTPException(status_code=404, detail="指定的风险责任人不存在")

    old_status = risk.status
    for k, v in data.items():
        if k == "title" and v is not None:
            setattr(risk, k, v.strip())
        else:
            setattr(risk, k, v)
    if "status" in data:
        if data["status"] in ("resolved", "closed"):
            risk.resolved_at = risk.resolved_at or utc_now()
        else:
            risk.resolved_at = None

    await record_project_activity(
        db,
        tenant_id=current_user.tenant_id,
        project_id=proj.id,
        actor_id=current_user.id,
        action_type="risk_updated",
        target_type="risk",
        target_id=risk.id,
        summary=f"{current_user.full_name or current_user.username} 更新风险【{risk.title}】状态 {old_status} → {risk.status}",
        detail={"before_status": old_status, "after_status": risk.status, "level": risk.level},
    )
    await refresh_project_metrics_cache(db, tenant_id=current_user.tenant_id, project_id=proj.id)
    await db.commit()
    loaded = await _get_risk(db, proj.id, risk.id, current_user.tenant_id)
    return _serialize_risk(loaded)


@router.delete("/{project_id}/risks/{risk_id}")
async def delete_project_risk(
    project_id: uuid.UUID,
    risk_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_collaborate(db, current_user, proj)
    risk = await _get_risk(db, proj.id, risk_id, current_user.tenant_id)
    role = await get_user_project_role(db, current_user, proj)
    is_admin = role == "superuser" or PROJECT_ROLE_RANK.get(role or "", 0) >= PROJECT_ROLE_RANK["project_admin"]
    if not is_admin and risk.created_by_id != current_user.id:
        raise HTTPException(status_code=403, detail="仅项目管理员或登记人可删除风险记录")
    risk.is_deleted = True
    risk.deleted_at = utc_now()
    await refresh_project_metrics_cache(db, tenant_id=current_user.tenant_id, project_id=proj.id)
    await db.commit()
    return {"status": "deleted", "id": str(risk.id)}


@router.post("/{project_id}/risks/{risk_id}/nudge")
async def nudge_project_risk(
    project_id: uuid.UUID,
    risk_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """一键飞书催办风险/阻塞责任人（同风险 4 小时冷却防骚扰）"""
    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_collaborate(db, current_user, proj)
    risk = await _get_risk(db, proj.id, risk_id, current_user.tenant_id)

    now = utc_now()
    if risk.last_nudged_at:
        last_dt = risk.last_nudged_at
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=timezone.utc)
        if now - last_dt < timedelta(hours=NUDGE_COOLDOWN_HOURS):
            wait_min = int((timedelta(hours=NUDGE_COOLDOWN_HOURS) - (now - last_dt)).total_seconds() // 60) + 1
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"该风险在 4 小时内已催办过，请 {wait_min} 分钟后再试",
            )

    recipient_id = risk.owner_id or proj.owner_id or current_user.id
    if module_registry.is_enabled("notification_center") and recipient_id:
        from app.modules.notification_center.facade import notification_center
        from app.modules.notification_center.types import NotificationField, NotificationMessage

        await notification_center.send(
            db,
            NotificationMessage(
                tenant_id=current_user.tenant_id,
                source="projects",
                event_type="project.risk_nudged",
                title=f"[风险催办] {proj.name} · {risk.title}",
                summary=f"{current_user.full_name or current_user.username} 催办您尽快推进风险/阻塞项处理",
                recipients=[recipient_id],
                actor_id=current_user.id,
                channels=("in_app", "feishu_dm"),
                fields=[
                    NotificationField(label="项目", value=proj.name),
                    NotificationField(label="类型 / 级别", value=f"{risk.item_type} / {risk.level.upper()}"),
                    NotificationField(label="截止日期", value=risk.due_date.isoformat() if risk.due_date else "未设定"),
                ],
                link_type="project",
                link_id=str(proj.id),
                action_url=f"/management/projects/{proj.id}?tab=docs",
            ),
        )
    risk.last_nudged_at = now
    await db.commit()
    return {"status": "nudged", "last_nudged_at": now.isoformat()}
