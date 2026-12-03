"""
环境变量管理 API - 数据库持久化版

三空间隔离(见 需求文档/接口测试_场景计划环境隔离方案.md 第四节):
- 读全开:所有空间的环境都可见;加密变量对非本空间授权写者返回 ****,auth_config 整体不返回
- 写受控:复用 require_space_write(dev=本人 / test=test 角色或权限点 / baseline=权限点 / admin 直通)
- 全局环境按 (space, owner_id) 精确匹配:baseline/test 各 1 个,dev 每人 1 个(惰性创建)
"""

import time
import uuid
import hmac
import hashlib
import json
import base64
import urllib
import urllib.parse
from typing import Any, Dict, List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy import select, and_, delete, or_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_active_user, get_user_role
from app.core.database import get_async_session
from app.models.environment import Environment, EnvironmentVariable, EnvironmentCertificate
from app.models.user import User
from app.schemas.environment import (
    EnvironmentCreate,
    EnvironmentUpdate,
    EnvironmentResponse,
    EnvironmentCopyRequest,
    EnvironmentCopyResult,
    EnvironmentVariableCopyRequest,
    GenerateTokenRequest,
    GenerateTokenResponse,
    CertificateItem,
    CertVariableGroup,
)
from app.services.api_test.space import require_space_write
from app.services.api_test.env_space import (
    MASK,
    SPACES,
    can_edit_env,
    can_view_env_secrets,
    check_env_usable,
    get_or_create_global_env,
    is_env_selectable,
    load_env,
    load_owner_names,
    resolve_env_context,
    serialize_env,
)
from app.core.executor.context import ExecutionContext, ScriptRequest
from app.core.executor.runners import get_runner, StepStatus
from app.core.executor.script_utils import install_script_dependencies

router = APIRouter()


def _check_space(space: str) -> None:
    if space not in SPACES:
        raise HTTPException(status_code=400, detail="space 只能是 baseline / dev / test")


async def _get_env_or_404(db: AsyncSession, env_id: UUID) -> Environment:
    env = await load_env(db, env_id)
    if not env:
        raise HTTPException(status_code=404, detail="环境不存在")
    return env


def _require_env_write(user: User, env: Environment) -> None:
    require_space_write(user, env.space or "baseline", env.owner_id)


def _require_env_copy_target_write(
    user: User,
    target_space: str,
    owner_id: UUID | None = None,
    source_space: str | None = None,
) -> None:
    """环境变量复制到目标空间的写权限校验:
    在 require_space_write 基础上, 额外允许 test 角色将测试空间的环境/变量合入基线空间。
    """
    if target_space == "baseline" and source_space == "test" and get_user_role(user) == "test":
        return
    require_space_write(user, target_space, owner_id=owner_id)


async def _serialize_one(db: AsyncSession, env: Environment, user: User) -> dict:
    owner_names = await load_owner_names(db, [env.owner_id])
    return serialize_env(env, user, owner_names)


async def _deactivate_siblings(db: AsyncSession, env: Environment) -> None:
    """is_active 互斥范围收窄到「同项目 + 同空间(+ dev 同 owner)」的非全局环境,
    不会把别的空间/别人的激活环境取消掉。"""
    conds = [
        Environment.id != env.id,
        Environment.is_global == False,  # noqa: E712
        Environment.space == (env.space or "baseline"),
    ]
    conds.append(
        Environment.project_id.is_(None) if env.project_id is None else Environment.project_id == env.project_id
    )
    if env.space == "dev":
        conds.append(Environment.owner_id == env.owner_id)
    await db.execute(Environment.__table__.update().where(and_(*conds)).values(is_active=False))


