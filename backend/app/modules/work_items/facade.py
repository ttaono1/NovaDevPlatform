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


async def _get_closed_defect_states(db: AsyncSession, tenant_id: uuid.UUID) -> set[str]:
    rows = (
        await db.execute(
            select(DefectStateModel.name).where(
                DefectStateModel.tenant_id == tenant_id,
                DefectStateModel.is_closed.is_(True),
            )
        )
    ).scalars().all()
    return set(rows) | CLOSED_DEFECT_STATE_NAMES


async def get_project_req_task_summary(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
) -> dict[str, Any]:
    """统计项目下需求与研发任务进展（供项目健康评估与总览卡片消费）"""
    from app.modules.work_items.shared.req_task_models import (
        REQ_CLOSED_STATUSES,
        REQ_DONE_STATUSES,
        TASK_CLOSED_STATUSES,
        TASK_DONE_STATUSES,
        WIRequirement,
        WITask,
    )

    reqs = list(
        (
            await db.execute(
                select(WIRequirement).where(
                    WIRequirement.tenant_id == tenant_id,
                    WIRequirement.project_id == project_id,
                    WIRequirement.is_deleted.is_(False),
                )
            )
        )
        .scalars()
        .all()
    )
    tasks = list(
        (
            await db.execute(
                select(WITask).where(
                    WITask.tenant_id == tenant_id,
                    WITask.project_id == project_id,
                    WITask.is_deleted.is_(False),
                )
            )
        )
        .scalars()
        .all()
    )
    req_active = [r for r in reqs if r.status != "rejected"]
    task_active = [t for t in tasks if t.status != "cancelled"]
    # 3 级父子任务防重复计数：仅统计叶子任务工时与点数
    parent_task_ids = {t.parent_id for t in task_active if t.parent_id}
    leaf_tasks = [t for t in task_active if t.id not in parent_task_ids]
    dev_tasks = [t for t in task_active if (t.task_type or "dev") != "test"]
    qa_tasks = [t for t in task_active if (t.task_type or "dev") == "test"]
    dev_leaf_tasks = [t for t in leaf_tasks if (t.task_type or "dev") != "test"]
    qa_leaf_tasks = [t for t in leaf_tasks if (t.task_type or "dev") == "test"]
    return {
        "req_total": len(req_active),
        "req_done": sum(1 for r in req_active if r.status in REQ_DONE_STATUSES),
        "req_open": sum(1 for r in req_active if r.status not in REQ_CLOSED_STATUSES),
        "req_in_testing": sum(1 for r in req_active if r.status == "testing"),
        "req_scope_change_count": sum(1 for r in req_active if r.is_scope_change),
        "task_total": len(task_active),
        "task_done": sum(1 for t in task_active if t.status in TASK_DONE_STATUSES),
        "task_open": sum(1 for t in task_active if t.status not in TASK_CLOSED_STATUSES),
        "dev_task_total": len(dev_tasks),
        "dev_task_done": sum(1 for t in dev_tasks if t.status in TASK_DONE_STATUSES),
        "dev_hours_total": round(sum(float(t.estimate_hours or 0) for t in dev_leaf_tasks), 1),
        "dev_hours_done": round(
            sum(float(t.estimate_hours or 0) for t in dev_leaf_tasks if t.status in TASK_DONE_STATUSES), 1
        ),
        "qa_task_total": len(qa_tasks),
        "qa_task_done": sum(1 for t in qa_tasks if t.status in TASK_DONE_STATUSES),
        "qa_hours_total": round(sum(float(t.estimate_hours or 0) for t in qa_leaf_tasks), 1),
        "qa_hours_done": round(
            sum(float(t.estimate_hours or 0) for t in qa_leaf_tasks if t.status in TASK_DONE_STATUSES), 1
        ),
        "req_points_total": round(sum(float(r.story_points or 0) for r in req_active), 1),
        "req_points_done": round(
            sum(float(r.story_points or 0) for r in req_active if r.status in REQ_DONE_STATUSES), 1
        ),
        "task_points_total": round(sum(float(t.story_points or 0) for t in leaf_tasks), 1),
        "task_points_done": round(
            sum(float(t.story_points or 0) for t in leaf_tasks if t.status in TASK_DONE_STATUSES), 1
        ),
    }


