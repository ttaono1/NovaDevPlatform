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


RESOLVED_DEFECT_STATE_NAMES = {
    "已完成",
    "已解决",
    "待验证",
    "已修复",
    "已关闭",
    "关闭",
    "closed",
    "resolved",
    "已拒绝",
    "rejected",
    "已取消",
    "cancelled",
}


async def get_defect_resolution_map(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    defect_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, dict[str, Any]]:
    """批量查询缺陷当前状态及是否已解决/已关闭（供 test_management 多缺陷待复测判断与报告消费）"""
    if not defect_ids:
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
            select(DefectModel)
            .where(DefectModel.tenant_id == tenant_id, DefectModel.id.in_(list(defect_ids)))
            .options(selectinload(DefectModel.assignees))
        )
    ).scalars().all()
    out: dict[uuid.UUID, dict[str, Any]] = {}
    for d in rows:
        st = (d.status or "").strip()
        is_closed = st in closed_states or st.lower() in CLOSED_DEFECT_STATE_NAMES
        is_resolved = is_closed or st in RESOLVED_DEFECT_STATE_NAMES or st.lower() in RESOLVED_DEFECT_STATE_NAMES
        out[d.id] = {
            "id": str(d.id),
            "defect_num": d.defect_num or str(d.id)[:8],
            "title": d.title,
            "severity": d.severity,
            "status": d.status,
            "is_resolved": is_resolved,
            "is_closed": is_closed,
            "project_id": str(d.project_id) if d.project_id else None,
            "commit_records": getattr(d, "commit_records", None),
            "reopen_count": int(getattr(d, "reopen_count", 0) or 0),
            "root_cause": getattr(d, "root_cause", None) or (d.custom_data or {}).get("root_cause"),
            "assignees": [
                {"id": str(u.id), "username": u.username, "full_name": u.full_name}
                for u in (d.assignees or [])
            ],
            "created_at": d.created_at.isoformat() if d.created_at else None,
            "resolved_at": d.resolved_at.isoformat() if d.resolved_at else None,
        }
    return out


