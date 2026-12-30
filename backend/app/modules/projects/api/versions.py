"""
版本发布中心 API（Phase A 加固与统一发布门禁升级）

- 修复租户隔离（tenant_id）、软删除（soft_delete）、RBAC 权限与 ProjectScopeResolver 过滤；
- 新旧负责人 UUID / 纯文本姓名双向平滑同步；
- 新增：跨项目发版日历视角、统一质量门禁体检、软阻断 + 管理员特批放行冻结快照审计、AI Release Notes 起草。
"""

from __future__ import annotations

import re
import uuid
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import check_permission, get_current_active_user
from app.core.database import get_async_session
from app.core.event_bus import event_bus
from app.models.base import utc_now
from app.models.project import Project as ProjectModel
from app.models.user import User
from app.models.version import Version as VersionModel
from app.modules.projects.events import ProjectMetricsDirtyEvent, VersionGateOverriddenEvent
from app.modules.projects.facade import apply_project_scope_filter, get_visible_project_ids
from app.modules.projects.schemas import VersionPublishRequest, VersionReleaseNotesRequest
from app.modules.projects.scope import assert_project_admin, assert_project_view
from app.modules.projects.service import (
    evaluate_version_release_gate,
    generate_version_release_notes,
    record_project_activity,
)
from app.schemas.version import Version, VersionCreate, VersionUpdate

router = APIRouter()


async def _sync_version_lead_names(db: AsyncSession, ver: VersionModel, tenant_id: uuid.UUID) -> None:
    """当版本设置了 pm_id/po_id/dev_lead_id/test_lead_id 时，自动回填旧字符串姓名列保持 100% 兼容"""
    uid_map_fields = [
        ("pm_id", "project_manager"),
        ("po_id", "product_manager"),
        ("dev_lead_id", "dev_manager"),
        ("test_lead_id", "test_manager"),
    ]
    uids = {getattr(ver, f) for f, _ in uid_map_fields if getattr(ver, f, None)}
    if not uids:
        return
    urows = (
        await db.execute(select(User.id, User.full_name, User.username).where(User.id.in_(uids), User.tenant_id == tenant_id))
    ).all()
    name_map = {uid: (fn or un) for uid, fn, un in urows}
    for uid_col, str_col in uid_map_fields:
        uid_val = getattr(ver, uid_col, None)
        if uid_val and uid_val in name_map:
            setattr(ver, str_col, name_map[uid_val])


async def _get_version_and_project(
    db: AsyncSession,
    version_id: uuid.UUID,
    tenant_id: uuid.UUID,
) -> tuple[VersionModel, ProjectModel | None]:
    ver = (
        await db.execute(
            select(VersionModel)
            .where(
                VersionModel.id == version_id,
                VersionModel.tenant_id == tenant_id,
                VersionModel.is_deleted.is_(False),
            )
            .options(selectinload(VersionModel.created_by), selectinload(VersionModel.updated_by))
        )
    ).scalars().first()
    if not ver:
        raise HTTPException(status_code=404, detail="版本不存在")
    proj: ProjectModel | None = None
    if ver.project_id:
        proj = (
            await db.execute(
                select(ProjectModel).where(
                    ProjectModel.id == ver.project_id,
                    ProjectModel.tenant_id == tenant_id,
                    ProjectModel.is_deleted.is_(False),
                )
            )
        ).scalars().first()
    return ver, proj


