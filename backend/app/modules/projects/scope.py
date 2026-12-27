"""
项目数据权限域裁决器（ProjectScopeResolver 真实实现）与项目内 4 级角色守卫

架构规范（v2.4 冻结定稿）：
1. Redis 快路径：
   - 先查 `proj:has_private:{tenant_id}`：若全租户无 `members_only` 项目，直接返回 `None`（零额外 SQL 开销）；
   - 受限路径：缓存 `proj:scope:{tenant_id}:{user_id}`（TTL 300s），值为
     「租户内所有 open 项目 ∪ 用户在 project_members 中的 members_only 项目」。
2. 权限变动即时失效：
   - 增删项目成员、切 `open ↔ members_only`、项目归档/删除时立即清理 Redis 缓存并发布 `ProjectAccessChangedEvent`。
3. 两层正交角色裁决：
   - 系统超管 (`is_superuser`) 全局穿透兜底；
   - 4 级项目角色：`project_owner > project_admin > member > viewer`；
   - 治理权按项目隔离（哪怕 `open` 项目，非管理员也不能改排期/门禁/成员）；
   - 节点负责人例外：`member` 负责人可更新本人负责节点的状态/Checklist/实际时间，不可改计划与基线；
   - 归档/终止保护：`archived` / `terminated` 项目只读冻结（仅 Owner/超管可恢复）。
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Iterable

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.project import Project
from app.models.user import User
from app.modules.projects.models import PROJECT_ROLE_RANK, ProjectMember

logger = logging.getLogger(__name__)

SCOPE_CACHE_TTL_SECONDS = 300
HAS_PRIVATE_TTL_SECONDS = 300


def _has_private_key(tenant_id: uuid.UUID) -> str:
    return f"proj:has_private:{tenant_id}"


def _user_scope_key(tenant_id: uuid.UUID, user_id: uuid.UUID) -> str:
    return f"proj:scope:{tenant_id}:{user_id}"


async def _get_redis():
    try:
        from app.core.redis import redis_client

        return redis_client
    except Exception:
        return None


async def invalidate_project_scope_cache(
    tenant_id: uuid.UUID,
    user_ids: Iterable[uuid.UUID] | None = None,
    *,
    clear_all_tenant: bool = False,
) -> None:
    """权限变更后立即清理 Redis 缓存，保证多 Worker 实时生效"""
    rc = await _get_redis()
    if not rc:
        return
    try:
        await rc.delete(_has_private_key(tenant_id))
        if clear_all_tenant:
            pattern = f"proj:scope:{tenant_id}:*"
            cursor = 0
            while True:
                cursor, keys = await rc.scan(cursor=cursor, match=pattern, count=200)
                if keys:
                    await rc.delete(*keys)
                if cursor == 0:
                    break
        elif user_ids:
            keys = [_user_scope_key(tenant_id, uid) for uid in user_ids if uid]
            if keys:
                await rc.delete(*keys)
    except Exception as exc:
        logger.warning("清理项目权限缓存失败 tenant=%s: %s", tenant_id, exc)


async def resolve_user_visible_projects(
    db: AsyncSession,
    user: User,
    module: str = "work_items",
    action: str = "read",
) -> set[uuid.UUID] | None:
    """
    `ProjectScopeResolver` 真实实现：
    - 超级管理员直接返回 None（不限项目）；
    - 若当前租户没有任何 `members_only` 项目，快路径返回 None（零额外 SQL 开销）；
    - 否则返回用户可见的项目 ID 集合（open 项目 ∪ 成员所在的 members_only 项目）。
    """
    if getattr(user, "is_superuser", False):
        return None
    tenant_id = getattr(user, "tenant_id", None)
    if not tenant_id:
        return None

    rc = await _get_redis()
    # 1. 快路径检查租户是否存在私密项目
    has_private: bool | None = None
    if rc:
        try:
            raw_flag = await rc.get(_has_private_key(tenant_id))
            if raw_flag is not None:
                val = raw_flag.decode("utf-8") if isinstance(raw_flag, bytes) else str(raw_flag)
                has_private = val == "1"
        except Exception:
            has_private = None

    if has_private is False:
        return None

    if has_private is None:
        priv_row = (
            await db.execute(
                select(Project.id)
                .where(
                    Project.tenant_id == tenant_id,
                    Project.is_deleted.is_(False),
                    Project.visibility == "members_only",
                )
                .limit(1)
            )
        ).first()
        has_private = priv_row is not None
        if rc:
            try:
                await rc.set(_has_private_key(tenant_id), "1" if has_private else "0", ex=HAS_PRIVATE_TTL_SECONDS)
            except Exception:
                pass
        if not has_private:
            return None

    # 2. 受限路径：先查用户级 Redis 缓存
    if rc:
        try:
            cached = await rc.get(_user_scope_key(tenant_id, user.id))
            if cached is not None:
                text = cached.decode("utf-8") if isinstance(cached, bytes) else str(cached)
                raw_ids = json.loads(text)
                return {uuid.UUID(x) for x in raw_ids}
        except Exception:
            pass

    # 3. 回源查数据库：open 项目 ∪ 成员项目
    open_ids = set(
        (
            await db.execute(
                select(Project.id).where(
                    Project.tenant_id == tenant_id,
                    Project.is_deleted.is_(False),
                    Project.visibility != "members_only",
                )
            )
        )
        .scalars()
        .all()
    )
    member_ids = set(
        (
            await db.execute(
                select(ProjectMember.project_id)
                .join(Project, Project.id == ProjectMember.project_id)
                .where(
                    ProjectMember.tenant_id == tenant_id,
                    ProjectMember.user_id == user.id,
                    Project.is_deleted.is_(False),
                )
            )
        )
        .scalars()
        .all()
    )
    visible = open_ids | member_ids

    if rc:
        try:
            await rc.set(
                _user_scope_key(tenant_id, user.id),
                json.dumps([str(x) for x in visible]),
                ex=SCOPE_CACHE_TTL_SECONDS,
            )
        except Exception:
            pass

    return visible


async def get_user_project_role(
    db: AsyncSession,
    user: User,
    project: Project,
) -> str | None:
    """返回用户在指定项目中的有效角色：superuser / project_owner / project_admin / member / viewer / None"""
    if getattr(user, "is_superuser", False):
        return "superuser"
    row = (
        await db.execute(
            select(ProjectMember.role).where(
                ProjectMember.tenant_id == project.tenant_id,
                ProjectMember.project_id == project.id,
                ProjectMember.user_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if row:
        return str(row)
    # 兼容历史数据：尚未写入 project_members 的旧项目 owner 兜底识别为 project_owner
    if project.owner_id and project.owner_id == user.id:
        return "project_owner"
    return None


async def get_user_project_roles_batch(
    db: AsyncSession,
    user: User,
    projects: list[Project],
) -> dict[uuid.UUID, str | None]:
    """批量获取当前用户在多个项目中的角色，防列表 N+1"""
    if not projects:
        return {}
    if getattr(user, "is_superuser", False):
        return {p.id: "superuser" for p in projects}
    pids = [p.id for p in projects]
    rows = (
        await db.execute(
            select(ProjectMember.project_id, ProjectMember.role).where(
                ProjectMember.tenant_id == user.tenant_id,
                ProjectMember.user_id == user.id,
                ProjectMember.project_id.in_(pids),
            )
        )
    ).all()
    role_map: dict[uuid.UUID, str | None] = {pid: str(r) for pid, r in rows}
    for p in projects:
        if p.id not in role_map:
            role_map[p.id] = "project_owner" if (p.owner_id and p.owner_id == user.id) else None
    return role_map


def is_project_frozen(project: Project) -> bool:
    st = project.status.value if hasattr(project.status, "value") else str(project.status or "")
    return st in ("archived", "terminated")


async def assert_project_view(db: AsyncSession, user: User, project: Project) -> str | None:
    """校验项目查看权（含 Fail-Closed members_only 隔离）"""
    if project.tenant_id != user.tenant_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在")
    role = await get_user_project_role(db, user, project)
    if role == "superuser":
        return role
    if project.visibility == "members_only" and role is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="您不是该私密项目的成员，请联系项目管理员添加后再访问",
        )
    return role


async def assert_project_collaborate(
    db: AsyncSession,
    user: User,
    project: Project,
    *,
    allow_frozen: bool = False,
) -> str | None:
    """校验日常协作写权限（需求/任务/缺陷/评论/风险；viewer 禁止，open 非成员放行，members_only 需 member+）"""
    role = await assert_project_view(db, user, project)
    if not allow_frozen and is_project_frozen(project):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="项目已归档或终止，当前为只读冻结态")
    if role == "superuser":
        return role
    if role == "viewer":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="只读成员无权修改项目业务数据")
    if project.visibility == "members_only" and PROJECT_ROLE_RANK.get(role or "", 0) < PROJECT_ROLE_RANK["member"]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="您无权在该私密项目中执行写操作")
    return role


async def assert_project_admin(
    db: AsyncSession,
    user: User,
    project: Project,
    *,
    require_owner: bool = False,
    allow_frozen: bool = False,
) -> str:
    """校验项目治理权（排期/基线/门禁/成员/发版特批/归档）—— 即使 open 模式也按项目严格隔离"""
    role = await assert_project_view(db, user, project)
    if not allow_frozen and is_project_frozen(project):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="项目已归档或终止，请先由项目所有者恢复后再编辑")
    if role == "superuser":
        return "superuser"
    min_role = "project_owner" if require_owner else "project_admin"
    if PROJECT_ROLE_RANK.get(role or "", 0) < PROJECT_ROLE_RANK[min_role]:
        label = "项目所有者或系统管理员" if require_owner else "项目管理员及以上角色"
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"该操作仅限{label}执行",
        )
    return role or min_role


__all__ = [
    "resolve_user_visible_projects",
    "invalidate_project_scope_cache",
    "get_user_project_role",
    "get_user_project_roles_batch",
    "is_project_frozen",
    "assert_project_view",
    "assert_project_collaborate",
    "assert_project_admin",
]
