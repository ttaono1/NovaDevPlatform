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
    stmt = select(Project.id, Project.name, Project.code).where(
        Project.id.in_(clean_ids),
        Project.tenant_id == tenant_id,
    )
    rows = (await db.execute(stmt)).all()
    return {
        row.id: ProjectBrief(id=row.id, name=row.name, code=row.code)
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
    """校验用户对目标项目的访问权限；对无项目数据（project_id=None）不误拦"""
    if project_id is None:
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
) -> dict[str, int]:
    """获取当前租户项目数与版本数（供 infra 仪表盘插件聚合，零越界查询）"""
    project_count = (
        await db.execute(
            select(func.count(Project.id)).where(
                Project.tenant_id == tenant_id,
                Project.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar() or 0
    version_count = (
        await db.execute(
            select(func.count(Version.id)).where(
                Version.tenant_id == tenant_id,
                Version.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar() or 0
    return {
        "project_count": int(project_count),
        "version_count": int(version_count),
    }


__all__ = [
    "ProjectBrief",
    "VersionBrief",
    "ProjectDefaultRoles",
    "register_project_scope_resolver",
    "get_projects_map",
    "get_versions_map",
    "get_project_default_roles",
    "get_project_dashboard_stats",
    "get_visible_project_ids",
    "assert_project_access",
    "apply_project_scope_filter",
]
