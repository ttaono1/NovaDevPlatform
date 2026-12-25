"""
统一配置中心分级 KV 与基础数据字典服务（L0-B）

核心特性：
1. 三级继承解析：`project` > `tenant` > `platform` > `default`；
2. 敏感参数（`is_secret=True`）自动走 `encrypt_secret` / `decrypt_secret` 加密落库，对外列表默认脱敏；
3. 零依赖业务表，严守 L0 边界红线。
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decrypt_secret, encrypt_secret
from app.modules.config_center.kv_models import ConfigDictionary, ConfigKVSetting

VALID_SCOPES = ("platform", "tenant", "project")
SECRET_MASK = "******"


def _normalize_scope(
    scope_type: str,
    scope_id: str | None,
    tenant_id: uuid.UUID,
    *,
    is_superuser: bool = False,
) -> tuple[str, str]:
    st = (scope_type or "tenant").strip().lower()
    if st not in VALID_SCOPES:
        raise ValueError(f"不支持的配置作用域: {scope_type}，仅允许 platform/tenant/project")
    if st == "platform":
        return "platform", ""
    if st == "tenant":
        req_sid = str(scope_id or "").strip()
        cur_tid = str(tenant_id)
        if not is_superuser:
            if req_sid and req_sid != cur_tid:
                raise PermissionError("无权修改其他租户的参数配置")
            return "tenant", cur_tid
        return "tenant", req_sid or cur_tid
    sid = str(scope_id or "").strip()
    if not sid:
        raise ValueError("project 作用域必须指定 scope_id（项目 ID）")
    return "project", sid


def _extract_value(row: ConfigKVSetting, *, reveal_secret: bool) -> Any:
    if row.is_secret:
        if not reveal_secret:
            return SECRET_MASK
        if not row.encrypted_value:
            return None
        plain = decrypt_secret(row.encrypted_value)
        try:
            return json.loads(plain)
        except Exception:
            return plain
    return row.value_json


async def resolve_kv(
    db: AsyncSession,
    key: str,
    *,
    tenant_id: uuid.UUID | str | None = None,
    project_id: uuid.UUID | str | None = None,
    default: Any = None,
    reveal_secret: bool = False,
) -> dict[str, Any]:
    """按 project -> tenant -> platform 顺序解析生效参数，并返回命中层级与覆盖链路"""
    candidates: list[tuple[str, str]] = [("platform", "")]
    if tenant_id is not None:
        candidates.append(("tenant", str(tenant_id)))
    if project_id is not None:
        candidates.append(("project", str(project_id)))

    conds = [and_(ConfigKVSetting.scope_type == st, ConfigKVSetting.scope_id == sid) for st, sid in candidates]
    rows = (
        await db.execute(
            select(ConfigKVSetting).where(
                ConfigKVSetting.key == key,
                or_(*conds),
            )
        )
    ).scalars().all()

    by_scope = {(r.scope_type, r.scope_id): r for r in rows}
    priority = [("project", str(project_id))] if project_id is not None else []
    if tenant_id is not None:
        priority.append(("tenant", str(tenant_id)))
    priority.append(("platform", ""))

    effective_value = default
    matched_scope: str | None = None
    is_secret = False
    for st, sid in priority:
        hit = by_scope.get((st, sid))
        if hit is not None:
            effective_value = _extract_value(hit, reveal_secret=reveal_secret)
            matched_scope = st
            is_secret = bool(hit.is_secret)
            break

    chain = [
        {
            "scope_type": st,
            "scope_id": sid,
            "configured": (st, sid) in by_scope,
            "value": _extract_value(by_scope[(st, sid)], reveal_secret=False) if (st, sid) in by_scope else None,
            "is_secret": bool(by_scope[(st, sid)].is_secret) if (st, sid) in by_scope else False,
        }
        for st, sid in candidates
    ]
    return {
        "key": key,
        "value": effective_value,
        "matched_scope": matched_scope,
        "is_secret": is_secret,
        "chain": chain,
    }


async def get_effective_kv(
    db: AsyncSession,
    key: str,
    *,
    tenant_id: uuid.UUID | str | None = None,
    project_id: uuid.UUID | str | None = None,
    default: Any = None,
    reveal_secret: bool = False,
) -> Any:
    """便捷读取单个生效配置值（数据库未建表或异常时回落 default）"""
    try:
        res = await resolve_kv(
            db,
            key,
            tenant_id=tenant_id,
            project_id=project_id,
            default=default,
            reveal_secret=reveal_secret,
        )
        return res["value"]
    except Exception:
        return default


async def set_kv(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    scope_type: str,
    scope_id: str | None,
    key: str,
    value: Any,
    is_secret: bool = False,
    description: str | None = None,
    actor_id: uuid.UUID | None = None,
    is_superuser: bool = False,
) -> ConfigKVSetting:
    """新增或更新分级 KV 参数（敏感项自动加密）"""
    norm_key = (key or "").strip()
    if not norm_key:
        raise ValueError("配置键 key 不能为空")
    st, sid = _normalize_scope(scope_type, scope_id, tenant_id, is_superuser=is_superuser)

    row = (
        await db.execute(
            select(ConfigKVSetting).where(
                ConfigKVSetting.scope_type == st,
                ConfigKVSetting.scope_id == sid,
                ConfigKVSetting.key == norm_key,
            )
        )
    ).scalars().first()

    if row is not None and row.scope_type != "platform" and row.tenant_id != tenant_id and not is_superuser:
        raise PermissionError("无权覆盖其他租户的配置参数")

    keep_old_secret = bool(is_secret and row is not None and value == SECRET_MASK)
    if row is None:
        row_tenant_id = tenant_id
        if st == "tenant" and is_superuser and sid:
            try:
                row_tenant_id = uuid.UUID(sid)
            except ValueError:
                row_tenant_id = tenant_id
        row = ConfigKVSetting(
            tenant_id=row_tenant_id,
            scope_type=st,
            scope_id=sid,
            key=norm_key,
        )
        db.add(row)

    row.is_secret = bool(is_secret)
    if description is not None:
        row.description = description
    row.updated_by_id = actor_id

    if is_secret:
        row.value_json = None
        if not keep_old_secret:
            raw_str = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
            row.encrypted_value = encrypt_secret(raw_str)
    else:
        row.encrypted_value = None
        row.value_json = value

    await db.commit()
    await db.refresh(row)
    return row


def serialize_kv(row: ConfigKVSetting) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "scope_type": row.scope_type,
        "scope_id": row.scope_id,
        "key": row.key,
        "value": SECRET_MASK if row.is_secret else row.value_json,
        "is_secret": bool(row.is_secret),
        "description": row.description,
        "updated_by_id": str(row.updated_by_id) if row.updated_by_id else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


async def list_kvs(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    scope_type: str | None = None,
    key_prefix: str | None = None,
) -> list[dict[str, Any]]:
    stmt = select(ConfigKVSetting).where(
        or_(
            ConfigKVSetting.scope_type == "platform",
            ConfigKVSetting.tenant_id == tenant_id,
        )
    )
    if scope_type:
        stmt = stmt.where(ConfigKVSetting.scope_type == scope_type)
    if key_prefix:
        stmt = stmt.where(ConfigKVSetting.key.startswith(key_prefix))
    rows = (await db.execute(stmt.order_by(ConfigKVSetting.key, ConfigKVSetting.scope_type))).scalars().all()
    return [serialize_kv(r) for r in rows]


async def delete_kv(db: AsyncSession, *, tenant_id: uuid.UUID, kv_id: uuid.UUID, is_superuser: bool) -> bool:
    row = await db.get(ConfigKVSetting, kv_id)
    if row is None:
        return False
    if row.scope_type == "platform" and not is_superuser:
        raise PermissionError("仅超级管理员可删除平台级参数")
    if row.scope_type != "platform" and row.tenant_id != tenant_id:
        return False
    await db.delete(row)
    await db.commit()
    return True


# ==================== 基础数据字典 ====================


def serialize_dictionary(row: ConfigDictionary) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "dict_type": row.dict_type,
        "code": row.code,
        "label": row.label,
        "color": row.color,
        "sort_order": row.sort_order,
        "is_enabled": bool(row.is_enabled),
        "is_system": bool(row.is_system),
        "extra_json": row.extra_json or {},
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


async def list_dictionaries(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    dict_type: str | None = None,
    enabled_only: bool = False,
) -> list[dict[str, Any]]:
    stmt = select(ConfigDictionary).where(ConfigDictionary.tenant_id == tenant_id)
    if dict_type:
        stmt = stmt.where(ConfigDictionary.dict_type == dict_type)
    if enabled_only:
        stmt = stmt.where(ConfigDictionary.is_enabled == True)  # noqa: E712
    rows = (
        await db.execute(stmt.order_by(ConfigDictionary.dict_type, ConfigDictionary.sort_order, ConfigDictionary.code))
    ).scalars().all()
    return [serialize_dictionary(r) for r in rows]


async def create_dictionary(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    dict_type: str,
    code: str,
    label: str,
    color: str | None = None,
    sort_order: int = 0,
    is_enabled: bool = True,
    extra_json: dict[str, Any] | None = None,
) -> dict[str, Any]:
    dt = (dict_type or "").strip()
    cd = (code or "").strip()
    lb = (label or "").strip()
    if not dt or not cd or not lb:
        raise ValueError("字典分组 dict_type、编码 code、名称 label 均不能为空")
    dup = (
        await db.execute(
            select(ConfigDictionary).where(
                ConfigDictionary.tenant_id == tenant_id,
                ConfigDictionary.dict_type == dt,
                ConfigDictionary.code == cd,
            )
        )
    ).scalars().first()
    if dup is not None:
        raise ValueError(f"字典项 {dt}/{cd} 已存在")
    row = ConfigDictionary(
        tenant_id=tenant_id,
        dict_type=dt,
        code=cd,
        label=lb,
        color=color,
        sort_order=sort_order,
        is_enabled=is_enabled,
        extra_json=extra_json or {},
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return serialize_dictionary(row)


async def update_dictionary(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    dict_id: uuid.UUID,
    label: str | None = None,
    color: str | None = None,
    sort_order: int | None = None,
    is_enabled: bool | None = None,
    extra_json: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    row = (
        await db.execute(
            select(ConfigDictionary).where(
                ConfigDictionary.id == dict_id,
                ConfigDictionary.tenant_id == tenant_id,
            )
        )
    ).scalars().first()
    if row is None:
        return None
    if label is not None:
        row.label = label.strip() or row.label
    if color is not None:
        row.color = color
    if sort_order is not None:
        row.sort_order = sort_order
    if is_enabled is not None:
        row.is_enabled = is_enabled
    if extra_json is not None:
        row.extra_json = extra_json
    await db.commit()
    await db.refresh(row)
    return serialize_dictionary(row)


async def delete_dictionary(db: AsyncSession, *, tenant_id: uuid.UUID, dict_id: uuid.UUID) -> bool:
    row = (
        await db.execute(
            select(ConfigDictionary).where(
                ConfigDictionary.id == dict_id,
                ConfigDictionary.tenant_id == tenant_id,
            )
        )
    ).scalars().first()
    if row is None:
        return False
    if row.is_system:
        raise ValueError("内置系统字典项不允许删除，可设为停用")
    await db.delete(row)
    await db.commit()
    return True


__all__ = [
    "SECRET_MASK",
    "VALID_SCOPES",
    "resolve_kv",
    "get_effective_kv",
    "set_kv",
    "list_kvs",
    "delete_kv",
    "serialize_kv",
    "list_dictionaries",
    "create_dictionary",
    "update_dictionary",
    "delete_dictionary",
]
