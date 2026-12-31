"""
项目管理域对外门面（Projects Facade）

供 work_items、test_management、api_testing、ui_testing、ai_platform 等平行域跨模块调用：
- 批量查询项目名与版本元信息（含 created_at，消除跨表 ORM outerjoin）
- 查询项目默认项目经理 / 产品经理角色（创建工作项自动回填）
- 预埋项目数据权限域（ProjectScopeResolver）统一裁决与 SQL 过滤助手
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Awaitable, Callable, Iterable

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.project import Project
from app.models.user import User
from app.models.version import Version


@dataclass(frozen=True)
class ProjectBrief:
    id: uuid.UUID
    name: str
    code: str | None = None
    status: str | None = None
    visibility: str | None = None


@dataclass(frozen=True)
class ProjectAccessInfo:
    project_id: uuid.UUID
    project_role: str | None
    visibility: str
    is_frozen: bool


@dataclass(frozen=True)
class VersionBrief:
    id: uuid.UUID
    version_number: str
    version_name: str | None = None
    created_at: datetime | None = None

    @property
    def display_label(self) -> str:
        if self.version_name and self.version_name != self.version_number:
            return f"{self.version_number} ({self.version_name})"
        return self.version_number


@dataclass(frozen=True)
class ProjectDefaultRoles:
    project_id: uuid.UUID
    project_manager_ids: tuple[uuid.UUID, ...] = ()
    product_manager_ids: tuple[uuid.UUID, ...] = ()


@dataclass(frozen=True)
class ScheduleContainerMeta:
    project_id: uuid.UUID | None = None
    version_id: uuid.UUID | None = None
    start_date: Any = None
    end_date: Any = None


async def get_schedule_container_meta(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID | None,
    sprint_id: uuid.UUID | None = None,
    milestone_id: uuid.UUID | None = None,
) -> ScheduleContainerMeta:
    """
    安全读取排期容器（迭代 Sprint / 阶段节点 Milestone）关联版本与起止日元数据：
    - 强制校验容器归属同一租户与目标 project_id（防跨项目错绑脏数据）；
    - 若同时存在 sprint_id 与 milestone_id，优先取迭代的起止日与关联版本，缺失项再回退取里程碑。
    """
    from fastapi import HTTPException
    from app.modules.projects.models import ProjectMilestone, ProjectSprint

    eff_pid = project_id
    ver_id: uuid.UUID | None = None
    s_date = None
    e_date = None

    if sprint_id is not None:
        sp = (
            await db.execute(
                select(ProjectSprint).where(
                    ProjectSprint.id == sprint_id,
                    ProjectSprint.tenant_id == tenant_id,
                    ProjectSprint.is_deleted.is_(False),
                )
            )
        ).scalars().first()
        if not sp:
            raise HTTPException(status_code=404, detail="指定的目标迭代不存在")
        if eff_pid is not None and sp.project_id != eff_pid:
            raise HTTPException(status_code=400, detail="目标迭代不属于所选项目")
        eff_pid = eff_pid or sp.project_id
        ver_id = sp.version_id
        s_date = sp.start_date
        e_date = sp.end_date

    if milestone_id is not None:
        ms = (
            await db.execute(
                select(ProjectMilestone).where(
                    ProjectMilestone.id == milestone_id,
                    ProjectMilestone.tenant_id == tenant_id,
                    ProjectMilestone.is_deleted.is_(False),
                )
            )
        ).scalars().first()
        if not ms:
            raise HTTPException(status_code=404, detail="指定的目标阶段节点不存在")
        if eff_pid is not None and ms.project_id != eff_pid:
            raise HTTPException(status_code=400, detail="目标阶段节点不属于所选项目")
        eff_pid = eff_pid or ms.project_id
        if ver_id is None and ms.version_id is not None:
            ver_id = ms.version_id
        if s_date is None and ms.planned_start is not None:
            s_date = ms.planned_start
        if e_date is None and ms.planned_end is not None:
            e_date = ms.planned_end

    return ScheduleContainerMeta(
        project_id=eff_pid,
        version_id=ver_id,
        start_date=s_date,
        end_date=e_date,
    )


ProjectScopeResolverFn = Callable[
    [AsyncSession, User, str, str],
    Awaitable[set[uuid.UUID] | None],
]

_scope_resolver: ProjectScopeResolverFn | None = None


def register_project_scope_resolver(resolver: ProjectScopeResolverFn | None) -> None:
    """
    注册项目数据权限域裁决实现（供后期 projects + iam 启用 members_only 模式时注入）。
    传 None 恢复 Phase 0/1 默认宽松模式（返回 None = 不限项目）。
    """
    global _scope_resolver
    _scope_resolver = resolver


async def get_projects_map(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    project_ids: Iterable[uuid.UUID | None],
) -> dict[uuid.UUID, ProjectBrief]:
    """批量解析项目基本信息映射"""
    clean_ids = {pid for pid in project_ids if pid is not None}
    if not clean_ids:
        return {}
    stmt = select(Project.id, Project.name, Project.code, Project.status, Project.visibility).where(
        Project.id.in_(clean_ids),
        Project.tenant_id == tenant_id,
    )
    rows = (await db.execute(stmt)).all()
    return {
        row.id: ProjectBrief(
            id=row.id,
            name=row.name,
            code=row.code,
            status=row.status.value if hasattr(row.status, "value") else (str(row.status) if row.status else None),
            visibility=row.visibility,
        )
        for row in rows
    }


async def get_versions_map(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    version_ids: Iterable[uuid.UUID | None],
) -> dict[uuid.UUID, VersionBrief]:
    """批量解析版本元信息（含 created_at 供统计图表排序，消除跨表 outerjoin）"""
    clean_ids = {vid for vid in version_ids if vid is not None}
    if not clean_ids:
        return {}
    stmt = select(
        Version.id,
        Version.version_number,
        Version.version_name,
        Version.created_at,
    ).where(
        Version.id.in_(clean_ids),
        Version.tenant_id == tenant_id,
    )
    rows = (await db.execute(stmt)).all()
    return {
        row.id: VersionBrief(
            id=row.id,
            version_number=row.version_number,
            version_name=row.version_name,
            created_at=row.created_at,
        )
        for row in rows
    }


async def get_project_default_roles(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
) -> ProjectDefaultRoles:
    """读取项目默认配置的项目经理与产品经理用户 ID 列表"""
    stmt = (
        select(Project)
        .where(Project.id == project_id, Project.tenant_id == tenant_id)
        .options(
            selectinload(Project.project_managers),
            selectinload(Project.product_owners),
        )
    )
    proj = (await db.execute(stmt)).scalars().first()
    if not proj:
        return ProjectDefaultRoles(project_id=project_id)
    return ProjectDefaultRoles(
        project_id=project_id,
        project_manager_ids=tuple(u.id for u in (proj.project_managers or [])),
        product_manager_ids=tuple(u.id for u in (proj.product_owners or [])),
    )


async def get_visible_project_ids(
    db: AsyncSession,
    user: User,
    *,
    module: str = "work_items",
    action: str = "read",
) -> set[uuid.UUID] | None:
    """
    项目数据权限域统一裁决钩子：
    - 返回 None：表示不限项目（超管 / 当前处于默认 open 宽松模式）
    - 返回 set[UUID]：表示当前用户仅可见该集合内的项目数据
    """
    if getattr(user, "is_superuser", False):
        return None
    if _scope_resolver is None:
        return None
    return await _scope_resolver(db, user, module, action)


async def assert_project_access(
    db: AsyncSession,
    user: User,
    project_id: uuid.UUID | None,
    *,
    module: str = "work_items",
    action: str = "read",
) -> None:
    """校验用户对目标项目的访问/协作写权限；对无项目数据（project_id=None）不误拦"""
    if project_id is None:
        return
    if action == "write":
        from fastapi import HTTPException

        try:
            await assert_project_collaborate_by_id(db, user, project_id)
        except HTTPException as exc:
            raise PermissionError(str(exc.detail)) from exc
        return
    visible = await get_visible_project_ids(db, user, module=module, action=action)
    if visible is not None and project_id not in visible:
        raise PermissionError("无权访问目标项目下的数据")


def apply_project_scope_filter(
    stmt: Any,
    project_id_col: Any,
    visible_project_ids: set[uuid.UUID] | None,
    *,
    collaborator_clause: Any = None,
) -> Any:
    """
    统一将项目数据权限范围应用到 SQLAlchemy Select 语句：
    - visible_project_ids is None：宽松模式，直接原样放行
    - project_id IS NULL：无项目归属工作项（需求池/无项目任务）不被误过滤隐藏
    - collaborator_clause：叠加协作者兜底（创建人/责任人/开发/测试等不被误锁）
    """
    if visible_project_ids is None:
        return stmt

    clauses = [project_id_col.is_(None)]
    if visible_project_ids:
        clauses.append(project_id_col.in_(visible_project_ids))
    if collaborator_clause is not None:
        clauses.append(collaborator_clause)
    return stmt.where(or_(*clauses))


async def get_project_dashboard_stats(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
) -> dict[str, Any]:
    """获取当前租户项目与版本态势总览（供 infra 仪表盘卡片插件聚合，保持向后兼容字段）"""
    from datetime import date as _date

    from app.models.project import ProjectStatus
    from app.modules.projects.models import ProjectMilestone, ProjectRisk, ProjectStatusUpdate

    projs = list(
        (
            await db.execute(
                select(Project).where(
                    Project.tenant_id == tenant_id,
                    Project.is_deleted == False,  # noqa: E712
                )
            )
        )
        .scalars()
        .all()
    )
    version_count = (
        await db.execute(
            select(func.count(Version.id)).where(
                Version.tenant_id == tenant_id,
                Version.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar() or 0

    active = [p for p in projs if p.status in (ProjectStatus.NEW, ProjectStatus.PLANNED, ProjectStatus.IN_PROGRESS)]
    red_cnt = sum(1 for p in active if p.health_status == "red")
    yellow_cnt = sum(1 for p in active if p.health_status == "yellow")
    green_cnt = sum(1 for p in active if p.health_status == "green")

    active_pids = [p.id for p in active]
    proj_name_map = {p.id: p.name for p in active}
    open_high_risks = 0
    upcoming_milestones: list[dict[str, Any]] = []
    recent_pulses: list[dict[str, Any]] = []

    if active_pids:
        open_high_risks = int(
            (
                await db.scalar(
                    select(func.count(ProjectRisk.id)).where(
                        ProjectRisk.tenant_id == tenant_id,
                        ProjectRisk.project_id.in_(active_pids),
                        ProjectRisk.is_deleted.is_(False),
                        ProjectRisk.level == "high",
                        ProjectRisk.status.in_(("open", "mitigating")),
                    )
                )
            )
            or 0
        )
        ms_rows = list(
            (
                await db.execute(
                    select(ProjectMilestone)
                    .where(
                        ProjectMilestone.tenant_id == tenant_id,
                        ProjectMilestone.project_id.in_(active_pids),
                        ProjectMilestone.is_deleted.is_(False),
                        ProjectMilestone.status != "completed",
                        ProjectMilestone.planned_end.is_not(None),
                    )
                    .order_by(ProjectMilestone.planned_end.asc())
                    .limit(5)
                )
            )
            .scalars()
            .all()
        )
        today = _date.today()
        upcoming_milestones = [
            {
                "id": str(m.id),
                "project_id": str(m.project_id),
                "project_name": proj_name_map.get(m.project_id, ""),
                "name": m.name,
                "planned_end": m.planned_end.isoformat() if m.planned_end else None,
                "days_left": (m.planned_end - today).days if m.planned_end else None,
            }
            for m in ms_rows
        ]
        pulse_rows = list(
            (
                await db.execute(
                    select(ProjectStatusUpdate)
                    .where(
                        ProjectStatusUpdate.tenant_id == tenant_id,
                        ProjectStatusUpdate.project_id.in_(active_pids),
                    )
                    .order_by(ProjectStatusUpdate.created_at.desc())
                    .limit(3)
                )
            )
            .scalars()
            .all()
        )
        recent_pulses = [
            {
                "id": str(u.id),
                "project_id": str(u.project_id),
                "project_name": proj_name_map.get(u.project_id, ""),
                "title": u.title,
                "health_status": u.health_status,
                "created_at": u.created_at.isoformat() if u.created_at else None,
            }
            for u in pulse_rows
        ]

    return {
        "project_count": len(projs),
        "version_count": int(version_count),
        "active_projects_count": len(active),
        "health_distribution": {"green": green_cnt, "yellow": yellow_cnt, "red": red_cnt},
        "open_high_risks": open_high_risks,
        "upcoming_milestones": upcoming_milestones,
        "recent_pulses": recent_pulses,
    }


async def get_project_member_ids(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
) -> set[uuid.UUID]:
    """查询指定项目的全部成员用户 ID"""
    from app.modules.projects.models import ProjectMember

    rows = (
        await db.execute(
            select(ProjectMember.user_id).where(
                ProjectMember.tenant_id == tenant_id,
                ProjectMember.project_id == project_id,
            )
        )
    ).scalars().all()
    return set(rows)


async def check_release_gate(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    version_id: uuid.UUID,
) -> dict[str, Any]:
    """跨模块统一版本发布质量门禁体检入口"""
    from app.modules.projects.service import evaluate_version_release_gate

    ver = (
        await db.execute(
            select(Version).where(
                Version.id == version_id,
                Version.tenant_id == tenant_id,
                Version.is_deleted.is_(False),
            )
        )
    ).scalars().first()
    if not ver:
        raise ValueError("版本不存在")
    return await evaluate_version_release_gate(db, tenant_id=tenant_id, version=ver)


async def is_project_baseline_locked(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
) -> bool:
    """检查项目是否已锁定基线（供 work_items 新增需求自动打标 is_scope_change=True）"""
    locked_at = (
        await db.execute(
            select(Project.baseline_locked_at).where(
                Project.id == project_id,
                Project.tenant_id == tenant_id,
                Project.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    return locked_at is not None


async def get_collaborate_project_ids(
    db: AsyncSession,
    user: User,
    project_ids: Iterable[uuid.UUID | None],
) -> set[uuid.UUID]:
    """批量判定当前用户在哪些项目上拥有日常协作写权限（排除已归档/终止冻结项目、viewer 只读成员与无权限私密项目）"""
    clean_ids = {pid for pid in project_ids if pid is not None}
    if not clean_ids:
        return set()
    from app.modules.projects.models import PROJECT_ROLE_RANK
    from app.modules.projects.scope import get_user_project_roles_batch, is_project_frozen

    projs = list(
        (
            await db.execute(
                select(Project).where(
                    Project.id.in_(clean_ids),
                    Project.tenant_id == user.tenant_id,
                    Project.is_deleted.is_(False),
                )
            )
        )
        .scalars()
        .all()
    )
    if not projs:
        return set()
    role_map = await get_user_project_roles_batch(db, user, projs)
    editable: set[uuid.UUID] = set()
    for p in projs:
        if is_project_frozen(p):
            continue
        role = role_map.get(p.id)
        if role == "superuser":
            editable.add(p.id)
            continue
        if role == "viewer":
            continue
        if p.visibility == "members_only" and PROJECT_ROLE_RANK.get(role or "", 0) < PROJECT_ROLE_RANK["member"]:
            continue
        editable.add(p.id)
    return editable


async def assert_project_collaborate_by_id(
    db: AsyncSession,
    user: User,
    project_id: uuid.UUID | None,
) -> None:
    """供平行模块校验目标项目的协作写权限（拒绝 viewer / 非成员私密项目 / 已归档冻结项目）"""
    if project_id is None:
        return
    from app.modules.projects.scope import assert_project_collaborate

    proj = (
        await db.execute(
            select(Project).where(
                Project.id == project_id,
                Project.tenant_id == user.tenant_id,
                Project.is_deleted.is_(False),
            )
        )
    ).scalars().first()
    if not proj:
        from fastapi import HTTPException

        raise HTTPException(status_code=404, detail="关联项目不存在")
    await assert_project_collaborate(db, user, proj)


async def assert_project_comment_by_id(
    db: AsyncSession,
    user: User,
    project_id: uuid.UUID | None,
) -> None:
    """校验项目评论权限（允许 viewer，拒绝私密项目非成员与已归档/终止冻结项目）"""
    if project_id is None:
        return
    from fastapi import HTTPException
    from app.modules.projects.scope import assert_project_view, is_project_frozen

    proj = (
        await db.execute(
            select(Project).where(
                Project.id == project_id,
                Project.tenant_id == user.tenant_id,
                Project.is_deleted.is_(False),
            )
        )
    ).scalars().first()
    if not proj:
        raise HTTPException(status_code=404, detail="关联项目不存在")
    await assert_project_view(db, user, proj)
    if is_project_frozen(proj):
        raise HTTPException(status_code=409, detail="项目已归档或终止，当前为只读冻结态")


async def invalidate_project_brief_cache(
    tenant_id: uuid.UUID,
    project_id: uuid.UUID | None,
) -> None:
    """立即同步清除项目概览简报 Redis 缓存（防止工作项/里程碑写后立即读取简报命中旧缓存）"""
    if not project_id:
        return
    try:
        from app.core.redis import redis_client

        if redis_client:
            await redis_client.delete(f"proj:brief:{tenant_id}:{project_id}")
    except Exception:
        pass


def notify_project_metrics_dirty(tenant_id: uuid.UUID, project_id: uuid.UUID | None, reason: str = "work_item_changed") -> None:
    """非阻塞发布项目聚合指标脏标记事件（同时立即触发简报 Redis 缓存失效与后台刷新 metrics_cache_json）"""
    if not project_id:
        return
    try:
        import asyncio

        loop = asyncio.get_running_loop()
        loop.create_task(invalidate_project_brief_cache(tenant_id, project_id))
    except Exception:
        pass
    try:
        from app.core.event_bus import event_bus
        from app.modules.projects.events import ProjectMetricsDirtyEvent

        event_bus.publish_background(
            ProjectMetricsDirtyEvent(tenant_id=tenant_id, project_id=project_id, trigger=reason)
        )
    except Exception:
        pass


async def get_user_project_access_info(
    db: AsyncSession,
    user: User,
    project_id: uuid.UUID,
) -> ProjectAccessInfo | None:
    """供 knowledge 等平行模块精确查询用户在单个项目中的角色、可见性与冻结状态"""
    from app.modules.projects.scope import get_user_project_role, is_project_frozen

    proj = (
        await db.execute(
            select(Project).where(
                Project.id == project_id,
                Project.tenant_id == user.tenant_id,
                Project.is_deleted.is_(False),
            )
        )
    ).scalars().first()
    if not proj:
        return None
    role = await get_user_project_role(db, user, proj)
    return ProjectAccessInfo(
        project_id=proj.id,
        project_role=role,
        visibility=str(proj.visibility or "open"),
        is_frozen=is_project_frozen(proj),
    )


__all__ = [
    "ProjectBrief",
    "ProjectAccessInfo",
    "VersionBrief",
    "ProjectDefaultRoles",
    "ScheduleContainerMeta",
    "register_project_scope_resolver",
    "get_projects_map",
    "get_user_project_access_info",
    "get_versions_map",
    "get_project_default_roles",
    "get_schedule_container_meta",
    "get_project_member_ids",
    "check_release_gate",
    "is_project_baseline_locked",
    "get_collaborate_project_ids",
    "assert_project_collaborate_by_id",
    "assert_project_comment_by_id",
    "invalidate_project_brief_cache",
    "notify_project_metrics_dirty",
    "get_project_dashboard_stats",
    "get_visible_project_ids",
    "assert_project_access",
    "apply_project_scope_filter",
]
