"""
项目管理核心 API（Phase A 加固与现代化升级）

- 100% 兼容旧 GET/POST/PUT/DELETE /projects 契约与 webtmux 影子同步容错；
- 强制多租户隔离（tenant_id）、软删除过滤（is_deleted=False）、RBAC 权限码与 ProjectScopeResolver；
- 列表读取 metrics_cache_json + 批量角色/星标查询，严禁逐行 N+1；
- 提供：模板管理、星标收藏、归档/暂停/恢复、基线锁定、健康灯覆写、5 秒 AI 作战简报、
  三轨树形甘特、质量门禁配置 UI、确定性自动化选项、本项目我的待办。
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import check_permission, get_current_active_user
from app.core.database import get_async_session
from app.core.event_bus import event_bus
from app.core.module_registry import module_registry
from app.models.base import utc_now
from app.models.project import Project, ProjectStatus
from app.models.requirement_document import RequirementDocument
from app.models.user import User
from app.models.version import Version
from app.modules.projects.events import ProjectAccessChangedEvent, ProjectMetricsDirtyEvent
from app.modules.projects.facade import get_visible_project_ids
from app.modules.projects.models import ProjectFavorite, ProjectMember, ProjectMilestone, ProjectSprint, ProjectTemplate
from app.modules.projects.schemas import (
    ProjectBaselineLockRequest,
    ProjectHealthOverrideRequest,
    ProjectQualityGateUpdate,
    ProjectSaveAsTemplateRequest,
    ProjectTemplateCreate,
)
from app.modules.projects.scope import (
    assert_project_admin,
    assert_project_view,
    get_user_project_role,
    get_user_project_roles_batch,
    is_project_frozen,
)
from app.modules.projects.service import (
    apply_template_to_project,
    build_project_master_plan,
    ensure_system_templates,
    get_project_executive_brief,
    record_project_activity,
    refresh_project_metrics_cache,
    sync_members_from_legacy_lead_ids,
)
from app.schemas.project import ProjectCreate, ProjectRead, ProjectUpdate
from app.services.webtmux_client import webtmux_client
from app.services.webtmux_sync import upsert_shadow_project

logger = logging.getLogger(__name__)

router = APIRouter()


_webtmux_sync_task: asyncio.Task[None] | None = None
_webtmux_last_sync_ts: float = 0.0


async def _bg_sync_webtmux_projects() -> None:
    from app.core.database import async_session_factory

    try:
        items = await webtmux_client.list_projects()
        if not items:
            return
        async with async_session_factory() as bg_db:
            for item in items:
                await _sync_shadow_project(bg_db, item)
    except Exception:
        logger.debug("后台 webtmux 影子项目同步跳过", exc_info=True)


def _trigger_webtmux_shadow_sync() -> None:
    global _webtmux_sync_task, _webtmux_last_sync_ts
    if not webtmux_client.enabled:
        return
    now = time.monotonic()
    if now - _webtmux_last_sync_ts < 30.0:
        return
    if _webtmux_sync_task is not None and not _webtmux_sync_task.done():
        return
    _webtmux_last_sync_ts = now
    try:
        _webtmux_sync_task = asyncio.get_running_loop().create_task(_bg_sync_webtmux_projects())
    except RuntimeError:
        pass


async def _sync_shadow_project(db: AsyncSession, item: Any) -> None:
    try:
        await upsert_shadow_project(db, item)
    except Exception:
        logger.warning("影子同步项目失败，跳过 (webtmux_id=%s)", getattr(item, "id", "?"), exc_info=True)
        await db.rollback()


def _parse_date_str(raw: str | None) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(str(raw).strip()[:10])
    except ValueError:
        return None


def _serialize_project(
    proj: Project,
    *,
    is_favorite: bool = False,
    current_user_role: str | None = None,
) -> dict[str, Any]:
    data = ProjectRead.model_validate(proj).model_dump()
    data["is_favorite"] = is_favorite
    data["current_user_role"] = current_user_role
    data["health_reasons_json"] = list(proj.health_reasons_json or [])
    data["metrics_cache_json"] = dict(proj.metrics_cache_json or {})
    data["bound_automation_json"] = dict(proj.bound_automation_json or {})
    data["automation_config_json"] = dict(proj.automation_config_json or {})
    return data


async def _load_project_or_404(
    db: AsyncSession,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID,
) -> Project:
    stmt = (
        select(Project)
        .where(
            Project.id == project_id,
            Project.tenant_id == tenant_id,
            Project.is_deleted.is_(False),
        )
        .options(
            selectinload(Project.created_by),
            selectinload(Project.updated_by),
            selectinload(Project.project_managers),
            selectinload(Project.product_owners),
            selectinload(Project.dev_leads),
            selectinload(Project.test_leads),
        )
    )
    proj = (await db.execute(stmt)).scalars().first()
    if not proj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在")
    return proj


# ===================== 静态路径（务必在 /{project_id} 之前） =====================

@router.get("/templates")
async def list_project_templates(
    current_user: User = Depends(check_permission("mgmt:project:view")),
    db: AsyncSession = Depends(get_async_session),
) -> list[dict[str, Any]]:
    """获取当前租户全部项目模板（首次自动幂等初始化 4 套内置模板）"""
    templates = await ensure_system_templates(db, current_user.tenant_id)
    await db.commit()
    return [
        {
            "id": str(t.id),
            "name": t.name,
            "description": t.description,
            "management_mode": t.management_mode,
            "is_system": t.is_system,
            "milestones_count": len(t.default_milestones_json or []),
            "default_milestones_json": t.default_milestones_json or [],
            "default_gate_config_json": t.default_gate_config_json or {},
            "default_checklist_json": t.default_checklist_json or [],
            "default_automation_json": t.default_automation_json or {},
            "created_at": t.created_at.isoformat() if t.created_at else None,
        }
        for t in templates
    ]


@router.post("/templates", status_code=status.HTTP_201_CREATED)
async def create_project_template(
    body: ProjectTemplateCreate,
    current_user: User = Depends(check_permission("mgmt:project:edit")),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    tpl = ProjectTemplate(
        tenant_id=current_user.tenant_id,
        name=body.name.strip(),
        description=body.description,
        management_mode=body.management_mode,
        is_system=False,
        default_milestones_json=body.default_milestones_json,
        default_gate_config_json=body.default_gate_config_json,
        default_checklist_json=body.default_checklist_json,
        default_automation_json=body.default_automation_json,
        created_by_id=current_user.id,
    )
    db.add(tpl)
    await db.commit()
    await db.refresh(tpl)
    return {"id": str(tpl.id), "name": tpl.name, "management_mode": tpl.management_mode}


@router.delete("/templates/{template_id}")
async def delete_project_template(
    template_id: uuid.UUID,
    current_user: User = Depends(check_permission("mgmt:project:edit")),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, str]:
    tpl = (
        await db.execute(
            select(ProjectTemplate).where(
                ProjectTemplate.id == template_id,
                ProjectTemplate.tenant_id == current_user.tenant_id,
                ProjectTemplate.is_deleted.is_(False),
            )
        )
    ).scalars().first()
    if not tpl:
        raise HTTPException(status_code=404, detail="模板不存在")
    if tpl.is_system and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="系统内置模板不可删除")
    tpl.soft_delete()
    await db.commit()
    return {"status": "success"}


@router.get("/automation-options")
async def list_bindable_automation_options(
    current_user: User = Depends(check_permission("mgmt:project:view")),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """供项目/版本「确定性可选绑定自动化」选择器拉取可选接口测试计划与 UI 自动化任务"""
    visible_pids = await get_visible_project_ids(db, current_user, module="projects", action="read")
    api_plans: list[dict[str, Any]] = []
    ui_tasks: list[dict[str, Any]] = []
    ui_comparisons: list[dict[str, Any]] = []

    if module_registry.is_enabled("api_testing"):
        from app.modules.api_testing.facade import list_selectable_api_plans

        api_plans = await list_selectable_api_plans(
            db, tenant_id=current_user.tenant_id, visible_project_ids=visible_pids
        )
    if module_registry.is_enabled("ui_testing"):
        from app.modules.ui_testing.facade import list_selectable_ui_targets

        ui_data = await list_selectable_ui_targets(
            db, tenant_id=current_user.tenant_id, visible_project_ids=visible_pids
        )
        ui_tasks = ui_data.get("ui_tasks", [])
        ui_comparisons = ui_data.get("ui_comparisons", [])

    return {
        "api_plans": api_plans,
        "ui_tasks": ui_tasks,
        "ui_comparisons": ui_comparisons,
    }


# ===================== 项目列表与 CRUD =====================

@router.get("", response_model=list[ProjectRead])
async def list_projects(
    skip: int = 0,
    limit: int = 1000,
    scope: str | None = Query(None, description="快捷视角: mine / active / risk / favorite / archived / all"),
    health: str | None = Query(None, description="健康灯筛选: green / yellow / red"),
    keyword: str | None = Query(None, description="名称/编码关键词"),
    include_archived: bool = Query(True, description="是否包含归档项目（默认兼容老选择器全量返回）"),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> list[dict[str, Any]]:
    """获取当前用户可见项目列表（租户隔离 + ProjectScopeResolver + 星标优先 + 快照零 N+1）"""
    _trigger_webtmux_shadow_sync()

    visible_ids = await get_visible_project_ids(db, current_user, module="projects", action="read")
    stmt = (
        select(Project)
        .where(
            Project.tenant_id == current_user.tenant_id,
            Project.is_deleted.is_(False),
        )
        .options(
            selectinload(Project.created_by),
            selectinload(Project.updated_by),
            selectinload(Project.project_managers),
            selectinload(Project.product_owners),
            selectinload(Project.dev_leads),
            selectinload(Project.test_leads),
        )
    )
    if visible_ids is not None:
        if not visible_ids:
            return []
        stmt = stmt.where(Project.id.in_(visible_ids))

    if scope == "archived":
        stmt = stmt.where(Project.status.in_([ProjectStatus.ARCHIVED, ProjectStatus.TERMINATED]))
    elif scope == "active":
        stmt = stmt.where(Project.status.in_([ProjectStatus.NEW, ProjectStatus.PLANNED, ProjectStatus.IN_PROGRESS]))
    elif scope == "risk":
        stmt = stmt.where(
            Project.health_status.in_(["yellow", "red"]),
            Project.status.notin_([ProjectStatus.ARCHIVED, ProjectStatus.TERMINATED]),
        )
    elif not include_archived:
        stmt = stmt.where(Project.status.notin_([ProjectStatus.ARCHIVED, ProjectStatus.TERMINATED]))

    if health in ("green", "yellow", "red"):
        stmt = stmt.where(Project.health_status == health)

    if keyword and keyword.strip():
        kw = f"%{keyword.strip()}%"
        stmt = stmt.where((Project.name.ilike(kw)) | (Project.code.ilike(kw)))

    stmt = stmt.order_by(Project.created_at.desc()).offset(skip).limit(limit)
    projects = list((await db.execute(stmt)).scalars().all())
    if not projects:
        return []

    pids = [p.id for p in projects]
    fav_ids = set(
        (
            await db.execute(
                select(ProjectFavorite.project_id).where(
                    ProjectFavorite.tenant_id == current_user.tenant_id,
                    ProjectFavorite.user_id == current_user.id,
                    ProjectFavorite.project_id.in_(pids),
                )
            )
        )
        .scalars()
        .all()
    )
    role_map = await get_user_project_roles_batch(db, current_user, projects)

    if scope == "favorite":
        projects = [p for p in projects if p.id in fav_ids]
    elif scope == "mine":
        projects = [p for p in projects if role_map.get(p.id) is not None or p.owner_id == current_user.id]

    # 星标项目自然置顶，其余保持创建时间倒序
    projects.sort(key=lambda p: (0 if p.id in fav_ids else 1))

    # 对从未刷新过缓存的历史项目改为异步后台初始化，杜绝 GET /projects 同步阻塞（从 5s+ 降至 <200ms）
    stale_ids = [p.id for p in projects if p.metrics_refreshed_at is None][:15]
    for spid in stale_ids:
        event_bus.publish_background(
            ProjectMetricsDirtyEvent(tenant_id=current_user.tenant_id, project_id=spid, trigger="lazy_list_init")
        )

    return [
        _serialize_project(p, is_favorite=(p.id in fav_ids), current_user_role=role_map.get(p.id))
        for p in projects
    ]


@router.post("", response_model=ProjectRead, status_code=status.HTTP_201_CREATED)
async def create_project(
    project: ProjectCreate,
    current_user: User = Depends(check_permission("mgmt:project:edit")),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """创建项目（支持从模板一键生成 DAG 里程碑，自动赋予创建人 project_owner）"""
    dup_name = (
        await db.execute(
            select(Project.id).where(
                Project.tenant_id == current_user.tenant_id,
                Project.is_deleted.is_(False),
                Project.name == project.name,
            )
        )
    ).first()
    if dup_name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="项目名已存在")

    dup_code = (
        await db.execute(
            select(Project.id).where(
                Project.tenant_id == current_user.tenant_id,
                Project.is_deleted.is_(False),
                Project.code == project.code,
            )
        )
    ).first()
    if dup_code:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="项目编码已存在")

    p_start = project.planned_start_date or _parse_date_str(project.start_date)
    p_end = project.planned_end_date or _parse_date_str(project.end_date)
    start_str = project.start_date or (p_start.isoformat() if p_start else None)
    end_str = project.end_date or (p_end.isoformat() if p_end else None)

    tpl: ProjectTemplate | None = None
    mgmt_mode = project.management_mode
    if project.template_id:
        tpl = (
            await db.execute(
                select(ProjectTemplate).where(
                    ProjectTemplate.id == project.template_id,
                    ProjectTemplate.tenant_id == current_user.tenant_id,
                    ProjectTemplate.is_deleted.is_(False),
                )
            )
        ).scalars().first()
        if tpl and not mgmt_mode:
            mgmt_mode = tpl.management_mode

    db_project = Project(
        tenant_id=current_user.tenant_id,
        name=project.name,
        code=project.code,
        description=project.description,
        owner_id=current_user.id,
        created_by_id=current_user.id,
        duration=project.duration,
        start_date=start_str,
        end_date=end_str,
        planned_start_date=p_start,
        planned_end_date=p_end,
        status=project.status,
        priority=project.priority,
        product_module=project.product_module,
        product_category=project.product_category,
        related_requirements=project.related_requirements,
        is_reviewed=project.is_reviewed,
        management_mode=mgmt_mode or "scrum",
        visibility=project.visibility if project.visibility in ("open", "members_only") else "open",
        progress_mode=project.progress_mode or "auto_milestone",
        progress_pct=project.progress_pct or 0,
        template_id=tpl.id if tpl else None,
        actual_start_date=date.today() if project.status == ProjectStatus.IN_PROGRESS else None,
    )

    if project.project_manager_ids:
        res = await db.execute(select(User).where(User.id.in_(project.project_manager_ids), User.tenant_id == current_user.tenant_id))
        db_project.project_managers = list(res.scalars().all())
    if project.product_owner_ids:
        res = await db.execute(select(User).where(User.id.in_(project.product_owner_ids), User.tenant_id == current_user.tenant_id))
        db_project.product_owners = list(res.scalars().all())
    if project.dev_lead_ids:
        res = await db.execute(select(User).where(User.id.in_(project.dev_lead_ids), User.tenant_id == current_user.tenant_id))
        db_project.dev_leads = list(res.scalars().all())
    if project.test_lead_ids:
        res = await db.execute(select(User).where(User.id.in_(project.test_lead_ids), User.tenant_id == current_user.tenant_id))
        db_project.test_leads = list(res.scalars().all())

    db.add(db_project)
    await db.flush()

    # 同步写入 project_members（创建人自动成为 project_owner）
    await sync_members_from_legacy_lead_ids(
        db,
        db_project,
        owner_id=current_user.id,
        pm_ids=project.project_manager_ids,
        po_ids=project.product_owner_ids,
        dev_ids=project.dev_lead_ids,
        test_ids=project.test_lead_ids,
        actor_id=current_user.id,
    )

    # 套用项目模板里程碑（可选同步初始化默认首发版本 v1.0.0 与首期迭代 Sprint 1）
    if tpl and project.apply_template_milestones:
        await apply_template_to_project(
            db,
            project=db_project,
            template=tpl,
            actor_id=current_user.id,
            init_default_containers=bool(project.init_default_containers),
        )

    await record_project_activity(
        db,
        tenant_id=current_user.tenant_id,
        project_id=db_project.id,
        actor_id=current_user.id,
        action_type="project_created",
        target_type="project",
        target_id=db_project.id,
        summary=f"{current_user.full_name or current_user.username} 创建了项目【{db_project.name}】"
        + (f"（套用模板：{tpl.name}）" if tpl else ""),
    )
    await refresh_project_metrics_cache(db, tenant_id=current_user.tenant_id, project_id=db_project.id)
    await db.commit()

    await event_bus.publish(
        ProjectAccessChangedEvent(
            tenant_id=current_user.tenant_id,
            project_id=db_project.id,
            reason="project_created",
            clear_all_tenant=True,
            affected_user_ids=(current_user.id,),
        )
    )

    reloaded = await _load_project_or_404(db, db_project.id, current_user.tenant_id)
    role = await get_user_project_role(db, current_user, reloaded)
    return _serialize_project(reloaded, is_favorite=False, current_user_role=role)


@router.get("/{project_id}", response_model=ProjectRead)
async def get_project(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    proj = await _load_project_or_404(db, project_id, current_user.tenant_id)
    role = await assert_project_view(db, current_user, proj)
    fav = (
        await db.execute(
            select(ProjectFavorite.id).where(
                ProjectFavorite.tenant_id == current_user.tenant_id,
                ProjectFavorite.project_id == proj.id,
                ProjectFavorite.user_id == current_user.id,
            )
        )
    ).first()
    return _serialize_project(proj, is_favorite=bool(fav), current_user_role=role)


@router.put("/{project_id}", response_model=ProjectRead)
async def update_project(
    project_id: uuid.UUID,
    project_in: ProjectUpdate,
    current_user: User = Depends(check_permission("mgmt:project:edit")),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    proj = await _load_project_or_404(db, project_id, current_user.tenant_id)
    update_data = project_in.model_dump(exclude_unset=True)

    # 归档/终止/恢复操作仅限 Owner 或超管；普通治理修改需 project_admin+
    new_status = update_data.get("status")
    is_lifecycle_freeze = new_status in (ProjectStatus.ARCHIVED, ProjectStatus.TERMINATED, ProjectStatus.SUSPENDED)
    is_unarchive = is_project_frozen(proj) and new_status is not None and new_status not in (
        ProjectStatus.ARCHIVED,
        ProjectStatus.TERMINATED,
    )
    await assert_project_admin(
        db,
        current_user,
        proj,
        require_owner=(is_lifecycle_freeze or is_unarchive),
        allow_frozen=is_unarchive,
    )

    if "code" in update_data and update_data["code"] and update_data["code"] != proj.code:
        dup = (
            await db.execute(
                select(Project.id).where(
                    Project.tenant_id == current_user.tenant_id,
                    Project.is_deleted.is_(False),
                    Project.code == update_data["code"],
                    Project.id != proj.id,
                )
            )
        ).first()
        if dup:
            raise HTTPException(status_code=400, detail="项目编码已存在")

    # 若新计划结束日晚于已锁定基线，强制要求填写变更原因
    schedule_reason = update_data.pop("schedule_change_reason", None)
    new_planned_end = update_data.get("planned_end_date") or (
        _parse_date_str(update_data.get("end_date")) if "end_date" in update_data else None
    )
    old_planned_end = proj.planned_end_date
    if (
        new_planned_end
        and proj.baseline_end_date
        and new_planned_end > proj.baseline_end_date
        and new_planned_end != old_planned_end
    ):
        if not (schedule_reason or "").strip():
            raise HTTPException(
                status_code=400,
                detail="调整后的计划结束日期晚于锁定基线，请填写变更原因",
            )
        slip_days = (new_planned_end - proj.baseline_end_date).days
        await record_project_activity(
            db,
            tenant_id=current_user.tenant_id,
            project_id=proj.id,
            actor_id=current_user.id,
            action_type="schedule_changed",
            target_type="project",
            target_id=proj.id,
            summary=f"{current_user.full_name or current_user.username} 调整项目结束日 {old_planned_end} → {new_planned_end}（超基线 {slip_days} 天），原因：{schedule_reason.strip()}",
            detail={
                "before": old_planned_end.isoformat() if old_planned_end else None,
                "after": new_planned_end.isoformat(),
                "baseline_end": proj.baseline_end_date.isoformat(),
                "slip_days": slip_days,
                "reason": schedule_reason.strip(),
            },
        )

    # 兼容新旧日期双向同步
    if "planned_start_date" in update_data and "start_date" not in update_data:
        update_data["start_date"] = (
            update_data["planned_start_date"].isoformat() if update_data["planned_start_date"] else None
        )
    elif "start_date" in update_data and "planned_start_date" not in update_data:
        update_data["planned_start_date"] = _parse_date_str(update_data["start_date"])

    if "planned_end_date" in update_data and "end_date" not in update_data:
        update_data["end_date"] = (
            update_data["planned_end_date"].isoformat() if update_data["planned_end_date"] else None
        )
    elif "end_date" in update_data and "planned_end_date" not in update_data:
        update_data["planned_end_date"] = _parse_date_str(update_data["end_date"])

    old_status = proj.status.value if hasattr(proj.status, "value") else str(proj.status)

    pm_ids = update_data.pop("project_manager_ids", None)
    po_ids = update_data.pop("product_owner_ids", None)
    dev_ids = update_data.pop("dev_lead_ids", None)
    test_ids = update_data.pop("test_lead_ids", None)

    for k, v in update_data.items():
        setattr(proj, k, v)
    proj.updated_by_id = current_user.id

    if "automation_config_json" in update_data or "bound_automation_json" in update_data:
        await record_project_activity(
            db,
            tenant_id=current_user.tenant_id,
            project_id=proj.id,
            actor_id=current_user.id,
            action_type="gate_config_changed",
            target_type="project",
            target_id=proj.id,
            summary=f"{current_user.full_name or current_user.username} 更新了项目自动化规则或绑定配置",
            detail={
                "automation_config": update_data.get("automation_config_json"),
                "bound_automation": update_data.get("bound_automation_json"),
            },
        )

    # 状态自动回写实际起止日并记审计
    if new_status is not None:
        new_st_str = new_status.value if hasattr(new_status, "value") else str(new_status)
        if new_st_str == "in_progress" and not proj.actual_start_date:
            proj.actual_start_date = date.today()
        if new_st_str == "published" and not proj.actual_end_date:
            proj.actual_end_date = date.today()
        if new_st_str != old_status:
            await record_project_activity(
                db,
                tenant_id=current_user.tenant_id,
                project_id=proj.id,
                actor_id=current_user.id,
                action_type="project_status_changed",
                target_type="project",
                target_id=proj.id,
                summary=f"{current_user.full_name or current_user.username} 将项目状态从 {old_status} 调整为 {new_st_str}",
                detail={"before": old_status, "after": new_st_str},
            )

    # 多选领队同步更新
    if pm_ids is not None:
        proj.project_managers = list(
            (await db.execute(select(User).where(User.id.in_(pm_ids), User.tenant_id == current_user.tenant_id))).scalars().all()
        )
    if po_ids is not None:
        proj.product_owners = list(
            (await db.execute(select(User).where(User.id.in_(po_ids), User.tenant_id == current_user.tenant_id))).scalars().all()
        )
    if dev_ids is not None:
        proj.dev_leads = list(
            (await db.execute(select(User).where(User.id.in_(dev_ids), User.tenant_id == current_user.tenant_id))).scalars().all()
        )
    if test_ids is not None:
        proj.test_leads = list(
            (await db.execute(select(User).where(User.id.in_(test_ids), User.tenant_id == current_user.tenant_id))).scalars().all()
        )

    affected_uids: list[uuid.UUID] = []
    if any(x is not None for x in (pm_ids, po_ids, dev_ids, test_ids)):
        affected_uids = await sync_members_from_legacy_lead_ids(
            db,
            proj,
            owner_id=proj.owner_id,
            pm_ids=pm_ids,
            po_ids=po_ids,
            dev_ids=dev_ids,
            test_ids=test_ids,
            actor_id=current_user.id,
        )

    await refresh_project_metrics_cache(db, tenant_id=current_user.tenant_id, project_id=proj.id)
    await db.commit()

    if affected_uids:
        await event_bus.publish(
            ProjectAccessChangedEvent(
                tenant_id=current_user.tenant_id,
                project_id=proj.id,
                reason="legacy_leads_updated",
                affected_user_ids=tuple(affected_uids),
            )
        )

    reloaded = await _load_project_or_404(db, proj.id, current_user.tenant_id)
    role = await get_user_project_role(db, current_user, reloaded)
    return _serialize_project(reloaded, current_user_role=role)


@router.get("/{project_id}/delete-check")
async def check_project_delete_impact(
    project_id: uuid.UUID,
    current_user: User = Depends(check_permission("mgmt:project:delete")),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """软删除前返回关联资产影响汇总，防误删"""
    proj = await _load_project_or_404(db, project_id, current_user.tenant_id)
    await assert_project_admin(db, current_user, proj, require_owner=True, allow_frozen=True)

    ms_cnt = int(
        (
            await db.scalar(
                select(func.count(ProjectMilestone.id)).where(
                    ProjectMilestone.project_id == proj.id,
                    ProjectMilestone.is_deleted.is_(False),
                )
            )
        )
        or 0
    )
    ver_cnt = int(
        (
            await db.scalar(
                select(func.count(Version.id)).where(
                    Version.project_id == proj.id,
                    Version.is_deleted.is_(False),
                )
            )
        )
        or 0
    )
    mc = proj.metrics_cache_json or {}
    return {
        "project_id": str(proj.id),
        "project_name": proj.name,
        "milestones_count": ms_cnt,
        "versions_count": ver_cnt,
        "requirements_count": int((mc.get("requirements") or {}).get("total", 0) or 0),
        "tasks_count": int((mc.get("tasks") or {}).get("total", 0) or 0),
        "open_defects_count": int((mc.get("defects") or {}).get("open", 0) or 0),
        "test_plans_count": int((mc.get("testing") or {}).get("plan_count", 0) or 0),
        "soft_delete_note": "删除仅软删除项目主记录，关联历史工作项与测试资产不会物理销毁",
    }


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(
    project_id: uuid.UUID,
    current_user: User = Depends(check_permission("mgmt:project:delete")),
    db: AsyncSession = Depends(get_async_session),
) -> None:
    """软删除项目（仅限 project_owner 或超管，绝不物理销毁关联资产）"""
    proj = await _load_project_or_404(db, project_id, current_user.tenant_id)
    await assert_project_admin(db, current_user, proj, require_owner=True, allow_frozen=True)
    proj.soft_delete()
    proj.updated_by_id = current_user.id
    await record_project_activity(
        db,
        tenant_id=current_user.tenant_id,
        project_id=proj.id,
        actor_id=current_user.id,
        action_type="project_status_changed",
        target_type="project",
        target_id=proj.id,
        summary=f"{current_user.full_name or current_user.username} 软删除了项目【{proj.name}】",
    )
    await db.commit()
    await event_bus.publish(
        ProjectAccessChangedEvent(
            tenant_id=current_user.tenant_id,
            project_id=proj.id,
            reason="project_deleted",
            clear_all_tenant=True,
        )
    )


# ===================== 星标收藏 / 基线锁定 / 健康度覆写 / 存为模板 =====================

@router.post("/{project_id}/favorite")
async def toggle_project_favorite(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    proj = await _load_project_or_404(db, project_id, current_user.tenant_id)
    await assert_project_view(db, current_user, proj)
    existing = (
        await db.execute(
            select(ProjectFavorite).where(
                ProjectFavorite.tenant_id == current_user.tenant_id,
                ProjectFavorite.project_id == proj.id,
                ProjectFavorite.user_id == current_user.id,
            )
        )
    ).scalars().first()
    if existing:
        await db.delete(existing)
        is_fav = False
    else:
        db.add(
            ProjectFavorite(
                tenant_id=current_user.tenant_id,
                project_id=proj.id,
                user_id=current_user.id,
            )
        )
        is_fav = True
    await db.commit()
    return {"project_id": str(proj.id), "is_favorite": is_fav}


@router.post("/{project_id}/lock-baseline")
async def lock_project_baseline(
    project_id: uuid.UUID,
    body: ProjectBaselineLockRequest,
    current_user: User = Depends(check_permission("mgmt:project:edit")),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """锁定或重设项目及全量里程碑排期基线（重设已锁基线强制写原因进审计）"""
    proj = await _load_project_or_404(db, project_id, current_user.tenant_id)
    await assert_project_admin(db, current_user, proj)

    already_locked = proj.baseline_locked_at is not None
    if already_locked and not body.reset_existing:
        raise HTTPException(status_code=400, detail="项目基线已锁定，如需调整请勾选重设基线并填写原因")
    if already_locked and not (body.reason or "").strip():
        raise HTTPException(status_code=400, detail="重设已锁定基线必须填写变更原因")

    old_baseline = proj.baseline_end_date
    if body.planned_end_date:
        proj.planned_end_date = body.planned_end_date
        proj.end_date = body.planned_end_date.isoformat()

    milestones = list(
        (
            await db.execute(
                select(ProjectMilestone).where(
                    ProjectMilestone.tenant_id == current_user.tenant_id,
                    ProjectMilestone.project_id == proj.id,
                    ProjectMilestone.is_deleted.is_(False),
                )
            )
        )
        .scalars()
        .all()
    )
    ms_locked = 0
    for m in milestones:
        if m.planned_end and (body.reset_existing or m.baseline_end is None):
            m.baseline_end = m.planned_end
            ms_locked += 1

    # 同步锁定该项目下版本的发版基线日期
    versions = list(
        (
            await db.execute(
                select(Version).where(
                    Version.tenant_id == current_user.tenant_id,
                    Version.project_id == proj.id,
                    Version.is_deleted.is_(False),
                )
            )
        )
        .scalars()
        .all()
    )
    ver_locked = 0
    for v in versions:
        if v.target_release_date and (body.reset_existing or v.baseline_release_date is None):
            v.baseline_release_date = v.target_release_date
            ver_locked += 1

    if not proj.planned_end_date and milestones:
        ends = [m.planned_end for m in milestones if m.planned_end]
        if ends:
            proj.planned_end_date = max(ends)
            proj.end_date = proj.planned_end_date.isoformat()

    proj.baseline_end_date = proj.planned_end_date
    proj.baseline_locked_at = utc_now()

    action_type = "baseline_reset" if already_locked else "baseline_locked"
    await record_project_activity(
        db,
        tenant_id=current_user.tenant_id,
        project_id=proj.id,
        actor_id=current_user.id,
        action_type=action_type,
        target_type="project",
        target_id=proj.id,
        summary=f"{current_user.full_name or current_user.username} {'重设' if already_locked else '锁定'}了项目基线"
        + (f"（基线日 {proj.baseline_end_date}，锁定 {ms_locked} 个里程碑）" if proj.baseline_end_date else f"（锁定 {ms_locked} 个里程碑）")
        + (f"，原因：{body.reason.strip()}" if body.reason else ""),
        detail={
            "before": old_baseline.isoformat() if old_baseline else None,
            "after": proj.baseline_end_date.isoformat() if proj.baseline_end_date else None,
            "milestones_locked": ms_locked,
            "reason": (body.reason or "").strip() or None,
        },
    )
    await refresh_project_metrics_cache(db, tenant_id=current_user.tenant_id, project_id=proj.id)
    await db.commit()
    return {
        "project_id": str(proj.id),
        "baseline_end_date": proj.baseline_end_date.isoformat() if proj.baseline_end_date else None,
        "baseline_locked_at": proj.baseline_locked_at.isoformat() if proj.baseline_locked_at else None,
        "milestones_locked": ms_locked,
    }


@router.put("/{project_id}/health")
async def override_project_health(
    project_id: uuid.UUID,
    body: ProjectHealthOverrideRequest,
    current_user: User = Depends(check_permission("mgmt:project:edit")),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """切换项目健康度为自动评估或人工覆写（人工覆写强制记录理由）"""
    proj = await _load_project_or_404(db, project_id, current_user.tenant_id)
    await assert_project_admin(db, current_user, proj)

    if body.mode not in ("auto", "manual"):
        raise HTTPException(status_code=400, detail="mode 仅允许 auto 或 manual")
    old_status = proj.health_status
    old_mode = proj.health_override_mode

    if body.mode == "manual":
        if body.health_status not in ("green", "yellow", "red"):
            raise HTTPException(status_code=400, detail="手工标定时 health_status 必须是 green/yellow/red")
        if not (body.reason or "").strip():
            raise HTTPException(status_code=400, detail="手工覆写健康灯必须填写说明理由")
        proj.health_override_mode = "manual"
        proj.health_status = body.health_status
        proj.health_summary = body.reason.strip()[:500]
    else:
        proj.health_override_mode = "auto"
        proj.health_summary = (body.reason or "").strip()[:500] or None

    res = await refresh_project_metrics_cache(db, tenant_id=current_user.tenant_id, project_id=proj.id)
    await record_project_activity(
        db,
        tenant_id=current_user.tenant_id,
        project_id=proj.id,
        actor_id=current_user.id,
        action_type="health_overridden",
        target_type="project",
        target_id=proj.id,
        summary=f"{current_user.full_name or current_user.username} 将健康度设为 {proj.health_status}（模式：{proj.health_override_mode}）"
        + (f"，理由：{body.reason.strip()}" if body.reason else ""),
        detail={"before": {"mode": old_mode, "status": old_status}, "after": {"mode": proj.health_override_mode, "status": proj.health_status}, "reason": body.reason},
    )
    await db.commit()
    return {
        "project_id": str(proj.id),
        "health_override_mode": proj.health_override_mode,
        "health_status": proj.health_status,
        "system_health": res["system_health"] if res else proj.health_status,
        "health_summary": proj.health_summary,
        "health_reasons_json": proj.health_reasons_json or [],
    }


@router.post("/{project_id}/save-as-template", status_code=status.HTTP_201_CREATED)
async def save_project_as_template(
    project_id: uuid.UUID,
    body: ProjectSaveAsTemplateRequest,
    current_user: User = Depends(check_permission("mgmt:project:edit")),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """将当前项目的里程碑 DAG 与自动化配置一键另存为可复用模板"""
    proj = await _load_project_or_404(db, project_id, current_user.tenant_id)
    await assert_project_view(db, current_user, proj)

    milestones = list(
        (
            await db.execute(
                select(ProjectMilestone)
                .where(
                    ProjectMilestone.tenant_id == current_user.tenant_id,
                    ProjectMilestone.project_id == proj.id,
                    ProjectMilestone.is_deleted.is_(False),
                )
                .order_by(ProjectMilestone.sort_order.asc(), ProjectMilestone.planned_start.asc().nullslast())
            )
        )
        .scalars()
        .all()
    )
    starts = [m.planned_start for m in milestones if m.planned_start]
    base_d = min(starts) if starts else (proj.planned_start_date or date.today())
    id_to_idx = {str(m.id): i for i, m in enumerate(milestones)}
    ms_defs: list[dict[str, Any]] = []
    for idx, m in enumerate(milestones):
        off = (m.planned_start - base_d).days if m.planned_start else idx * 5
        dur = max(1, (m.planned_end - m.planned_start).days + 1) if (m.planned_start and m.planned_end) else 3
        ms_defs.append(
            {
                "name": m.name,
                "description": m.description,
                "stage_type": m.stage_type,
                "parallel_group": m.parallel_group,
                "platform_tags": m.platform_tags or ["all"],
                "offset_start": max(0, off),
                "duration_days": dur,
                "depends_on_idx": [id_to_idx[d] for d in (m.depends_on_ids or []) if d in id_to_idx],
                "checklist": [{"title": c.get("title"), "required": bool(c.get("required", True))} for c in (m.checklist_json or [])],
            }
        )

    tpl = ProjectTemplate(
        tenant_id=current_user.tenant_id,
        name=body.name.strip(),
        description=body.description or f"由项目【{proj.name}】另存",
        management_mode=proj.management_mode,
        is_system=False,
        default_milestones_json=ms_defs,
        default_automation_json=dict(proj.automation_config_json or {}),
        created_by_id=current_user.id,
    )
    db.add(tpl)
    await db.commit()
    await db.refresh(tpl)
    return {"id": str(tpl.id), "name": tpl.name, "milestones_count": len(ms_defs)}


@router.post("/{project_id}/apply-template/{template_id}")
async def apply_template_endpoint(
    project_id: uuid.UUID,
    template_id: uuid.UUID,
    init_default_containers: bool = Query(False, description="是否同步初始化默认版本 v1.0.0 与首期迭代 Sprint 1"),
    body: dict[str, Any] | None = None,
    current_user: User = Depends(check_permission("mgmt:project:edit")),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """在空白项目甘特 Smart Empty State 中一键套用模板生成里程碑（可选同步建版本与迭代）"""
    proj = await _load_project_or_404(db, project_id, current_user.tenant_id)
    await assert_project_admin(db, current_user, proj)
    tpl = (
        await db.execute(
            select(ProjectTemplate).where(
                ProjectTemplate.id == template_id,
                ProjectTemplate.tenant_id == current_user.tenant_id,
                ProjectTemplate.is_deleted.is_(False),
            )
        )
    ).scalars().first()
    if not tpl:
        raise HTTPException(status_code=404, detail="模板不存在")
    eff_init = bool(body.get("init_default_containers")) if (isinstance(body, dict) and "init_default_containers" in body) else bool(init_default_containers)
    had_ver = False
    had_sp = False
    if eff_init:
        had_ver = bool(
            (
                await db.execute(
                    select(Version.id)
                    .where(
                        Version.tenant_id == current_user.tenant_id,
                        Version.project_id == proj.id,
                        Version.is_deleted.is_(False),
                    )
                    .limit(1)
                )
            ).first()
        )
        had_sp = bool(
            (
                await db.execute(
                    select(ProjectSprint.id)
                    .where(
                        ProjectSprint.tenant_id == current_user.tenant_id,
                        ProjectSprint.project_id == proj.id,
                        ProjectSprint.is_deleted.is_(False),
                    )
                    .limit(1)
                )
            ).first()
        )
    created = await apply_template_to_project(
        db,
        project=proj,
        template=tpl,
        actor_id=current_user.id,
        init_default_containers=eff_init,
    )
    now_ver = False
    now_sp = False
    if eff_init:
        now_ver = bool(
            (
                await db.execute(
                    select(Version.id)
                    .where(
                        Version.tenant_id == current_user.tenant_id,
                        Version.project_id == proj.id,
                        Version.is_deleted.is_(False),
                    )
                    .limit(1)
                )
            ).first()
        )
        now_sp = bool(
            (
                await db.execute(
                    select(ProjectSprint.id)
                    .where(
                        ProjectSprint.tenant_id == current_user.tenant_id,
                        ProjectSprint.project_id == proj.id,
                        ProjectSprint.is_deleted.is_(False),
                    )
                    .limit(1)
                )
            ).first()
        )
    await refresh_project_metrics_cache(db, tenant_id=current_user.tenant_id, project_id=proj.id)
    await db.commit()
    return {
        "created_count": len(created),
        "template_name": tpl.name,
        "init_default_containers": eff_init,
        "default_version_created": bool(eff_init and not had_ver and now_ver),
        "default_sprint_created": bool(eff_init and not had_sp and now_sp),
    }


# ===================== 工作台核心聚合：AI 简报 / 三轨甘特 / 我的待办 / 文档 / 质量门禁配置 =====================

@router.get("/{project_id}/executive-brief")
async def get_project_brief_endpoint(
    project_id: uuid.UUID,
    refresh: bool = Query(False, description="强制重新计算并刷新缓存"),
    use_llm: bool = Query(True, description="是否尝试使用 LLM 润色（失败自动优雅降级）"),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """首屏 5 秒 AI 作战简报（确定性事实 + 优雅降级）"""
    proj = await _load_project_or_404(db, project_id, current_user.tenant_id)
    await assert_project_view(db, current_user, proj)
    if refresh:
        await refresh_project_metrics_cache(db, tenant_id=current_user.tenant_id, project_id=proj.id)
        await db.commit()
    res = await get_project_executive_brief(
        db, project=proj, user=current_user, force_refresh=refresh, use_llm=use_llm
    )
    return res


@router.get("/{project_id}/master-plan")
async def get_project_master_plan_endpoint(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """获取项目综合计划三轨树形甘特图数据（项目里程碑 × 开发轨插槽 × 只读测试计划/轮次轨）"""
    proj = await _load_project_or_404(db, project_id, current_user.tenant_id)
    await assert_project_view(db, current_user, proj)
    return await build_project_master_plan(db, project=proj)


@router.get("/{project_id}/my-todos")
async def get_project_my_todos(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """获取「本项目我的待办」（我的里程碑节点 + 我的需求/任务 + 我的未关闭缺陷 + 我的待办风险）"""
    from app.modules.projects.models import ProjectRisk

    proj = await _load_project_or_404(db, project_id, current_user.tenant_id)
    await assert_project_view(db, current_user, proj)

    my_ms = list(
        (
            await db.execute(
                select(ProjectMilestone)
                .where(
                    ProjectMilestone.tenant_id == current_user.tenant_id,
                    ProjectMilestone.project_id == proj.id,
                    ProjectMilestone.owner_id == current_user.id,
                    ProjectMilestone.is_deleted.is_(False),
                    ProjectMilestone.status != "completed",
                )
                .order_by(ProjectMilestone.planned_end.asc().nullslast())
                .limit(10)
            )
        )
        .scalars()
        .all()
    )
    my_risks = list(
        (
            await db.execute(
                select(ProjectRisk)
                .where(
                    ProjectRisk.tenant_id == current_user.tenant_id,
                    ProjectRisk.project_id == proj.id,
                    ProjectRisk.owner_id == current_user.id,
                    ProjectRisk.is_deleted.is_(False),
                    ProjectRisk.status.in_(("open", "mitigating")),
                )
                .order_by(ProjectRisk.due_date.asc().nullslast())
                .limit(10)
            )
        )
        .scalars()
        .all()
    )
    my_defects: list[dict[str, Any]] = []
    my_reqs: list[dict[str, Any]] = []
    my_tasks: list[dict[str, Any]] = []
    if module_registry.is_enabled("work_items"):
        from app.modules.work_items.facade import get_my_req_task_todos, list_open_defects_for_user

        my_defects = await list_open_defects_for_user(
            db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            project_id=proj.id,
            limit=10,
        )
        rt = await get_my_req_task_todos(
            db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            project_id=proj.id,
            limit=10,
        )
        my_reqs = rt.get("requirements", [])
        my_tasks = rt.get("tasks", [])

    my_self_tests: list[dict[str, Any]] = []
    my_test_rounds: list[dict[str, Any]] = []
    if module_registry.is_enabled("test_management"):
        from app.modules.test_management.facade import get_my_project_testing_todos

        tm_todos = await get_my_project_testing_todos(
            db,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            project_id=proj.id,
            limit=10,
        )
        my_self_tests = tm_todos.get("self_tests", [])
        my_test_rounds = tm_todos.get("test_rounds", [])

    return {
        "milestones": [
            {
                "id": str(m.id),
                "name": m.name,
                "stage_type": m.stage_type,
                "status": m.status,
                "planned_end": m.planned_end.isoformat() if m.planned_end else None,
            }
            for m in my_ms
        ],
        "defects": my_defects,
        "requirements": my_reqs,
        "tasks": my_tasks,
        "self_tests": my_self_tests,
        "test_rounds": my_test_rounds,
        "risks": [
            {
                "id": str(r.id),
                "item_type": r.item_type,
                "title": r.title,
                "level": r.level,
                "status": r.status,
                "due_date": r.due_date.isoformat() if r.due_date else None,
            }
            for r in my_risks
        ],
    }


@router.get("/{project_id}/code-activity")
async def get_project_code_activity(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> list[dict[str, Any]]:
    """只读读取项目关联代码仓的异步活跃快照（经 ai_platform.facade 严守模块边界，严禁同步拉取 git）"""
    proj = await _load_project_or_404(db, project_id, current_user.tenant_id)
    await assert_project_view(db, current_user, proj)
    if not module_registry.is_enabled("ai_platform"):
        return []
    from app.modules.ai_platform.facade import list_project_code_repos_activity

    return await list_project_code_repos_activity(
        db, tenant_id=current_user.tenant_id, project_id=proj.id
    )


@router.get("/{project_id}/documents")
async def list_project_documents(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> list[dict[str, Any]]:
    """聚合本项目关联的 PRD 需求文档（RequirementDocument）"""
    proj = await _load_project_or_404(db, project_id, current_user.tenant_id)
    await assert_project_view(db, current_user, proj)
    docs = list(
        (
            await db.execute(
                select(RequirementDocument)
                .where(
                    RequirementDocument.tenant_id == current_user.tenant_id,
                    RequirementDocument.project_id == proj.id,
                    RequirementDocument.is_deleted.is_(False),
                )
                .order_by(RequirementDocument.updated_at.desc())
                .limit(100)
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": str(d.id),
            "name": d.name,
            "code": d.code,
            "link": d.link,
            "filename": d.filename,
            "version": d.version,
            "file_size": d.file_size,
            "created_at": d.created_at.isoformat() if d.created_at else None,
            "updated_at": d.updated_at.isoformat() if d.updated_at else None,
        }
        for d in docs
    ]


@router.get("/{project_id}/quality-gate-config")
async def get_project_quality_gate_config(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """读取项目统一质量门禁配置（单一真源 config_center tm.quality_gate.default + 继承链路）"""
    proj = await _load_project_or_404(db, project_id, current_user.tenant_id)
    await assert_project_view(db, current_user, proj)

    from app.modules.config_center.kv_service import resolve_kv
    from app.modules.test_management.facade import DEFAULT_QUALITY_GATE, QUALITY_GATE_KV_KEY, get_quality_gate_config

    effective = await get_quality_gate_config(db, tenant_id=current_user.tenant_id, project_id=proj.id)
    effective.setdefault("max_ai_pending_review", 0)
    effective.setdefault("min_ui_pass_rate", 90.0)
    effective.setdefault("require_report_go", False)
    effective.setdefault("require_checklist_done", True)
    effective.setdefault("require_requirements_accepted", False)
    kv_res = await resolve_kv(
        db,
        QUALITY_GATE_KV_KEY,
        tenant_id=current_user.tenant_id,
        project_id=proj.id,
        default=DEFAULT_QUALITY_GATE,
    )
    return {
        "key": QUALITY_GATE_KV_KEY,
        "effective": effective,
        "matched_scope": kv_res.get("matched_scope"),
        "chain": kv_res.get("chain", []),
        "bound_automation_json": dict(proj.bound_automation_json or {}),
    }


@router.put("/{project_id}/quality-gate-config")
async def update_project_quality_gate_config(
    project_id: uuid.UUID,
    body: ProjectQualityGateUpdate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """更新项目级统一质量门禁配置（直接写入 config_center tm.quality_gate.default project 作用域）"""
    proj = await _load_project_or_404(db, project_id, current_user.tenant_id)
    await assert_project_admin(db, current_user, proj)

    from app.modules.config_center.kv_service import set_kv
    from app.modules.test_management.facade import QUALITY_GATE_KV_KEY

    await set_kv(
        db,
        tenant_id=current_user.tenant_id,
        scope_type="project",
        scope_id=str(proj.id),
        key=QUALITY_GATE_KV_KEY,
        value=body.config,
        description=f"项目【{proj.name}】统一质量门禁配置",
        actor_id=current_user.id,
        is_superuser=bool(current_user.is_superuser),
    )
    if body.bound_automation_json is not None:
        proj.bound_automation_json = body.bound_automation_json

    await record_project_activity(
        db,
        tenant_id=current_user.tenant_id,
        project_id=proj.id,
        actor_id=current_user.id,
        action_type="gate_config_changed",
        target_type="project",
        target_id=proj.id,
        summary=f"{current_user.full_name or current_user.username} 更新了项目质量门禁与自动化绑定配置",
        detail={"config": body.config, "bound_automation": body.bound_automation_json},
    )
    await db.commit()
    return await get_project_quality_gate_config(project_id, current_user, db)