@router.get("/", response_model=List[EnvironmentResponse])
async def list_environments(
    project_id: Optional[UUID] = Query(None, description="项目 ID"),
    space: Optional[str] = Query(None, description="空间过滤: baseline/dev/test;不传返回全部空间"),
    owner: Optional[str] = Query(None, description="dev 空间归属过滤: my=我的 / others=他人;不传全部"),
    selectable: bool = Query(
        False, description="true=只返回当前用户可用于执行/调试/绑定的环境(有写=值可见权限),供环境选择器使用"
    ),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """获取环境列表(读全开,加密变量按权限打码)"""
    if space:
        _check_space(space)
        # 进入某空间时惰性保证该空间的全局环境存在(dev 为本人的)
        await get_or_create_global_env(db, space, user.id if space == "dev" else None)
        await db.commit()

    stmt = select(Environment).where(Environment.is_deleted == False)  # noqa: E712
    if project_id:
        stmt = stmt.where(Environment.project_id == project_id)
    if space:
        stmt = stmt.where(Environment.space == space)
        if space == "dev" and owner == "my":
            stmt = stmt.where(Environment.owner_id == user.id)
        elif space == "dev" and owner == "others":
            stmt = stmt.where(or_(Environment.owner_id != user.id, Environment.owner_id.is_(None)))
    stmt = stmt.options(selectinload(Environment.variables)).order_by(
        Environment.is_global.desc(), Environment.created_at.asc()
    )
    envs = list((await db.execute(stmt)).scalars().all())
    if selectable:
        envs = [e for e in envs if is_env_selectable(user, e)]
    owner_names = await load_owner_names(db, [e.owner_id for e in envs])
    return [serialize_env(e, user, owner_names) for e in envs]


@router.get("/{env_id}", response_model=EnvironmentResponse)
async def get_environment(
    env_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """获取单个环境详情"""
    env = await _get_env_or_404(db, env_id)
    return await _serialize_one(db, env, user)


@router.post("/", response_model=EnvironmentResponse, status_code=201)
async def create_environment(
    data: EnvironmentCreate,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """创建环境(全局环境由系统按空间惰性创建,不能通过本接口新建)"""
    _check_space(data.space)
    require_space_write(user, data.space, owner_id=user.id)

    env = Environment(
        name=data.name,
        description=data.description,
        is_active=data.is_active,
        is_global=False,
        env_tier=data.env_tier or "shared_test",
        project_id=data.project_id,
        space=data.space,
        owner_id=user.id if data.space == "dev" else None,
    )
    db.add(env)
    await db.flush()

    if env.is_active:
        await _deactivate_siblings(db, env)

    for idx, v in enumerate(data.variables or []):
        db.add(EnvironmentVariable(
            environment_id=env.id,
            key=v.key,
            value=v.value,
            description=v.description,
            is_encrypted=v.is_encrypted,
            sort_order=idx,
        ))

    if data.auth_config is not None:
        env.auth_config = data.auth_config.model_dump()

    await db.commit()
    env = await _get_env_or_404(db, env.id)
    return await _serialize_one(db, env, user)


@router.put("/{env_id}", response_model=EnvironmentResponse)
async def update_environment(
    env_id: UUID,
    data: EnvironmentUpdate,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """更新环境"""
    env = await _get_env_or_404(db, env_id)
    _require_env_write(user, env)

    if data.name is not None:
        env.name = data.name
    if data.description is not None:
        env.description = data.description
    if data.is_active is not None:
        env.is_active = data.is_active
        if env.is_active and not env.is_global:
            await _deactivate_siblings(db, env)
    if data.env_tier is not None:
        env.env_tier = data.env_tier

    # 更新变量(全量替换)
    if data.variables is not None:
        # 打码覆盖真值防护:加密变量提交上来的值仍是 **** 时,保留库里的真值
        old_values = {v.key: v.value for v in env.variables if v.key}
        await db.execute(delete(EnvironmentVariable).where(EnvironmentVariable.environment_id == env.id))
        seen_keys: set[str] = set()
        for idx, v in enumerate(data.variables):
            key = (v.key or "").strip()
            if not key or key in seen_keys:
                continue
            seen_keys.add(key)
            value = v.value
            if v.is_encrypted and value == MASK and key in old_values:
                value = old_values[key]
            db.add(EnvironmentVariable(
                environment_id=env.id,
                key=key,
                value=value,
                description=v.description,
                is_encrypted=v.is_encrypted,
                sort_order=idx,
            ))

    if data.auth_config is not None:
        env.auth_config = data.auth_config.model_dump()

    await db.commit()
    db.expire(env)
    env = await _get_env_or_404(db, env_id)
    return await _serialize_one(db, env, user)


@router.delete("/{env_id}")
async def delete_environment(
    env_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """删除环境"""
    env = await _get_env_or_404(db, env_id)
    _require_env_write(user, env)
    if env.is_global:
        raise HTTPException(status_code=403, detail="全局环境不可删除")

    env.is_deleted = True
    await db.commit()
    return {"message": "删除成功"}


@router.put("/{env_id}/activate")
async def activate_environment(
    env_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """激活环境"""
    env = await _get_env_or_404(db, env_id)
    _require_env_write(user, env)
    if not env.is_global:
        await _deactivate_siblings(db, env)
    env.is_active = True
    await db.commit()
    return {"message": f"已激活环境: {env.name}"}


@router.get("/resolved/all")
async def get_resolved_variables(
    project_id: Optional[UUID] = Query(None),
    space: str = Query("baseline", description="空间: baseline/dev/test(dev 取本人的)"),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """获取合并后的变量(该空间全局环境 + 该空间项目激活环境),加密变量按权限打码"""
    _check_space(space)
    owner_id = user.id if space == "dev" else None
    resolved: Dict[str, str] = {}

    global_env, _, _ = await resolve_env_context(db, None, space, owner_id)
    envs: list[Environment] = [global_env] if global_env else []

    if project_id:
        stmt = select(Environment).where(
            Environment.project_id == project_id,
            Environment.is_active == True,  # noqa: E712
            Environment.is_global == False,  # noqa: E712
            Environment.is_deleted == False,  # noqa: E712
            Environment.space == space,
        ).options(selectinload(Environment.variables))
        if space == "dev":
            stmt = stmt.where(Environment.owner_id == owner_id)
        envs.extend((await db.execute(stmt)).scalars().all())

    for env in envs:
        can_view = can_view_env_secrets(user, env)
        for v in env.variables:
            resolved[v.key] = v.value if (can_view or not v.is_encrypted) else MASK
    return {"variables": resolved}


# ============== 环境复制(→ 基线 / → 测试 / → 我的 dev 模板) ==============

def _check_copy_direction(source: Environment, target_space: str) -> None:
    _check_space(target_space)
    src_space = source.space or "baseline"
    # 同空间内允许复制(本空间内环境复制副本、或 dev 空间复制他人环境到我的开发空间)
    if target_space == src_space:
        return
    if target_space in ("baseline", "test"):
        return
    if target_space == "dev":
        if src_space in ("baseline", "test", "dev"):
            return
    raise HTTPException(status_code=400, detail="不支持该跨空间环境复制方向")


def _copy_value(source: Environment, var: EnvironmentVariable, can_view: bool, with_value: bool = True) -> tuple[str, bool]:
    """返回 (要写入的值, 是否因无权限跳过了值)。加密变量无值可见权限 → 只带键不带值,防 **** 写进目标。"""
    if var.is_encrypted and not can_view:
        return "", True
    return (var.value if with_value else ""), False


@router.post("/{env_id}/copy", response_model=EnvironmentCopyResult, status_code=201)
async def copy_environment(
    env_id: UUID,
    data: EnvironmentCopyRequest,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """整套环境复制:变量(键+值)+ auth_config + 证书。

    - → 基线:admin + 基线授权者(api:asset:baseline:edit)
    - 基线/测试 → 我的 dev:模板拷贝,归属当前用户
    - 目标空间已有同名环境:409,前端提示改名或传 merge_into_env_id 合并更新
    - 加密变量复制者无值可见权限:只带键不带值;auth_config(含账密)同理不带
    """
    source = await _get_env_or_404(db, env_id)
    if source.is_global:
        raise HTTPException(status_code=400, detail="全局环境不支持整套复制,请用单变量复制")
    target_space = data.target_space
    _check_copy_direction(source, target_space)
    target_owner = user.id if target_space == "dev" else None
    _require_env_copy_target_write(user, target_space, owner_id=target_owner, source_space=source.space or "baseline")

    can_view = can_view_env_secrets(user, source)
    skipped: list[str] = []

    if data.merge_into_env_id:
        target = await _get_env_or_404(db, data.merge_into_env_id)
        if target.space != target_space or (target_space == "dev" and target.owner_id != user.id):
            raise HTTPException(status_code=400, detail="合并目标环境不在目标空间(或不属于本人)")
        if target.is_global:
            raise HTTPException(status_code=400, detail="不能合并到全局环境")
        _require_env_copy_target_write(user, target_space, owner_id=target.owner_id, source_space=source.space or "baseline")
        existing = {v.key: v for v in target.variables}
        next_order = max([v.sort_order or 0 for v in target.variables] + [-1]) + 1
        for var in source.variables:
            value, was_skipped = _copy_value(source, var, can_view)
            if was_skipped:
                skipped.append(var.key)
            if var.key in existing:
                ev = existing[var.key]
                if not was_skipped:  # 无权限的加密变量不覆盖目标已有值
                    ev.value = value
                ev.is_encrypted = var.is_encrypted
                if var.description is not None:
                    ev.description = var.description
            else:
                db.add(EnvironmentVariable(
                    environment_id=target.id, key=var.key, value=value, description=var.description,
                    is_encrypted=var.is_encrypted, sort_order=next_order,
                ))
                next_order += 1
        if source.auth_config and can_view:
            target.auth_config = source.auth_config
        await db.commit()
        db.expire(target)
        target = await _get_env_or_404(db, target.id)
        return EnvironmentCopyResult(environment=await _serialize_one(db, target, user), skipped_value_keys=skipped)

    name = (data.name or source.name).strip()
    dup_stmt = select(Environment.id).where(
        Environment.is_deleted == False,  # noqa: E712
        Environment.space == target_space,
        Environment.name == name,
    )
    if target_space == "dev":
        dup_stmt = dup_stmt.where(Environment.owner_id == user.id)
    if (await db.execute(dup_stmt)).first():
        raise HTTPException(status_code=409, detail=f"目标空间已存在同名环境「{name}」,请改名或选择合并更新")

    new_env = Environment(
        name=name,
        description=source.description,
        is_active=False,
        is_global=False,
        project_id=source.project_id,
        space=target_space,
        owner_id=target_owner,
        auth_config=source.auth_config if can_view else None,
    )
    db.add(new_env)
    await db.flush()
    for idx, var in enumerate(source.variables):
        value, was_skipped = _copy_value(source, var, can_view)
        if was_skipped:
            skipped.append(var.key)
        db.add(EnvironmentVariable(
            environment_id=new_env.id, key=var.key, value=value, description=var.description,
            is_encrypted=var.is_encrypted, sort_order=idx,
        ))
    # 证书是服务端公钥证书(公开信息),一起带
    certs = (await db.execute(select(EnvironmentCertificate).where(
        EnvironmentCertificate.environment_id == source.id,
        EnvironmentCertificate.is_deleted == False,  # noqa: E712
    ))).scalars().all()
    for c in certs:
        db.add(EnvironmentCertificate(
            environment_id=new_env.id, variable_key=c.variable_key, filename=c.filename,
            content=c.content, is_default=c.is_default,
        ))
    await db.commit()
    new_env = await _get_env_or_404(db, new_env.id)
    return EnvironmentCopyResult(environment=await _serialize_one(db, new_env, user), skipped_value_keys=skipped)


@router.post("/{env_id}/variables/copy", response_model=EnvironmentCopyResult)
async def copy_environment_variables(
    env_id: UUID,
    data: EnvironmentVariableCopyRequest,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """单变量(可多选)复制到目标环境(基线环境,或本人 dev 环境做模板)。同 key 覆盖。"""
    source = await _get_env_or_404(db, env_id)
    target = await _get_env_or_404(db, data.target_env_id)
    if target.id == source.id:
        raise HTTPException(status_code=400, detail="目标环境不能是源环境")
    _check_copy_direction(source, target.space)
    _require_env_copy_target_write(user, target.space or "baseline", owner_id=target.owner_id, source_space=source.space or "baseline")

    can_view = can_view_env_secrets(user, source)
    src_vars = {v.key: v for v in source.variables}
    missing = [k for k in data.keys if k not in src_vars]
    if missing:
        raise HTTPException(status_code=404, detail=f"源环境中不存在变量: {missing}")

    existing = {v.key: v for v in target.variables}
    next_order = max([v.sort_order or 0 for v in target.variables] + [-1]) + 1
    skipped: list[str] = []
    for key in dict.fromkeys(data.keys):
        var = src_vars[key]
        value, was_skipped = _copy_value(source, var, can_view, data.with_value)
        if was_skipped:
            skipped.append(key)
        if key in existing:
            ev = existing[key]
            # 取消勾选「同时复制变量值」(with_value=False) 或无权限查看加密值时, 保留目标环境原有值不覆盖
            if data.with_value and not was_skipped:
                ev.value = value
                ev.is_encrypted = var.is_encrypted
            if var.description is not None:
                ev.description = var.description
        else:
            db.add(EnvironmentVariable(
                environment_id=target.id, key=key, value=value, description=var.description,
                is_encrypted=var.is_encrypted, sort_order=next_order,
            ))
            next_order += 1
    await db.commit()
    db.expire(target)
    target = await _get_env_or_404(db, target.id)
    return EnvironmentCopyResult(environment=await _serialize_one(db, target, user), skipped_value_keys=skipped)


@router.post("/{env_id}/generate-token", response_model=GenerateTokenResponse)
async def generate_token(
    env_id: UUID,
    payload: Optional[GenerateTokenRequest] = None,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """
    执行环境认证配置里的登录请求,提取 token 并回写到本环境的变量里。

    login_request 里的 {{变量}} 按"本空间全局环境变量 < 本环境变量"合并解析,
    这样登录接口的 base_url/账号密码等也能引用环境变量,不同环境登录出不同的 token。

    权限:有该环境写权限才回写 token,否则只在内存里返回;
    无值可见权限者不能传自定义 auth_config(否则可以把加密变量拼进登录请求发到任意地址)。
    """
    env = await _get_env_or_404(db, env_id)
    can_write = can_edit_env(user, env)

    auth_config = (payload.auth_config if payload and payload.auth_config else None)
    if auth_config is not None and not can_view_env_secrets(user, env):
        raise HTTPException(status_code=403, detail="RBAC_ERROR: 无该环境值可见权限,不能使用自定义认证配置")
    auth_config_dict = auth_config.model_dump() if auth_config else env.auth_config
    if not auth_config_dict:
        raise HTTPException(status_code=400, detail="该环境未配置认证信息")

    login_request: Dict[str, Any] = dict(auth_config_dict.get("login_request") or {})
    token_extractor: Dict[str, Any] = auth_config_dict.get("token_extractor") or {}
    target_variable: str = auth_config_dict.get("target_variable") or "token"

    # 变量合并: 本空间全局环境变量 < 本环境变量,并校验加密变量使用边界
    global_env, merged_vars, _ = await resolve_env_context(db, env)
    check_env_usable(user, env, global_env)

    context = ExecutionContext(global_vars=merged_vars)

    # 登录请求自己的前置脚本(登录接口本身也需要时间戳/签名等动态头时使用)
    pre_script = login_request.pop("pre_script", None)
    if pre_script:
        variables_dict = context.variables
        req_wrapper = ScriptRequest(login_request, ctx=context, variables=variables_dict)
        script_env = {
            "variables": variables_dict,
            "request": req_wrapper,
            "ctx": context,
            "time": time,
            "uuid": uuid,
            "hmac": hmac,
            "hashlib": hashlib,
            "json": json,
            "base64": base64,
            "urllib": urllib,
            "quote": urllib.parse.quote,
            "urlparse": urllib.parse.urlparse,
        }
        install_script_dependencies(pre_script)
        try:
            exec(pre_script, script_env)
            login_request.update(req_wrapper.to_dict())
            vars_snapshot = script_env.get("variables")
            if isinstance(vars_snapshot, dict):
                for k, v in vars_snapshot.items():
                    # 真实bug复盘:target_variable(如 auth_token)如果本来就是环境里保存的
                    # 旧变量(上一次登录成功留下的),前置脚本(在请求发出前执行,只用来算
                    # 时间戳/签名,不会也不应该碰这个变量)不会去改它,但这个"把脚本执行后
                    # 的完整变量字典整个搬进 extracted 作用域"的循环会把这个没被脚本动过的
                    # 旧值也原样搬进去——后面 token_value = context.extracted_vars.get(...)
                    # 就会捞到这个旧值，把"这次登录其实失败了(账号密码错误/被限流等)"误判成
                    # 成功、把旧token当新的返回。target_variable 的值只能来自请求发出后
                    # token_extractor 从真实响应里提取的结果，前置脚本阶段一律不采信。
                    if k == target_variable:
                        continue
                    context.set(k, v, scope="extracted")
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"登录前置脚本执行错误: {e}")

    runner = get_runner("http")
    extractor_item = {
        "name": target_variable,
        "source": token_extractor.get("source", "body"),
        "path": token_extractor.get("path"),
        "extractor_type": token_extractor.get("extractor_type", "jsonpath"),
    }
    step_result = await runner.execute(step_config=login_request, context=context, extractors=[extractor_item])

    if step_result.status in (StepStatus.ERROR, StepStatus.FAILED):
        status_code = (step_result.response_data or {}).get("status_code")
        body = (step_result.response_data or {}).get("body")
        raise HTTPException(
            status_code=400,
            detail=f"登录请求失败: {step_result.error_message or f'HTTP {status_code}'} — {body}",
        )

    # 真实bug复盘:这里原来是 token_value = context.get(target_variable) 兜底——
    # ExecutionContext.get() 会按 data_driven→extracted→scenario→global 五层优先级查找,
    # global_vars 里存的正是 merged_vars(环境已有的旧变量,可能包含上一次成功登录留下的
    # 旧token)。登录真的失败时(比如账号密码错误但HTTP状态码仍是200,login_request没配
    # 断言、runner默认"2xx视为成功"不会拦截),提取器从响应体里正确地提不出新值,
    # 就会一路穿透到 global_vars 捞到那个旧token,把失败误判成功、把旧token当新的返回。
    # 只应该在 context.extracted_vars 里找(script通过 context.set(scope="extracted")
    # 显式设置的场景,兼容前置脚本手动提取的写法),不能穿透到 global_vars 兜底。
    token_value = (step_result.extracted_vars or {}).get(target_variable)
    if token_value is None:
        token_value = context.extracted_vars.get(target_variable)
    if token_value is None:
        raise HTTPException(status_code=400, detail=f"未能从登录响应中提取到变量 {target_variable},请检查提取规则或确认登录是否成功(响应体: {(step_result.response_data or {}).get('body')})")

    # 用数据库层面的原子 upsert(而不是"先查有没有、没有再插入"),避免手快连点/调试页与
    # 场景执行同时触发生成Token 时,两个并发请求都判断"不存在"从而各自插入,
    # 导致同一个环境里出现两条同名变量。命中 (environment_id, key) 唯一约束就地更新 value。
    upsert_stmt = pg_insert(EnvironmentVariable).values(
        environment_id=env.id, key=target_variable, value=str(token_value),
    )
    upsert_stmt = upsert_stmt.on_conflict_do_update(
        constraint="uq_environment_variables_env_key",
        set_={"value": upsert_stmt.excluded.value},
    )
    # 无写权限者:只在内存里返回 token,不回写他人/他空间的环境
    if can_write:
        await db.execute(upsert_stmt)
        await db.commit()

    return GenerateTokenResponse(variable=target_variable, value=str(token_value))


# ============== 证书变量管理（给「专项测试」E2EE 用） ==============
# 一个环境下可以配置多个命名的证书变量(variable_key)，每个证书变量下可以挂多个证书文件，
# 其中一个标记为默认。证书里存的是服务端公钥证书(X.509)，是公开信息，明文存储没有敏感性问题。

def _cert_to_item(cert: EnvironmentCertificate) -> CertificateItem:
    return CertificateItem(
        id=cert.id, filename=cert.filename, is_default=cert.is_default,
        size=len(cert.content.encode("utf-8")), created_at=cert.created_at,
    )


@router.get("/{env_id}/cert-variables", response_model=List[CertVariableGroup])
async def list_cert_variables(
    env_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """按 variable_key 分组列出该环境下所有证书变量及其证书。"""
    stmt = select(EnvironmentCertificate).where(
        EnvironmentCertificate.environment_id == env_id,
        EnvironmentCertificate.is_deleted == False,
    ).order_by(EnvironmentCertificate.variable_key, EnvironmentCertificate.created_at)
    certs = (await db.execute(stmt)).scalars().all()

    groups: Dict[str, List[EnvironmentCertificate]] = {}
    for c in certs:
        groups.setdefault(c.variable_key, []).append(c)
    return [
        CertVariableGroup(variable_key=key, certs=[_cert_to_item(c) for c in items])
        for key, items in groups.items()
    ]


@router.post("/{env_id}/cert-variables/{variable_key}/certs", response_model=CertificateItem, status_code=201)
async def upload_cert(
    env_id: UUID,
    variable_key: str,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """上传一个证书到指定证书变量；该证书变量不存在则自动新建。分组下第一个证书自动设为默认。"""
    env = await _get_env_or_404(db, env_id)
    _require_env_write(user, env)

    if not file.filename or not file.filename.lower().endswith((".crt", ".pem")):
        raise HTTPException(status_code=400, detail="证书文件名需以 .crt 或 .pem 结尾")
    content_bytes = await file.read()
    if not content_bytes:
        raise HTTPException(status_code=400, detail="证书文件为空")
    try:
        from cryptography.x509 import load_pem_x509_certificate
        load_pem_x509_certificate(content_bytes)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"证书内容不是合法的 PEM 格式 X.509 证书: {e}")

    existing_stmt = select(EnvironmentCertificate).where(
        EnvironmentCertificate.environment_id == env_id,
        EnvironmentCertificate.variable_key == variable_key,
        EnvironmentCertificate.is_deleted == False,
    )
    has_existing = (await db.execute(existing_stmt)).scalars().first() is not None

    cert = EnvironmentCertificate(
        environment_id=env_id,
        variable_key=variable_key,
        filename=file.filename,
        content=content_bytes.decode("utf-8"),
        is_default=not has_existing,
    )
    db.add(cert)
    await db.commit()
    await db.refresh(cert)
    return _cert_to_item(cert)


@router.post("/{env_id}/cert-variables/{variable_key}/certs/{cert_id}/default")
async def set_default_cert(
    env_id: UUID,
    variable_key: str,
    cert_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """设为该证书变量分组下的默认证书（先清同组其余默认标记，再置位，事务内完成）。"""
    _require_env_write(user, await _get_env_or_404(db, env_id))
    stmt = select(EnvironmentCertificate).where(
        EnvironmentCertificate.environment_id == env_id,
        EnvironmentCertificate.variable_key == variable_key,
        EnvironmentCertificate.is_deleted == False,
    )
    certs = (await db.execute(stmt)).scalars().all()
    target = next((c for c in certs if c.id == cert_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="证书不存在")

    for c in certs:
        c.is_default = (c.id == cert_id)
    await db.commit()
    return {"message": f"已设为默认证书: {target.filename}"}


@router.delete("/{env_id}/cert-variables/{variable_key}/certs/{cert_id}")
async def delete_cert(
    env_id: UUID,
    variable_key: str,
    cert_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """删除证书；如果删的是默认证书且分组内还有其他证书，自动把最近上传的一个提升为默认。"""
    _require_env_write(user, await _get_env_or_404(db, env_id))
    stmt = select(EnvironmentCertificate).where(
        EnvironmentCertificate.environment_id == env_id,
        EnvironmentCertificate.variable_key == variable_key,
        EnvironmentCertificate.is_deleted == False,
    ).order_by(EnvironmentCertificate.created_at.desc())
    certs = (await db.execute(stmt)).scalars().all()
    target = next((c for c in certs if c.id == cert_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="证书不存在")

    was_default = target.is_default
    target.is_deleted = True
    remaining = [c for c in certs if c.id != cert_id]
    if was_default and remaining:
        remaining[0].is_default = True
    await db.commit()
    return {"message": "已删除"}
