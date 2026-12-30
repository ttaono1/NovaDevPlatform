"""
LLM 网关管理后台、个人密钥管理、配额管控与多维用量分析 API
挂载前缀：`/api/v1/ai-platform/gateway`

安全红线：
1. Provider `api_key` 使用 AES-256-GCM + AAD 静态加密，任何列表/详情接口仅返回 `****last4` 掩码；
   编辑时提交空字符串代表不修改密钥，提交 `****` 掩码直接返回 400 拦截。
2. 个人网关密钥 `tpgw_...` 仅在 `POST /my/keys` 创建成功响应中 `once=true` 回显一次明文，库中仅存 SHA-256。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.core.config import settings
from app.core.crypto import (
    build_aad,
    encrypt_secret,
    generate_opaque_token,
    is_masked_placeholder,
    mask_secret,
)
from app.core.database import get_async_session
from app.models.config import AIModelConfig
from app.models.user import User
from app.modules.ai_platform.gateway.circuit import circuit_manager
from app.modules.ai_platform.gateway.quota import SHANGHAI_TZ, get_user_bucket_quota_snapshot
from app.modules.ai_platform.models.gateway import (
    AIGatewayKey,
    AIGatewayModelRoute,
    AIGatewayProvider,
    AIGatewayQuotaAdjustment,
    AIGatewaySourceRule,
    AIGatewayTenantQuotaDefault,
    AIModelPricing,
    AIUsageRecord,
    AIUserProfile,
)

router = APIRouter(prefix="/gateway", tags=["AI Gateway Admin & Usage"])


def _require_gateway_admin(user: User) -> None:
    if user.is_superuser:
        return
    perms: set[str] = set()
    for g in getattr(user, "groups", []) or []:
        for p in getattr(g, "permissions", []) or []:
            if getattr(p, "code", None):
                perms.add(p.code)
    for p in getattr(user, "direct_permissions", []) or []:
        if getattr(p, "code", None):
            perms.add(p.code)
    if not (perms & {"ai.gateway.manage", "ai.admin", "settings:manage"}):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="需要网关管理员权限")


# ===================== Pydantic Schemas =====================


class ProviderCreateReq(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    provider_type: str = Field(..., pattern="^(anthropic|openai_compat|gemini|ccr_proxy|mock)$")
    base_url: str | None = None
    api_key: str = ""
    extra_keys: list[str] = Field(default_factory=list)
    default_model: str | None = None
    weight: int = Field(default=100, ge=1, le=10000)
    priority: int = Field(default=100, ge=0, le=10000)
    max_concurrency: int = Field(default=50, ge=1, le=2000)
    timeout_seconds: int = Field(default=180, ge=5, le=900)
    enabled: bool = True
    extra_config: dict[str, Any] = Field(default_factory=dict)


class ProviderUpdateReq(BaseModel):
    name: str | None = None
    provider_type: str | None = Field(default=None, pattern="^(anthropic|openai_compat|gemini|ccr_proxy|mock)$")
    base_url: str | None = None
    api_key: str | None = None  # 空字符串或 None 表示不修改密钥
    extra_keys: list[str] | None = None
    default_model: str | None = None
    weight: int | None = Field(default=None, ge=1, le=10000)
    priority: int | None = Field(default=None, ge=0, le=10000)
    max_concurrency: int | None = Field(default=None, ge=1, le=2000)
    timeout_seconds: int | None = Field(default=None, ge=5, le=900)
    enabled: bool | None = None
    extra_config: dict[str, Any] | None = None


class RouteUpsertReq(BaseModel):
    alias: str = Field(..., min_length=1, max_length=120)
    description: str | None = None
    bucket: str = Field(default="claude", pattern="^(claude|thirdparty|embedding)$")
    targets: list[dict[str, Any]] = Field(default_factory=list)
    fallback_targets: list[dict[str, Any]] = Field(default_factory=list)
    is_default_chat: bool = False
    is_default_fast: bool = False
    is_default_embedding: bool = False
    enabled: bool = True


class SourceRuleUpsertReq(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    priority: int = 100
    source_pattern: str = "*"
    target_user_id: uuid.UUID | None = None
    target_group_code: str | None = None
    requested_model_pattern: str = "*"
    override_route_alias: str
    enabled: bool = True


class PricingUpsertReq(BaseModel):
    model_pattern: str = Field(..., min_length=1, max_length=120)
    bucket: str = Field(default="claude", pattern="^(claude|thirdparty|embedding)$")
    input_price_per_1m: float = 3.0
    cache_write_price_per_1m: float = 3.75
    cache_read_price_per_1m: float = 0.30
    output_price_per_1m: float = 15.0
    thinking_price_per_1m: float = 15.0
    weight_multiplier: float = 1.0


class TenantQuotaDefaultReq(BaseModel):
    bucket: str = Field(..., pattern="^(claude|thirdparty|embedding)$")
    daily_cost_limit_usd: float = Field(default=20.0, ge=0.0)
    weekly_cost_limit_usd: float = Field(default=80.0, ge=0.0)
    monthly_cost_limit_usd: float = Field(default=250.0, ge=0.0)
    daily_token_limit: int = Field(default=0, ge=0)
    monthly_token_limit: int = Field(default=0, ge=0)


class QuotaAdjustmentReq(BaseModel):
    user_id: uuid.UUID
    bucket: str = Field(default="claude", pattern="^(claude|thirdparty|embedding)$")
    period: str = Field(default="daily", pattern="^(daily|weekly|monthly)$")
    delta_cost_usd: float = Field(..., gt=0.0)
    hours_valid: int = Field(default=24, ge=1, le=720)
    reason: str = Field(..., min_length=2, max_length=300)


class UserProfileUpdateReq(BaseModel):
    ai_enabled: bool | None = None
    claude_enabled: bool | None = None
    terminal_enabled: bool | None = None
    batch_enabled: bool | None = None
    default_model_alias: str | None = None
    permission_mode_max: str | None = Field(default=None, pattern="^(manual|accept_edits|auto)$")
    quota_overrides: dict[str, Any] | None = None


class PersonalKeyCreateReq(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    source_tag: str = Field(default="claude_terminal", max_length=32)
    scopes: list[str] = Field(default_factory=lambda: ["gateway", "embeddings"])
    expires_days: int | None = Field(default=90, ge=1, le=3650)


def _serialize_provider(p: AIGatewayProvider) -> dict[str, Any]:
    extra = p.extra_config if isinstance(p.extra_config, dict) else {}
    cm_label = circuit_manager.get_status_label(p.id)
    db_health = getattr(p, "health_status", None) or "unknown"
    if cm_label != "healthy":
        eff_health = cm_label
    elif db_health in ("healthy", "unhealthy", "degraded"):
        eff_health = db_health
    else:
        eff_health = "unknown"
    return {
        "id": str(p.id),
        "name": p.name,
        "provider_type": p.provider_type,
        "base_url": p.base_url,
        "api_key_masked": p.api_key_masked or "****",
        "extra_keys_count": len(p.extra_keys_enc or []),
        "default_model": p.default_model,
        "weight": p.weight,
        "priority": p.priority,
        "max_concurrency": p.max_concurrency,
        "timeout_seconds": p.timeout_seconds,
        "enabled": p.enabled,
        "is_legacy_imported": bool(getattr(p, "legacy_model_config_id", None)),
        "health_status": db_health,
        "runtime_health": eff_health,
        "last_probe_at": extra.get("last_probe_at"),
        "last_probe_latency_ms": extra.get("last_probe_latency_ms"),
        "last_probe_status_code": extra.get("last_probe_status_code"),
        "last_probe_error": extra.get("last_probe_error"),
        "extra_config": extra,
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "updated_at": p.updated_at.isoformat() if p.updated_at else None,
    }


# ===================== 个人自助接口（Key / 配额 / 个人用量） =====================


@router.get("/my/info")
async def get_my_gateway_connection_info(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """返回个人接入统一网关所需连接地址、配额状态与环境变量示例"""
    base = settings.public_base_url.rstrip("/")
    buckets = []
    for bkt in ("claude", "thirdparty", "embedding"):
        buckets.append(await get_user_bucket_quota_snapshot(db, current_user.tenant_id, current_user.id, bkt))

    prof = (
        await db.execute(
            select(AIUserProfile).where(
                AIUserProfile.tenant_id == current_user.tenant_id,
                AIUserProfile.user_id == current_user.id,
            )
        )
    ).scalars().first()

    return {
        "username": current_user.username,
        "full_name": current_user.full_name or current_user.username,
        "user_id": str(current_user.id),
        "anthropic_base_url": f"{base}/gw",
        "openai_base_url": f"{base}/gw/v1",
        "mcp_endpoint": f"{base}/api/v1/mcp",
        "profile": {
            "ai_enabled": prof.ai_enabled if prof else True,
            "claude_enabled": prof.claude_enabled if prof else True,
            "terminal_enabled": prof.terminal_enabled if prof else True,
            "batch_enabled": prof.batch_enabled if prof else True,
            "default_model_alias": prof.default_model_alias if prof else None,
            "permission_mode_max": prof.permission_mode_max if prof else "auto",
        },
        "quotas": buckets,
    }


@router.get("/my/keys")
async def list_my_gateway_keys(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """列出当前用户的个人网关密钥（永不返回明文）"""
    stmt = (
        select(AIGatewayKey)
        .where(
            AIGatewayKey.tenant_id == current_user.tenant_id,
            AIGatewayKey.user_id == current_user.id,
        )
        .order_by(desc(AIGatewayKey.created_at))
    )
    rows = (await db.execute(stmt)).scalars().all()
    return [
        {
            "id": str(k.id),
            "name": k.name,
            "key_prefix": k.key_prefix,
            "key_masked": f"{k.key_prefix}_****",
            "source_tag": k.source_tag,
            "scopes": k.scopes,
            "is_active": k.is_active,
            "expires_at": k.expires_at.isoformat() if k.expires_at else None,
            "last_used_at": k.last_used_at.isoformat() if k.last_used_at else None,
            "created_at": k.created_at.isoformat() if k.created_at else None,
        }
        for k in rows
    ]


@router.post("/my/keys", status_code=status.HTTP_201_CREATED)
async def create_my_gateway_key(
    req: PersonalKeyCreateReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """创建个人网关密钥，明文仅在此处 `once=true` 返回一次"""
    raw_key, prefix, digest = generate_opaque_token("tpgw")
    expires_at = (
        datetime.now(timezone.utc) + timedelta(days=req.expires_days)
        if req.expires_days
        else None
    )
    rec = AIGatewayKey(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        name=req.name.strip(),
        key_prefix=prefix,
        key_hash=digest,
        source_tag=req.source_tag,
        scopes=req.scopes,
        is_active=True,
        expires_at=expires_at,
    )
    db.add(rec)
    from app.modules.ai_platform.governance.api import write_ai_audit_log

    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="apikey.created",
        target_type="gateway_key",
        target_id=str(rec.id),
        summary=f"创建个人网关 API Key「{rec.name}」（{prefix}****，来源={req.source_tag}）",
    )
    await db.commit()
    await db.refresh(rec)
    return {
        "id": str(rec.id),
        "name": rec.name,
        "key_prefix": rec.key_prefix,
        "api_key": raw_key,
        "once": True,
        "expires_at": rec.expires_at.isoformat() if rec.expires_at else None,
    }


@router.patch("/my/keys/{key_id}")
async def toggle_my_gateway_key(
    key_id: uuid.UUID,
    is_active: bool,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    rec = (
        await db.execute(
            select(AIGatewayKey).where(
                AIGatewayKey.id == key_id,
                AIGatewayKey.user_id == current_user.id,
            )
        )
    ).scalars().first()
    if not rec:
        raise HTTPException(status_code=404, detail="密钥不存在")
    rec.is_active = is_active
    from app.modules.ai_platform.governance.api import write_ai_audit_log

    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="apikey.toggled",
        target_type="gateway_key",
        target_id=str(rec.id),
        summary=f"{'启用' if is_active else '停用'}个人网关 API Key「{rec.name}」",
    )
    await db.commit()
    return {"id": str(rec.id), "is_active": rec.is_active}


@router.delete("/my/keys/{key_id}")
async def delete_my_gateway_key(
    key_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    rec = (
        await db.execute(
            select(AIGatewayKey).where(
                AIGatewayKey.id == key_id,
                AIGatewayKey.user_id == current_user.id,
            )
        )
    ).scalars().first()
    if not rec:
        raise HTTPException(status_code=404, detail="密钥不存在")
    key_name = rec.name
    await db.delete(rec)
    from app.modules.ai_platform.governance.api import write_ai_audit_log

    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="apikey.deleted",
        target_type="gateway_key",
        target_id=str(key_id),
        summary=f"吊销个人网关 API Key「{key_name}」",
    )
    await db.commit()
    return {"deleted": True}


@router.get("/my/usage")
async def get_my_usage_analytics(
    days: int = Query(default=14, ge=1, le=90),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """个人 Token 与费用多维统计（按天趋势、按模型分布、按来源分布、缓存命中率）"""
    return await _query_usage_analytics(
        db=db,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        days=days,
    )


# ===================== 管理员接口（Providers / Routes / Rules / Pricing / Quotas / All Usage） =====================


@router.get("/providers")
async def list_providers(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    _require_gateway_admin(current_user)
    stmt = (
        select(AIGatewayProvider)
        .where(AIGatewayProvider.tenant_id == current_user.tenant_id)
        .order_by(desc(AIGatewayProvider.priority), AIGatewayProvider.name)
    )
    return [_serialize_provider(p) for p in (await db.execute(stmt)).scalars().all()]


@router.post("/providers", status_code=status.HTTP_201_CREATED)
async def create_provider(
    req: ProviderCreateReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    _require_gateway_admin(current_user)
    if is_masked_placeholder(req.api_key):
        raise HTTPException(status_code=400, detail="禁止将 **** 掩码占位符作为 API Key 提交")

    prov_id = uuid.uuid4()
    aad_main = build_aad(current_user.tenant_id, "ai_gateway_providers", prov_id, "api_key")
    enc_main = encrypt_secret(req.api_key.strip(), aad=aad_main) if req.api_key.strip() else ""
    enc_extras = [
        encrypt_secret(
            k.strip(),
            aad=build_aad(current_user.tenant_id, "ai_gateway_providers", prov_id, f"extra_key_{i}"),
        )
        for i, k in enumerate(req.extra_keys)
        if k.strip() and not is_masked_placeholder(k)
    ]

    prov = AIGatewayProvider(
        id=prov_id,
        tenant_id=current_user.tenant_id,
        name=req.name.strip(),
        provider_type=req.provider_type,
        base_url=(req.base_url or "").strip() or None,
        api_key_enc=enc_main,
        api_key_masked=mask_secret(req.api_key) if req.api_key.strip() else "****",
        extra_keys_enc=enc_extras,
        default_model=(req.default_model or "").strip() or None,
        weight=req.weight,
        priority=req.priority,
        max_concurrency=req.max_concurrency,
        timeout_seconds=req.timeout_seconds,
        enabled=req.enabled,
        extra_config=req.extra_config,
    )
    db.add(prov)
    from app.modules.ai_platform.governance.api import write_ai_audit_log

    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="gateway.provider_created",
        target_type="gateway_provider",
        target_id=str(prov.id),
        summary=f"新增上游模型池「{prov.name}」（{prov.provider_type}，{prov.base_url}）",
    )
    await db.commit()
    await db.refresh(prov)
    return _serialize_provider(prov)


@router.put("/providers/{provider_id}")
async def update_provider(
    provider_id: uuid.UUID,
    req: ProviderUpdateReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    _require_gateway_admin(current_user)
    prov = (
        await db.execute(
            select(AIGatewayProvider).where(
                AIGatewayProvider.id == provider_id,
                AIGatewayProvider.tenant_id == current_user.tenant_id,
            )
        )
    ).scalars().first()
    if not prov:
        raise HTTPException(status_code=404, detail="Provider 不存在")

    if req.api_key is not None and req.api_key != "":
        if is_masked_placeholder(req.api_key):
            raise HTTPException(status_code=400, detail="禁止提交脱敏掩码 ****；若不修改密钥请留空")
        aad = build_aad(prov.tenant_id, "ai_gateway_providers", prov.id, "api_key")
        prov.api_key_enc = encrypt_secret(req.api_key.strip(), aad=aad)
        prov.api_key_masked = mask_secret(req.api_key)

    if req.extra_keys is not None:
        if any(is_masked_placeholder(k) for k in req.extra_keys):
            raise HTTPException(status_code=400, detail="备用密钥列表中包含掩码占位符 ****")
        prov.extra_keys_enc = [
            encrypt_secret(
                k.strip(),
                aad=build_aad(prov.tenant_id, "ai_gateway_providers", prov.id, f"extra_key_{i}"),
            )
            for i, k in enumerate(req.extra_keys)
            if k.strip()
        ]

    for attr in (
        "name",
        "provider_type",
        "base_url",
        "default_model",
        "weight",
        "priority",
        "max_concurrency",
        "timeout_seconds",
        "enabled",
        "extra_config",
    ):
        val = getattr(req, attr)
        if val is not None:
            setattr(prov, attr, val)

    circuit_manager.reset(prov.id)
    from app.modules.ai_platform.governance.api import write_ai_audit_log

    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="gateway.provider_updated",
        target_type="gateway_provider",
        target_id=str(prov.id),
        summary=f"更新上游模型池「{prov.name}」（enabled={prov.enabled}）",
    )
    await db.commit()
    await db.refresh(prov)
    if req.default_model is not None:
        from app.modules.ai_platform.host.api import sync_tenant_default_model_to_hosts

        await sync_tenant_default_model_to_hosts(db, current_user.tenant_id)
    return _serialize_provider(prov)


@router.delete("/providers/{provider_id}")
async def delete_provider(
    provider_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    _require_gateway_admin(current_user)
    prov = (
        await db.execute(
            select(AIGatewayProvider).where(
                AIGatewayProvider.id == provider_id,
                AIGatewayProvider.tenant_id == current_user.tenant_id,
            )
        )
    ).scalars().first()
    if not prov:
        raise HTTPException(status_code=404, detail="Provider 不存在")
    prov_name = prov.name
    circuit_manager.reset(prov.id)
    await db.delete(prov)
    from app.modules.ai_platform.governance.api import write_ai_audit_log

    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="gateway.provider_deleted",
        target_type="gateway_provider",
        target_id=str(provider_id),
        summary=f"删除上游模型池「{prov_name}」",
    )
    await db.commit()
    return {"deleted": True}


@router.post("/providers/{provider_id}/probe")
async def probe_provider_connectivity(
    provider_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """真实零推理 Token 连通与鉴权探测：校验上游 HTTP 连通性、API Key 合法性、延迟并持久化真实健康状态"""
    _require_gateway_admin(current_user)
    prov = (
        await db.execute(
            select(AIGatewayProvider).where(
                AIGatewayProvider.id == provider_id,
                AIGatewayProvider.tenant_id == current_user.tenant_id,
            )
        )
    ).scalars().first()
    if not prov:
        raise HTTPException(status_code=404, detail="Provider 不存在")

    now_iso = datetime.now(timezone.utc).isoformat()
    extra = dict(prov.extra_config or {})

    if prov.provider_type == "mock":
        circuit_manager.record_success(prov.id)
        prov.health_status = "healthy"
        extra.update({"last_probe_at": now_iso, "last_probe_latency_ms": 1, "last_probe_status_code": 200, "last_probe_error": None})
        prov.extra_config = extra
        await db.commit()
        return {"ok": True, "latency_ms": 1, "status_code": 200, "detail": "Mock Provider 在线"}

    api_key = circuit_manager.pick_decrypted_api_key(prov)
    import time as _time

    t0 = _time.perf_counter()
    probe_url = ""
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(12.0), follow_redirects=True) as client:
            if prov.provider_type == "gemini":
                base = (prov.base_url or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
                if base.endswith("/openai"):
                    probe_url = f"{base}/models"
                    resp = await client.get(probe_url, headers={"Authorization": f"Bearer {api_key}"})
                else:
                    if not base.endswith("/v1beta") and not base.endswith("/v1"):
                        base = f"{base}/v1beta"
                    probe_url = f"{base}/models"
                    resp = await client.get(probe_url, params={"key": api_key, "pageSize": 5})
            elif prov.provider_type in ("anthropic", "ccr_proxy"):
                base = (prov.base_url or "https://api.anthropic.com").rstrip("/")
                if base.endswith("/v1"):
                    base = base[:-3]
                headers = {
                    "anthropic-version": "2023-06-01",
                    "Authorization": f"Bearer {api_key}",
                    "x-api-key": api_key,
                }
                probe_url = f"{base}/v1/models"
                resp = await client.get(probe_url, headers=headers)
            else:
                base = (prov.base_url or "https://api.openai.com/v1").rstrip("/")
                if not base.endswith("/v1") and not base.endswith("/openai"):
                    base = f"{base}/v1"
                probe_url = f"{base}/models"
                resp = await client.get(probe_url, headers={"Authorization": f"Bearer {api_key}"})

        ms = int((_time.perf_counter() - t0) * 1000)
        if 200 <= resp.status_code < 300:
            circuit_manager.record_success(prov.id)
            prov.health_status = "healthy"
            extra.update(
                {
                    "last_probe_at": now_iso,
                    "last_probe_latency_ms": ms,
                    "last_probe_status_code": resp.status_code,
                    "last_probe_error": None,
                }
            )
            prov.extra_config = extra
            await db.commit()
            return {
                "ok": True,
                "latency_ms": ms,
                "status_code": resp.status_code,
                "probe_url": probe_url,
                "detail": f"连通正常（HTTP {resp.status_code}，{ms}ms）",
            }

        err_snippet = (resp.text or "").strip().replace("\n", " ")[:240]
        if resp.status_code in (401, 403):
            reason = f"鉴权失败（HTTP {resp.status_code}）：API Key 无效或无权限 — {err_snippet}"
        elif resp.status_code == 404:
            reason = f"接口路径不存在（HTTP 404，检查 Base URL：{probe_url}）"
        else:
            reason = f"上游返回异常 HTTP {resp.status_code}：{err_snippet}"

        circuit_manager.record_failure(prov.id, status_code=resp.status_code)
        prov.health_status = "unhealthy"
        extra.update(
            {
                "last_probe_at": now_iso,
                "last_probe_latency_ms": ms,
                "last_probe_status_code": resp.status_code,
                "last_probe_error": reason[:300],
            }
        )
        prov.extra_config = extra
        await db.commit()
        return {
            "ok": False,
            "latency_ms": ms,
            "status_code": resp.status_code,
            "probe_url": probe_url,
            "detail": reason,
        }
    except Exception as exc:
        ms = int((_time.perf_counter() - t0) * 1000)
        reason = f"网络连接失败（{ms}ms）：{type(exc).__name__}: {exc}"
        circuit_manager.record_failure(prov.id, status_code=None)
        prov.health_status = "unhealthy"
        extra.update(
            {
                "last_probe_at": now_iso,
                "last_probe_latency_ms": ms,
                "last_probe_status_code": 0,
                "last_probe_error": reason[:300],
            }
        )
        prov.extra_config = extra
        await db.commit()
        return {"ok": False, "latency_ms": ms, "status_code": 0, "probe_url": probe_url, "detail": reason}


@router.post("/providers/import-legacy")
async def import_legacy_ai_model_configs(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """幂等将旧 `ai_model_configs` 表配置加密迁入网关 Provider 与默认路由"""
    _require_gateway_admin(current_user)
    legacy_rows = (
        await db.execute(select(AIModelConfig).where(AIModelConfig.tenant_id == current_user.tenant_id))
    ).scalars().all()

    imported = 0
    for row in legacy_rows:
        exists = (
            await db.execute(
                select(AIGatewayProvider).where(
                    AIGatewayProvider.tenant_id == current_user.tenant_id,
                    AIGatewayProvider.legacy_model_config_id == row.id,
                )
            )
        ).scalars().first()
        if exists:
            continue

        p_low = (row.provider or "openai").lower()
        if p_low in ("ccr-proxy", "ccr_proxy"):
            ptype = "ccr_proxy"
        elif p_low == "anthropic":
            ptype = "anthropic"
        elif p_low == "gemini":
            ptype = "gemini"
        elif p_low == "mock":
            ptype = "mock"
        else:
            ptype = "openai_compat"

        pid = uuid.uuid4()
        aad = build_aad(current_user.tenant_id, "ai_gateway_providers", pid, "api_key")
        enc_key = encrypt_secret(row.api_key or "", aad=aad) if row.api_key else ""
        prov = AIGatewayProvider(
            id=pid,
            tenant_id=current_user.tenant_id,
            name=f"{row.name}",
            provider_type=ptype,
            base_url=row.base_url,
            api_key_enc=enc_key,
            api_key_masked=mask_secret(row.api_key),
            default_model=row.model,
            priority=200 if row.is_default_global else 100,
            enabled=True,
            legacy_model_config_id=row.id,
        )
        db.add(prov)
        imported += 1

    await db.commit()
    return {"imported": imported}


# ===================== Model Routes / Source Rules / Pricing =====================


@router.get("/routes")
async def list_model_routes(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    _require_gateway_admin(current_user)
    rows = (
        await db.execute(
            select(AIGatewayModelRoute)
            .where(AIGatewayModelRoute.tenant_id == current_user.tenant_id)
            .order_by(AIGatewayModelRoute.alias)
        )
    ).scalars().all()
    return [r.to_dict() for r in rows]


@router.post("/routes")
async def upsert_model_route(
    req: RouteUpsertReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    _require_gateway_admin(current_user)
    row = (
        await db.execute(
            select(AIGatewayModelRoute).where(
                AIGatewayModelRoute.tenant_id == current_user.tenant_id,
                AIGatewayModelRoute.alias == req.alias.strip(),
            )
        )
    ).scalars().first()
    if row is None:
        row = AIGatewayModelRoute(tenant_id=current_user.tenant_id, alias=req.alias.strip())
        db.add(row)

    row.description = req.description
    row.bucket = req.bucket
    row.targets = req.targets
    row.fallback_targets = req.fallback_targets
    row.is_default_chat = req.is_default_chat
    row.is_default_fast = req.is_default_fast
    row.is_default_embedding = req.is_default_embedding
    row.enabled = req.enabled
    await db.commit()
    await db.refresh(row)
    from app.modules.ai_platform.host.api import sync_tenant_default_model_to_hosts

    await sync_tenant_default_model_to_hosts(db, current_user.tenant_id)
    return row.to_dict()


@router.delete("/routes/{route_id}")
async def delete_model_route(
    route_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    _require_gateway_admin(current_user)
    row = (
        await db.execute(
            select(AIGatewayModelRoute).where(
                AIGatewayModelRoute.id == route_id,
                AIGatewayModelRoute.tenant_id == current_user.tenant_id,
            )
        )
    ).scalars().first()
    if not row:
        raise HTTPException(status_code=404, detail="路由不存在")
    await db.delete(row)
    await db.commit()
    from app.modules.ai_platform.host.api import sync_tenant_default_model_to_hosts

    await sync_tenant_default_model_to_hosts(db, current_user.tenant_id)
    return {"deleted": True}


@router.get("/source-rules")
async def list_source_rules(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    _require_gateway_admin(current_user)
    rows = (
        await db.execute(
            select(AIGatewaySourceRule)
            .where(AIGatewaySourceRule.tenant_id == current_user.tenant_id)
            .order_by(desc(AIGatewaySourceRule.priority))
        )
    ).scalars().all()
    return [r.to_dict() for r in rows]


@router.post("/source-rules", status_code=status.HTTP_201_CREATED)
async def create_source_rule(
    req: SourceRuleUpsertReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    _require_gateway_admin(current_user)
    row = AIGatewaySourceRule(
        tenant_id=current_user.tenant_id,
        name=req.name,
        priority=req.priority,
        source_pattern=req.source_pattern,
        target_user_id=req.target_user_id,
        target_group_code=req.target_group_code,
        requested_model_pattern=req.requested_model_pattern,
        override_route_alias=req.override_route_alias,
        enabled=req.enabled,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row.to_dict()


@router.delete("/source-rules/{rule_id}")
async def delete_source_rule(
    rule_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    _require_gateway_admin(current_user)
    row = (
        await db.execute(
            select(AIGatewaySourceRule).where(
                AIGatewaySourceRule.id == rule_id,
                AIGatewaySourceRule.tenant_id == current_user.tenant_id,
            )
        )
    ).scalars().first()
    if not row:
        raise HTTPException(status_code=404, detail="来源规则不存在")
    await db.delete(row)
    await db.commit()
    return {"deleted": True}


@router.get("/pricing")
async def list_model_pricing(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    _require_gateway_admin(current_user)
    rows = (
        await db.execute(
            select(AIModelPricing)
            .where(AIModelPricing.tenant_id == current_user.tenant_id)
            .order_by(AIModelPricing.model_pattern)
        )
    ).scalars().all()
    return [r.to_dict() for r in rows]


@router.post("/pricing")
async def upsert_model_pricing(
    req: PricingUpsertReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    _require_gateway_admin(current_user)
    row = (
        await db.execute(
            select(AIModelPricing).where(
                AIModelPricing.tenant_id == current_user.tenant_id,
                AIModelPricing.model_pattern == req.model_pattern.strip(),
            )
        )
    ).scalars().first()
    if row is None:
        row = AIModelPricing(tenant_id=current_user.tenant_id, model_pattern=req.model_pattern.strip())
        db.add(row)
    row.bucket = req.bucket
    row.input_price_per_1m = req.input_price_per_1m
    row.cache_write_price_per_1m = req.cache_write_price_per_1m
    row.cache_read_price_per_1m = req.cache_read_price_per_1m
    row.output_price_per_1m = req.output_price_per_1m
    row.thinking_price_per_1m = req.thinking_price_per_1m
    row.weight_multiplier = req.weight_multiplier
    await db.commit()
    await db.refresh(row)
    return row.to_dict()


# ===================== 配额默认值、个人档案与临时加额 =====================


@router.get("/users/simple")
async def list_tenant_users_simple(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """管理员下拉选择人员列表（用于单人临时加额、策略配置，替代手工输入 UUID）"""
    _require_gateway_admin(current_user)
    rows = (
        await db.execute(
            select(User.id, User.username, User.full_name)
            .where(User.tenant_id == current_user.tenant_id, User.is_active.is_(True))
            .order_by(User.username.asc())
            .limit(500)
        )
    ).all()
    return [
        {"id": str(uid), "username": uname, "full_name": fname or uname}
        for uid, uname, fname in rows
    ]


@router.get("/quotas/defaults")
async def list_quota_defaults(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    _require_gateway_admin(current_user)
    rows = (
        await db.execute(
            select(AIGatewayTenantQuotaDefault).where(
                AIGatewayTenantQuotaDefault.tenant_id == current_user.tenant_id
            )
        )
    ).scalars().all()
    return [r.to_dict() for r in rows]


@router.post("/quotas/defaults")
async def upsert_quota_default(
    req: TenantQuotaDefaultReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    _require_gateway_admin(current_user)
    row = (
        await db.execute(
            select(AIGatewayTenantQuotaDefault).where(
                AIGatewayTenantQuotaDefault.tenant_id == current_user.tenant_id,
                AIGatewayTenantQuotaDefault.bucket == req.bucket,
            )
        )
    ).scalars().first()
    if row is None:
        row = AIGatewayTenantQuotaDefault(tenant_id=current_user.tenant_id, bucket=req.bucket)
        db.add(row)
    row.daily_cost_limit_usd = req.daily_cost_limit_usd
    row.weekly_cost_limit_usd = req.weekly_cost_limit_usd
    row.monthly_cost_limit_usd = req.monthly_cost_limit_usd
    row.daily_token_limit = req.daily_token_limit
    row.monthly_token_limit = req.monthly_token_limit
    from app.modules.ai_platform.governance.api import write_ai_audit_log

    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="gateway.quota_default_updated",
        target_type="quota_bucket",
        target_id=req.bucket,
        summary=f"更新全员默认额度（桶={req.bucket}，日=${req.daily_cost_limit_usd}/周=${req.weekly_cost_limit_usd}/月=${req.monthly_cost_limit_usd}）",
    )
    await db.commit()
    await db.refresh(row)
    return row.to_dict()


@router.post("/quotas/adjustments", status_code=status.HTTP_201_CREATED)
async def create_temporary_quota_adjustment(
    req: QuotaAdjustmentReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """管理员临时给指定账号提额（全量审计落库）"""
    _require_gateway_admin(current_user)
    adj = AIGatewayQuotaAdjustment(
        tenant_id=current_user.tenant_id,
        user_id=req.user_id,
        operator_id=current_user.id,
        bucket=req.bucket,
        period=req.period,
        delta_cost_usd=req.delta_cost_usd,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=req.hours_valid),
        reason=req.reason.strip(),
    )
    db.add(adj)
    from app.modules.ai_platform.governance.api import write_ai_audit_log

    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="gateway.quota_adjusted",
        target_type="user",
        target_id=str(req.user_id),
        summary=f"给用户临时加额 +${req.delta_cost_usd}（桶={req.bucket}/{req.period}，原因={req.reason.strip()}）",
    )
    await db.commit()
    await db.refresh(adj)
    return adj.to_dict()


@router.put("/users/{target_user_id}/profile")
async def update_user_ai_profile(
    target_user_id: uuid.UUID,
    req: UserProfileUpdateReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    _require_gateway_admin(current_user)
    prof = (
        await db.execute(
            select(AIUserProfile).where(
                AIUserProfile.tenant_id == current_user.tenant_id,
                AIUserProfile.user_id == target_user_id,
            )
        )
    ).scalars().first()
    if prof is None:
        prof = AIUserProfile(tenant_id=current_user.tenant_id, user_id=target_user_id)
        db.add(prof)

    for attr in (
        "ai_enabled",
        "claude_enabled",
        "terminal_enabled",
        "batch_enabled",
        "default_model_alias",
        "permission_mode_max",
        "quota_overrides",
    ):
        val = getattr(req, attr)
        if val is not None:
            setattr(prof, attr, val)

    await db.commit()
    await db.refresh(prof)
    return prof.to_dict()


@router.get("/admin/usage")
async def get_admin_usage_analytics(
    days: int = Query(default=14, ge=1, le=90),
    user_id: uuid.UUID | None = Query(default=None),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """管理员全局或指定用户用量统计面板"""
    _require_gateway_admin(current_user)
    return await _query_usage_analytics(
        db=db,
        tenant_id=current_user.tenant_id,
        user_id=user_id,
        days=days,
        include_by_user=True,
    )


async def _query_usage_analytics(
    *,
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID | None,
    days: int,
    include_by_user: bool = False,
) -> dict[str, Any]:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    filters = [AIUsageRecord.tenant_id == tenant_id, AIUsageRecord.created_at >= since]
    if user_id is not None:
        filters.append(AIUsageRecord.user_id == user_id)

    sum_stmt = select(
        func.count(AIUsageRecord.id),
        func.coalesce(func.sum(AIUsageRecord.input_tokens), 0),
        func.coalesce(func.sum(AIUsageRecord.cache_write_tokens), 0),
        func.coalesce(func.sum(AIUsageRecord.cache_read_tokens), 0),
        func.coalesce(func.sum(AIUsageRecord.output_tokens), 0),
        func.coalesce(func.sum(AIUsageRecord.total_tokens), 0),
        func.coalesce(func.sum(AIUsageRecord.cost_usd), 0.0),
    ).where(*filters)
    cnt, in_tok, cw_tok, cr_tok, out_tok, tot_tok, tot_cost = (await db.execute(sum_stmt)).one()
    prompt_sum = int(in_tok) + int(cw_tok) + int(cr_tok)
    cache_hit_ratio = round(int(cr_tok) / prompt_sum, 4) if prompt_sum > 0 else 0.0

    # 按模型 + Provider 分组分布（只返回有用量的模型）
    model_stmt = (
        select(
            AIUsageRecord.resolved_model,
            AIUsageRecord.bucket,
            AIUsageRecord.resolved_provider_name,
            func.count(AIUsageRecord.id),
            func.coalesce(func.sum(AIUsageRecord.input_tokens), 0),
            func.coalesce(func.sum(AIUsageRecord.output_tokens), 0),
            func.coalesce(func.sum(AIUsageRecord.total_tokens), 0),
            func.coalesce(func.sum(AIUsageRecord.cache_read_tokens), 0),
            func.coalesce(func.sum(AIUsageRecord.cache_write_tokens), 0),
            func.coalesce(func.sum(AIUsageRecord.cost_usd), 0.0),
        )
        .where(*filters)
        .group_by(AIUsageRecord.resolved_model, AIUsageRecord.bucket, AIUsageRecord.resolved_provider_name)
        .order_by(desc(func.sum(AIUsageRecord.total_tokens)))
    )
    by_model = []
    for m, b, pname, rc, mit, mot, tt, ct, cwt, cu in (await db.execute(model_stmt)).all():
        if int(tt or 0) <= 0 and int(rc or 0) <= 0:
            continue
        p_sum = int(mit or 0) + int(ct or 0) + int(cwt or 0)
        by_model.append(
            {
                "model": m or "unknown",
                "provider_name": pname or (b or "default"),
                "bucket": b,
                "requests": int(rc),
                "input_tokens": int(mit or 0),
                "output_tokens": int(mot or 0),
                "total_tokens": int(tt or 0),
                "cached_tokens": int(ct or 0),
                "cache_hit_ratio": round(int(ct or 0) / p_sum, 4) if p_sum > 0 else 0.0,
                "cost_usd": round(float(cu or 0.0), 6),
            }
        )

    # 今日 & 本月大字统计（按 UTC+8 自然日与自然月）
    tz_cn = timezone(timedelta(hours=8))
    now_cn = datetime.now(tz_cn)
    today_start_utc = now_cn.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    month_start_utc = now_cn.replace(day=1, hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)

    async def _period_agg(start_dt: datetime) -> dict[str, Any]:
        pf = [AIUsageRecord.tenant_id == tenant_id, AIUsageRecord.created_at >= start_dt]
        if user_id is not None:
            pf.append(AIUsageRecord.user_id == user_id)
        rc_, it_, cw_, cr_, ot_, tt_, cu_ = (
            await db.execute(
                select(
                    func.count(AIUsageRecord.id),
                    func.coalesce(func.sum(AIUsageRecord.input_tokens), 0),
                    func.coalesce(func.sum(AIUsageRecord.cache_write_tokens), 0),
                    func.coalesce(func.sum(AIUsageRecord.cache_read_tokens), 0),
                    func.coalesce(func.sum(AIUsageRecord.output_tokens), 0),
                    func.coalesce(func.sum(AIUsageRecord.total_tokens), 0),
                    func.coalesce(func.sum(AIUsageRecord.cost_usd), 0.0),
                ).where(*pf)
            )
        ).one()
        return {
            "requests": int(rc_ or 0),
            "input_tokens": int(it_ or 0),
            "cache_write_tokens": int(cw_ or 0),
            "cache_read_tokens": int(cr_ or 0),
            "output_tokens": int(ot_ or 0),
            "total_tokens": int(tt_ or 0),
            "cost_usd": round(float(cu_ or 0.0), 6),
        }

    today_stats = await _period_agg(today_start_utc)
    month_stats = await _period_agg(month_start_utc)

    # 按日趋势（补全空日期便于 ECharts 柱状图展示）
    day_col = func.date_trunc("day", AIUsageRecord.created_at).label("d")
    trend_rows = (
        await db.execute(
            select(
                day_col,
                func.count(AIUsageRecord.id),
                func.coalesce(func.sum(AIUsageRecord.input_tokens), 0),
                func.coalesce(func.sum(AIUsageRecord.output_tokens), 0),
                func.coalesce(func.sum(AIUsageRecord.cache_read_tokens), 0),
                func.coalesce(func.sum(AIUsageRecord.total_tokens), 0),
                func.coalesce(func.sum(AIUsageRecord.cost_usd), 0.0),
            )
            .where(*filters)
            .group_by(day_col)
            .order_by(day_col)
        )
    ).all()
    trend_map = {
        (d.strftime("%Y-%m-%d") if hasattr(d, "strftime") else str(d)[:10]): {
            "date": d.strftime("%Y-%m-%d") if hasattr(d, "strftime") else str(d)[:10],
            "requests": int(rc),
            "input_tokens": int(it),
            "output_tokens": int(ot),
            "cache_read_tokens": int(crt),
            "total_tokens": int(tt),
            "cost_usd": round(float(cu or 0.0), 6),
        }
        for d, rc, it, ot, crt, tt, cu in trend_rows
    }
    daily_trend = []
    for i in range(days - 1, -1, -1):
        ds = (now_cn - timedelta(days=i)).strftime("%Y-%m-%d")
        daily_trend.append(
            trend_map.get(
                ds,
                {
                    "date": ds,
                    "requests": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "cache_read_tokens": 0,
                    "total_tokens": 0,
                    "cost_usd": 0.0,
                },
            )
        )

    # 按来源分布
    src_stmt = (
        select(
            AIUsageRecord.source,
            func.count(AIUsageRecord.id),
            func.coalesce(func.sum(AIUsageRecord.total_tokens), 0),
            func.coalesce(func.sum(AIUsageRecord.cost_usd), 0.0),
        )
        .where(*filters)
        .group_by(AIUsageRecord.source)
        .order_by(desc(func.sum(AIUsageRecord.cost_usd)))
    )
    by_source = [
        {
            "source": s,
            "requests": int(rc),
            "total_tokens": int(tt),
            "cost_usd": round(float(cu or 0.0), 6),
        }
        for s, rc, tt, cu in (await db.execute(src_stmt)).all()
    ]

    result: dict[str, Any] = {
        "window_days": days,
        "today": today_stats,
        "month": month_stats,
        "daily_trend": daily_trend,
        "summary": {
            "requests": int(cnt),
            "input_tokens": int(in_tok),
            "cache_write_tokens": int(cw_tok),
            "cache_read_tokens": int(cr_tok),
            "output_tokens": int(out_tok),
            "total_tokens": int(tot_tok),
            "cost_usd": round(float(tot_cost or 0.0), 6),
            "cache_hit_ratio": cache_hit_ratio,
        },
        "by_model": by_model,
        "by_source": by_source,
    }

    if include_by_user:
        user_stmt = (
            select(
                User.id,
                User.username,
                User.full_name,
                func.count(AIUsageRecord.id),
                func.coalesce(func.sum(AIUsageRecord.total_tokens), 0),
                func.coalesce(func.sum(AIUsageRecord.cost_usd), 0.0),
            )
            .outerjoin(User, User.id == AIUsageRecord.user_id)
            .where(*filters)
            .group_by(User.id, User.username, User.full_name)
            .order_by(desc(func.sum(AIUsageRecord.cost_usd)))
            .limit(100)
        )
        result["by_user"] = [
            {
                "user_id": str(uid) if uid else None,
                "username": uname or "system",
                "full_name": fname or uname or "System",
                "requests": int(rc),
                "total_tokens": int(tt),
                "cost_usd": round(float(cu or 0.0), 6),
            }
            for uid, uname, fname, rc, tt, cu in (await db.execute(user_stmt)).all()
        ]

    return result


@router.get("/admin/usage/report")
async def get_admin_usage_visual_report(
    days: int = Query(default=30, ge=1, le=365),
    user_id: uuid.UUID | None = Query(default=None),
    source: str | None = Query(default=None),
    model: str | None = Query(default=None),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """管理员 AI 用量可视化报表数据（含每日趋势、用户排行、模型/来源占比与明细）"""
    _require_gateway_admin(current_user)
    since = datetime.now(timezone.utc) - timedelta(days=days)
    filters = [AIUsageRecord.tenant_id == current_user.tenant_id, AIUsageRecord.created_at >= since]
    if user_id is not None:
        filters.append(AIUsageRecord.user_id == user_id)
    if source:
        filters.append(AIUsageRecord.source == source)
    if model:
        filters.append(AIUsageRecord.resolved_model == model)

    sum_row = (
        await db.execute(
            select(
                func.count(AIUsageRecord.id),
                func.coalesce(func.sum(AIUsageRecord.input_tokens), 0),
                func.coalesce(func.sum(AIUsageRecord.output_tokens), 0),
                func.coalesce(func.sum(AIUsageRecord.cache_read_tokens), 0),
                func.coalesce(func.sum(AIUsageRecord.total_tokens), 0),
                func.coalesce(func.sum(AIUsageRecord.cost_usd), 0.0),
                func.count(func.distinct(AIUsageRecord.user_id)),
                func.coalesce(func.avg(AIUsageRecord.latency_ms), 0.0),
            ).where(*filters)
        )
    ).one()
    req_cnt, in_tok, out_tok, cr_tok, tot_tok, tot_cost, active_users, avg_lat = sum_row

    # 每日趋势（按东八区日期聚合）
    day_col = func.date(func.timezone("Asia/Shanghai", AIUsageRecord.created_at)).label("day")
    trend_rows = (
        await db.execute(
            select(
                day_col,
                func.count(AIUsageRecord.id),
                func.coalesce(func.sum(AIUsageRecord.input_tokens), 0),
                func.coalesce(func.sum(AIUsageRecord.output_tokens), 0),
                func.coalesce(func.sum(AIUsageRecord.total_tokens), 0),
                func.coalesce(func.sum(AIUsageRecord.cost_usd), 0.0),
            )
            .where(*filters)
            .group_by(day_col)
            .order_by(day_col.asc())
        )
    ).all()
    daily_trend = [
        {
            "date": str(d),
            "requests": int(rc),
            "input_tokens": int(it),
            "output_tokens": int(ot),
            "total_tokens": int(tt),
            "cost_usd": round(float(cu or 0.0), 6),
        }
        for d, rc, it, ot, tt, cu in trend_rows
    ]

    # 按用户排行（按总 Token 降序）
    user_rows = (
        await db.execute(
            select(
                User.id,
                User.username,
                User.full_name,
                func.count(AIUsageRecord.id),
                func.coalesce(func.sum(AIUsageRecord.input_tokens), 0),
                func.coalesce(func.sum(AIUsageRecord.output_tokens), 0),
                func.coalesce(func.sum(AIUsageRecord.total_tokens), 0),
                func.coalesce(func.sum(AIUsageRecord.cost_usd), 0.0),
            )
            .outerjoin(User, User.id == AIUsageRecord.user_id)
            .where(*filters)
            .group_by(User.id, User.username, User.full_name)
            .order_by(desc(func.sum(AIUsageRecord.total_tokens)))
            .limit(100)
        )
    ).all()
    by_user = [
        {
            "user_id": str(uid) if uid else None,
            "username": uname or "system",
            "full_name": fname or uname or "System",
            "requests": int(rc),
            "input_tokens": int(it),
            "output_tokens": int(ot),
            "total_tokens": int(tt),
            "cost_usd": round(float(cu or 0.0), 6),
        }
        for uid, uname, fname, rc, it, ot, tt, cu in user_rows
    ]

    # 按模型分布
    model_rows = (
        await db.execute(
            select(
                AIUsageRecord.resolved_model,
                func.count(AIUsageRecord.id),
                func.coalesce(func.sum(AIUsageRecord.total_tokens), 0),
                func.coalesce(func.sum(AIUsageRecord.cost_usd), 0.0),
            )
            .where(*filters)
            .group_by(AIUsageRecord.resolved_model)
            .order_by(desc(func.sum(AIUsageRecord.total_tokens)))
        )
    ).all()
    by_model = [
        {"model": m or "unknown", "requests": int(rc), "total_tokens": int(tt), "cost_usd": round(float(cu or 0.0), 6)}
        for m, rc, tt, cu in model_rows
    ]

    # 按来源分布
    src_rows = (
        await db.execute(
            select(
                AIUsageRecord.source,
                func.count(AIUsageRecord.id),
                func.coalesce(func.sum(AIUsageRecord.total_tokens), 0),
                func.coalesce(func.sum(AIUsageRecord.cost_usd), 0.0),
            )
            .where(*filters)
            .group_by(AIUsageRecord.source)
            .order_by(desc(func.sum(AIUsageRecord.total_tokens)))
        )
    ).all()
    by_source = [
        {"source": s or "unknown", "requests": int(rc), "total_tokens": int(tt), "cost_usd": round(float(cu or 0.0), 6)}
        for s, rc, tt, cu in src_rows
    ]

    # 最近 100 条调用明细
    recent_rows = (
        await db.execute(
            select(AIUsageRecord, User.username, User.full_name)
            .outerjoin(User, User.id == AIUsageRecord.user_id)
            .where(*filters)
            .order_by(desc(AIUsageRecord.created_at))
            .limit(100)
        )
    ).all()
    recent_records = [
        {
            "id": str(rec.id),
            "created_at": rec.created_at.isoformat() if rec.created_at else None,
            "username": uname or "system",
            "full_name": fname or uname or "System",
            "source": rec.source,
            "model": rec.resolved_model or rec.requested_model,
            "input_tokens": rec.input_tokens,
            "output_tokens": rec.output_tokens,
            "total_tokens": rec.total_tokens,
            "cost_usd": round(float(rec.cost_usd or 0.0), 6),
            "latency_ms": rec.latency_ms,
            "status_code": rec.status_code,
        }
        for rec, uname, fname in recent_rows
    ]

    return {
        "window_days": days,
        "summary": {
            "requests": int(req_cnt),
            "input_tokens": int(in_tok),
            "output_tokens": int(out_tok),
            "cache_read_tokens": int(cr_tok),
            "total_tokens": int(tot_tok),
            "cost_usd": round(float(tot_cost or 0.0), 6),
            "active_users": int(active_users or 0),
            "avg_latency_ms": round(float(avg_lat or 0.0), 1),
        },
        "daily_trend": daily_trend,
        "by_user": by_user,
        "by_model": by_model,
        "by_source": by_source,
        "recent_records": recent_records,
    }


@router.get("/admin/usage/export.csv")
async def export_admin_usage_csv(
    days: int = Query(default=30, ge=1, le=365),
    user_id: uuid.UUID | None = Query(default=None),
    source: str | None = Query(default=None),
    model: str | None = Query(default=None),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """管理员一键导出全员 AI 用量明细 CSV（带 UTF-8 BOM，Excel 直开无乱码）"""
    import csv
    import io
    from fastapi.responses import Response

    _require_gateway_admin(current_user)
    since = datetime.now(timezone.utc) - timedelta(days=days)
    filters = [AIUsageRecord.tenant_id == current_user.tenant_id, AIUsageRecord.created_at >= since]
    if user_id is not None:
        filters.append(AIUsageRecord.user_id == user_id)
    if source:
        filters.append(AIUsageRecord.source == source)
    if model:
        filters.append(AIUsageRecord.resolved_model == model)

    rows = (
        await db.execute(
            select(AIUsageRecord, User.username, User.full_name)
            .outerjoin(User, User.id == AIUsageRecord.user_id)
            .where(*filters)
            .order_by(desc(AIUsageRecord.created_at))
            .limit(10000)
        )
    ).all()

    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf)
    writer.writerow(
        [
            "调用时间(UTC)",
            "用户名",
            "姓名",
            "来源",
            "协议",
            "请求模型",
            "实际模型",
            "输入Token",
            "输出Token",
            "缓存命中Token",
            "总Token",
            "估算费用(USD)",
            "耗时(ms)",
            "HTTP状态码",
        ]
    )
    for rec, uname, fname in rows:
        writer.writerow(
            [
                rec.created_at.strftime("%Y-%m-%d %H:%M:%S") if rec.created_at else "",
                uname or "system",
                fname or uname or "System",
                rec.source,
                rec.protocol,
                rec.requested_model,
                rec.resolved_model,
                rec.input_tokens,
                rec.output_tokens,
                rec.cache_read_tokens,
                rec.total_tokens,
                f"{float(rec.cost_usd or 0.0):.6f}",
                rec.latency_ms,
                rec.status_code,
            ]
        )

    filename = f"ai_usage_report_{datetime.now(timezone.utc).strftime('%Y%m%d')}.csv"
    return Response(
        content=buf.getvalue().encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