@router.get("/calendar")
async def get_release_calendar(
    start_date: date | None = Query(None),
    end_date: date | None = Query(None),
    project_id: uuid.UUID | None = Query(None),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> list[dict[str, Any]]:
    """跨项目全局发版日历视角（融合版本计划/实际发版日 + 提测里程碑节点 + 门禁状态徽章）"""
    from app.modules.projects.models import ProjectMilestone

    visible_pids = await get_visible_project_ids(db, current_user, module="projects", action="read")
    stmt = select(VersionModel).where(
        VersionModel.tenant_id == current_user.tenant_id,
        VersionModel.is_deleted.is_(False),
    )
    stmt = apply_project_scope_filter(stmt, VersionModel.project_id, visible_pids)
    if project_id:
        if visible_pids is not None and project_id not in visible_pids:
            raise HTTPException(status_code=403, detail="无权查看该私密项目的日历")
        stmt = stmt.where(VersionModel.project_id == project_id)
    if start_date:
        stmt = stmt.where(
            (VersionModel.target_release_date >= start_date) | (VersionModel.actual_release_date >= start_date)
        )
    if end_date:
        stmt = stmt.where(
            (VersionModel.target_release_date <= end_date) | (VersionModel.actual_release_date <= end_date)
        )
    versions = list(
        (await db.execute(stmt.order_by(VersionModel.target_release_date.asc().nullslast()).limit(200))).scalars().all()
    )

    # 同步叠加可见项目的提测（submit_test）里程碑节点
    ms_stmt = select(ProjectMilestone).where(
        ProjectMilestone.tenant_id == current_user.tenant_id,
        ProjectMilestone.is_deleted.is_(False),
        ProjectMilestone.stage_type == "submit_test",
        ProjectMilestone.planned_end.is_not(None),
    )
    ms_stmt = apply_project_scope_filter(ms_stmt, ProjectMilestone.project_id, visible_pids)
    if project_id:
        ms_stmt = ms_stmt.where(ProjectMilestone.project_id == project_id)
    if start_date:
        ms_stmt = ms_stmt.where(ProjectMilestone.planned_end >= start_date)
    if end_date:
        ms_stmt = ms_stmt.where(ProjectMilestone.planned_end <= end_date)
    submit_ms = list((await db.execute(ms_stmt.limit(100))).scalars().all())

    pids = {v.project_id for v in versions if v.project_id} | {m.project_id for m in submit_ms if m.project_id}
    pmap: dict[uuid.UUID, tuple[str, str, str]] = {}
    if pids:
        prows = (
            await db.execute(
                select(ProjectModel.id, ProjectModel.name, ProjectModel.code, ProjectModel.health_status).where(
                    ProjectModel.id.in_(pids)
                )
            )
        ).all()
        pmap = {pid: (pname, pcode, ph or "green") for pid, pname, pcode, ph in prows}

    events: list[dict[str, Any]] = []
    for v in versions:
        pname, pcode, phealth = pmap.get(v.project_id, ("未归属项目", "", "green")) if v.project_id else ("未归属项目", "", "green")
        snap_gate = (v.release_snapshot_json or {}).get("gate") or {}
        gate_badge = "green" if (v.status == "published" and not v.gate_override_json) else (
            "yellow" if v.gate_override_json else (snap_gate.get("overall") or phealth)
        )
        events.append(
            {
                "id": str(v.id),
                "event_type": "version",
                "project_id": str(v.project_id) if v.project_id else None,
                "project_name": pname,
                "project_code": pcode,
                "version_number": v.version_number,
                "version_name": v.version_name,
                "status": v.status,
                "health_badge": gate_badge,
                "date": (v.actual_release_date or v.target_release_date or (v.created_at.date() if v.created_at else date.today())).isoformat(),
                "target_release_date": v.target_release_date.isoformat() if v.target_release_date else None,
                "baseline_release_date": v.baseline_release_date.isoformat() if v.baseline_release_date else None,
                "actual_release_date": v.actual_release_date.isoformat() if v.actual_release_date else None,
                "git_tag": v.git_tag,
                "has_gate_override": bool(v.gate_override_json),
            }
        )
    for m in submit_ms:
        pname, pcode, phealth = pmap.get(m.project_id, ("项目", "", "green"))
        events.append(
            {
                "id": f"ms_{m.id}",
                "event_type": "submit_test",
                "project_id": str(m.project_id),
                "project_name": pname,
                "project_code": pcode,
                "version_number": "提测",
                "version_name": m.name,
                "status": m.status,
                "health_badge": "red" if m.status == "delayed" else ("green" if m.status == "completed" else "yellow"),
                "date": (m.actual_end or m.planned_end).isoformat(),
                "target_release_date": m.planned_end.isoformat() if m.planned_end else None,
                "has_gate_override": False,
            }
        )
    events.sort(key=lambda x: x["date"])
    return events


@router.get("", response_model=list[Version])
async def list_versions(
    project_id: uuid.UUID | None = Query(None, description="按项目筛选"),
    skip: int = 0,
    limit: int = 200,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """获取当前租户可见版本列表"""
    visible_pids = await get_visible_project_ids(db, current_user, module="projects", action="read")
    query = (
        select(VersionModel)
        .where(
            VersionModel.tenant_id == current_user.tenant_id,
            VersionModel.is_deleted.is_(False),
        )
        .options(selectinload(VersionModel.created_by), selectinload(VersionModel.updated_by))
    )
    query = apply_project_scope_filter(query, VersionModel.project_id, visible_pids)
    if project_id:
        if visible_pids is not None and project_id not in visible_pids:
            raise HTTPException(status_code=403, detail="您无权查看该私密项目的版本")
        query = query.where(VersionModel.project_id == project_id)

    query = query.offset(skip).limit(limit).order_by(VersionModel.created_at.desc())
    rows = list((await db.execute(query)).scalars().all())
    if rows:
        from app.core.module_registry import module_registry

        if module_registry.is_enabled("work_items"):
            try:
                from app.modules.projects.models import ProjectSprint
                from app.modules.work_items.facade import get_versions_requirement_summary

                vids = [v.id for v in rows]
                sp_rows = (
                    await db.execute(
                        select(ProjectSprint.id, ProjectSprint.version_id).where(
                            ProjectSprint.tenant_id == current_user.tenant_id,
                            ProjectSprint.version_id.in_(vids),
                            ProjectSprint.is_deleted.is_(False),
                        )
                    )
                ).all()
                sp_ver_map = {sid: vid for sid, vid in sp_rows if vid}
                req_map = await get_versions_requirement_summary(
                    db,
                    tenant_id=current_user.tenant_id,
                    project_id=project_id,
                    version_ids=vids,
                    sprint_version_map=sp_ver_map,
                )
                for v in rows:
                    setattr(v, "requirement_metrics", req_map.get(v.id))
            except Exception:
                pass
    return rows


@router.post("", response_model=Version, status_code=status.HTTP_201_CREATED)
async def create_version(
    *,
    version_in: VersionCreate,
    current_user: User = Depends(check_permission("mgmt:version:edit")),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    project = (
        await db.execute(
            select(ProjectModel).where(
                ProjectModel.id == version_in.project_id,
                ProjectModel.tenant_id == current_user.tenant_id,
                ProjectModel.is_deleted.is_(False),
            )
        )
    ).scalars().first()
    if not project:
        raise HTTPException(status_code=404, detail="所属项目不存在")
    await assert_project_admin(db, current_user, project)

    payload = version_in.model_dump()
    if not payload.get("status"):
        payload["status"] = "new"
    db_obj = VersionModel(
        **payload,
        id=uuid.uuid4(),
        tenant_id=current_user.tenant_id,
        created_by_id=current_user.id,
    )
    await _sync_version_lead_names(db, db_obj, current_user.tenant_id)
    db.add(db_obj)
    await db.commit()
    event_bus.publish_background(
        ProjectMetricsDirtyEvent(tenant_id=current_user.tenant_id, project_id=project.id, trigger="version_created")
    )
    ver, _ = await _get_version_and_project(db, db_obj.id, current_user.tenant_id)
    return ver


@router.get("/{id}", response_model=Version)
async def get_version(
    *,
    id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    ver, proj = await _get_version_and_project(db, id, current_user.tenant_id)
    if proj:
        await assert_project_view(db, current_user, proj)
    from app.core.module_registry import module_registry

    if module_registry.is_enabled("work_items"):
        try:
            from app.modules.projects.models import ProjectSprint
            from app.modules.work_items.facade import get_versions_requirement_summary

            sp_rows = (
                await db.execute(
                    select(ProjectSprint.id, ProjectSprint.version_id).where(
                        ProjectSprint.tenant_id == current_user.tenant_id,
                        ProjectSprint.version_id == ver.id,
                        ProjectSprint.is_deleted.is_(False),
                    )
                )
            ).all()
            sp_ver_map = {sid: vid for sid, vid in sp_rows if vid}
            req_map = await get_versions_requirement_summary(
                db,
                tenant_id=current_user.tenant_id,
                project_id=ver.project_id,
                version_ids=[ver.id],
                sprint_version_map=sp_ver_map,
            )
            setattr(ver, "requirement_metrics", req_map.get(ver.id))
        except Exception:
            pass
    return ver


@router.put("/{id}", response_model=Version)
async def update_version(
    *,
    id: uuid.UUID,
    version_in: VersionUpdate,
    current_user: User = Depends(check_permission("mgmt:version:edit")),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    ver, proj = await _get_version_and_project(db, id, current_user.tenant_id)
    if proj:
        await assert_project_admin(db, current_user, proj)

    update_data = version_in.model_dump(exclude_unset=True)
    # 严禁通过编辑接口绕过统一质量门禁直接将版本置为已发布
    if update_data.get("status") == "published" and ver.status != "published":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="禁止直接编辑状态为已发布，请使用「发版体检与正式发布」流程通过质量门禁后发布",
        )
    if "project_id" in update_data and update_data["project_id"] is not None and update_data["project_id"] != ver.project_id:
        new_proj = (
            await db.execute(
                select(ProjectModel).where(
                    ProjectModel.id == update_data["project_id"],
                    ProjectModel.tenant_id == current_user.tenant_id,
                    ProjectModel.is_deleted.is_(False),
                )
            )
        ).scalars().first()
        if not new_proj:
            raise HTTPException(status_code=404, detail="目标项目不存在")
        await assert_project_admin(db, current_user, new_proj)

    for field, value in update_data.items():
        setattr(ver, field, value)
    ver.updated_by_id = current_user.id
    await _sync_version_lead_names(db, ver, current_user.tenant_id)
    await db.commit()
    reloaded, _ = await _get_version_and_project(db, id, current_user.tenant_id)
    return reloaded


@router.delete("/{id}")
async def delete_version(
    *,
    id: uuid.UUID,
    current_user: User = Depends(check_permission("mgmt:version:delete")),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """软删除版本（修复历史硬删除隐患）"""
    ver, proj = await _get_version_and_project(db, id, current_user.tenant_id)
    if proj:
        await assert_project_admin(db, current_user, proj)
    ver.soft_delete()
    ver.updated_by_id = current_user.id
    await db.commit()
    return {"status": "success"}


@router.post("/{id}/copy", response_model=list[Version], status_code=status.HTTP_201_CREATED)
async def copy_version(
    *,
    id: uuid.UUID,
    count: int = Query(1, ge=1, le=10, description="复制数量 (1-10)"),
    current_user: User = Depends(check_permission("mgmt:version:edit")),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    source_version, proj = await _get_version_and_project(db, id, current_user.tenant_id)
    if proj:
        await assert_project_admin(db, current_user, proj)

    def increment_version(version_str: str) -> str:
        match = re.search(r"(.*?)([0-9]+)([^0-9]*)$", version_str)
        if match:
            prefix, digits, suffix = match.groups()
            new_digits = str(int(digits) + 1).zfill(len(digits))
            return f"{prefix}{new_digits}{suffix}"
        return f"{version_str}.1"

    new_ids: list[uuid.UUID] = []
    last_number = source_version.version_number
    for _ in range(count):
        last_number = increment_version(last_number)
        new_v = VersionModel(
            id=uuid.uuid4(),
            tenant_id=current_user.tenant_id,
            version_number=last_number,
            version_name=source_version.version_name,
            project_id=source_version.project_id,
            product_name=source_version.product_name,
            project_manager=source_version.project_manager,
            product_manager=source_version.product_manager,
            dev_manager=source_version.dev_manager,
            test_manager=source_version.test_manager,
            pm_id=source_version.pm_id,
            po_id=source_version.po_id,
            dev_lead_id=source_version.dev_lead_id,
            test_lead_id=source_version.test_lead_id,
            bound_automation_json=source_version.bound_automation_json,
            release_checklist=[
                {**dict(c), "done": False, "checked_by": None, "checked_at": None}
                for c in (source_version.release_checklist or [])
                if isinstance(c, dict)
            ],
            status="new",
            created_by_id=current_user.id,
        )
        db.add(new_v)
        new_ids.append(new_v.id)

    await db.commit()
    rows = list(
        (
            await db.execute(
                select(VersionModel)
                .where(VersionModel.id.in_(new_ids))
                .options(selectinload(VersionModel.created_by), selectinload(VersionModel.updated_by))
            )
        )
        .scalars()
        .all()
    )
    return rows


# ===================== 统一质量门禁体检 / 软阻断与特批发布 / AI Release Notes =====================

@router.get("/{id}/quality-gate")
async def get_version_quality_gate(
    id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    ver, proj = await _get_version_and_project(db, id, current_user.tenant_id)
    if proj:
        await assert_project_view(db, current_user, proj)
    return await evaluate_version_release_gate(db, tenant_id=current_user.tenant_id, version=ver, project=proj)


@router.post("/{id}/publish")
async def publish_version(
    id: uuid.UUID,
    body: VersionPublishRequest,
    current_user: User = Depends(check_permission("mgmt:version:edit")),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """
    正式发版与质量门禁裁决：
    - 全绿通过：直接发布，冻结不可变 release_snapshot_json；
    - 存在红灯项：默认软阻断返回 409 及明细；管理员带 force_override + ≥10字理由可特批放行并留审计 + 飞书通知。
    """
    ver, proj = await _get_version_and_project(db, id, current_user.tenant_id)
    actor_role = "superuser" if current_user.is_superuser else "project_admin"
    if proj:
        actor_role = await assert_project_admin(db, current_user, proj)
    if ver.status == "published":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该版本已完成正式发布并冻结发布快照，请勿重复发布",
        )

    gate = await evaluate_version_release_gate(db, tenant_id=current_user.tenant_id, version=ver, project=proj)
    failed_checks = [c for c in gate["checks"] if c["status"] == "fail"]

    overridden = False
    if failed_checks:
        if not body.force_override:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "QUALITY_GATE_FAILED",
                    "message": f"质量门禁未通过（{len(failed_checks)} 项红灯），请整改或由管理员填写原因特批放行",
                    "gate": gate,
                },
            )
        if not (
            current_user.is_superuser
            or actor_role in ("project_owner", "project_admin")
            or "mgmt:version:override_gate" in current_user.all_permissions
        ):
            raise HTTPException(status_code=403, detail="当前账号缺少特批放行权限（mgmt:version:override_gate）")
        reason = (body.override_reason or "").strip()
        if len(reason) < 10:
            raise HTTPException(status_code=400, detail="特批放行必须填写不少于 10 字的明确原因以便审计追溯")
        overridden = True
        ver.gate_override_json = {
            "overridden": True,
            "actor_id": str(current_user.id),
            "actor_name": current_user.full_name or current_user.username,
            "reason": reason,
            "overridden_at": utc_now().isoformat(),
            "failed_checks": failed_checks,
            "gate_snapshot": gate,
        }

    ver.status = "published"
    ver.actual_release_date = body.actual_release_date or date.today()
    if body.git_tag is not None:
        ver.git_tag = body.git_tag
    if body.release_notes is not None:
        ver.release_notes = body.release_notes
    ver.updated_by_id = current_user.id
    ver.release_snapshot_json = {
        "published_at": utc_now().isoformat(),
        "published_by_id": str(current_user.id),
        "published_by_name": current_user.full_name or current_user.username,
        "overridden": overridden,
        "gate": gate,
    }

    if proj:
        await record_project_activity(
            db,
            tenant_id=current_user.tenant_id,
            project_id=proj.id,
            actor_id=current_user.id,
            action_type="gate_overridden" if overridden else "version_published",
            target_type="version",
            target_id=ver.id,
            summary=(
                f"{current_user.full_name or current_user.username} 特批放行并发布了版本 {ver.version_number}（{len(failed_checks)} 项门禁未达标），原因：{(body.override_reason or '').strip()}"
                if overridden
                else f"{current_user.full_name or current_user.username} 通过质量门禁正式发布了版本 {ver.version_number}"
            ),
            detail={"version_number": ver.version_number, "overridden": overridden, "failed_count": len(failed_checks)},
        )

    # 版本正式发布后，自动将该版本（含直绑与经迭代间接归属）下已验收（accepted）的业务需求推进为已上线（released）
    from app.core.module_registry import module_registry

    if module_registry.is_enabled("work_items"):
        try:
            from app.modules.projects.models import ProjectSprint
            from app.modules.work_items.facade import advance_requirements_lifecycle

            ver_sprint_ids = list(
                (
                    await db.execute(
                        select(ProjectSprint.id).where(
                            ProjectSprint.tenant_id == current_user.tenant_id,
                            ProjectSprint.version_id == ver.id,
                            ProjectSprint.is_deleted.is_(False),
                        )
                    )
                )
                .scalars()
                .all()
            )
            await advance_requirements_lifecycle(
                db,
                tenant_id=current_user.tenant_id,
                project_id=proj.id if proj else ver.project_id,
                version_id=ver.id,
                sprint_ids=ver_sprint_ids,
                target_stage="released",
            )
        except Exception:
            pass

    await db.commit()
    if proj:
        from app.modules.projects.facade import invalidate_project_brief_cache

        await invalidate_project_brief_cache(current_user.tenant_id, proj.id)
        event_bus.publish_background(
            ProjectMetricsDirtyEvent(tenant_id=current_user.tenant_id, project_id=proj.id, trigger="version_published")
        )

    if proj and overridden and body.notify_feishu:
        await event_bus.publish(
            VersionGateOverriddenEvent(
                tenant_id=current_user.tenant_id,
                project_id=proj.id,
                version_id=ver.id,
                version_number=ver.version_number,
                actor_id=current_user.id,
                actor_name=current_user.full_name or current_user.username,
                reason=(body.override_reason or "").strip(),
                failed_items=tuple(f"{c['label']}: {c['actual']}" for c in failed_checks),
            )
        )

    return {
        "status": "published",
        "version_id": str(ver.id),
        "version_number": ver.version_number,
        "actual_release_date": ver.actual_release_date.isoformat() if ver.actual_release_date else None,
        "overridden": overridden,
        "release_snapshot": ver.release_snapshot_json,
    }


@router.post("/{id}/release-notes")
async def generate_release_notes_endpoint(
    id: uuid.UUID,
    body: VersionReleaseNotesRequest,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """AI 一键起草版本发布说明（支持 LLM 润色与确定性降级）"""
    ver, proj = await _get_version_and_project(db, id, current_user.tenant_id)
    if proj:
        await assert_project_view(db, current_user, proj)
    return await generate_version_release_notes(
        db, version=ver, project=proj, user=current_user, use_ai=body.use_ai
    )
