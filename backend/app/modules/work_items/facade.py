"""
工作项域对外唯一门面（WorkItems Facade）

设计规范（v2.3）：
- 所有写方法均显式接收 `(db, actor: User, ...)`，不耦合 FastAPI Depends，可供 HTTP 路由、
  `ai_platform/testops_tools`、飞书 `inbound_router`、`worker_main` 及未来测试/项目模块零摩擦共用；
- 写方法默认 `auto_commit=True`；若外部需要在同一事务内原子提交（如 `AIIntent` 确认落库），
  可传 `auto_commit=False` 获取 `(result, pending_events)`，待外层 `await db.commit()` 后再调用 `publish_pending_events(events)`；
- 严禁外部模块直接 `INSERT/UPDATE/DELETE` 缺陷相关表。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.user import User
from app.modules.notification_center.types import DigestTodoItem, DueReminderItem
from app.modules.projects.facade import get_visible_project_ids
from app.modules.work_items.defects.models import (
    Defect as DefectModel,
    DefectState as DefectStateModel,
)
from app.modules.work_items.defects.schemas import (
    DefectBatchUpdate,
    DefectBatchUpdateResult,
    DefectCreate,
    DefectUpdate,
)
from app.modules.work_items.defects.service import (
    batch_update_defects_service,
    create_comment_service,
    create_defect_service,
    delete_defect_service,
    publish_pending_events,
    transition_defect_status_service,
    update_defect_service,
)
from app.modules.work_items.shared.east8_time import parse_due_datetime
from app.modules.work_items.shared.link_models import WorkItemLink
from app.modules.work_items.shared.link_service import (
    LinkCreateSpec,
    create_link,
    list_links_for_entity,
)

CLOSED_DEFECT_STATE_NAMES = {"已关闭", "关闭", "closed", "已拒绝", "rejected", "已取消", "cancelled"}


@dataclass(frozen=True)
class DefectBrief:
    id: uuid.UUID
    defect_num: str
    title: str
    status: str
    severity: str
    project_id: uuid.UUID
    assignee_ids: tuple[uuid.UUID, ...] = ()


async def create_defect(
    db: AsyncSession,
    actor: User,
    data: DefectCreate,
    *,
    history_comment: str = "创建缺陷",
    links: Iterable[LinkCreateSpec | dict[str, Any]] | None = None,
    auto_commit: bool = True,
) -> tuple[DefectModel, list[Any]]:
    return await create_defect_service(
        db,
        actor=actor,
        data=data,
        history_comment=history_comment,
        links=links,
        auto_commit=auto_commit,
    )


async def update_defect(
    db: AsyncSession,
    actor: User,
    defect_id: uuid.UUID,
    data: DefectUpdate,
    *,
    auto_commit: bool = True,
) -> tuple[DefectModel | None, list[Any]]:
    return await update_defect_service(
        db,
        actor=actor,
        defect_id=defect_id,
        data=data,
        auto_commit=auto_commit,
    )


async def transition_defect(
    db: AsyncSession,
    actor: User,
    defect_id: uuid.UUID,
    to_status: str,
    *,
    comment: str | None = None,
    notify: bool = True,
    add_comment_record: bool = False,
    require_resolution: bool = False,
    auto_commit: bool = True,
) -> tuple[DefectModel | None, list[Any]]:
    return await transition_defect_status_service(
        db,
        actor=actor,
        defect_id=defect_id,
        to_status=to_status,
        comment=comment,
        notify=notify,
        add_comment_record=add_comment_record,
        require_resolution=require_resolution,
        auto_commit=auto_commit,
    )


async def batch_update_defects(
    db: AsyncSession,
    actor: User,
    data: DefectBatchUpdate,
    *,
    auto_commit: bool = True,
) -> tuple[DefectBatchUpdateResult, list[Any]]:
    return await batch_update_defects_service(
        db,
        actor=actor,
        data=data,
        auto_commit=auto_commit,
    )


async def add_comment(
    db: AsyncSession,
    actor: User,
    defect_id: uuid.UUID,
    content: str,
    *,
    parent_id: uuid.UUID | None = None,
    auto_commit: bool = True,
) -> tuple[Any, list[Any]]:
    return await create_comment_service(
        db,
        actor=actor,
        defect_id=defect_id,
        content=content,
        parent_id=parent_id,
        auto_commit=auto_commit,
    )


async def delete_defect(
    db: AsyncSession,
    actor: User,
    defect_id: uuid.UUID,
    *,
    auto_commit: bool = True,
) -> tuple[bool, list[Any]]:
    return await delete_defect_service(
        db,
        actor=actor,
        defect_id=defect_id,
        auto_commit=auto_commit,
    )


async def get_defect_brief(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    defect_id: uuid.UUID,
) -> DefectBrief | None:
    obj = (
        await db.execute(
            select(DefectModel)
            .where(DefectModel.id == defect_id, DefectModel.tenant_id == tenant_id)
            .options(selectinload(DefectModel.assignees))
        )
    ).scalars().first()
    if obj is None:
        return None
    return DefectBrief(
        id=obj.id,
        defect_num=obj.defect_num or str(obj.id)[:8],
        title=obj.title,
        status=obj.status,
        severity=obj.severity,
        project_id=obj.project_id,
        assignee_ids=tuple(u.id for u in (obj.assignees or [])),
    )


async def list_by_links(
    db: AsyncSession,
    actor: User,
    *,
    entity_type: str,
    entity_id: str | uuid.UUID,
) -> list[WorkItemLink]:
    visible_pids = await get_visible_project_ids(db, actor, module="work_items", action="read")
    return await list_links_for_entity(
        db,
        tenant_id=actor.tenant_id,
        entity_type=entity_type,
        entity_id=entity_id,
        visible_project_ids=visible_pids,
    )


async def get_project_summary(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    project_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, dict[str, int]]:
    """按项目批量统计总缺陷数与未关闭缺陷数（供项目管理/仪表盘聚合）"""
    if not project_ids:
        return {}
    closed_states = set(
        (
            await db.execute(
                select(DefectStateModel.name).where(
                    DefectStateModel.tenant_id == tenant_id,
                    DefectStateModel.is_closed.is_(True),
                )
            )
        )
        .scalars()
        .all()
    )
    rows = (
        await db.execute(
            select(DefectModel.project_id, DefectModel.status, func.count(DefectModel.id))
            .where(DefectModel.tenant_id == tenant_id, DefectModel.project_id.in_(project_ids))
            .group_by(DefectModel.project_id, DefectModel.status)
        )
    ).all()
    summary: dict[uuid.UUID, dict[str, int]] = {
        pid: {"total": 0, "open": 0, "closed": 0} for pid in project_ids
    }
    for pid, st, cnt in rows:
        bucket = summary.setdefault(pid, {"total": 0, "open": 0, "closed": 0})
        bucket["total"] += int(cnt)
        if st in closed_states or (st or "").strip().lower() in CLOSED_DEFECT_STATE_NAMES:
            bucket["closed"] += int(cnt)
        else:
            bucket["open"] += int(cnt)
    return summary


async def fetch_due_reminder_items(db: AsyncSession, tenant_id: uuid.UUID) -> list[DueReminderItem]:
    """供定时到期/逾期扫描（ReminderSourceProvider）拉取未关闭缺陷列表"""
    stmt = (
        select(DefectModel)
        .where(DefectModel.tenant_id == tenant_id)
        .options(
            selectinload(DefectModel.assignees),
            selectinload(DefectModel.developers),
            selectinload(DefectModel.testers),
        )
    )
    defects = (await db.execute(stmt)).scalars().all()
    items: list[DueReminderItem] = []
    for d in defects:
        st_clean = (d.status or "").strip()
        if st_clean in CLOSED_DEFECT_STATE_NAMES or st_clean.lower() in CLOSED_DEFECT_STATE_NAMES:
            continue
        due_dt = parse_due_datetime(getattr(d, "due_date", None), d.custom_data)
        if due_dt is None:
            continue
        recipients = list(d.assignees or [])
        if not recipients:
            recipients = list(d.developers or []) or list(d.testers or [])
        recipient_ids = tuple(dict.fromkeys(u.id for u in recipients))
        if not recipient_ids:
            continue
        items.append(
            DueReminderItem(
                entity_type="defect",
                entity_id=str(d.id),
                display_num=d.defect_num or str(d.id)[:8],
                title=d.title,
                status=d.status,
                priority=d.severity,
                due_at=due_dt,
                recipient_user_ids=recipient_ids,
                detail_path=f"/defects/{d.id}",
                project_id=d.project_id,
            )
        )
    return items


async def fetch_open_digest_items(db: AsyncSession, tenant_id: uuid.UUID) -> list[DigestTodoItem]:
    """供每日个人任务状态汇总（ReminderSourceProvider）拉取未关闭缺陷列表"""
    stmt = (
        select(DefectModel)
        .where(DefectModel.tenant_id == tenant_id)
        .options(selectinload(DefectModel.assignees))
    )
    defects = (await db.execute(stmt)).scalars().all()
    items: list[DigestTodoItem] = []
    for d in defects:
        st_clean = (d.status or "").strip()
        if st_clean in CLOSED_DEFECT_STATE_NAMES or st_clean.lower() in CLOSED_DEFECT_STATE_NAMES:
            continue
        items.append(
            DigestTodoItem(
                entity_type="defect",
                entity_id=str(d.id),
                code=d.defect_num or f"DEF-{str(d.id)[:6]}",
                title=d.title,
                status=d.status or "待处理",
                due_at=parse_due_datetime(getattr(d, "due_date", None), d.custom_data),
                assignee_user_ids=tuple(u.id for u in (d.assignees or [])),
            )
        )
    return items


async def get_defect_dashboard_stats(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
) -> dict[str, int]:
    """获取当前租户缺陷总览统计（供 infra 仪表盘卡片插件聚合）"""
    closed_states = set(
        (
            await db.execute(
                select(DefectStateModel.name).where(
                    DefectStateModel.tenant_id == tenant_id,
                    DefectStateModel.is_closed.is_(True),
                )
            )
        )
        .scalars()
        .all()
    )
    rows = (
        await db.execute(
            select(DefectModel.status, func.count(DefectModel.id))
            .where(DefectModel.tenant_id == tenant_id)
            .group_by(DefectModel.status)
        )
    ).all()
    total = 0
    closed = 0
    for st, cnt in rows:
        n = int(cnt)
        total += n
        if st in closed_states or (st or "").strip().lower() in CLOSED_DEFECT_STATE_NAMES:
            closed += n
    return {"total": total, "open": total - closed, "closed": closed}


async def get_defect_briefs_map(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    defect_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, DefectBrief]:
    """批量获取缺陷简要信息（供测试管理展示关联缺陷与待复测进度，零跨表直查）"""
    if not defect_ids:
        return {}
    rows = list(
        (
            await db.execute(
                select(DefectModel)
                .where(DefectModel.tenant_id == tenant_id, DefectModel.id.in_(defect_ids))
                .options(selectinload(DefectModel.assignees))
            )
        )
        .scalars()
        .all()
    )
    return {
        obj.id: DefectBrief(
            id=obj.id,
            defect_num=obj.defect_num or str(obj.id)[:8],
            title=obj.title,
            status=obj.status,
            severity=obj.severity,
            project_id=obj.project_id,
            assignee_ids=tuple(u.id for u in (obj.assignees or [])),
        )
        for obj in rows
    }


async def list_open_defects_for_user(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    project_id: uuid.UUID | None = None,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """供测试概览（DEV 视角）拉取指派给当前用户的未关闭缺陷摘要"""
    closed_states = set(
        (
            await db.execute(
                select(DefectStateModel.name).where(
                    DefectStateModel.tenant_id == tenant_id,
                    DefectStateModel.is_closed.is_(True),
                )
            )
        )
        .scalars()
        .all()
    )
    stmt = (
        select(DefectModel)
        .where(
            DefectModel.tenant_id == tenant_id,
            DefectModel.assignees.any(User.id == user_id),
        )
        .order_by(DefectModel.updated_at.desc())
        .limit(limit * 3)
    )
    if project_id is not None:
        stmt = stmt.where(DefectModel.project_id == project_id)
    rows = list((await db.execute(stmt)).scalars().all())
    out: list[dict[str, Any]] = []
    for d in rows:
        st_clean = (d.status or "").strip()
        if st_clean in closed_states or st_clean.lower() in CLOSED_DEFECT_STATE_NAMES:
            continue
        out.append(
            {
                "id": str(d.id),
                "defect_num": d.defect_num or str(d.id)[:8],
                "title": d.title,
                "status": d.status,
                "severity": d.severity,
                "project_id": str(d.project_id) if d.project_id else None,
                "updated_at": d.updated_at.isoformat() if d.updated_at else None,
            }
        )
        if len(out) >= limit:
            break
    return out


async def get_open_high_severity_counts_by_project(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    project_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, dict[str, int]]:
    """按项目统计未关闭 P0/P1 高危缺陷数量（供测试概览活跃交付雷达使用）"""
    if not project_ids:
        return {}
    closed_states = set(
        (
            await db.execute(
                select(DefectStateModel.name).where(
                    DefectStateModel.tenant_id == tenant_id,
                    DefectStateModel.is_closed.is_(True),
                )
            )
        )
        .scalars()
        .all()
    )
    rows = (
        await db.execute(
            select(DefectModel.project_id, DefectModel.status, DefectModel.severity, func.count(DefectModel.id))
            .where(DefectModel.tenant_id == tenant_id, DefectModel.project_id.in_(project_ids))
            .group_by(DefectModel.project_id, DefectModel.status, DefectModel.severity)
        )
    ).all()
    out: dict[uuid.UUID, dict[str, int]] = {pid: {"p0": 0, "p1": 0, "open": 0} for pid in project_ids}
    for pid, st, sev, cnt in rows:
        st_clean = (st or "").strip()
        if st_clean in closed_states or st_clean.lower() in CLOSED_DEFECT_STATE_NAMES:
            continue
        bucket = out.setdefault(pid, {"p0": 0, "p1": 0, "open": 0})
        n = int(cnt or 0)
        bucket["open"] += n
        sev_up = str(sev or "").strip().upper()
        if sev_up in ("P0", "CRITICAL", "致命", "阻塞"):
            bucket["p0"] += n
        elif sev_up in ("P1", "HIGH", "严重"):
            bucket["p1"] += n
    return out


__all__ = [
    "DefectBrief",
    "LinkCreateSpec",
    "create_link",
    "create_defect",
    "update_defect",
    "transition_defect",
    "batch_update_defects",
    "add_comment",
    "delete_defect",
    "get_defect_brief",
    "get_defect_briefs_map",
    "list_open_defects_for_user",
    "get_open_high_severity_counts_by_project",
    "list_by_links",
    "get_project_summary",
    "get_defect_dashboard_stats",
    "fetch_due_reminder_items",
    "fetch_open_digest_items",
    "publish_pending_events",
]
