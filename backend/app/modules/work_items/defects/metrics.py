"""
缺陷度量与统计聚合逻辑（严格无跨表 ORM outerjoin，版本分布通过 projects.facade.get_versions_map 排序）
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import Date, cast, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User as UserModel
from app.modules.projects.facade import (
    apply_project_scope_filter,
    get_versions_map,
    get_visible_project_ids,
)
from app.modules.work_items.defects.models import (
    Defect as DefectModel,
    DefectModule as DefectModuleModel,
    DefectSeverity as DefectSeverityModel,
    DefectState as DefectStateModel,
    defect_assignees,
)
from app.modules.work_items.defects.schemas import (
    DailyTrendPoint,
    MetricsSummary,
    ModuleDistribution,
    SimpleDistributionItem,
    UserStatusDistribution,
    VersionStatusDistribution,
)


async def get_quality_trend(
    db: AsyncSession,
    *,
    actor: UserModel,
    project_id: uuid.UUID,
    days: int = 30,
) -> list[DailyTrendPoint]:
    visible_pids = await get_visible_project_ids(db, actor, module="work_items", action="read")

    created_stmt = (
        select(
            cast(DefectModel.created_at, Date).label("date"),
            func.count().label("count"),
        )
        .where(DefectModel.project_id == project_id)
        .where(DefectModel.tenant_id == actor.tenant_id)
        .where(DefectModel.created_at >= text(f"NOW() - INTERVAL '{int(days)} days'"))
        .group_by(cast(DefectModel.created_at, Date))
        .order_by(cast(DefectModel.created_at, Date))
    )
    created_stmt = apply_project_scope_filter(created_stmt, DefectModel.project_id, visible_pids)
    created_map = {str(row.date): row.count for row in (await db.execute(created_stmt))}

    resolved_stmt = (
        select(
            cast(DefectModel.resolved_at, Date).label("date"),
            func.count().label("count"),
        )
        .where(DefectModel.project_id == project_id)
        .where(DefectModel.tenant_id == actor.tenant_id)
        .where(DefectModel.resolved_at.is_not(None))
        .where(DefectModel.resolved_at >= text(f"NOW() - INTERVAL '{int(days)} days'"))
        .group_by(cast(DefectModel.resolved_at, Date))
        .order_by(cast(DefectModel.resolved_at, Date))
    )
    resolved_stmt = apply_project_scope_filter(resolved_stmt, DefectModel.project_id, visible_pids)
    resolved_map = {str(row.date): row.count for row in (await db.execute(resolved_stmt))}

    all_dates = sorted(set(created_map.keys()) | set(resolved_map.keys()))
    return [
        DailyTrendPoint(
            date=d,
            created_count=created_map.get(d, 0),
            resolved_count=resolved_map.get(d, 0),
        )
        for d in all_dates
    ]


async def get_module_distribution(
    db: AsyncSession,
    *,
    actor: UserModel,
    project_id: uuid.UUID,
) -> list[ModuleDistribution]:
    visible_pids = await get_visible_project_ids(db, actor, module="work_items", action="read")
    stmt = (
        select(
            DefectModel.module_id,
            DefectModuleModel.name.label("module_name"),
            func.count(DefectModel.id).label("count"),
        )
        .outerjoin(DefectModuleModel, DefectModel.module_id == DefectModuleModel.id)
        .where(DefectModel.project_id == project_id)
        .where(DefectModel.tenant_id == actor.tenant_id)
        .group_by(DefectModel.module_id, DefectModuleModel.name)
        .order_by(func.count(DefectModel.id).desc())
    )
    stmt = apply_project_scope_filter(stmt, DefectModel.project_id, visible_pids)
    result = await db.execute(stmt)
    return [
        ModuleDistribution(
            module_id=row.module_id,
            module_name=row.module_name or "未分类",
            count=row.count,
        )
        for row in result
    ]


async def get_version_distribution(
    db: AsyncSession,
    *,
    actor: UserModel,
    project_id: uuid.UUID,
) -> list[VersionStatusDistribution]:
    """版本维度缺陷统计：先按 affected_version_id 聚合，再经 projects.facade.get_versions_map 排序组装"""
    visible_pids = await get_visible_project_ids(db, actor, module="work_items", action="read")
    stmt = (
        select(
            DefectModel.affected_version_id,
            DefectModel.status,
            func.count(DefectModel.id).label("count"),
        )
        .where(DefectModel.project_id == project_id)
        .where(DefectModel.tenant_id == actor.tenant_id)
        .group_by(DefectModel.affected_version_id, DefectModel.status)
    )
    stmt = apply_project_scope_filter(stmt, DefectModel.project_id, visible_pids)
    rows = list((await db.execute(stmt)).all())

    version_ids = [row.affected_version_id for row in rows if row.affected_version_id is not None]
    version_map = await get_versions_map(db, actor.tenant_id, version_ids)

    grouped: dict[uuid.UUID | None, dict[str, int]] = {}
    for row in rows:
        bucket = grouped.setdefault(row.affected_version_id, {})
        bucket[row.status] = row.count

    epoch_max = datetime(9999, 12, 31, tzinfo=timezone.utc)

    def _sort_key(vid: uuid.UUID | None) -> tuple[int, datetime, str]:
        if vid is None:
            return (1, epoch_max, "未分配版本")
        vb = version_map.get(vid)
        if not vb:
            return (1, epoch_max, str(vid))
        dt = vb.created_at
        if dt is not None and dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (0, dt or epoch_max, vb.version_number)

    output: list[VersionStatusDistribution] = []
    for vid in sorted(grouped.keys(), key=_sort_key):
        vb = version_map.get(vid) if vid is not None else None
        label = (
            f"{vb.version_number} {vb.version_name or ''}".strip()
            if vb is not None
            else "未分配版本"
        )
        output.append(VersionStatusDistribution(version_name=label, status_data=grouped[vid]))
    return output


async def get_severity_distribution(
    db: AsyncSession,
    *,
    actor: UserModel,
    project_id: uuid.UUID,
    mode: str = "unclosed",
) -> list[SimpleDistributionItem]:
    visible_pids = await get_visible_project_ids(db, actor, module="work_items", action="read")
    stmt = (
        select(DefectModel.severity, func.count(DefectModel.id).label("count"))
        .where(DefectModel.project_id == project_id)
        .where(DefectModel.tenant_id == actor.tenant_id)
    )
    stmt = apply_project_scope_filter(stmt, DefectModel.project_id, visible_pids)

    if mode == "unsolved":
        unsolved_states = [
            row[0]
            for row in (
                await db.execute(
                    select(DefectStateModel.name).where(
                        DefectStateModel.tenant_id == actor.tenant_id,
                        DefectStateModel.is_unsolved.is_(True),
                    )
                )
            )
        ]
        if unsolved_states:
            stmt = stmt.where(DefectModel.status.in_(unsolved_states))
        else:
            closed_states = [
                row[0]
                for row in (
                    await db.execute(
                        select(DefectStateModel.name).where(
                            DefectStateModel.tenant_id == actor.tenant_id,
                            DefectStateModel.is_closed.is_(True),
                        )
                    )
                )
            ]
            if closed_states:
                stmt = stmt.where(DefectModel.status.notin_(closed_states))
    else:
        closed_states = [
            row[0]
            for row in (
                await db.execute(
                    select(DefectStateModel.name).where(
                        DefectStateModel.tenant_id == actor.tenant_id,
                        DefectStateModel.is_closed.is_(True),
                    )
                )
            )
        ]
        if closed_states:
            stmt = stmt.where(DefectModel.status.notin_(closed_states))

    stmt = stmt.group_by(DefectModel.severity)
    result = await db.execute(stmt)
    return [SimpleDistributionItem(name=row[0], value=row[1]) for row in result]


async def get_responsible_distribution(
    db: AsyncSession,
    *,
    actor: UserModel,
    project_id: uuid.UUID,
    mode: str = "unsolved",
) -> list[UserStatusDistribution]:
    visible_pids = await get_visible_project_ids(db, actor, module="work_items", action="read")
    target_statuses = [
        row[0]
        for row in (
            await db.execute(
                select(DefectStateModel.name).where(
                    DefectStateModel.tenant_id == actor.tenant_id,
                    DefectStateModel.is_unsolved.is_(True),
                )
            )
        )
    ]

    stmt = (
        select(
            UserModel.full_name,
            UserModel.username,
            DefectModel.status,
            func.count(DefectModel.id).label("count"),
        )
        .join(defect_assignees, defect_assignees.c.user_id == UserModel.id)
        .join(DefectModel, DefectModel.id == defect_assignees.c.defect_id)
        .where(DefectModel.project_id == project_id)
        .where(DefectModel.tenant_id == actor.tenant_id)
    )
    stmt = apply_project_scope_filter(stmt, DefectModel.project_id, visible_pids)

    if not target_statuses:
        closed_states = [
            row[0]
            for row in (
                await db.execute(
                    select(DefectStateModel.name).where(
                        DefectStateModel.tenant_id == actor.tenant_id,
                        DefectStateModel.is_closed.is_(True),
                    )
                )
            )
        ]
        if closed_states:
            stmt = stmt.where(DefectModel.status.notin_(closed_states))
    else:
        stmt = stmt.where(DefectModel.status.in_(target_statuses))

    stmt = stmt.group_by(UserModel.full_name, UserModel.username, DefectModel.status)
    result = await db.execute(stmt)

    user_data: dict[str, dict[str, int]] = {}
    for row in result:
        name = row.full_name if row.full_name else row.username
        user_data.setdefault(name, {})[row.status] = row.count

    return [UserStatusDistribution(name=name, status_data=data) for name, data in user_data.items()]


async def get_status_distribution(
    db: AsyncSession,
    *,
    actor: UserModel,
    project_id: uuid.UUID,
) -> list[SimpleDistributionItem]:
    visible_pids = await get_visible_project_ids(db, actor, module="work_items", action="read")
    stmt = (
        select(DefectModel.status, func.count(DefectModel.id).label("count"))
        .where(DefectModel.project_id == project_id)
        .where(DefectModel.tenant_id == actor.tenant_id)
        .group_by(DefectModel.status)
    )
    stmt = apply_project_scope_filter(stmt, DefectModel.project_id, visible_pids)
    result = await db.execute(stmt)
    return [SimpleDistributionItem(name=row[0], value=row[1]) for row in result]


async def get_metrics_summary(
    db: AsyncSession,
    *,
    actor: UserModel,
    project_id: uuid.UUID,
) -> MetricsSummary:
    visible_pids = await get_visible_project_ids(db, actor, module="work_items", action="read")
    state_info = {
        row[0]: {"is_closed": row[1], "include_in_di": row[2]}
        for row in (
            await db.execute(
                select(DefectStateModel.name, DefectStateModel.is_closed, DefectStateModel.include_in_di).where(
                    DefectStateModel.tenant_id == actor.tenant_id
                )
            )
        )
    }
    closed_states = {name for name, info in state_info.items() if info["is_closed"]}
    included_states = {name for name, info in state_info.items() if info["include_in_di"]}

    sev_weights = {
        row[0]: row[1]
        for row in (
            await db.execute(
                select(DefectSeverityModel.name, DefectSeverityModel.weight).where(
                    DefectSeverityModel.tenant_id == actor.tenant_id
                )
            )
        )
    }
    serious_severities = {"P0", "P1"}

    base_stmt = select(DefectModel).where(
        DefectModel.project_id == project_id,
        DefectModel.tenant_id == actor.tenant_id,
    )
    base_stmt = apply_project_scope_filter(base_stmt, DefectModel.project_id, visible_pids)
    defects = (await db.execute(base_stmt)).scalars().all()

    total = len(defects)
    unclosed = 0
    serious = 0
    resolved = 0
    closed = 0
    di_value = 0.0

    for d in defects:
        if d.status in closed_states:
            closed += 1
        else:
            unclosed += 1
        if d.severity in serious_severities:
            serious += 1
        if d.resolved_at and (d.status in ("已完成", "已关闭") or d.status in closed_states):
            resolved += 1
        if d.status in included_states:
            di_value += float(sev_weights.get(d.severity, 0.0))

    return MetricsSummary(
        total=total,
        unclosed=unclosed,
        serious=serious,
        resolved=resolved,
        closed=closed,
        di_value=round(di_value, 2),
    )