async def get_project_dev_track_for_gantt(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
) -> dict[str, Any]:
    """供项目总控台三轨树形甘特图轨道 2（开发执行轨道：Sprint → REQ → TASK）消费"""
    from app.modules.work_items.shared.req_task_models import TASK_DONE_STATUSES, WIRequirement, WITask

    reqs = list(
        (
            await db.execute(
                select(WIRequirement)
                .where(
                    WIRequirement.tenant_id == tenant_id,
                    WIRequirement.project_id == project_id,
                    WIRequirement.is_deleted.is_(False),
                    WIRequirement.status != "rejected",
                )
                .options(selectinload(WIRequirement.owner), selectinload(WIRequirement.dev_owner))
                .order_by(WIRequirement.seq.asc())
            )
        )
        .scalars()
        .all()
    )
    tasks = list(
        (
            await db.execute(
                select(WITask)
                .where(
                    WITask.tenant_id == tenant_id,
                    WITask.project_id == project_id,
                    WITask.is_deleted.is_(False),
                    WITask.status != "cancelled",
                )
                .options(selectinload(WITask.assignee))
                .order_by(WITask.seq.asc())
            )
        )
        .scalars()
        .all()
    )

    tasks_by_req: dict[uuid.UUID, list[WITask]] = {}
    orphan_tasks: list[WITask] = []
    for t in tasks:
        if t.requirement_id:
            tasks_by_req.setdefault(t.requirement_id, []).append(t)
        else:
            orphan_tasks.append(t)

    req_nodes: list[dict[str, Any]] = []
    for r in reqs:
        tlist = tasks_by_req.get(r.id, [])
        t_done = sum(1 for t in tlist if t.status in TASK_DONE_STATUSES)
        dev_t = [t for t in tlist if (t.task_type or "dev") != "test"]
        qa_t = [t for t in tlist if (t.task_type or "dev") == "test"]
        # 若需求无计划日期，回退取子任务最早开始/最晚结束
        starts = [d for d in [r.planned_start, *[t.planned_start for t in tlist]] if d is not None]
        ends = [d for d in [r.planned_end, *[t.planned_end for t in tlist]] if d is not None]
        eff_owner_id = r.dev_owner_id or r.owner_id
        req_nodes.append(
            {
                "id": str(r.id),
                "code": r.req_code,
                "title": r.title,
                "status": r.status,
                "priority": r.priority,
                "version_id": str(r.version_id) if r.version_id else None,
                "sprint_id": str(r.sprint_id) if r.sprint_id else None,
                "milestone_id": str(r.milestone_id) if r.milestone_id else None,
                "owner_id": str(eff_owner_id) if eff_owner_id else None,
                "owner_name": (r.dev_owner.full_name or r.dev_owner.username)
                if r.dev_owner
                else ((r.owner.full_name or r.owner.username) if r.owner else None),
                "planned_start": min(starts).isoformat() if starts else None,
                "planned_end": max(ends).isoformat() if ends else None,
                "story_points": float(r.story_points or 0),
                "is_scope_change": bool(r.is_scope_change),
                "platform_tags": list(r.platform_tags or []),
                "task_total": len(tlist),
                "task_done": t_done,
                "dev_task_total": len(dev_t),
                "dev_task_done": sum(1 for t in dev_t if t.status in TASK_DONE_STATUSES),
                "qa_task_total": len(qa_t),
                "qa_task_done": sum(1 for t in qa_t if t.status in TASK_DONE_STATUSES),
                "progress_pct": round((t_done / len(tlist)) * 100) if tlist else (100 if r.status in ("accepted", "released") else 0),
                "tasks": [
                    {
                        "id": str(t.id),
                        "code": t.task_code,
                        "title": t.title,
                        "task_type": t.task_type or "dev",
                        "status": t.status,
                        "priority": t.priority,
                        "platform_tag": t.platform_tag,
                        "version_id": str(t.version_id) if t.version_id else (str(r.version_id) if r.version_id else None),
                        "sprint_id": str(t.sprint_id) if t.sprint_id else (str(r.sprint_id) if r.sprint_id else None),
                        "milestone_id": str(t.milestone_id) if t.milestone_id else (str(r.milestone_id) if r.milestone_id else None),
                        "assignee_id": str(t.assignee_id) if t.assignee_id else None,
                        "owner_id": str(t.assignee_id) if t.assignee_id else None,
                        "assignee_name": (t.assignee.full_name or t.assignee.username) if t.assignee else None,
                        "planned_start": t.planned_start.isoformat() if t.planned_start else None,
                        "planned_end": t.planned_end.isoformat() if t.planned_end else None,
                        "completed_at": t.completed_at.isoformat() if t.completed_at else None,
                        "story_points": float(t.story_points or 0),
                        "estimate_hours": float(t.estimate_hours) if t.estimate_hours is not None else None,
                        "is_blocked": bool(t.is_blocked),
                        "blocked_reason": t.blocked_reason,
                    }
                    for t in tlist
                ],
            }
        )

    standalone = [
        {
            "id": str(t.id),
            "code": t.task_code,
            "title": t.title,
            "task_type": t.task_type or "dev",
            "status": t.status,
            "priority": t.priority,
            "platform_tag": t.platform_tag,
            "version_id": str(t.version_id) if t.version_id else None,
            "sprint_id": str(t.sprint_id) if t.sprint_id else None,
            "milestone_id": str(t.milestone_id) if t.milestone_id else None,
            "assignee_id": str(t.assignee_id) if t.assignee_id else None,
            "owner_id": str(t.assignee_id) if t.assignee_id else None,
            "assignee_name": (t.assignee.full_name or t.assignee.username) if t.assignee else None,
            "planned_start": t.planned_start.isoformat() if t.planned_start else None,
            "planned_end": t.planned_end.isoformat() if t.planned_end else None,
            "completed_at": t.completed_at.isoformat() if t.completed_at else None,
            "story_points": float(t.story_points or 0),
            "estimate_hours": float(t.estimate_hours) if t.estimate_hours is not None else None,
            "is_blocked": bool(t.is_blocked),
            "blocked_reason": t.blocked_reason,
        }
        for t in orphan_tasks
    ]
    return {"requirements": req_nodes, "standalone_tasks": standalone}


