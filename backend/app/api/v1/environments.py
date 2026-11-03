"""
环境变量管理 API - 数据库持久化版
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
from sqlalchemy import select, and_, delete
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import get_async_session
from app.models.environment import Environment, EnvironmentVariable, EnvironmentCertificate
from app.schemas.environment import (
    EnvironmentCreate,
    EnvironmentUpdate,
    EnvironmentResponse,
    ResolvedVariablesResponse,
    GenerateTokenRequest,
    GenerateTokenResponse,
    CertificateItem,
    CertVariableGroup,
)
from app.core.executor.context import ExecutionContext, ScriptRequest
from app.core.executor.runners import get_runner, StepStatus
from app.core.executor.script_utils import install_script_dependencies

router = APIRouter()


@router.get("/", response_model=List[EnvironmentResponse])
async def list_environments(
    project_id: Optional[UUID] = Query(None, description="项目 ID"),
    db: AsyncSession = Depends(get_async_session),
):
    """获取环境列表"""
    stmt = select(Environment).where(Environment.is_deleted == False)
    if project_id:
        stmt = stmt.where(Environment.project_id == project_id)
    
    stmt = stmt.options(selectinload(Environment.variables)).order_by(Environment.is_global.desc(), Environment.created_at.asc())
    result = await db.execute(stmt)
    return result.scalars().all()


@router.get("/{env_id}", response_model=EnvironmentResponse)
async def get_environment(
    env_id: UUID,
    db: AsyncSession = Depends(get_async_session),
):
    """获取单个环境详情"""
    stmt = select(Environment).where(
        Environment.id == env_id,
        Environment.is_deleted == False
    ).options(selectinload(Environment.variables))
    
    result = await db.execute(stmt)
    env = result.scalar_one_or_none()
    if not env:
        raise HTTPException(status_code=404, detail="环境不存在")
    return env


@router.post("/", response_model=EnvironmentResponse, status_code=201)
async def create_environment(
    data: EnvironmentCreate,
    db: AsyncSession = Depends(get_async_session),
):
    """创建环境"""
    # 1. 创建环境对象
    env = Environment(
        name=data.name,
        description=data.description,
        is_active=data.is_active,
        is_global=data.is_global,
        project_id=data.project_id
    )
    db.add(env)
    await db.flush()
    
    # 2. 如果是激活状态且非全局，取消同项目其他环境的激活
    if env.is_active and not env.is_global:
        await db.execute(
            Environment.__table__.update()
            .where(and_(
                Environment.project_id == data.project_id,
                Environment.id != env.id,
                Environment.is_global == False
            ))
            .values(is_active=False)
        )
    
    # 3. 添加变量
    if data.variables:
        for idx, v in enumerate(data.variables):
            var = EnvironmentVariable(
                environment_id=env.id,
                key=v.key,
                value=v.value,
                description=v.description,
                sort_order=idx
            )
            db.add(var)

    # 4. 认证配置
    if data.auth_config is not None:
        env.auth_config = data.auth_config.model_dump()

    await db.commit()
    await db.refresh(env)
    return env


@router.put("/{env_id}", response_model=EnvironmentResponse)
async def update_environment(
    env_id: UUID,
    data: EnvironmentUpdate,
    db: AsyncSession = Depends(get_async_session),
):
    """更新环境"""
    stmt = select(Environment).where(Environment.id == env_id).options(selectinload(Environment.variables))
    result = await db.execute(stmt)
    env = result.scalar_one_or_none()
    
    if not env:
        raise HTTPException(status_code=404, detail="环境不存在")
    
    # 更新基础字段
    if data.name is not None:
        env.name = data.name
    if data.description is not None:
        env.description = data.description
    if data.is_active is not None:
        env.is_active = data.is_active
        if env.is_active and not env.is_global:
            await db.execute(
                Environment.__table__.update()
                .where(and_(
                    Environment.project_id == env.project_id,
                    Environment.id != env.id,
                    Environment.is_global == False
                ))
                .values(is_active=False)
            )
    
    # 更新变量（全量替换）
    if data.variables is not None:
        # 删除旧变量
        await db.execute(delete(EnvironmentVariable).where(EnvironmentVariable.environment_id == env.id))
        # 添加新变量（sort_order 按前端数组下标写入，保证顺序稳定）
        for idx, v in enumerate(data.variables):
            var = EnvironmentVariable(
                environment_id=env.id,
                key=v.key,
                value=v.value,
                description=v.description,
                sort_order=idx
            )
            db.add(var)

    # 更新认证配置
    if data.auth_config is not None:
        env.auth_config = data.auth_config.model_dump()

    await db.commit()
    await db.refresh(env)
    return env


@router.delete("/{env_id}")
async def delete_environment(
    env_id: UUID,
    db: AsyncSession = Depends(get_async_session),
):
    """删除环境"""
    stmt = select(Environment).where(Environment.id == env_id)
    result = await db.execute(stmt)
    env = result.scalar_one_or_none()
    
    if not env:
        raise HTTPException(status_code=404, detail="环境不存在")
    
    if env.is_global:
        raise HTTPException(status_code=403, detail="全局环境不可删除")
    
    # 软删除
    env.is_deleted = True
    await db.commit()
    return {"message": "删除成功"}


@router.put("/{env_id}/activate")
async def activate_environment(
    env_id: UUID,
    db: AsyncSession = Depends(get_async_session),
):
    """激活环境"""
    stmt = select(Environment).where(Environment.id == env_id)
    result = await db.execute(stmt)
    env = result.scalar_one_or_none()
    
    if not env:
        raise HTTPException(status_code=404, detail="环境不存在")
    
    if not env.is_global:
        # 取消对本项目其他非全局环境的激活
        await db.execute(
            Environment.__table__.update()
            .where(and_(
                Environment.project_id == env.project_id,
                Environment.id != env.id,
                Environment.is_global == False
            ))
            .values(is_active=False)
        )
    
    env.is_active = True
    await db.commit()
    return {"message": f"已激活环境: {env.name}"}


@router.get("/resolved/all")
async def get_resolved_variables(
    project_id: Optional[UUID] = Query(None),
    db: AsyncSession = Depends(get_async_session),
):
    """获取合并后的变量（全局激活环境 + 项目激活环境）"""
    resolved = {}
    
    # 1. 获取全局且激活的环境
    global_stmt = select(Environment).where(
        Environment.is_global == True,
        Environment.is_active == True,
        Environment.is_deleted == False
    ).options(selectinload(Environment.variables))
    
    global_envs = (await db.execute(global_stmt)).scalars().all()
    for env in global_envs:
        for v in env.variables:
            resolved[v.key] = v.value
            
    # 2. 获取项目激活的环境
    if project_id:
        proj_stmt = select(Environment).where(
            Environment.project_id == project_id,
            Environment.is_active == True,
            Environment.is_global == False,
            Environment.is_deleted == False
        ).options(selectinload(Environment.variables))
        
        proj_envs = (await db.execute(proj_stmt)).scalars().all()
        for env in proj_envs:
            for v in env.variables:
                resolved[v.key] = v.value

    return {"variables": resolved}


@router.post("/{env_id}/generate-token", response_model=GenerateTokenResponse)
async def generate_token(
    env_id: UUID,
    payload: Optional[GenerateTokenRequest] = None,
    db: AsyncSession = Depends(get_async_session),
):
    """
    执行环境认证配置里的登录请求,提取 token 并回写到本环境的变量里。

    login_request 里的 {{变量}} 按"全局公共环境变量 < 本环境变量"合并解析,
    这样登录接口的 base_url/账号密码等也能引用环境变量,不同环境登录出不同的 token。
    """
    stmt = select(Environment).where(
        Environment.id == env_id, Environment.is_deleted == False
    ).options(selectinload(Environment.variables))
    env = (await db.execute(stmt)).scalar_one_or_none()
    if not env:
        raise HTTPException(status_code=404, detail="环境不存在")

    auth_config = (payload.auth_config if payload and payload.auth_config else None)
    auth_config_dict = auth_config.model_dump() if auth_config else env.auth_config
    if not auth_config_dict:
        raise HTTPException(status_code=400, detail="该环境未配置认证信息")

    login_request: Dict[str, Any] = dict(auth_config_dict.get("login_request") or {})
    token_extractor: Dict[str, Any] = auth_config_dict.get("token_extractor") or {}
    target_variable: str = auth_config_dict.get("target_variable") or "token"

    # 变量合并: 全局公共环境变量 < 本环境变量
    merged_vars: Dict[str, str] = {}
    global_stmt = select(Environment).options(selectinload(Environment.variables)).where(
        Environment.is_global == True, Environment.is_deleted == False  # noqa: E712
    )
    global_env = (await db.execute(global_stmt)).scalars().first()
    if global_env and global_env.id != env.id:
        merged_vars.update({v.key: v.value for v in global_env.variables if v.key})
    merged_vars.update({v.key: v.value for v in env.variables if v.key})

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
):
    """上传一个证书到指定证书变量；该证书变量不存在则自动新建。分组下第一个证书自动设为默认。"""
    env_stmt = select(Environment).where(Environment.id == env_id, Environment.is_deleted == False)
    if not (await db.execute(env_stmt)).scalar_one_or_none():
        raise HTTPException(status_code=404, detail="环境不存在")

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
):
    """设为该证书变量分组下的默认证书（先清同组其余默认标记，再置位，事务内完成）。"""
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
):
    """删除证书；如果删的是默认证书且分组内还有其他证书，自动把最近上传的一个提升为默认。"""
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