async def get_defect_report_stats(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    defect_ids: Sequence[uuid.UUID],
    project_id: uuid.UUID | None = None,
    version_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """供发布质量报告中心消费的全链路缺陷统计与高危遗留清单（经 Facade 严格跨模块隔离）"""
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
    ids_set = {d for d in defect_ids if d}
    rows: list[DefectModel] = []
    if ids_set:
        rows = list(
            (
                await db.execute(
                    select(DefectModel)
                    .where(DefectModel.tenant_id == tenant_id, DefectModel.id.in_(list(ids_set)))
                    .options(selectinload(DefectModel.assignees))
                )
            )
            .scalars()
            .all()
        )
    elif project_id or version_id:
        from sqlalchemy import or_

        stmt = (
            select(DefectModel)
            .where(DefectModel.tenant_id == tenant_id)
            .options(selectinload(DefectModel.assignees))
        )
        if project_id:
            stmt = stmt.where(DefectModel.project_id == project_id)
        if version_id:
            stmt = stmt.where(
                or_(
                    DefectModel.affected_version_id == version_id,
                    DefectModel.fix_version_id == version_id,
                )
            )
        rows = list((await db.execute(stmt.order_by(DefectModel.created_at.desc()).limit(300))).scalars().all())

    # 基于 DefectHistory 统计真实重开次数（从已关闭/已解决态回到开放态的流转记录）
    reopen_map: dict[uuid.UUID, int] = {}
    if rows:
        from app.modules.work_items.defects.models import DefectHistory as DefectHistoryModel

        d_ids = [d.id for d in rows]
        hist_rows = (
            await db.execute(
                select(
                    DefectHistoryModel.defect_id,
                    DefectHistoryModel.from_status,
                    DefectHistoryModel.to_status,
                ).where(DefectHistoryModel.defect_id.in_(d_ids))
            )
        ).all()
        resolved_all = closed_states | CLOSED_DEFECT_STATE_NAMES | RESOLVED_DEFECT_STATE_NAMES
        for did_h, f_st, t_st in hist_rows:
            fs = (f_st or "").strip()
            ts = (t_st or "").strip()
            if (fs in resolved_all or fs.lower() in resolved_all) and not (
                ts in resolved_all or ts.lower() in resolved_all
            ):
                reopen_map[did_h] = reopen_map.get(did_h, 0) + 1

    by_severity: dict[str, int] = {}
    by_status: dict[str, int] = {}
    by_root_cause: dict[str, int] = {}
    open_high_defects: list[dict[str, Any]] = []
    all_defects: list[dict[str, Any]] = []
    open_p0 = 0
    open_p1 = 0
    open_total = 0
    closed_total = 0
    reopened_total = 0

    for d in rows:
        st = (d.status or "未知").strip()
        sev = (d.severity or "P2").strip()
        by_severity[sev] = by_severity.get(sev, 0) + 1
        by_status[st] = by_status.get(st, 0) + 1
        rc = getattr(d, "root_cause", None) or (d.custom_data or {}).get("root_cause") or "未分类"
        by_root_cause[str(rc)] = by_root_cause.get(str(rc), 0) + 1

        reopen_cnt = int(reopen_map.get(d.id, 0) or 0)
        if reopen_cnt > 0:
            reopened_total += 1

        is_closed = st in closed_states or st.lower() in CLOSED_DEFECT_STATE_NAMES
        is_resolved = is_closed or st in RESOLVED_DEFECT_STATE_NAMES or st.lower() in RESOLVED_DEFECT_STATE_NAMES
        item_dict = {
            "id": str(d.id),
            "defect_num": d.defect_num or str(d.id)[:8],
            "title": d.title,
            "severity": sev,
            "status": st,
            "is_closed": is_closed,
            "is_resolved": is_resolved,
            "reopen_count": reopen_cnt,
            "commit_records": getattr(d, "commit_records", None) or "",
            "assignees": [u.full_name or u.username for u in (d.assignees or [])],
            "created_at": d.created_at.isoformat() if d.created_at else None,
        }
        all_defects.append(item_dict)

        if is_closed:
            closed_total += 1
        else:
            open_total += 1
            sev_up = sev.upper()
            if sev_up in ("P0", "CRITICAL", "致命", "阻塞"):
                open_p0 += 1
                open_high_defects.append(item_dict)
            elif sev_up in ("P1", "HIGH", "严重"):
                open_p1 += 1
                open_high_defects.append(item_dict)

    total = len(rows)
    return {
        "total": total,
        "open_total": open_total,
        "closed_total": closed_total,
        "open_p0": open_p0,
        "open_p1": open_p1,
        "reopen_rate": round((reopened_total / total) * 100, 1) if total > 0 else 0.0,
        "by_severity": by_severity,
        "by_status": by_status,
        "by_root_cause": by_root_cause,
        "open_high_defects": open_high_defects,
        "defects": all_defects,
    }


async def get_linked_entity_ids_batch(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    entity_type: str,
    entity_ids: Sequence[str | uuid.UUID],
    other_type: str,
) -> dict[str, list[str]]:
    """
    批量查询指定实体集合关联到的另一类实体 ID 映射（严格模块边界 Facade，消除调用方直查 WorkItemLink & N+1）。
    返回: {entity_id_lower: [other_id_lower, ...]}
    """
    from sqlalchemy import and_, or_

    id_strs = list({str(x).lower() for x in entity_ids if x})
    if not id_strs:
        return {}
    links = (
        await db.execute(
            select(WorkItemLink).where(
                WorkItemLink.tenant_id == tenant_id,
                or_(
                    and_(
                        WorkItemLink.source_type == entity_type,
                        WorkItemLink.source_id.in_(id_strs),
                        WorkItemLink.target_type == other_type,
                    ),
                    and_(
                        WorkItemLink.target_type == entity_type,
                        WorkItemLink.target_id.in_(id_strs),
                        WorkItemLink.source_type == other_type,
                    ),
                ),
            )
        )
    ).scalars().all()
    out: dict[str, list[str]] = {}
    for lk in links:
        if lk.source_type == entity_type:
            k = (lk.source_id or "").lower()
            v = (lk.target_id or "").lower()
        else:
            k = (lk.target_id or "").lower()
            v = (lk.source_id or "").lower()
        if k and v:
            lst = out.setdefault(k, [])
            if v not in lst:
                lst.append(v)
    return out


async def count_linked_sources(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    source_type: str,
    relation_type: str,
    source_ids: Sequence[str | uuid.UUID] | None = None,
) -> int:
    """按 source_type + relation_type 统计已建立关联的去重源实体数量（严格经由 work_items.facade）"""
    conds = [
        WorkItemLink.tenant_id == tenant_id,
        WorkItemLink.source_type == source_type,
        WorkItemLink.relation_type == relation_type,
    ]
    if source_ids is not None:
        id_strs = [str(x).lower() for x in source_ids if x]
        if not id_strs:
            return 0
        conds.append(WorkItemLink.source_id.in_(id_strs))
    return int(
        (await db.scalar(select(func.count(func.distinct(WorkItemLink.source_id))).where(*conds)))
        or 0
    )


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
    "get_defect_resolution_map",
    "get_defect_report_stats",
    "get_linked_entity_ids_batch",
    "count_linked_sources",
    "list_open_defects_for_user",
    "get_open_high_severity_counts_by_project",
    "list_by_links",
    "get_project_summary",
    "get_defect_dashboard_stats",
    "fetch_due_reminder_items",
    "fetch_open_digest_items",
    "publish_pending_events",
]
