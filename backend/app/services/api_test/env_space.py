"""
接口测试「环境变量」三空间公共逻辑

见 需求文档/接口测试_场景计划环境隔离方案.md 第四节。

- 全局环境按 (space, owner_id) 精确匹配:baseline/test 每空间 1 个(owner 为空),dev 每人 1 个(惰性创建)
- 加密变量 = 接口层脱敏打码(库内明文):非本空间授权写者读到 ****
- 执行快照落库前同样打码;自愈重跑等复用快照的地方用 unmask_snapshot 从环境回填真值
- 执行/调试的环境选择边界:环境必须与场景/计划同空间(dev 下同 owner),且执行者对含加密变量的
  环境必须有「值可见」权限,封死「借执行引擎 print 加密变量」
"""

import uuid
from typing import Any, Iterable

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_user_role
from app.models.environment import Environment, EnvironmentVariable
from app.models.user import User
from app.services.api_test.space import can_write_space

MASK = "****"
SPACES = ("baseline", "dev", "test")
GLOBAL_ENV_NAME = "全局公共"


# ---------------------------------------------------------------------------
# 权限
# ---------------------------------------------------------------------------

def env_owner_scope(space: str, owner_id: uuid.UUID | None) -> uuid.UUID | None:
    """空间归属维度:dev 按人,其余空间共享(owner 维度为 None)。"""
    return owner_id if space == "dev" else None


def can_edit_env(user: User | None, env: Environment) -> bool:
    """环境写权限 = 所在空间写权限(dev=本人 / test=test 角色或权限点 / baseline=权限点 / admin 直通)。"""
    if user is None:
        return False
    return can_write_space(user, env.space or "baseline", env.owner_id)


def can_view_env_secrets(user: User | None, env: Environment) -> bool:
    """加密变量「值可见」权限:管理员 + 所属空间授权写者。与写权限同口径。"""
    return can_edit_env(user, env)


def can_refresh_env_token(user: User | None, env: Environment) -> bool:
    """是否允许使用环境已保存的 auth_config 刷新并回写目标 Token 变量。

    测试角色虽无基线环境其它变量的编辑权，但允许执行基线场景/计划（allow_test_on_baseline），
    因此放行测试角色基于管理员已配置的 auth_config 刷新并回写目标 Token（仅更新 target_variable）。
    """
    if user is None:
        return True
    if can_edit_env(user, env):
        return True
    return (env.space or "baseline") == "baseline" and get_user_role(user) == "test"


def is_env_selectable(user: User | None, env: Environment) -> bool:
    """环境选择器(执行/调试/绑定)可选范围:
    - dev 空间:仅本人名下环境可选(不能绑定或用他人 dev 环境执行)
    - baseline / test 空间:无加密变量的环境全员可选;含加密变量的环境需具备值可见权限
    """
    if user is None:
        return False
    space = env.space or "baseline"
    if space == "dev":
        return env.owner_id == user.id or bool(getattr(user, "is_superuser", False))
    if any(v.is_encrypted for v in (env.variables or [])):
        return can_view_env_secrets(user, env)
    return True


# ---------------------------------------------------------------------------
# 全局环境
# ---------------------------------------------------------------------------

def _global_env_stmt(space: str, owner_id: uuid.UUID | None):
    stmt = select(Environment).options(selectinload(Environment.variables)).where(
        Environment.is_global == True,  # noqa: E712
        Environment.is_deleted == False,  # noqa: E712
        Environment.space == space,
    )
    if space == "dev":
        stmt = stmt.where(Environment.owner_id == owner_id)
    else:
        stmt = stmt.where(Environment.owner_id.is_(None))
    return stmt.limit(1)


async def get_global_env(db: AsyncSession, space: str, owner_id: uuid.UUID | None) -> Environment | None:
    """按 (space, owner_id) 精确匹配全局环境;dev 空间缺 owner 时直接返回 None。"""
    space = space or "baseline"
    if space == "dev" and owner_id is None:
        return None
    return (await db.execute(_global_env_stmt(space, owner_id))).scalars().first()


async def get_or_create_global_env(db: AsyncSession, space: str, owner_id: uuid.UUID | None) -> Environment | None:
    """取全局环境,不存在则惰性创建(并发安全:部分唯一索引 + SAVEPOINT 兜底)。"""
    space = space or "baseline"
    if space not in SPACES or (space == "dev" and owner_id is None):
        return None
    env = await get_global_env(db, space, owner_id)
    if env:
        return env
    env = Environment(
        name=GLOBAL_ENV_NAME,
        is_global=True,
        is_active=True,
        space=space,
        owner_id=env_owner_scope(space, owner_id),
    )
    try:
        async with db.begin_nested():
            db.add(env)
            await db.flush()
    except IntegrityError:
        env = await get_global_env(db, space, owner_id)
        if env is None:
            raise
    return env


# ---------------------------------------------------------------------------
# 变量合并 / 打码
# ---------------------------------------------------------------------------

def env_vars_dict(env: Environment | None) -> dict[str, str]:
    if not env:
        return {}
    return {v.key: v.value for v in (env.variables or []) if v.key}


def encrypted_keys_of(*envs: Environment | None) -> set[str]:
    keys: set[str] = set()
    for env in envs:
        if env:
            keys.update(v.key for v in (env.variables or []) if v.key and v.is_encrypted)
    return keys


