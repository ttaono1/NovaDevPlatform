"""
统一配置中心管理 API（挂于 /api/v1/config-center）

提供：
- GET /sections              已启用模块注册的配置中心分区列表
- GET/PUT/DELETE /kv         分级 KV 系统参数管理（platform -> tenant -> project）
- GET /kv/resolve            三级继承生效值与覆盖链查询
- GET/POST/PUT/DELETE /dictionaries  全平台通用基础数据字典管理
- GET /modules               全平台 11 个内置模块拓扑、依赖与当前启用状态可视化清单
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.core.config import settings
from app.core.database import get_async_session
from app.core.module_registry import module_registry
from app.models.user import User
from app.modules.config_center.kv_service import (
    create_dictionary,
    delete_dictionary,
    delete_kv,
    list_dictionaries,
    list_kvs,
    resolve_kv,
    serialize_kv,
    set_kv,
    update_dictionary,
)
from app.modules.config_center.section_registry import config_section_registry

router = APIRouter()


_CONFIG_READ_PERMS = frozenset({
    "config:ai:view",
    "config:ai:edit",
    "config:notify:view",
    "config:notify:edit",
    "sys:user:view",
    "sys:user:edit",
})
_CONFIG_WRITE_PERMS = frozenset({
    "config:ai:edit",
    "config:notify:edit",
    "sys:user:edit",
})


def _require_config_read(user: User) -> None:
    if user.is_superuser:
        return
    perms = set(user.all_permissions or [])
    if perms.intersection(_CONFIG_READ_PERMS):
        return
    raise HTTPException(status_code=403, detail="需要配置查看或管理员权限")


def _require_config_write(user: User) -> None:
    if user.is_superuser:
        return
    perms = set(user.all_permissions or [])
    if perms.intersection(_CONFIG_WRITE_PERMS):
        return
    raise HTTPException(status_code=403, detail="需要配置编辑或管理员权限")


class KVUpsertReq(BaseModel):
    scope_type: str = Field("tenant", description="platform | tenant | project")
    scope_id: Optional[str] = Field(None, description="platform 留空；tenant 默认当前租户；project 传项目 ID")
    key: str = Field(..., min_length=1, max_length=128)
    value: Any = None
    is_secret: bool = False
    description: Optional[str] = Field(None, max_length=500)


class DictCreateReq(BaseModel):
    dict_type: str = Field(..., min_length=1, max_length=64)
    code: str = Field(..., min_length=1, max_length=64)
    label: str = Field(..., min_length=1, max_length=128)
    color: Optional[str] = None
    sort_order: int = 0
    is_enabled: bool = True
    extra_json: Optional[dict[str, Any]] = None


class DictUpdateReq(BaseModel):
    label: Optional[str] = None
    color: Optional[str] = None
    sort_order: Optional[int] = None
    is_enabled: Optional[bool] = None
    extra_json: Optional[dict[str, Any]] = None


@router.get("/sections")
async def list_config_center_sections(
    current_user: User = Depends(get_current_active_user),
) -> dict[str, Any]:
    """返回当前所有已启用模块向统一配置中心注册的配置分区清单"""
    _ = current_user
    return {"sections": config_section_registry.list_sections()}


@router.get("/modules")
async def list_platform_modules_status(
    current_user: User = Depends(get_current_active_user),
) -> dict[str, Any]:
    """返回全平台所有已注册模块的启用态、必选标识、依赖拓扑与当前 ENABLED_MODULES 配置"""
    _require_config_read(current_user)
    items = []
    for code in module_registry._order:
        mf = module_registry.get_manifest(code)
        if mf is None:
            continue
        items.append(
            {
                "code": mf.code,
                "name": mf.name,
                "version": mf.version,
                "required": mf.required,
                "enabled": module_registry.is_enabled(mf.code),
                "menu_parent": mf.menu_parent,
                "depends_on": list(mf.depends_on),
                "optional_depends_on": list(mf.optional_depends_on),
                "has_routes": mf.register_routes is not None,
                "has_events": mf.register_events is not None,
                "has_ai_adapters": mf.register_ai_adapters is not None,
                "has_schedulers": mf.register_schedulers is not None,
                "has_dashboard_providers": mf.register_dashboard_providers is not None,
            }
        )
    return {
        "env_enabled_modules": settings.enabled_modules,
        "total": len(items),
        "enabled_count": sum(1 for it in items if it["enabled"]),
        "modules": items,
    }


@router.get("/kv")
async def api_list_kvs(
    scope_type: Optional[str] = Query(None),
    key_prefix: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
) -> dict[str, Any]:
    _require_config_read(current_user)
    items = await list_kvs(db, tenant_id=current_user.tenant_id, scope_type=scope_type, key_prefix=key_prefix)
    return {"items": items}


@router.get("/kv/resolve")
async def api_resolve_kv(
    key: str = Query(..., min_length=1),
    project_id: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
) -> dict[str, Any]:
    return await resolve_kv(
        db,
        key,
        tenant_id=current_user.tenant_id,
        project_id=project_id,
        reveal_secret=False,
    )


@router.put("/kv")
async def api_upsert_kv(
    body: KVUpsertReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
) -> dict[str, Any]:
    _require_config_write(current_user)
    if (body.scope_type or "").strip().lower() == "platform" and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="仅超级管理员可修改平台级（platform）参数")
    try:
        row = await set_kv(
            db,
            tenant_id=current_user.tenant_id,
            scope_type=body.scope_type,
            scope_id=body.scope_id,
            key=body.key,
            value=body.value,
            is_secret=body.is_secret,
            description=body.description,
            actor_id=current_user.id,
            is_superuser=bool(current_user.is_superuser),
        )
        return serialize_kv(row)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/kv/{kv_id}")
async def api_delete_kv(
    kv_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
) -> dict[str, Any]:
    _require_config_write(current_user)
    try:
        ok = await delete_kv(
            db,
            tenant_id=current_user.tenant_id,
            kv_id=kv_id,
            is_superuser=bool(current_user.is_superuser),
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if not ok:
        raise HTTPException(status_code=404, detail="配置项不存在")
    return {"deleted": True, "id": str(kv_id)}


@router.get("/dictionaries")
async def api_list_dictionaries(
    dict_type: Optional[str] = Query(None),
    enabled_only: bool = Query(False),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
) -> dict[str, Any]:
    items = await list_dictionaries(
        db,
        tenant_id=current_user.tenant_id,
        dict_type=dict_type,
        enabled_only=enabled_only,
    )
    return {"items": items}


@router.post("/dictionaries")
async def api_create_dictionary(
    body: DictCreateReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
) -> dict[str, Any]:
    _require_config_write(current_user)
    try:
        return await create_dictionary(
            db,
            tenant_id=current_user.tenant_id,
            dict_type=body.dict_type,
            code=body.code,
            label=body.label,
            color=body.color,
            sort_order=body.sort_order,
            is_enabled=body.is_enabled,
            extra_json=body.extra_json,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/dictionaries/{dict_id}")
async def api_update_dictionary(
    dict_id: uuid.UUID,
    body: DictUpdateReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
) -> dict[str, Any]:
    _require_config_write(current_user)
    item = await update_dictionary(
        db,
        tenant_id=current_user.tenant_id,
        dict_id=dict_id,
        label=body.label,
        color=body.color,
        sort_order=body.sort_order,
        is_enabled=body.is_enabled,
        extra_json=body.extra_json,
    )
    if item is None:
        raise HTTPException(status_code=404, detail="字典项不存在")
    return item


@router.delete("/dictionaries/{dict_id}")
async def api_delete_dictionary(
    dict_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
) -> dict[str, Any]:
    _require_config_write(current_user)
    try:
        ok = await delete_dictionary(db, tenant_id=current_user.tenant_id, dict_id=dict_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not ok:
        raise HTTPException(status_code=404, detail="字典项不存在")
    return {"deleted": True, "id": str(dict_id)}
