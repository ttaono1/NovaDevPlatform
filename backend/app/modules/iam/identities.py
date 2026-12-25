"""
IAM 统一外部身份联邦查询与维护服务（L0-A）

严守依赖红线：
- 零导入 ai_platform 或任意 L1 业务域模块；
- 优先读取 `iam_user_identities`，并对存量 `ai_user_im_bindings` 通过轻量原生 SQL 兜底兼容，
  确保即使尚未重新同步或关闭 ai_platform，通知中心飞书 1v1 私聊依然能精准拿到 open_id。
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Any, Sequence

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.iam.models import IAMUserIdentity

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ExternalIdentityBrief:
    user_id: uuid.UUID
    provider: str
    external_id: str
    notify_enabled: bool = True
    display_name: str | None = None
    extra_meta: dict[str, Any] | None = None


async def get_users_external_ids_map(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    user_ids: Sequence[uuid.UUID],
    provider: str = "feishu",
) -> dict[uuid.UUID, ExternalIdentityBrief]:
    """批量解析用户的外部身份标识（如飞书 open_id），供通知中心 L0 原生通道使用"""
    uids = [u for u in set(user_ids) if u is not None]
    if not uids:
        return {}

    result: dict[uuid.UUID, ExternalIdentityBrief] = {}
    rows = (
        await db.execute(
            select(IAMUserIdentity).where(
                IAMUserIdentity.tenant_id == tenant_id,
                IAMUserIdentity.provider == provider,
                IAMUserIdentity.user_id.in_(uids),
            )
        )
    ).scalars().all()
    for r in rows:
        if r.external_id:
            result[r.user_id] = ExternalIdentityBrief(
                user_id=r.user_id,
                provider=r.provider,
                external_id=r.external_id,
                notify_enabled=bool(r.notify_enabled),
                display_name=r.display_name,
                extra_meta=dict(r.extra_meta or {}),
            )

    # 兜底兼容尚未回填的存量 ai_user_im_bindings（纯只读 SQL，零导入 ai_platform）
    missing_uids = [u for u in uids if u not in result]
    if missing_uids and provider in ("feishu", "dingtalk"):
        try:
            fallback_rows = (
                await db.execute(
                    text(
                        """
                        SELECT user_id, open_id, notify_enabled, display_name, preference_overrides
                        FROM ai_user_im_bindings
                        WHERE tenant_id = :tid AND channel = :prov AND user_id = ANY(:uids)
                        """
                    ),
                    {"tid": tenant_id, "prov": provider, "uids": missing_uids},
                )
            ).fetchall()
            for row in fallback_rows:
                uid_val, open_id, notify_on, disp, prefs = row
                if open_id:
                    result[uid_val] = ExternalIdentityBrief(
                        user_id=uid_val,
                        provider=provider,
                        external_id=str(open_id),
                        notify_enabled=bool(notify_on),
                        display_name=disp,
                        extra_meta=dict(prefs or {}),
                    )
        except Exception as exc:
            logger.debug("Fallback read ai_user_im_bindings skipped: %s", exc)

    return result


async def get_user_external_id(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    provider: str = "feishu",
) -> ExternalIdentityBrief | None:
    mapping = await get_users_external_ids_map(
        db,
        tenant_id=tenant_id,
        user_ids=[user_id],
        provider=provider,
    )
    return mapping.get(user_id)


async def list_user_identities(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID | None = None,
    provider: str | None = None,
) -> list[IAMUserIdentity]:
    stmt = select(IAMUserIdentity).where(IAMUserIdentity.tenant_id == tenant_id)
    if user_id is not None:
        stmt = stmt.where(IAMUserIdentity.user_id == user_id)
    if provider:
        stmt = stmt.where(IAMUserIdentity.provider == provider)
    stmt = stmt.order_by(IAMUserIdentity.created_at.desc())
    return list((await db.execute(stmt)).scalars().all())


async def upsert_user_identity(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    provider: str,
    external_id: str,
    union_id: str | None = None,
    external_user_id: str | None = None,
    display_name: str | None = None,
    bind_method: str = "manual",
    notify_enabled: bool = True,
    extra_meta: dict[str, Any] | None = None,
) -> IAMUserIdentity:
    prov = provider.strip().lower()
    ext_id = external_id.strip()
    if not prov or not ext_id:
        raise ValueError("provider 与 external_id 不能为空")

    existing = (
        await db.execute(
            select(IAMUserIdentity).where(
                IAMUserIdentity.tenant_id == tenant_id,
                IAMUserIdentity.provider == prov,
                IAMUserIdentity.user_id == user_id,
            )
        )
    ).scalars().first()
    if existing is not None:
        existing.external_id = ext_id
        if union_id is not None:
            existing.union_id = union_id
        if external_user_id is not None:
            existing.external_user_id = external_user_id
        if display_name is not None:
            existing.display_name = display_name
        existing.bind_method = bind_method
        existing.notify_enabled = notify_enabled
        if extra_meta is not None:
            existing.extra_meta = extra_meta
        await db.commit()
        await db.refresh(existing)
        return existing

    rec = IAMUserIdentity(
        tenant_id=tenant_id,
        user_id=user_id,
        provider=prov,
        external_id=ext_id,
        union_id=union_id,
        external_user_id=external_user_id,
        display_name=display_name,
        bind_method=bind_method,
        notify_enabled=notify_enabled,
        extra_meta=dict(extra_meta or {}),
    )
    db.add(rec)
    await db.commit()
    await db.refresh(rec)
    return rec


async def delete_user_identity(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    identity_id: uuid.UUID,
) -> bool:
    rec = (
        await db.execute(
            select(IAMUserIdentity).where(
                IAMUserIdentity.id == identity_id,
                IAMUserIdentity.tenant_id == tenant_id,
            )
        )
    ).scalars().first()
    if rec is None:
        return False
    await db.delete(rec)
    await db.commit()
    return True


__all__ = [
    "ExternalIdentityBrief",
    "get_users_external_ids_map",
    "get_user_external_id",
    "list_user_identities",
    "upsert_user_identity",
    "delete_user_identity",
]
