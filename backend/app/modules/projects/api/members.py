"""
项目成员、4 级权限角色与数据可见性（open / members_only）API
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_active_user
from app.core.database import get_async_session
from app.core.event_bus import event_bus
from app.models.project import Project
from app.models.sys_admin import Group
from app.models.user import User
from app.modules.projects.events import ProjectAccessChangedEvent
from app.modules.projects.models import (
    VALID_PROJECT_ROLES,
    VALID_PROJECT_TITLES,
    ProjectMember,
)
from app.modules.projects.schemas import (
    ProjectMemberBatchImport,
    ProjectMemberCreate,
    ProjectMemberUpdate,
    ProjectTransferOwnerRequest,
    ProjectVisibilityUpdate,
)
from app.modules.projects.scope import assert_project_admin, assert_project_view
from app.modules.projects.service import record_project_activity, sync_legacy_leads_from_members

router = APIRouter()


async def _get_project(db: AsyncSession, project_id: uuid.UUID, tenant_id: uuid.UUID) -> Project:
    proj = (
        await db.execute(
            select(Project)
            .where(Project.id == project_id, Project.tenant_id == tenant_id, Project.is_deleted.is_(False))
            .options(
                selectinload(Project.project_managers),
                selectinload(Project.product_owners),
                selectinload(Project.dev_leads),
                selectinload(Project.test_leads),
            )
        )
    ).scalars().first()
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")
    return proj


def _serialize_member(m: ProjectMember) -> dict[str, Any]:
    u = m.user
    return {
        "id": str(m.id),
        "project_id": str(m.project_id),
        "user_id": str(m.user_id),
        "role": m.role,
        "titles": list(m.titles or []),
        "joined_at": m.joined_at.isoformat() if m.joined_at else None,
        "user": {
            "id": str(u.id),
            "username": u.username,
            "full_name": u.full_name,
            "email": u.email,
            "avatar_url": u.avatar_url,
            "is_superuser": bool(u.is_superuser),
        }
        if u
        else None,
    }


@router.get("/{project_id}/members")
async def list_project_members(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> list[dict[str, Any]]:
    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_view(db, current_user, proj)
    rows = list(
        (
            await db.execute(
                select(ProjectMember)
                .where(ProjectMember.project_id == proj.id, ProjectMember.tenant_id == current_user.tenant_id)
                .options(selectinload(ProjectMember.user))
                .order_by(ProjectMember.joined_at.asc())
            )
        )
        .scalars()
        .all()
    )
    return [_serialize_member(m) for m in rows]


@router.post("/{project_id}/members", status_code=status.HTTP_201_CREATED)
async def add_project_member(
    project_id: uuid.UUID,
    body: ProjectMemberCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    proj = await _get_project(db, project_id, current_user.tenant_id)
    actor_role = await assert_project_admin(db, current_user, proj)
    if body.role not in VALID_PROJECT_ROLES:
        raise HTTPException(status_code=400, detail=f"无效角色: {body.role}")
    if body.role == "project_owner" and actor_role not in ("superuser", "project_owner"):
        raise HTTPException(status_code=403, detail="仅项目所有者或系统超管可授予 project_owner 角色")

    clean_titles = [t for t in (body.titles or []) if t in VALID_PROJECT_TITLES]
    target_user = (
        await db.execute(select(User).where(User.id == body.user_id, User.tenant_id == current_user.tenant_id))
    ).scalars().first()
    if not target_user:
        raise HTTPException(status_code=404, detail="目标用户不存在")

    existing = (
        await db.execute(
            select(ProjectMember).where(
                ProjectMember.project_id == proj.id,
                ProjectMember.user_id == target_user.id,
            )
        )
    ).scalars().first()
    if existing:
        if existing.role == "project_owner" and actor_role not in ("superuser", "project_owner"):
            raise HTTPException(status_code=403, detail="仅项目所有者或系统超管可变更项目所有者角色")
        if existing.role == "project_owner" and body.role != "project_owner":
            owner_cnt = (
                await db.execute(
                    select(func.count(ProjectMember.id)).where(
                        ProjectMember.project_id == proj.id,
                        ProjectMember.role == "project_owner",
                    )
                )
            ).scalar() or 0
            if owner_cnt <= 1:
                raise HTTPException(status_code=400, detail="项目至少需要保留 1 名项目所有者，请先转让或新增所有者")
        existing.role = body.role
        existing.titles = clean_titles
        member = existing
    else:
        member = ProjectMember(
            tenant_id=current_user.tenant_id,
            project_id=proj.id,
            user_id=target_user.id,
            role=body.role,
            titles=clean_titles,
            added_by_id=current_user.id,
        )
        db.add(member)
    await db.flush()
    await sync_legacy_leads_from_members(db, proj)
    await record_project_activity(
        db,
        tenant_id=current_user.tenant_id,
        project_id=proj.id,
        actor_id=current_user.id,
        action_type="member_updated",
        target_type="user",
        target_id=target_user.id,
        summary=f"{current_user.full_name or current_user.username} 添加/更新成员 {target_user.full_name or target_user.username}（角色：{body.role}）",
        detail={"user_id": str(target_user.id), "role": body.role, "titles": clean_titles},
    )
    await db.commit()
    await event_bus.publish(
        ProjectAccessChangedEvent(
            tenant_id=current_user.tenant_id,
            project_id=proj.id,
            reason="member_added",
            affected_user_ids=(target_user.id,),
        )
    )
    reloaded = (
        await db.execute(
            select(ProjectMember)
            .where(ProjectMember.id == member.id)
            .options(selectinload(ProjectMember.user))
        )
    ).scalars().first()
    return _serialize_member(reloaded)


@router.post("/{project_id}/members/batch")
async def batch_import_project_members(
    project_id: uuid.UUID,
    body: ProjectMemberBatchImport,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """按用户 ID 列表 / 职能团队(Group) / 部门批量导入项目成员"""
    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_admin(db, current_user, proj)
    if body.role not in ("project_admin", "member", "viewer"):
        raise HTTPException(status_code=400, detail="批量导入仅支持 project_admin / member / viewer")

    candidate_ids: set[uuid.UUID] = set(body.user_ids or [])
    if body.group_id:
        grp = (
            await db.execute(
                select(Group)
                .where(Group.id == body.group_id, Group.tenant_id == current_user.tenant_id)
                .options(selectinload(Group.users))
            )
        ).scalars().first()
        if grp:
            for u in grp.users or []:
                if u.tenant_id == current_user.tenant_id and u.is_active:
                    candidate_ids.add(u.id)
    if body.department_id and hasattr(User, "department_id"):
        urows = (
            await db.execute(
                select(User.id).where(
                    User.tenant_id == current_user.tenant_id,
                    User.department_id == body.department_id,
                    User.is_active.is_(True),
                )
            )
        ).scalars().all()
        candidate_ids.update(urows)

    if not candidate_ids:
        return {"added_count": 0}

    # 严格限制候选用户仅属于当前租户且处于激活态（防跨租户 PII 泄露 IDOR）
    candidate_ids = set(
        (
            await db.execute(
                select(User.id).where(
                    User.id.in_(candidate_ids),
                    User.tenant_id == current_user.tenant_id,
                    User.is_active.is_(True),
                )
            )
        )
        .scalars()
        .all()
    )
    if not candidate_ids:
        return {"added_count": 0}

    existing_uids = set(
        (
            await db.execute(
                select(ProjectMember.user_id).where(
                    ProjectMember.project_id == proj.id,
                    ProjectMember.user_id.in_(candidate_ids),
                )
            )
        )
        .scalars()
        .all()
    )
    to_add = [uid for uid in candidate_ids if uid not in existing_uids]
    for uid in to_add:
        db.add(
            ProjectMember(
                tenant_id=current_user.tenant_id,
                project_id=proj.id,
                user_id=uid,
                role=body.role,
                titles=[],
                added_by_id=current_user.id,
            )
        )
    await db.flush()
    if to_add:
        await record_project_activity(
            db,
            tenant_id=current_user.tenant_id,
            project_id=proj.id,
            actor_id=current_user.id,
            action_type="member_updated",
            target_type="project",
            target_id=proj.id,
            summary=f"{current_user.full_name or current_user.username} 批量导入了 {len(to_add)} 名成员（角色：{body.role}）",
            detail={"added_count": len(to_add), "role": body.role},
        )
    await db.commit()
    if to_add:
        await event_bus.publish(
            ProjectAccessChangedEvent(
                tenant_id=current_user.tenant_id,
                project_id=proj.id,
                reason="members_batch_added",
                affected_user_ids=tuple(to_add),
            )
        )
    return {"added_count": len(to_add)}


@router.put("/{project_id}/members/{user_id}")
async def update_project_member(
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    body: ProjectMemberUpdate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    proj = await _get_project(db, project_id, current_user.tenant_id)
    actor_role = await assert_project_admin(db, current_user, proj)

    member = (
        await db.execute(
            select(ProjectMember)
            .where(
                ProjectMember.project_id == proj.id,
                ProjectMember.user_id == user_id,
                ProjectMember.tenant_id == current_user.tenant_id,
            )
            .options(selectinload(ProjectMember.user))
        )
    ).scalars().first()
    if not member:
        raise HTTPException(status_code=404, detail="成员不在本项目中")

    old_role = member.role
    if member.role == "project_owner" and actor_role not in ("superuser", "project_owner"):
        raise HTTPException(status_code=403, detail="项目管理员无权修改项目所有者角色")

    if body.role is not None:
        if body.role not in VALID_PROJECT_ROLES:
            raise HTTPException(status_code=400, detail=f"无效角色: {body.role}")
        if body.role == "project_owner" and actor_role not in ("superuser", "project_owner"):
            raise HTTPException(status_code=403, detail="仅项目所有者或系统超管可授予 project_owner")
        if member.role == "project_owner" and body.role != "project_owner":
            owner_cnt = len(
                (
                    await db.execute(
                        select(ProjectMember.id).where(
                            ProjectMember.project_id == proj.id,
                            ProjectMember.role == "project_owner",
                        )
                    )
                )
                .scalars()
                .all()
            )
            if owner_cnt <= 1:
                raise HTTPException(status_code=400, detail="每个项目至少保留 1 名项目所有者，请先转让或新增所有者")
        member.role = body.role

    if body.titles is not None:
        member.titles = [t for t in body.titles if t in VALID_PROJECT_TITLES]

    await db.flush()
    await sync_legacy_leads_from_members(db, proj)
    uname = (member.user.full_name or member.user.username) if member.user else str(user_id)[:8]
    await record_project_activity(
        db,
        tenant_id=current_user.tenant_id,
        project_id=proj.id,
        actor_id=current_user.id,
        action_type="member_updated",
        target_type="user",
        target_id=user_id,
        summary=f"{current_user.full_name or current_user.username} 将成员 {uname} 角色调整为 {member.role}（原：{old_role}）",
        detail={"before_role": old_role, "after_role": member.role, "titles": member.titles},
    )
    await db.commit()
    await event_bus.publish(
        ProjectAccessChangedEvent(
            tenant_id=current_user.tenant_id,
            project_id=proj.id,
            reason="member_role_updated",
            affected_user_ids=(user_id,),
        )
    )
    return _serialize_member(member)


@router.delete("/{project_id}/members/{user_id}")
async def remove_project_member(
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, str]:
    proj = await _get_project(db, project_id, current_user.tenant_id)
    actor_role = await assert_project_admin(db, current_user, proj)

    member = (
        await db.execute(
            select(ProjectMember)
            .where(
                ProjectMember.project_id == proj.id,
                ProjectMember.user_id == user_id,
                ProjectMember.tenant_id == current_user.tenant_id,
            )
            .options(selectinload(ProjectMember.user))
        )
    ).scalars().first()
    if not member:
        raise HTTPException(status_code=404, detail="成员不在本项目中")

    if member.role == "project_owner":
        if actor_role not in ("superuser", "project_owner"):
            raise HTTPException(status_code=403, detail="无权移除项目所有者")
        owner_cnt = len(
            (
                await db.execute(
                    select(ProjectMember.id).where(
                        ProjectMember.project_id == proj.id,
                        ProjectMember.role == "project_owner",
                    )
                )
            )
            .scalars()
            .all()
        )
        if owner_cnt <= 1:
            raise HTTPException(status_code=400, detail="每个项目至少保留 1 名项目所有者，不能移除最后一位所有者")

    uname = (member.user.full_name or member.user.username) if member.user else str(user_id)[:8]
    await db.delete(member)
    await db.flush()
    await sync_legacy_leads_from_members(db, proj)
    await record_project_activity(
        db,
        tenant_id=current_user.tenant_id,
        project_id=proj.id,
        actor_id=current_user.id,
        action_type="member_updated",
        target_type="user",
        target_id=user_id,
        summary=f"{current_user.full_name or current_user.username} 移除了项目成员 {uname}",
        detail={"removed_user_id": str(user_id)},
    )
    await db.commit()
    await event_bus.publish(
        ProjectAccessChangedEvent(
            tenant_id=current_user.tenant_id,
            project_id=proj.id,
            reason="member_removed",
            affected_user_ids=(user_id,),
        )
    )
    return {"status": "success"}


@router.post("/{project_id}/transfer-owner")
async def transfer_project_owner(
    project_id: uuid.UUID,
    body: ProjectTransferOwnerRequest,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """转让项目所有者（仅原 Owner 或系统超管可操作）"""
    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_admin(db, current_user, proj, require_owner=True)

    target = (
        await db.execute(select(User).where(User.id == body.new_owner_user_id, User.tenant_id == current_user.tenant_id))
    ).scalars().first()
    if not target:
        raise HTTPException(status_code=404, detail="目标用户不存在")

    # 将原 project_owner（除目标新所有者外）降级为 project_admin，防止转让后原所有者保留 Owner 权限
    old_owners = list(
        (
            await db.execute(
                select(ProjectMember).where(
                    ProjectMember.project_id == proj.id,
                    ProjectMember.role == "project_owner",
                    ProjectMember.user_id != target.id,
                )
            )
        )
        .scalars()
        .all()
    )
    demoted_ids: list[uuid.UUID] = []
    for old_m in old_owners:
        old_m.role = "project_admin"
        demoted_ids.append(old_m.user_id)

    m_new = (
        await db.execute(
            select(ProjectMember).where(ProjectMember.project_id == proj.id, ProjectMember.user_id == target.id)
        )
    ).scalars().first()
    if m_new:
        m_new.role = "project_owner"
    else:
        db.add(
            ProjectMember(
                tenant_id=current_user.tenant_id,
                project_id=proj.id,
                user_id=target.id,
                role="project_owner",
                titles=[],
                added_by_id=current_user.id,
            )
        )
    proj.owner_id = target.id
    await record_project_activity(
        db,
        tenant_id=current_user.tenant_id,
        project_id=proj.id,
        actor_id=current_user.id,
        action_type="member_updated",
        target_type="user",
        target_id=target.id,
        summary=f"{current_user.full_name or current_user.username} 将项目所有者转让给 {target.full_name or target.username}",
        detail={"new_owner_user_id": str(target.id), "demoted_owner_ids": [str(u) for u in demoted_ids]},
    )
    await db.commit()
    affected = tuple(dict.fromkeys([current_user.id, target.id, *demoted_ids]))
    await event_bus.publish(
        ProjectAccessChangedEvent(
            tenant_id=current_user.tenant_id,
            project_id=proj.id,
            reason="owner_transferred",
            affected_user_ids=affected,
        )
    )
    return {"status": "success", "new_owner_user_id": str(target.id)}


@router.put("/{project_id}/visibility")
async def update_project_visibility(
    project_id: uuid.UUID,
    body: ProjectVisibilityUpdate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """切换项目数据可见性（open ↔ members_only），即时刷新全租户 Redis 权限缓存"""
    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_admin(db, current_user, proj)
    if body.visibility not in ("open", "members_only"):
        raise HTTPException(status_code=400, detail="visibility 仅允许 open 或 members_only")

    old_vis = proj.visibility
    if old_vis == body.visibility:
        return {"project_id": str(proj.id), "visibility": proj.visibility}

    # 切为 members_only 前，确保当前操作人也在成员表中，防止把自己锁在外面
    if body.visibility == "members_only" and not current_user.is_superuser:
        self_m = (
            await db.execute(
                select(ProjectMember.id).where(
                    ProjectMember.project_id == proj.id,
                    ProjectMember.user_id == current_user.id,
                )
            )
        ).first()
        if not self_m:
            db.add(
                ProjectMember(
                    tenant_id=current_user.tenant_id,
                    project_id=proj.id,
                    user_id=current_user.id,
                    role="project_owner",
                    titles=[],
                    added_by_id=current_user.id,
                )
            )

    proj.visibility = body.visibility
    await record_project_activity(
        db,
        tenant_id=current_user.tenant_id,
        project_id=proj.id,
        actor_id=current_user.id,
        action_type="visibility_changed",
        target_type="project",
        target_id=proj.id,
        summary=f"{current_user.full_name or current_user.username} 将项目可见性从 {old_vis} 切换为 {body.visibility}",
        detail={"before": old_vis, "after": body.visibility},
    )
    await db.commit()
    await event_bus.publish(
        ProjectAccessChangedEvent(
            tenant_id=current_user.tenant_id,
            project_id=proj.id,
            reason="visibility_changed",
            clear_all_tenant=True,
        )
    )
    return {"project_id": str(proj.id), "visibility": proj.visibility}
