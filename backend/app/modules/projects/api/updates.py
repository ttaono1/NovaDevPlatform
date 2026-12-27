"""
项目健康脉冲流（Weekly Pulse）、9 类变更审计流（Activity Log）与项目域 @提及 评论 API
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_active_user
from app.core.database import get_async_session
from app.core.module_registry import module_registry
from app.models.base import utc_now
from app.models.project import Project
from app.models.user import User
from app.modules.projects.models import (
    ProjectActivity,
    ProjectComment,
    ProjectMember,
    ProjectStatusUpdate,
)
from app.modules.projects.schemas import ProjectCommentCreate, ProjectPulseCreate
from app.modules.projects.scope import (
    assert_project_admin,
    assert_project_collaborate,
    assert_project_view,
    is_project_frozen,
)
from app.modules.projects.service import (
    evaluate_project_health_and_metrics,
    get_project_executive_brief,
    record_project_activity,
    refresh_project_metrics_cache,
)

router = APIRouter()

ALLOWED_COMMENT_ENTITIES = ("milestone", "pulse", "risk")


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


# ===================== 健康脉冲流（Weekly Pulse + 不可变指标快照） =====================

@router.get("/{project_id}/updates")
async def list_project_updates(
    project_id: uuid.UUID,
    limit: int = Query(30, ge=1, le=100),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> list[dict[str, Any]]:
    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_view(db, current_user, proj)
    rows = list(
        (
            await db.execute(
                select(ProjectStatusUpdate)
                .where(
                    ProjectStatusUpdate.tenant_id == current_user.tenant_id,
                    ProjectStatusUpdate.project_id == proj.id,
                )
                .options(selectinload(ProjectStatusUpdate.author))
                .order_by(ProjectStatusUpdate.created_at.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": str(u.id),
            "project_id": str(u.project_id),
            "health_status": u.health_status,
            "system_health_status": u.system_health_status,
            "title": u.title,
            "content_md": u.content_md,
            "metrics_snapshot_json": u.metrics_snapshot_json or {},
            "pushed_feishu_at": u.pushed_feishu_at.isoformat() if u.pushed_feishu_at else None,
            "created_at": u.created_at.isoformat() if u.created_at else None,
            "author": {
                "id": str(u.author.id),
                "username": u.author.username,
                "full_name": u.author.full_name,
                "avatar_url": u.author.avatar_url,
            }
            if u.author
            else None,
        }
        for u in rows
    ]


@router.post("/{project_id}/updates/draft")
async def draft_project_pulse_with_ai(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """AI 一键起草本周健康脉冲草稿（含实时系统健康建议与指标快照预览）"""
    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_admin(db, current_user, proj)

    brief = await get_project_executive_brief(
        db, project=proj, user=current_user, force_refresh=True, use_llm=True
    )
    iso_week = date.today().isocalendar().week
    return {
        "title": f"{proj.name} · 第 {iso_week} 周项目健康脉冲",
        "health_status": brief["facts"]["health_status"],
        "system_health_status": brief["facts"]["system_health"],
        "content_md": brief["brief_md"],
        "metrics_preview": brief["facts"]["metrics"],
        "ai_powered": brief["ai_powered"],
    }


@router.post("/{project_id}/updates", status_code=status.HTTP_201_CREATED)
async def create_project_pulse(
    project_id: uuid.UUID,
    body: ProjectPulseCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """发布健康脉冲：瞬间冻结不可变 metrics_snapshot_json，并可选一键同步飞书通知项目成员"""
    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_admin(db, current_user, proj)
    if body.health_status not in ("green", "yellow", "red"):
        raise HTTPException(status_code=400, detail="health_status 必须是 green/yellow/red")

    eval_res = await evaluate_project_health_and_metrics(db, project=proj)
    snapshot = {
        "captured_at": utc_now().isoformat(),
        **eval_res["metrics_cache"],
    }

    update_row = ProjectStatusUpdate(
        tenant_id=current_user.tenant_id,
        project_id=proj.id,
        author_id=current_user.id,
        health_status=body.health_status,
        system_health_status=eval_res["system_health"],
        title=body.title.strip(),
        content_md=body.content_md.strip(),
        metrics_snapshot_json=snapshot,
    )
    db.add(update_row)

    # 同步刷新项目健康摘要
    proj.health_summary = body.title.strip()[:500]
    await refresh_project_metrics_cache(db, tenant_id=current_user.tenant_id, project_id=proj.id)
    await db.flush()

    if body.push_feishu and module_registry.is_enabled("notification_center"):
        members = list(
            (
                await db.execute(
                    select(ProjectMember.user_id).where(
                        ProjectMember.project_id == proj.id,
                        ProjectMember.tenant_id == current_user.tenant_id,
                    )
                )
            )
            .scalars()
            .all()
        )
        recipients = list(set(members) or {current_user.id})
        from app.modules.notification_center.facade import notification_center
        from app.modules.notification_center.types import NotificationField, NotificationMessage

        h_cn = {"green": "🟢 正常", "yellow": "🟡 关注", "red": "🔴 风险"}.get(body.health_status, "🟢 正常")
        await notification_center.send(
            db,
            NotificationMessage(
                tenant_id=current_user.tenant_id,
                source="projects",
                event_type="project.weekly_pulse",
                title=f"[项目脉冲] {body.title.strip()}",
                summary=body.content_md.strip()[:300],
                recipients=recipients,
                actor_id=current_user.id,
                channels=("in_app", "feishu_dm"),
                fields=[
                    NotificationField(label="项目", value=proj.name),
                    NotificationField(label="本期健康灯", value=h_cn),
                    NotificationField(label="当前进度", value=f"{eval_res['progress_pct']}%"),
                ],
                link_type="project",
                link_id=str(proj.id),
                action_url=f"/management/projects/{proj.id}?tab=overview",
            ),
        )
        update_row.pushed_feishu_at = utc_now()

    await db.commit()
    return {
        "id": str(update_row.id),
        "title": update_row.title,
        "health_status": update_row.health_status,
        "system_health_status": update_row.system_health_status,
        "metrics_snapshot_json": update_row.metrics_snapshot_json,
        "pushed_feishu_at": update_row.pushed_feishu_at.isoformat() if update_row.pushed_feishu_at else None,
        "created_at": update_row.created_at.isoformat() if update_row.created_at else None,
    }


# ===================== 9 类高价值变更审计流（Append-Only） =====================

@router.get("/{project_id}/activities")
async def list_project_activities(
    project_id: uuid.UUID,
    action_type: str | None = Query(None),
    actor_id: uuid.UUID | None = Query(None),
    limit: int = Query(60, ge=1, le=200),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> list[dict[str, Any]]:
    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_view(db, current_user, proj)
    stmt = (
        select(ProjectActivity)
        .where(
            ProjectActivity.tenant_id == current_user.tenant_id,
            ProjectActivity.project_id == proj.id,
        )
        .options(selectinload(ProjectActivity.actor))
    )
    if action_type:
        stmt = stmt.where(ProjectActivity.action_type == action_type)
    if actor_id:
        stmt = stmt.where(ProjectActivity.actor_id == actor_id)
    rows = list((await db.execute(stmt.order_by(ProjectActivity.created_at.desc()).limit(limit))).scalars().all())
    return [
        {
            "id": str(a.id),
            "action_type": a.action_type,
            "target_type": a.target_type,
            "target_id": a.target_id,
            "summary": a.summary,
            "detail_json": a.detail_json or {},
            "created_at": a.created_at.isoformat() if a.created_at else None,
            "actor_name": (a.actor.full_name or a.actor.username) if a.actor else "系统",
        }
        for a in rows
    ]


# ===================== 项目域专属轻量 @提及 评论（milestone / pulse / risk） =====================

@router.get("/{project_id}/comments")
async def list_project_comments(
    project_id: uuid.UUID,
    entity_type: str = Query(..., description="milestone / pulse / risk"),
    entity_id: uuid.UUID = Query(...),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> list[dict[str, Any]]:
    if entity_type not in ALLOWED_COMMENT_ENTITIES:
        raise HTTPException(status_code=400, detail="project_comments 仅支持 milestone / pulse / risk")
    proj = await _get_project(db, project_id, current_user.tenant_id)
    await assert_project_view(db, current_user, proj)
    rows = list(
        (
            await db.execute(
                select(ProjectComment)
                .where(
                    ProjectComment.tenant_id == current_user.tenant_id,
                    ProjectComment.project_id == proj.id,
                    ProjectComment.entity_type == entity_type,
                    ProjectComment.entity_id == entity_id,
                    ProjectComment.is_deleted.is_(False),
                )
                .options(selectinload(ProjectComment.author))
                .order_by(ProjectComment.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": str(c.id),
            "entity_type": c.entity_type,
            "entity_id": str(c.entity_id),
            "parent_id": str(c.parent_id) if c.parent_id else None,
            "content": c.content,
            "mentioned_user_ids": list(c.mentioned_user_ids or []),
            "created_at": c.created_at.isoformat() if c.created_at else None,
            "author": {
                "id": str(c.author.id),
                "username": c.author.username,
                "full_name": c.author.full_name,
                "avatar_url": c.author.avatar_url,
            }
            if c.author
            else None,
        }
        for c in rows
    ]


@router.post("/{project_id}/comments", status_code=status.HTTP_201_CREATED)
async def create_project_comment(
    project_id: uuid.UUID,
    body: ProjectCommentCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    if body.entity_type not in ALLOWED_COMMENT_ENTITIES:
        raise HTTPException(status_code=400, detail="project_comments 仅支持 milestone / pulse / risk")
    proj = await _get_project(db, project_id, current_user.tenant_id)
    # 只读成员也允许发表评论（按权限矩阵规范），仅校验查看权与非归档冻结
    await assert_project_view(db, current_user, proj)
    if is_project_frozen(proj):
        raise HTTPException(status_code=409, detail="项目已归档或终止，只读冻结态不允许新增评论")

    comment = ProjectComment(
        tenant_id=current_user.tenant_id,
        project_id=proj.id,
        entity_type=body.entity_type,
        entity_id=body.entity_id,
        parent_id=body.parent_id,
        author_id=current_user.id,
        content=body.content.strip(),
        mentioned_user_ids=body.mentioned_user_ids or [],
    )
    db.add(comment)
    await db.commit()

    # 若存在 @提及 用户，经 notification_center 即时推送站内信 + 飞书卡片深链
    mention_uuids: list[uuid.UUID] = []
    for raw in body.mentioned_user_ids or []:
        try:
            uid = uuid.UUID(str(raw))
            if uid != current_user.id:
                mention_uuids.append(uid)
        except ValueError:
            continue
    if mention_uuids and module_registry.is_enabled("notification_center"):
        valid_mentions = list(
            (
                await db.execute(
                    select(User.id).where(User.tenant_id == current_user.tenant_id, User.id.in_(mention_uuids))
                )
            )
            .scalars()
            .all()
        )
        from app.modules.notification_center.facade import notification_center
        from app.modules.notification_center.types import NotificationField, NotificationMessage

        tab = "plan" if body.entity_type == "milestone" else ("docs" if body.entity_type == "risk" else "overview")
        if valid_mentions:
            await notification_center.send(
                db,
                NotificationMessage(
                    tenant_id=current_user.tenant_id,
                    source="projects",
                    event_type="project.comment_mention",
                    title=f"[@提及] {current_user.full_name or current_user.username} 在 {proj.name} 中提到了你",
                    summary=body.content.strip()[:200],
                    recipients=valid_mentions,
                    actor_id=current_user.id,
                    channels=("in_app", "feishu_dm"),
                    fields=[
                        NotificationField(label="项目", value=proj.name),
                        NotificationField(label="对象", value=body.entity_type),
                    ],
                    link_type="project",
                    link_id=str(proj.id),
                    action_url=f"/management/projects/{proj.id}?tab={tab}",
                ),
            )
            await db.commit()

    return {
        "id": str(comment.id),
        "entity_type": comment.entity_type,
        "entity_id": str(comment.entity_id),
        "content": comment.content,
        "mentioned_user_ids": list(comment.mentioned_user_ids or []),
        "created_at": comment.created_at.isoformat() if comment.created_at else None,
        "author": {
            "id": str(current_user.id),
            "username": current_user.username,
            "full_name": current_user.full_name,
            "avatar_url": current_user.avatar_url,
        },
    }
