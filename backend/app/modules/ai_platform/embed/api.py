"""
跨平台标准化嵌入 SDK 后端接口（`/api/v1/ai-platform/embed`）

提供：
1. `GET /embed/config`：返回允许嵌入的 Origin 白名单、协议版本（`novadev-ai/v1`）与已注册业务域清单；
2. `POST /embed/token`：为当前登录用户签发短时限（默认 30 分钟、最长 120 分钟）嵌入令牌供外部平台通过 postMessage 握手下发。
"""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.api.deps import get_current_active_user
from app.core.config import settings
from app.core.security import create_access_token
from app.models.user import User
from app.modules.ai_platform.adapters.registry import domain_registry

router = APIRouter(prefix="/embed", tags=["AI Platform Embed SDK"])

EMBED_PROTOCOL = "novadev-ai/v1"


def get_allowed_embed_origins() -> list[str]:
    origins: list[str] = []
    seen: set[str] = set()
    raw_list = [settings.frontend_url, *(settings.ai_embed_allowed_origins or "").split(",")]
    for item in raw_list:
        o = str(item or "").strip().rstrip("/")
        if o and o != "*" and o not in seen:
            seen.add(o)
            origins.append(o)
    return origins


class EmbedTokenReq(BaseModel):
    ttl_minutes: int = Field(default=30, ge=5, le=120)
    scopes: list[str] = Field(default_factory=lambda: ["entity_ai", "drafts", "claude", "assistant"])


@router.get("/config")
async def get_embed_config():
    """公开嵌入配置：供外部宿主与 /embed/ai/* 页面做 Origin 校验与能力探测"""
    return {
        "protocol": EMBED_PROTOCOL,
        "allowed_origins": get_allowed_embed_origins(),
        "supported_entity_types": domain_registry.supported_entity_types(),
    }


@router.post("/token")
async def issue_embed_token(
    req: EmbedTokenReq,
    current_user: User = Depends(get_current_active_user),
):
    """签发短时限嵌入令牌（绝不拼在 URL，由外部宿主通过 postMessage 握手下发至 /embed/ai/*）"""
    ttl = timedelta(minutes=req.ttl_minutes)
    token = create_access_token(subject=str(current_user.id), expires_delta=ttl)
    return {
        "token": token,
        "expires_in_seconds": req.ttl_minutes * 60,
        "scopes": req.scopes,
        "protocol": EMBED_PROTOCOL,
        "allowed_origins": get_allowed_embed_origins(),
    }