async def get_sprint_work_items_stats(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    sprint_id: uuid.UUID,
    committed_scope: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """汇总某迭代下的需求/任务/缺陷点数与完成态，并对比 committed_scope 计算 Scope Creep（中途插单）"""
    from app.modules.work_items.shared.req_task_models import (
        REQ_DONE_STATUSES,
        TASK_DONE_STATUSES,
        WIRequirement,
        WITask,
    )

    closed_defect_states = await _get_closed_defect_states(db, tenant_id)

    reqs = list(
        (
            await db.execute(
                select(WIRequirement)
                .where(
                    WIRequirement.tenant_id == tenant_id,
                    WIRequirement.project_id == project_id,
                    WIRequirement.sprint_id == sprint_id,
                    WIRequirement.is_deleted.is_(False),
                    WIRequirement.status != "rejected",
                )
                .options(selectinload(WIRequirement.owner))
                .order_by(WIRequirement.seq.asc())
            )
        )
        .scalars()
        .all()
    )
    tasks = list(
        (
            await db.execute(
                select(WITask)
                .where(
                    WITask.tenant_id == tenant_id,
                    WITask.project_id == project_id,
                    WITask.sprint_id == sprint_id,
                    WITask.is_deleted.is_(False),
                    WITask.status != "cancelled",
                )
                .options(selectinload(WITask.assignee))
                .order_by(WITask.seq.asc())
            )
        )
        .scalars()
        .all()
    )
    defects = list(
        (
            await db.execute(
                select(DefectModel)
                .where(
                    DefectModel.tenant_id == tenant_id,
                    DefectModel.project_id == project_id,
                    DefectModel.sprint_id == sprint_id,
                )
                .options(selectinload(DefectModel.assignees))
                .order_by(DefectModel.created_at.desc())
            )
        )
        .scalars()
        .all()
    )

    # 统一按「预估工时(h)」驱动迭代燃尽图、历史速率与 Scope Creep 插单：
    # - 支持最多 3 级父子任务：若有子任务，仅叶子任务计入总工时（防止父子重复计数）；
    # - 有子任务的需求按叶子子任务工时计入，无子任务的需求按需求自身预估工时计入，缺陷每条折算 2.0h
    parent_task_ids_with_children = {t.parent_id for t in tasks if t.parent_id}
    req_ids_with_tasks = {t.requirement_id for t in tasks if t.requirement_id}
    req_task_hours_map: dict[uuid.UUID, float] = {}
    for t in tasks:
        if t.requirement_id and t.id not in parent_task_ids_with_children:
            t_hrs = float(t.estimate_hours) if t.estimate_hours is not None else float(t.story_points or 0.0)
            req_task_hours_map[t.requirement_id] = req_task_hours_map.get(t.requirement_id, 0.0) + t_hrs
    items_for_points: list[tuple[str, str, float, bool, str | None, str | None]] = []

    req_items_out = []
    for r in reqs:
        done = r.status in REQ_DONE_STATUSES
        own_hrs = float(r.story_points) if r.story_points is not None else 0.0
        eff_hrs = round(req_task_hours_map.get(r.id, own_hrs), 1)
        if r.id not in req_ids_with_tasks:
            items_for_points.append((f"req:{r.id}", r.req_code, own_hrs, done, r.actual_end.isoformat() if r.actual_end else None, str(r.id)))
        req_items_out.append(
            {
                "id": str(r.id),
                "code": r.req_code,
                "title": r.title,
                "status": r.status,
                "priority": r.priority,
                "story_points": eff_hrs,
                "estimate_hours": eff_hrs,
                "done": done,
                "is_scope_change": bool(r.is_scope_change),
                "owner_id": str(r.owner_id) if r.owner_id else None,
                "owner_name": (r.owner.full_name or r.owner.username) if r.owner else None,
            }
        )

    task_items_out = []
    for t in tasks:
        done = t.status in TASK_DONE_STATUSES
        hrs = float(t.estimate_hours) if t.estimate_hours is not None else float(t.story_points or 0.0)
        comp_d = t.completed_at.date().isoformat() if t.completed_at else None
        if t.id not in parent_task_ids_with_children:
            items_for_points.append((f"task:{t.id}", t.task_code, hrs, done, comp_d, str(t.requirement_id) if t.requirement_id else None))
        task_items_out.append(
            {
                "id": str(t.id),
                "code": t.task_code,
                "parent_id": str(t.parent_id) if t.parent_id else None,
                "title": t.title,
                "task_type": t.task_type or "dev",
                "status": t.status,
                "priority": t.priority,
                "platform_tag": t.platform_tag,
                "requirement_id": str(t.requirement_id) if t.requirement_id else None,
                "story_points": hrs,
                "estimate_hours": hrs,
                "done": done,
                "is_blocked": bool(t.is_blocked),
                "assignee_id": str(t.assignee_id) if t.assignee_id else None,
                "assignee_name": (t.assignee.full_name or t.assignee.username) if t.assignee else None,
                "completed_at": t.completed_at.isoformat() if t.completed_at else None,
            }
        )

    defect_items_out = []
    for d in defects:
        st_c = (d.status or "").strip()
        done = st_c in closed_defect_states or st_c.lower() in CLOSED_DEFECT_STATE_NAMES
        hrs = 2.0
        comp_d = d.resolved_at.date().isoformat() if d.resolved_at else None
        items_for_points.append((f"defect:{d.id}", d.defect_num or str(d.id)[:8], hrs, done, comp_d, None))
        defect_items_out.append(
            {
                "id": str(d.id),
                "defect_num": d.defect_num or str(d.id)[:8],
                "title": d.title,
                "severity": d.severity,
                "status": d.status,
                "done": done,
                "assignee_ids": [str(u.id) for u in (d.assignees or [])],
                "assignees": [u.full_name or u.username for u in (d.assignees or [])],
            }
        )

    total_points = round(sum(x[2] for x in items_for_points), 1)
    completed_points = round(sum(x[2] for x in items_for_points if x[3]), 1)
    remaining_points = round(max(0.0, total_points - completed_points), 1)

    has_frozen_scope = bool((committed_scope or {}).get("frozen_at"))
    committed_ids = set((committed_scope or {}).get("item_keys") or [])
    committed_req_ids = set((committed_scope or {}).get("req_ids") or [])
    committed_points = (
        float(committed_scope["committed_points"])
        if committed_scope and committed_scope.get("committed_points") is not None
        else total_points
    )
    added_items = (
        [
            x
            for x in items_for_points
            if x[0] not in committed_ids and not (x[0].startswith("task:") and x[5] and x[5] in committed_req_ids)
        ]
        if has_frozen_scope
        else []
    )
    added_points = round(sum(x[2] for x in added_items), 1)

    scope_snapshot = {
        "item_keys": [x[0] for x in items_for_points],
        "committed_points": total_points,
        "req_ids": [str(r.id) for r in reqs],
        "task_ids": [str(t.id) for t in tasks],
        "defect_ids": [str(d.id) for d in defects],
    }

    return {
        "requirements": req_items_out,
        "tasks": task_items_out,
        "defects": defect_items_out,
        "total_items_count": len(items_for_points),
        "completed_items_count": sum(1 for x in items_for_points if x[3]),
        "total_points": total_points,
        "completed_points": completed_points,
        "remaining_points": remaining_points,
        "committed_points": round(committed_points, 1),
        "added_points": added_points,
        "added_items_count": len(added_items),
        "added_item_codes": [x[1] for x in added_items[:20]],
        "items_for_burndown": [
            {"key": x[0], "code": x[1], "points": x[2], "done": x[3], "completed_date": x[4]}
            for x in items_for_points
        ],
        "scope_snapshot": scope_snapshot,
    }


def _apply_carryover_schedule_shift(
    obj: Any,
    *,
    to_sprint_id: uuid.UUID | None,
    from_sprint_start: Any = None,
    from_sprint_end: Any = None,
    from_version_id: uuid.UUID | None = None,
    to_sprint_start: Any = None,
    to_sprint_end: Any = None,
    to_version_id: uuid.UUID | None = None,
) -> None:
    """
    结转至新迭代时的柔性排期顺延策略：
    - 版本：原为空或跟随旧迭代版本时，自动切到新迭代关联版本；
    - 截止日/开始日：仅对原本为空或与旧迭代边界一致（跟随容器）的字段顺延到新迭代，
      严格保留人工单独精调过的子区间开始日或独立截止日，且保证 planned_start <= planned_end。
    """
    if to_sprint_id is None:
        return
    if to_version_id is not None and (
        obj.version_id is None or (from_version_id is not None and obj.version_id == from_version_id)
    ):
        obj.version_id = to_version_id

    orig_start = obj.planned_start
    orig_end = obj.planned_end
    is_end_following = orig_end is None or (from_sprint_end is not None and orig_end == from_sprint_end)
    if is_end_following:
        if to_sprint_end is not None:
            obj.planned_end = to_sprint_end
        is_start_following = orig_start is None or (
            from_sprint_start is not None and orig_start == from_sprint_start
        )
        if to_sprint_start is not None and is_start_following:
            obj.planned_start = to_sprint_start
        elif (
            obj.planned_start is not None
            and obj.planned_end is not None
            and obj.planned_start > obj.planned_end
        ):
            obj.planned_start = to_sprint_start if to_sprint_start is not None else obj.planned_end


async def carryover_sprint_work_items(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    from_sprint_id: uuid.UUID,
    to_sprint_id: uuid.UUID | None = None,
    from_sprint_start: Any = None,
    from_sprint_end: Any = None,
    from_version_id: uuid.UUID | None = None,
    to_sprint_start: Any = None,
    to_sprint_end: Any = None,
    to_version_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """
    迭代结束时将未完成的需求/任务/缺陷批量结转至目标迭代或需求池（to_sprint_id=None）。
    若结转至新迭代（to_sprint_id 非空），对原本处于空日期或与旧迭代边界同界跟随的工作项自动顺延起止日与版本，
    彻底消除结转首日全员标红假逾期，同时严格保护人工精调过的不等界子区间排期。
    """
    from app.modules.work_items.shared.req_task_models import (
        REQ_CLOSED_STATUSES,
        TASK_CLOSED_STATUSES,
        WIRequirement,
        WITask,
    )

    closed_defect_states = await _get_closed_defect_states(db, tenant_id)

    def _shift_item_schedule(obj: Any) -> None:
        _apply_carryover_schedule_shift(
            obj,
            to_sprint_id=to_sprint_id,
            from_sprint_start=from_sprint_start,
            from_sprint_end=from_sprint_end,
            from_version_id=from_version_id,
            to_sprint_start=to_sprint_start,
            to_sprint_end=to_sprint_end,
            to_version_id=to_version_id,
        )

    reqs = list(
        (
            await db.execute(
                select(WIRequirement).where(
                    WIRequirement.tenant_id == tenant_id,
                    WIRequirement.project_id == project_id,
                    WIRequirement.sprint_id == from_sprint_id,
                    WIRequirement.is_deleted.is_(False),
                )
            )
        )
        .scalars()
        .all()
    )
    carried_reqs: list[str] = []
    for r in reqs:
        if r.status not in REQ_CLOSED_STATUSES:
            r.sprint_id = to_sprint_id
            _shift_item_schedule(r)
            carried_reqs.append(r.req_code)

    tasks = list(
        (
            await db.execute(
                select(WITask).where(
                    WITask.tenant_id == tenant_id,
                    WITask.project_id == project_id,
                    WITask.sprint_id == from_sprint_id,
                    WITask.is_deleted.is_(False),
                )
            )
        )
        .scalars()
        .all()
    )
    carried_tasks: list[str] = []
    for t in tasks:
        if t.status not in TASK_CLOSED_STATUSES:
            t.sprint_id = to_sprint_id
            _shift_item_schedule(t)
            carried_tasks.append(t.task_code)

    defects = list(
        (
            await db.execute(
                select(DefectModel).where(
                    DefectModel.tenant_id == tenant_id,
                    DefectModel.project_id == project_id,
                    DefectModel.sprint_id == from_sprint_id,
                )
            )
        )
        .scalars()
        .all()
    )
    carried_defects: list[str] = []
    for d in defects:
        st_c = (d.status or "").strip()
        if st_c not in closed_defect_states and st_c.lower() not in CLOSED_DEFECT_STATE_NAMES:
            d.sprint_id = to_sprint_id
            carried_defects.append(d.defect_num or str(d.id)[:8])

    await db.flush()
    return {
        "carried_requirements": carried_reqs,
        "carried_tasks": carried_tasks,
        "carried_defects": carried_defects,
        "total_carried": len(carried_reqs) + len(carried_tasks) + len(carried_defects),
    }


async def clear_sprint_references(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    sprint_id: uuid.UUID,
) -> None:
    """迭代删除时安全清空工作项弱引用（严禁跨模块 CASCADE）"""
    from sqlalchemy import update

    from app.modules.work_items.shared.req_task_models import WIRequirement, WITask

    await db.execute(
        update(WIRequirement)
        .where(WIRequirement.tenant_id == tenant_id, WIRequirement.sprint_id == sprint_id)
        .values(sprint_id=None)
    )
    await db.execute(
        update(WITask)
        .where(WITask.tenant_id == tenant_id, WITask.sprint_id == sprint_id)
        .values(sprint_id=None)
    )
    await db.execute(
        update(DefectModel)
        .where(DefectModel.tenant_id == tenant_id, DefectModel.sprint_id == sprint_id)
        .values(sprint_id=None)
    )


async def clear_milestone_references(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    milestone_id: uuid.UUID,
) -> None:
    """里程碑删除时安全清空工作项弱引用"""
    from sqlalchemy import update

    from app.modules.work_items.shared.req_task_models import WIRequirement, WITask

    await db.execute(
        update(WIRequirement)
        .where(WIRequirement.tenant_id == tenant_id, WIRequirement.milestone_id == milestone_id)
        .values(milestone_id=None)
    )
    await db.execute(
        update(WITask)
        .where(WITask.tenant_id == tenant_id, WITask.milestone_id == milestone_id)
        .values(milestone_id=None)
    )
    await db.execute(
        update(DefectModel)
        .where(DefectModel.tenant_id == tenant_id, DefectModel.milestone_id == milestone_id)
        .values(milestone_id=None)
    )


async def get_member_workload_matrix(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    project_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, dict[str, Any]]:
    """按成员聚合活跃项目内的未完成任务/预估工时/开放需求/未关闭缺陷（供人员负载热力图消费）"""
    from app.modules.work_items.shared.req_task_models import (
        REQ_CLOSED_STATUSES,
        TASK_CLOSED_STATUSES,
        WIRequirement,
        WITask,
    )

    if not project_ids:
        return {}
    closed_defect_states = await _get_closed_defect_states(db, tenant_id)
    out: dict[uuid.UUID, dict[str, Any]] = {}

    def _bucket(uid: uuid.UUID) -> dict[str, Any]:
        return out.setdefault(
            uid,
            {
                "open_tasks": 0,
                "estimate_hours": 0.0,
                "story_points": 0.0,
                "open_reqs": 0,
                "open_defects": 0,
                "open_p0_p1": 0,
                "by_project": {},
            },
        )

    def _proj_bucket(b: dict[str, Any], pid: uuid.UUID) -> dict[str, Any]:
        return b["by_project"].setdefault(
            str(pid),
            {"open_tasks": 0, "estimate_hours": 0.0, "open_reqs": 0, "open_defects": 0, "open_p0_p1": 0},
        )

    tasks = list(
        (
            await db.execute(
                select(WITask).where(
                    WITask.tenant_id == tenant_id,
                    WITask.project_id.in_(list(project_ids)),
                    WITask.is_deleted.is_(False),
                )
            )
        )
        .scalars()
        .all()
    )
    # 3 级父子任务防重复负载计数：仅叶子任务计入成员工时负载
    parent_ids_in_scope = {t.parent_id for t in tasks if t.parent_id and t.status != "cancelled"}
    for t in tasks:
        if t.status in TASK_CLOSED_STATUSES or not t.assignee_id:
            continue
        if t.id in parent_ids_in_scope:
            continue
        b = _bucket(t.assignee_id)
        pb = _proj_bucket(b, t.project_id)
        hrs = float(t.estimate_hours or 0.0)
        pts = float(t.story_points or 1.0)
        b["open_tasks"] += 1
        b["estimate_hours"] = round(b["estimate_hours"] + hrs, 1)
        b["story_points"] = round(b["story_points"] + pts, 1)
        pb["open_tasks"] += 1
        pb["estimate_hours"] = round(pb["estimate_hours"] + hrs, 1)

    reqs = list(
        (
            await db.execute(
                select(WIRequirement).where(
                    WIRequirement.tenant_id == tenant_id,
                    WIRequirement.project_id.in_(list(project_ids)),
                    WIRequirement.is_deleted.is_(False),
                )
            )
        )
        .scalars()
        .all()
    )
    for r in reqs:
        if r.status in REQ_CLOSED_STATUSES:
            continue
        uid = r.dev_owner_id or r.owner_id
        if not uid:
            continue
        b = _bucket(uid)
        pb = _proj_bucket(b, r.project_id)
        b["open_reqs"] += 1
        pb["open_reqs"] += 1

    defects = list(
        (
            await db.execute(
                select(DefectModel)
                .where(
                    DefectModel.tenant_id == tenant_id,
                    DefectModel.project_id.in_(list(project_ids)),
                )
                .options(selectinload(DefectModel.assignees))
            )
        )
        .scalars()
        .all()
    )
    for d in defects:
        st_c = (d.status or "").strip()
        if st_c in closed_defect_states or st_c.lower() in CLOSED_DEFECT_STATE_NAMES:
            continue
        is_high = str(d.severity or "").strip().upper() in ("P0", "P1", "CRITICAL", "HIGH", "致命", "阻塞", "严重")
        for u in (d.assignees or []):
            b = _bucket(u.id)
            pb = _proj_bucket(b, d.project_id)
            b["open_defects"] += 1
            pb["open_defects"] += 1
            if is_high:
                b["open_p0_p1"] += 1
                pb["open_p0_p1"] += 1

    return out


async def get_my_req_task_todos(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    project_id: uuid.UUID | None = None,
    limit: int = 12,
) -> dict[str, list[dict[str, Any]]]:
    """查询当前用户的未完成需求与研发任务（供项目概览「我的待办」聚合）"""
    from sqlalchemy import or_

    from app.modules.work_items.shared.req_task_models import (
        REQ_CLOSED_STATUSES,
        TASK_CLOSED_STATUSES,
        WIRequirement,
        WITask,
    )

    t_stmt = select(WITask).where(
        WITask.tenant_id == tenant_id,
        WITask.is_deleted.is_(False),
        WITask.assignee_id == user_id,
        ~WITask.status.in_(list(TASK_CLOSED_STATUSES)),
    )
    if project_id:
        t_stmt = t_stmt.where(WITask.project_id == project_id)
    tasks = list((await db.execute(t_stmt.order_by(WITask.planned_end.asc().nullslast(), WITask.updated_at.desc()).limit(limit))).scalars().all())

    r_stmt = select(WIRequirement).where(
        WIRequirement.tenant_id == tenant_id,
        WIRequirement.is_deleted.is_(False),
        or_(WIRequirement.owner_id == user_id, WIRequirement.dev_owner_id == user_id, WIRequirement.qa_owner_id == user_id),
        ~WIRequirement.status.in_(list(REQ_CLOSED_STATUSES)),
    )
    if project_id:
        r_stmt = r_stmt.where(WIRequirement.project_id == project_id)
    reqs = list((await db.execute(r_stmt.order_by(WIRequirement.planned_end.asc().nullslast(), WIRequirement.updated_at.desc()).limit(limit))).scalars().all())

    return {
        "tasks": [
            {
                "id": str(t.id),
                "code": t.task_code,
                "title": t.title,
                "task_type": t.task_type or "dev",
                "status": t.status,
                "priority": t.priority,
                "platform_tag": t.platform_tag,
                "planned_end": t.planned_end.isoformat() if t.planned_end else None,
            }
            for t in tasks
        ],
        "requirements": [
            {
                "id": str(r.id),
                "code": r.req_code,
                "title": r.title,
                "status": r.status,
                "priority": r.priority,
                "planned_end": r.planned_end.isoformat() if r.planned_end else None,
                "is_scope_change": bool(r.is_scope_change),
            }
            for r in reqs
        ],
    }


async def list_cross_project_dependencies(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    project_ids: Sequence[uuid.UUID],
) -> list[dict[str, Any]]:
    """查询项目组合跨项目依赖关系（经 WorkItemLink 统一存储，严格模块边界）"""
    if not project_ids:
        return []
    id_strs = [str(p).lower() for p in project_ids]
    rows = list(
        (
            await db.execute(
                select(WorkItemLink).where(
                    WorkItemLink.tenant_id == tenant_id,
                    WorkItemLink.source_type == "project",
                    WorkItemLink.target_type == "project",
                    WorkItemLink.source_id.in_(id_strs),
                    WorkItemLink.target_id.in_(id_strs),
                )
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": str(lk.id),
            "source_project_id": lk.source_id,
            "target_project_id": lk.target_id,
            "relation_type": lk.relation_type,
        }
        for lk in rows
    ]


async def list_project_work_items_brief(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    item_type: str | None = None,
    sprint_id: uuid.UUID | None = None,
    limit: int = 30,
) -> dict[str, Any]:
    """供 AI MCP 工具查询项目下的需求/任务/缺陷摘要清单"""
    from app.modules.work_items.shared.req_task_models import WIRequirement, WITask

    out: dict[str, Any] = {}
    if item_type in (None, "", "all", "requirement"):
        r_stmt = select(WIRequirement).where(
            WIRequirement.tenant_id == tenant_id,
            WIRequirement.project_id == project_id,
            WIRequirement.is_deleted.is_(False),
        )
        if sprint_id:
            r_stmt = r_stmt.where(WIRequirement.sprint_id == sprint_id)
        reqs = list((await db.execute(r_stmt.order_by(WIRequirement.seq.desc()).limit(limit))).scalars().all())
        out["requirements"] = [
            {
                "id": str(r.id),
                "code": r.req_code,
                "title": r.title,
                "status": r.status,
                "priority": r.priority,
                "story_points": float(r.story_points or 0),
                "is_scope_change": bool(r.is_scope_change),
            }
            for r in reqs
        ]
    if item_type in (None, "", "all", "task"):
        t_stmt = select(WITask).where(
            WITask.tenant_id == tenant_id,
            WITask.project_id == project_id,
            WITask.is_deleted.is_(False),
        )
        if sprint_id:
            t_stmt = t_stmt.where(WITask.sprint_id == sprint_id)
        tasks = list((await db.execute(t_stmt.order_by(WITask.seq.desc()).limit(limit))).scalars().all())
        out["tasks"] = [
            {
                "id": str(t.id),
                "code": t.task_code,
                "title": t.title,
                "status": t.status,
                "priority": t.priority,
                "platform_tag": t.platform_tag,
                "story_points": float(t.story_points or 0),
            }
            for t in tasks
        ]
    if item_type in (None, "", "all", "defect"):
        d_stmt = select(DefectModel).where(
            DefectModel.tenant_id == tenant_id,
            DefectModel.project_id == project_id,
        )
        if sprint_id:
            d_stmt = d_stmt.where(DefectModel.sprint_id == sprint_id)
        defects = list((await db.execute(d_stmt.order_by(DefectModel.created_at.desc()).limit(limit))).scalars().all())
        out["defects"] = [
            {
                "id": str(d.id),
                "defect_num": d.defect_num or str(d.id)[:8],
                "title": d.title,
                "severity": d.severity,
                "status": d.status,
            }
            for d in defects
        ]
    return out


async def create_requirement_or_task_via_facade(
    db: AsyncSession,
    *,
    actor: User,
    item_type: str,
    project_id: uuid.UUID,
    title: str,
    description: str | None = None,
    priority: str = "P1",
    requirement_id: uuid.UUID | None = None,
    sprint_id: uuid.UUID | None = None,
    version_id: uuid.UUID | None = None,
    platform_tag: str | None = None,
    story_points: float | None = 1.0,
    estimate_hours: float | None = None,
    assignee_id: uuid.UUID | None = None,
    auto_commit: bool = True,
) -> dict[str, Any]:
    """供 AI MCP 工具与 DraftResourceHandler 统一创建需求或研发任务"""
    from app.modules.projects.facade import (
        assert_project_collaborate_by_id,
        is_project_baseline_locked,
        notify_project_metrics_dirty,
    )
    from app.modules.work_items.shared.req_task_models import WIRequirement, WITask, next_wi_seq

    await assert_project_collaborate_by_id(db, actor, project_id)
    if item_type == "requirement":
        seq = await next_wi_seq(db, "seq_wi_requirements_seq")
        locked = await is_project_baseline_locked(db, tenant_id=actor.tenant_id, project_id=project_id)
        obj = WIRequirement(
            tenant_id=actor.tenant_id,
            seq=seq,
            project_id=project_id,
            version_id=version_id,
            sprint_id=sprint_id,
            title=title.strip(),
            description=description,
            priority=priority or "P1",
            status="ready",
            owner_id=assignee_id or actor.id,
            story_points=story_points if story_points is not None else 1.0,
            platform_tags=[platform_tag] if platform_tag else [],
            is_scope_change=locked,
            created_by_id=actor.id,
            updated_by_id=actor.id,
        )
        db.add(obj)
        await db.flush()
        if auto_commit:
            await db.commit()
        notify_project_metrics_dirty(actor.tenant_id, project_id, "requirement_created_ai")
        return {"id": str(obj.id), "code": obj.req_code, "item_type": "requirement", "title": obj.title, "is_scope_change": obj.is_scope_change}
    else:
        seq = await next_wi_seq(db, "seq_wi_tasks_seq")
        obj = WITask(
            tenant_id=actor.tenant_id,
            seq=seq,
            project_id=project_id,
            requirement_id=requirement_id,
            version_id=version_id,
            sprint_id=sprint_id,
            title=title.strip(),
            description=description,
            priority=priority or "P1",
            status="todo",
            platform_tag=platform_tag,
            assignee_id=assignee_id,
            reporter_id=actor.id,
            story_points=story_points if story_points is not None else 1.0,
            estimate_hours=estimate_hours,
            created_by_id=actor.id,
            updated_by_id=actor.id,
        )
        db.add(obj)
        await db.flush()
        if auto_commit:
            await db.commit()
        notify_project_metrics_dirty(actor.tenant_id, project_id, "task_created_ai")
        return {"id": str(obj.id), "code": obj.task_code, "item_type": "task", "title": obj.title}


async def get_milestone_work_items_progress_batch(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    milestone_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, dict[str, Any]]:
    """批量聚合项目里程碑下关联需求与子任务的真实完成度（供 projects 节点动态进度消费，零 N+1）"""
    from app.modules.work_items.shared.req_task_models import (
        REQ_DONE_STATUSES,
        TASK_DONE_STATUSES,
        WIRequirement,
        WITask,
    )

    if not milestone_ids:
        return {}
    reqs = list(
        (
            await db.execute(
                select(WIRequirement.milestone_id, WIRequirement.status).where(
                    WIRequirement.tenant_id == tenant_id,
                    WIRequirement.project_id == project_id,
                    WIRequirement.milestone_id.in_(list(milestone_ids)),
                    WIRequirement.is_deleted.is_(False),
                    WIRequirement.status != "rejected",
                )
            )
        ).all()
    )
    tasks = list(
        (
            await db.execute(
                select(WITask.milestone_id, WITask.status).where(
                    WITask.tenant_id == tenant_id,
                    WITask.project_id == project_id,
                    WITask.milestone_id.in_(list(milestone_ids)),
                    WITask.is_deleted.is_(False),
                    WITask.status != "cancelled",
                )
            )
        ).all()
    )

    acc: dict[uuid.UUID, dict[str, int]] = {}
    for mid, st in reqs:
        if not mid:
            continue
        b = acc.setdefault(mid, {"req_total": 0, "req_done": 0, "task_total": 0, "task_done": 0})
        b["req_total"] += 1
        if st in REQ_DONE_STATUSES:
            b["req_done"] += 1
    for mid, st in tasks:
        if not mid:
            continue
        b = acc.setdefault(mid, {"req_total": 0, "req_done": 0, "task_total": 0, "task_done": 0})
        b["task_total"] += 1
        if st in TASK_DONE_STATUSES:
            b["task_done"] += 1

    out: dict[uuid.UUID, dict[str, Any]] = {}
    for mid, b in acc.items():
        if b["task_total"] > 0:
            pct = round((b["task_done"] / b["task_total"]) * 100)
        elif b["req_total"] > 0:
            pct = round((b["req_done"] / b["req_total"]) * 100)
        else:
            continue
        out[mid] = {**b, "progress_pct": pct}
    return out


async def advance_requirements_lifecycle(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    requirement_ids: Sequence[str | uuid.UUID] | None = None,
    project_id: uuid.UUID | None = None,
    version_id: uuid.UUID | None = None,
    sprint_ids: Sequence[uuid.UUID] | None = None,
    target_stage: str = "testing",
) -> int:
    """
    跨模块自动推进需求生命周期（v2.5 产研测同频）：
    - target_stage == "testing"：自测验收通过或测试轮次启动时，将关联需求从 draft/reviewing/ready/in_progress 推进为 testing；
    - target_stage == "released"：版本正式发布时，将该版本（含经迭代间接归属）下已验收（accepted）的需求自动归档为 released；
    - 自动跳过已归档/已终止冻结项目，并按东八区日期写入 actual_end。
    """
    from sqlalchemy import and_, or_
    from app.models.project import Project, ProjectStatus
    from app.modules.projects.facade import invalidate_project_brief_cache, notify_project_metrics_dirty
    from app.modules.work_items.shared.east8_time import east8_today
    from app.modules.work_items.shared.req_task_models import WIRequirement

    conds = [
        WIRequirement.tenant_id == tenant_id,
        WIRequirement.is_deleted.is_(False),
    ]
    if project_id is not None:
        conds.append(WIRequirement.project_id == project_id)
    if requirement_ids:
        uuids: list[uuid.UUID] = []
        for raw in requirement_ids:
            try:
                uuids.append(raw if isinstance(raw, uuid.UUID) else uuid.UUID(str(raw)))
            except ValueError:
                continue
        if not uuids:
            return 0
        conds.append(WIRequirement.id.in_(uuids))
    elif version_id:
        sp_list = list(sprint_ids or [])
        if sp_list:
            conds.append(
                or_(
                    WIRequirement.version_id == version_id,
                    and_(WIRequirement.version_id.is_(None), WIRequirement.sprint_id.in_(sp_list)),
                )
            )
        else:
            conds.append(WIRequirement.version_id == version_id)
    else:
        return 0

    rows = list((await db.execute(select(WIRequirement).where(*conds))).scalars().all())
    if not rows:
        return 0

    # 跳过已归档/终止冻结项目，避免修改历史冻结项目工作项
    cand_pids = {r.project_id for r in rows if r.project_id}
    frozen_pids: set[uuid.UUID] = set()
    if cand_pids:
        f_rows = (
            await db.execute(
                select(Project.id).where(
                    Project.id.in_(cand_pids),
                    Project.tenant_id == tenant_id,
                    Project.status.in_([ProjectStatus.ARCHIVED, ProjectStatus.TERMINATED]),
                )
            )
        ).scalars().all()
        frozen_pids = set(f_rows)

    today_e8 = east8_today()
    dirty_pids: set[uuid.UUID] = set()
    updated = 0
    for r in rows:
        if r.project_id and r.project_id in frozen_pids:
            continue
        if target_stage == "testing" and r.status in ("draft", "reviewing", "ready", "in_progress"):
            r.status = "testing"
            updated += 1
            if r.project_id:
                dirty_pids.add(r.project_id)
        elif target_stage == "released" and r.status == "accepted":
            r.status = "released"
            r.actual_end = r.actual_end or today_e8
            updated += 1
            if r.project_id:
                dirty_pids.add(r.project_id)
    if updated:
        await db.flush()
        for pid in dirty_pids:
            await invalidate_project_brief_cache(tenant_id, pid)
            notify_project_metrics_dirty(tenant_id, pid, f"req_auto_{target_stage}")
    return updated


async def resolve_valid_requirement_id(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    raw_req_id: Any,
    project_id: uuid.UUID | None = None,
) -> uuid.UUID | None:
    """跨模块安全校验需求 ID 归属同租户（且若指定 project_id 则必须属于该项目或公共池），供 test_management 消费"""
    if not raw_req_id:
        return None
    try:
        rid = raw_req_id if isinstance(raw_req_id, uuid.UUID) else uuid.UUID(str(raw_req_id))
    except (ValueError, TypeError):
        return None
    from sqlalchemy import or_
    from app.modules.work_items.shared.req_task_models import WIRequirement

    conds = [
        WIRequirement.id == rid,
        WIRequirement.tenant_id == tenant_id,
        WIRequirement.is_deleted.is_(False),
    ]
    if project_id is not None:
        conds.append(or_(WIRequirement.project_id == project_id, WIRequirement.project_id.is_(None)))
    found = (await db.execute(select(WIRequirement.id).where(*conds))).scalar_one_or_none()
    return found


async def get_plan_requirements_coverage(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID | None,
    version_ids: Sequence[str] | None = None,
    sprint_id: uuid.UUID | None = None,
    explicit_req_ids: Sequence[str] | None = None,
    case_covered_req_ids: Sequence[str] | None = None,
    covered_case_counts: dict[str, int] | None = None,
) -> dict[str, Any]:
    """
    计算测试计划/轮次的「需求测试范围契约」（严守模块边界：仅查 work_items 自身的 WIRequirement）：
    - bound_requirements：计划/轮次显式勾选关联 或 已入轮用例归属覆盖的需求清单（附用例条数）；
    - uncovered_requirements：同版本/同迭代（或同项目已提测）中尚未纳入覆盖的活跃需求防漏提醒。
    """
    from sqlalchemy import or_
    from app.modules.work_items.shared.req_task_models import WIRequirement

    exp_uuids: set[uuid.UUID] = set()
    for x in (explicit_req_ids or []):
        try:
            exp_uuids.add(uuid.UUID(str(x)))
        except ValueError:
            pass

    cov_uuids: set[uuid.UUID] = set()
    for x in (case_covered_req_ids or []):
        try:
            cov_uuids.add(uuid.UUID(str(x)))
        except ValueError:
            pass

    ver_uuids: list[uuid.UUID] = []
    for v in (version_ids or []):
        try:
            ver_uuids.append(uuid.UUID(str(v)))
        except ValueError:
            pass

    bound_set = exp_uuids | cov_uuids
    or_clauses = []
    if bound_set:
        or_clauses.append(WIRequirement.id.in_(list(bound_set)))
    if ver_uuids:
        or_clauses.append(WIRequirement.version_id.in_(ver_uuids))
    if sprint_id:
        or_clauses.append(WIRequirement.sprint_id == sprint_id)
    if not ver_uuids and not sprint_id and project_id:
        or_clauses.append(WIRequirement.project_id == project_id)

    if not or_clauses:
        return {
            "bound_requirements": [],
            "uncovered_requirements": [],
            "covered_count": 0,
            "uncovered_count": 0,
        }

    reqs = list(
        (
            await db.execute(
                select(WIRequirement)
                .where(
                    WIRequirement.tenant_id == tenant_id,
                    WIRequirement.is_deleted.is_(False),
                    WIRequirement.status != "rejected",
                    or_(*or_clauses),
                )
                .order_by(WIRequirement.seq.asc())
            )
        )
        .scalars()
        .all()
    )

    counts = covered_case_counts or {}
    bound_out: list[dict[str, Any]] = []
    uncovered_out: list[dict[str, Any]] = []
    for r in reqs:
        item = {
            "id": str(r.id),
            "req_code": r.req_code,
            "title": r.title,
            "status": r.status,
            "priority": r.priority,
            "case_count": int(counts.get(str(r.id), 0) or 0),
        }
        if r.id in bound_set:
            bound_out.append(item)
        else:
            # 若有明确版本/迭代，提醒其中 in_progress/testing/accepted 却未纳入测试的需求；否则仅提醒已提测(testing)需求防漏测
            if ver_uuids or sprint_id:
                if r.status in ("in_progress", "testing", "accepted"):
                    uncovered_out.append(item)
            elif r.status == "testing":
                uncovered_out.append(item)

    return {
        "bound_requirements": bound_out,
        "uncovered_requirements": uncovered_out,
        "covered_count": len(bound_out),
        "uncovered_count": len(uncovered_out),
    }


async def get_versions_requirement_summary(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    version_ids: Sequence[uuid.UUID],
    project_id: uuid.UUID | None = None,
    sprint_version_map: dict[uuid.UUID, uuid.UUID] | None = None,
) -> dict[uuid.UUID, dict[str, Any]]:
    """
    批量汇总各版本关联需求的验收与交付进度（零 N+1 查询）：
    同时纳入 ① 直绑 version_id 的需求；② version_id IS NULL 但所属迭代归属该版本的存量需求。
    """
    from sqlalchemy import and_, or_
    from app.modules.work_items.shared.req_task_models import REQ_DONE_STATUSES, WIRequirement

    clean_vids = [v for v in version_ids if v is not None]
    if not clean_vids:
        return {}
    out: dict[uuid.UUID, dict[str, Any]] = {
        vid: {
            "total": 0,
            "accepted": 0,
            "in_testing": 0,
            "in_progress": 0,
            "pending_review": 0,
            "items": [],
        }
        for vid in clean_vids
    }
    sp_to_ver = {sid: vid for sid, vid in (sprint_version_map or {}).items() if vid in out}

    or_clauses = [WIRequirement.version_id.in_(clean_vids)]
    if sp_to_ver:
        or_clauses.append(
            and_(
                WIRequirement.version_id.is_(None),
                WIRequirement.sprint_id.in_(list(sp_to_ver.keys())),
            )
        )
    conds = [
        WIRequirement.tenant_id == tenant_id,
        WIRequirement.is_deleted.is_(False),
        WIRequirement.status != "rejected",
        or_(*or_clauses),
    ]
    if project_id is not None:
        conds.append(WIRequirement.project_id == project_id)

    rows = list(
        (
            await db.execute(select(WIRequirement).where(*conds).order_by(WIRequirement.seq.asc()))
        )
        .scalars()
        .all()
    )
    for r in rows:
        target_vid = r.version_id if r.version_id in out else (sp_to_ver.get(r.sprint_id) if r.sprint_id else None)
        if not target_vid or target_vid not in out:
            continue
        b = out[target_vid]
        b["total"] += 1
        is_accepted = r.status in REQ_DONE_STATUSES
        if is_accepted:
            b["accepted"] += 1
        elif r.status == "testing":
            b["in_testing"] += 1
        elif r.status == "in_progress":
            b["in_progress"] += 1
        else:
            b["pending_review"] += 1
        b["items"].append(
            {
                "id": str(r.id),
                "req_code": r.req_code,
                "title": r.title,
                "status": r.status,
                "priority": r.priority,
                "spec_version": int(r.spec_version or 1),
                "is_accepted": is_accepted,
            }
        )
    return out


async def list_project_intrinsic_blockers(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
) -> dict[str, list[dict[str, Any]]]:
    """
    一次性聚合项目内生实时阻塞项（无需人工重复抄写进 RAID 表）：
    1. 未完成且 is_blocked == True 的阻塞任务；
    2. 未闭环 P0 / P1 高危缺陷；
    3. 待确认的需求变更记录（WIRequirementChange.status == 'pending'）。
    """
    from app.modules.work_items.shared.req_task_models import (
        TASK_CLOSED_STATUSES,
        WIRequirement,
        WIRequirementChange,
        WITask,
    )

    closed_defect_states = await _get_closed_defect_states(db, tenant_id)

    blocked_tasks_rows = list(
        (
            await db.execute(
                select(WITask)
                .where(
                    WITask.tenant_id == tenant_id,
                    WITask.project_id == project_id,
                    WITask.is_deleted.is_(False),
                    WITask.is_blocked.is_(True),
                    ~WITask.status.in_(list(TASK_CLOSED_STATUSES)),
                )
                .options(selectinload(WITask.assignee))
                .order_by(WITask.updated_at.desc())
                .limit(30)
            )
        )
        .scalars()
        .all()
    )
    blocked_tasks = [
        {
            "id": str(t.id),
            "task_code": t.task_code,
            "title": t.title,
            "priority": t.priority,
            "status": t.status,
            "blocked_reason": t.blocked_reason or "任务标记为阻塞待协调",
            "assignee_id": str(t.assignee_id) if t.assignee_id else None,
            "assignee_name": (t.assignee.full_name or t.assignee.username) if t.assignee else "未指派",
        }
        for t in blocked_tasks_rows
    ]

    # 在 SQL 层直接过滤未关闭 P0/P1 高优缺陷，避免拉取全量 120 条任意状态缺陷后在 Python 遗漏旧 P0/P1
    closed_all_lower = {s.lower() for s in closed_defect_states} | set(CLOSED_DEFECT_STATE_NAMES)
    high_sev_upper = ("P0", "P1", "CRITICAL", "HIGH", "致命", "阻塞", "严重")
    defects_rows = list(
        (
            await db.execute(
                select(DefectModel)
                .where(
                    DefectModel.tenant_id == tenant_id,
                    DefectModel.project_id == project_id,
                    ~func.lower(func.coalesce(DefectModel.status, "")).in_(list(closed_all_lower)),
                    func.upper(func.coalesce(DefectModel.severity, "")).in_(list(high_sev_upper)),
                )
                .options(selectinload(DefectModel.assignees))
                .order_by(DefectModel.updated_at.desc())
                .limit(30)
            )
        )
        .scalars()
        .all()
    )
    high_defects: list[dict[str, Any]] = []
    for d in defects_rows:
        sev_up = str(d.severity or "").strip().upper()
        assignees = [u.full_name or u.username for u in (d.assignees or [])]
        assignee_ids = [str(u.id) for u in (d.assignees or [])]
        high_defects.append(
            {
                "id": str(d.id),
                "defect_num": d.defect_num or str(d.id)[:8],
                "title": d.title,
                "severity": "P0" if sev_up in ("P0", "CRITICAL", "致命", "阻塞") else "P1",
                "status": d.status,
                "assignee_ids": assignee_ids,
                "assignee_name": "、".join(assignees) if assignees else "未指派",
            }
        )

    cr_rows = (
        await db.execute(
            select(WIRequirementChange, WIRequirement)
            .join(WIRequirement, WIRequirement.id == WIRequirementChange.requirement_id)
            .where(
                WIRequirementChange.tenant_id == tenant_id,
                WIRequirement.project_id == project_id,
                WIRequirement.is_deleted.is_(False),
                WIRequirementChange.status == "pending",
            )
            .order_by(WIRequirementChange.created_at.desc())
            .limit(20)
        )
    ).all()
    pending_changes = [
        {
            "id": str(ch.id),
            "requirement_id": str(req.id),
            "req_code": req.req_code,
            "title": req.title,
            "reason": ch.reason,
            "owner_id": str(req.owner_id) if req.owner_id else None,
        }
        for ch, req in cr_rows
    ]

    return {
        "blocked_tasks": blocked_tasks,
        "high_defects": high_defects,
        "pending_changes": pending_changes,
    }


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
    "get_project_req_task_summary",
    "get_project_dev_track_for_gantt",
    "get_sprint_work_items_stats",
    "carryover_sprint_work_items",
    "clear_sprint_references",
    "clear_milestone_references",
    "get_member_workload_matrix",
    "get_my_req_task_todos",
    "list_cross_project_dependencies",
    "list_project_work_items_brief",
    "create_requirement_or_task_via_facade",
    "get_milestone_work_items_progress_batch",
    "advance_requirements_lifecycle",
    "resolve_valid_requirement_id",
    "get_plan_requirements_coverage",
    "get_versions_requirement_summary",
    "list_project_intrinsic_blockers",
]