async def load_env(db: AsyncSession, env_id) -> Environment | None:
    if not env_id:
        return None
    if isinstance(env_id, str):
        try:
            env_id = uuid.UUID(env_id)
        except ValueError:
            return None
    stmt = select(Environment).options(selectinload(Environment.variables)).where(
        Environment.id == env_id, Environment.is_deleted == False  # noqa: E712
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def resolve_env_context(
    db: AsyncSession,
    env: Environment | None,
    space: str | None = None,
    owner_id: uuid.UUID | None = None,
) -> tuple[Environment | None, dict[str, str], set[str]]:
    """全局环境(按指定环境的 (space, owner),没指定环境则按调用方上下文) < 指定环境。

    返回 (全局环境, 合并后变量, 加密变量 key 集合)。
    """
    if env is not None:
        g_space, g_owner = env.space or "baseline", env.owner_id
    else:
        g_space, g_owner = space or "baseline", owner_id
    global_env = await get_global_env(db, g_space, g_owner)
    merged: dict[str, str] = {}
    if global_env and (env is None or global_env.id != env.id):
        merged.update(env_vars_dict(global_env))
    merged.update(env_vars_dict(env))
    return global_env, merged, encrypted_keys_of(global_env, env)


def mask_snapshot(variables: dict[str, Any] | None, encrypted_keys: Iterable[str]) -> dict[str, Any] | None:
    """执行快照落库前把加密变量替换成 ****(只替换来自环境、且值未被调用方覆盖成别的值也照样打码)。"""
    if not variables:
        return variables
    keys = set(encrypted_keys)
    if not keys:
        return variables
    return {k: (MASK if k in keys else v) for k, v in variables.items()}


async def unmask_snapshot(
    db: AsyncSession,
    snapshot: dict[str, Any] | None,
    environment_id,
    space: str | None = None,
    owner_id: uuid.UUID | None = None,
    user: User | None = None,
) -> dict[str, Any]:
    """复用历史快照重跑(自愈调试/局部重跑)时,把 **** 用环境当前真值回填。"""
    snapshot = dict(snapshot or {})
    if not any(v == MASK for v in snapshot.values()):
        return snapshot
    env = await load_env(db, environment_id)
    global_env, merged, _ = await resolve_env_context(db, env, space, owner_id)
    check_env_usable(user, env, global_env)
    for k, v in list(snapshot.items()):
        if v == MASK and k in merged:
            snapshot[k] = merged[k]
    return snapshot


# ---------------------------------------------------------------------------
# 执行 / 调试的环境选择边界(A1)
# ---------------------------------------------------------------------------

def check_env_binding(env: Environment, space: str, owner_id: uuid.UUID | None) -> None:
    """场景/计划只能绑定同空间(dev 下同 owner)的环境。"""
    if (env.space or "baseline") != space:
        raise HTTPException(
            status_code=400,
            detail=f"环境「{env.name}」属于 {env.space} 空间,只能绑定同空间({space})的环境",
        )
    if space == "dev" and env.owner_id != owner_id:
        raise HTTPException(status_code=400, detail=f"开发空间只能绑定归属人本人的环境(「{env.name}」不属于该归属人)")


def check_env_usable(user: User | None, env: Environment | None, global_env: Environment | None = None) -> None:
    """执行者必须对(含加密变量的)环境有「值可见」权限,否则可以借脚本把加密值打出来。

    没有加密变量的环境不拦——没有可套取的东西,也不影响存量用法。user=None 表示系统触发(定时/CI),放行。
    """
    if user is None:
        return
    for e in (env, global_env):
        if e is None:
            continue
        if any(v.is_encrypted for v in (e.variables or [])) and not can_view_env_secrets(user, e):
            raise HTTPException(
                status_code=403,
                detail=f"RBAC_ERROR: 环境「{e.name}」含加密变量,你没有该空间的值可见权限,不能用它执行/调试",
            )


# ---------------------------------------------------------------------------
# 序列化(读接口打码)
# ---------------------------------------------------------------------------

def serialize_env(env: Environment, user: User | None, owner_names: dict | None = None) -> dict[str, Any]:
    can_view = can_view_env_secrets(user, env)
    variables = []
    for v in env.variables or []:
        variables.append({
            "id": v.id,
            "environment_id": v.environment_id,
            "key": v.key,
            "value": v.value if (can_view or not v.is_encrypted) else MASK,
            "description": v.description,
            "is_encrypted": bool(v.is_encrypted),
        })
    return {
        "id": env.id,
        "name": env.name,
        "description": env.description,
        "is_active": env.is_active,
        "is_global": env.is_global,
        "env_tier": getattr(env, "env_tier", None) or "shared_test",
        "space": env.space or "baseline",
        "owner_id": env.owner_id,
        "owner_name": (owner_names or {}).get(env.owner_id) if env.owner_id else None,
        "project_id": env.project_id,
        "variables": variables,
        # 认证配置里通常有明文账号密码:无值可见权限者整体不返回,只给一个「已配置」标记
        "auth_config": env.auth_config if can_view else None,
        "has_auth_config": bool(env.auth_config),
        "can_edit": can_edit_env(user, env),
        "can_view_secrets": can_view,
        "can_refresh_token": bool(env.auth_config) and can_refresh_env_token(user, env),
        "created_at": env.created_at,
        "updated_at": env.updated_at,
    }


async def load_owner_names(db: AsyncSession, owner_ids: Iterable[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    ids = {o for o in owner_ids if o}
    if not ids:
        return {}
    rows = (await db.execute(select(User.id, User.username).where(User.id.in_(ids)))).all()
    return {uid: uname for uid, uname in rows}

