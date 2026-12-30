"""
统一 LLM 网关协议端点（挂载于 `/gw`）

兼容客户端配置：
1. Claude Code CLI / Anthropic SDK:
   `ANTHROPIC_BASE_URL=http://<host>:8986/gw`
   `ANTHROPIC_AUTH_TOKEN=<tpgw_个人密钥 或 tpsess_会话令牌>`（或 `ANTHROPIC_API_KEY`）
2. OpenAI SDK / LangChain / Embedding 客户端:
   `OPENAI_BASE_URL=http://<host>:8986/gw/v1`
   `OPENAI_API_KEY=<tpgw_个人密钥 或 tpsess_会话令牌>`
"""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_async_session
from app.modules.ai_platform.gateway.auth import GatewayCaller, authenticate_gateway_caller
from app.modules.ai_platform.gateway.quota import (
    get_user_bucket_quota_snapshot,
    infer_default_bucket,
)
from app.modules.ai_platform.gateway.router_engine import gateway_engine
from app.modules.ai_platform.models.gateway import (
    AIGatewayModelRoute,
    AIGatewayProvider,
    AIGatewayTenantQuotaDefault,
)

router = APIRouter(tags=["AI Gateway Protocol"])


@router.post("/v1/messages")
async def anthropic_messages_endpoint(
    request: Request,
    caller: GatewayCaller = Depends(authenticate_gateway_caller),
    db: AsyncSession = Depends(get_async_session),
):
    """Anthropic Messages 兼容端点（支持流式、工具调用、Extended Thinking、Prompt Caching、多模态）"""
    body: dict[str, Any] = await request.json()
    return await gateway_engine.handle_anthropic_messages(request=request, db=db, caller=caller, body=body)


@router.post("/v1/messages/count_tokens")
async def anthropic_count_tokens_endpoint(
    request: Request,
    caller: GatewayCaller = Depends(authenticate_gateway_caller),
    db: AsyncSession = Depends(get_async_session),
):
    """Claude Code CLI 上下文预估必需的 Token 计数端点"""
    body: dict[str, Any] = await request.json()
    return await gateway_engine.handle_count_tokens(request=request, db=db, caller=caller, body=body)


@router.post("/v1/chat/completions")
async def openai_chat_completions_endpoint(
    request: Request,
    caller: GatewayCaller = Depends(authenticate_gateway_caller),
    db: AsyncSession = Depends(get_async_session),
):
    """OpenAI Chat Completions 兼容端点（自动跨协议支持 Anthropic/CCR/OpenAI/Gemini 上游）"""
    body: dict[str, Any] = await request.json()
    return await gateway_engine.handle_openai_chat(request=request, db=db, caller=caller, body=body)


@router.post("/v1/embeddings")
async def openai_embeddings_endpoint(
    request: Request,
    caller: GatewayCaller = Depends(authenticate_gateway_caller),
    db: AsyncSession = Depends(get_async_session),
):
    """OpenAI Embeddings 兼容向量化端点"""
    body: dict[str, Any] = await request.json()
    return await gateway_engine.handle_embeddings(db=db, caller=caller, body=body)


@router.get("/v1/models")
async def list_gateway_models_endpoint(
    caller: GatewayCaller = Depends(authenticate_gateway_caller),
    db: AsyncSession = Depends(get_async_session),
):
    """返回当前租户可见且绑定了已启用 Provider 的逻辑路由别名与默认模型列表"""
    prov_stmt = select(AIGatewayProvider).where(
        AIGatewayProvider.tenant_id == caller.tenant_id,
        AIGatewayProvider.enabled.is_(True),
    )
    enabled_provs = list((await db.execute(prov_stmt)).scalars().all())
    enabled_pids = {str(p.id) for p in enabled_provs}

    route_stmt = select(AIGatewayModelRoute).where(
        AIGatewayModelRoute.tenant_id == caller.tenant_id,
        AIGatewayModelRoute.enabled.is_(True),
    )
    routes = list((await db.execute(route_stmt)).scalars().all())
    now = int(time.time())
    data = []
    for r in routes:
        all_targets = list(r.targets or []) + list(r.fallback_targets or [])
        has_active_provider = any(
            isinstance(t, dict) and str(t.get("provider_id") or "") in enabled_pids
            for t in all_targets
        )
        if not has_active_provider:
            continue
        data.append(
            {
                "id": r.alias,
                "object": "model",
                "created": now,
                "owned_by": f"novadev:{r.bucket}",
                "is_default_chat": r.is_default_chat,
                "is_default_fast": r.is_default_fast,
                "is_default_embedding": r.is_default_embedding,
            }
        )
    if not data:
        for p in enabled_provs:
            if p.default_model:
                data.append(
                    {
                        "id": p.default_model,
                        "object": "model",
                        "created": now,
                        "owned_by": p.name,
                    }
                )
    return {"object": "list", "data": data}


@router.get("/v1/quota")
async def get_gateway_caller_quota_endpoint(
    model: str | None = Query(default=None, description="可选模型名或路由别名，用于推断配额桶"),
    caller: GatewayCaller = Depends(authenticate_gateway_caller),
    db: AsyncSession = Depends(get_async_session),
):
    """返回当前调用者在对应配额桶上的日/周/月已用额度与有效限额（供终端 statusLine 展示）"""
    bucket: str | None = None
    m_name = (model or "").strip()
    if m_name:
        rt_stmt = select(AIGatewayModelRoute).where(
            AIGatewayModelRoute.tenant_id == caller.tenant_id,
            AIGatewayModelRoute.enabled.is_(True),
        )
        for r in (await db.execute(rt_stmt)).scalars().all():
            if r.alias.lower() == m_name.lower():
                bucket = r.bucket
                break
        if not bucket:
            bucket = infer_default_bucket(m_name)
    if not bucket:
        def_rt = (
            await db.execute(
                select(AIGatewayModelRoute).where(
                    AIGatewayModelRoute.tenant_id == caller.tenant_id,
                    AIGatewayModelRoute.enabled.is_(True),
                    AIGatewayModelRoute.is_default_chat.is_(True),
                )
            )
        ).scalars().first()
        bucket = def_rt.bucket if def_rt else "thirdparty"

    snap = await get_user_bucket_quota_snapshot(db, caller.tenant_id, caller.user_id, bucket)
    tenant_def = (
        await db.execute(
            select(AIGatewayTenantQuotaDefault).where(
                AIGatewayTenantQuotaDefault.tenant_id == caller.tenant_id,
                AIGatewayTenantQuotaDefault.bucket == bucket,
            )
        )
    ).scalars().first()
    snap["token_limits"] = {
        "daily": int(getattr(tenant_def, "daily_token_limit", 0) or 0),
        "monthly": int(getattr(tenant_def, "monthly_token_limit", 0) or 0),
    }
    return snap
