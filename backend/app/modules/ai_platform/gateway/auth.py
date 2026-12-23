"""
统一网关双轨鉴权器（兼容 Anthropic `x-api-key` 与 OpenAI `Authorization: Bearer`）

支持三类调用凭据：
1. `tpsess_...`：短期签名会话令牌（内置助手、Host Agent Claude 会话、旧业务透明收口层）
2. `tpgw_...`：个人长期网关密钥（终端直接运行 `claude` 命令、个人自动化脚本）
3. 平台登录态 Bearer JWT（Web 前端调试台直接测试网关时兼容）
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import hash_token, verify_short_lived_session_token
from app.core.database import get_async_session
from app.core.security import decode_access_token
from app.models.user import User
from app.modules.ai_platform.models.gateway import AIGatewayKey, AIUserProfile


@dataclass
class GatewayCaller:
    """经过验证的网关调用方上下文"""

    user_id: uuid.UUID
    tenant_id: uuid.UUID
    username: str
    source: str = "unknown"
    session_id: str | None = None
    run_id: str | None = None
    gateway_key_id: uuid.UUID | None = None
    scopes: list[str] = field(default_factory=lambda: ["gateway"])
    group_codes: list[str] = field(default_factory=list)
    is_superuser: bool = False


def extract_gateway_raw_token(request: Request) -> str | None:
    """同时支持 Authorization: Bearer <token> 与 x-api-key: <token>（Claude CLI / Anthropic SDK 标准头）"""
    auth_header = (request.headers.get("Authorization") or "").strip()
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        if token:
            return token
    x_api_key = (request.headers.get("x-api-key") or "").strip()
    if x_api_key:
        return x_api_key
    return None


def _build_gateway_auth_error(message: str, status_code: int = status.HTTP_401_UNAUTHORIZED) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={
            "type": "error",
            "error": {
                "type": "authentication_error" if status_code == 401 else "permission_error",
                "message": message,
                "code": "invalid_api_key" if status_code == 401 else "permission_denied",
            },
        },
    )


async def _load_user_and_check_profile(
    db: AsyncSession,
    user_id: uuid.UUID,
) -> tuple[User, AIUserProfile | None, list[str]]:
    from sqlalchemy.orm import selectinload

    stmt = select(User).where(User.id == user_id).options(selectinload(User.groups))
    user = (await db.execute(stmt)).scalars().first()
    if user is None or not user.is_active:
        raise _build_gateway_auth_error("网关关联用户不存在或已被停用")

    prof_stmt = select(AIUserProfile).where(
        AIUserProfile.tenant_id == user.tenant_id,
        AIUserProfile.user_id == user.id,
    )
    profile = (await db.execute(prof_stmt)).scalars().first()
    if profile is not None and not profile.ai_enabled:
        raise _build_gateway_auth_error("当前账号的 AI 网关访问权限已被管理员关闭", status.HTTP_403_FORBIDDEN)

    group_codes = [g.group_code for g in getattr(user, "groups", []) if getattr(g, "group_code", None)]
    return user, profile, group_codes


async def authenticate_gateway_caller(
    request: Request,
    db: AsyncSession = Depends(get_async_session),
) -> GatewayCaller:
    """FastAPI 依赖：校验网关调用凭据并返回归账身份"""
    raw_token = extract_gateway_raw_token(request)
    if not raw_token:
        raise _build_gateway_auth_error("缺少网关访问凭据（请通过 Authorization: Bearer 或 x-api-key 提供）")

    header_source = (request.headers.get("X-AI-Source") or "").strip()
    header_session = (request.headers.get("X-AI-Session-Id") or "").strip() or None
    header_run = (request.headers.get("X-AI-Run-Id") or "").strip() or None

    # 1. 短期签名会话令牌 tpsess_
    if raw_token.startswith("tpsess_"):
        payload = verify_short_lived_session_token(raw_token)
        if not payload:
            raise _build_gateway_auth_error("短期会话令牌无效或已过期")
        try:
            uid = uuid.UUID(payload["uid"])
        except Exception as exc:
            raise _build_gateway_auth_error("会话令牌用户标识非法") from exc

        user, _, group_codes = await _load_user_and_check_profile(db, uid)
        return GatewayCaller(
            user_id=user.id,
            tenant_id=user.tenant_id,
            username=user.username,
            source=header_source or payload.get("src") or "session",
            session_id=header_session or (payload.get("sid") or None),
            run_id=header_run or (payload.get("rid") or None),
            scopes=list(payload.get("scp") or ["gateway"]),
            group_codes=group_codes,
            is_superuser=bool(user.is_superuser),
        )

    # 2. 个人长期网关密钥 tpgw_
    if raw_token.startswith("tpgw_"):
        token_digest = hash_token(raw_token)
        stmt = select(AIGatewayKey).where(AIGatewayKey.key_hash == token_digest)
        gw_key = (await db.execute(stmt)).scalars().first()
        if gw_key is None or not gw_key.is_active:
            raise _build_gateway_auth_error("网关个人密钥无效或已停用")

        now = datetime.now(timezone.utc)
        if gw_key.expires_at and gw_key.expires_at < now:
            raise _build_gateway_auth_error("网关个人密钥已过期，请在个人中心轮换新密钥")

        user, _, group_codes = await _load_user_and_check_profile(db, gw_key.user_id)
        # 轻量刷新最后调用时间
        await db.execute(
            update(AIGatewayKey).where(AIGatewayKey.id == gw_key.id).values(last_used_at=now)
        )
        await db.commit()

        return GatewayCaller(
            user_id=user.id,
            tenant_id=user.tenant_id,
            username=user.username,
            source=header_source or gw_key.source_tag or "claude_terminal",
            session_id=header_session,
            run_id=header_run,
            gateway_key_id=gw_key.id,
            scopes=list(gw_key.scopes or ["gateway"]),
            group_codes=group_codes,
            is_superuser=bool(user.is_superuser),
        )

    # 3. 兼容平台登录 JWT（Web 控制台在线测试网关）
    jwt_payload = decode_access_token(raw_token)
    if jwt_payload and jwt_payload.get("sub"):
        try:
            uid = uuid.UUID(str(jwt_payload["sub"]))
        except ValueError as exc:
            raise _build_gateway_auth_error("JWT 用户标识非法") from exc
        user, _, group_codes = await _load_user_and_check_profile(db, uid)
        return GatewayCaller(
            user_id=user.id,
            tenant_id=user.tenant_id,
            username=user.username,
            source=header_source or "web_console",
            session_id=header_session,
            run_id=header_run,
            scopes=["gateway", "embeddings"],
            group_codes=group_codes,
            is_superuser=bool(user.is_superuser),
        )

    raise _build_gateway_auth_error("无法识别或已失效的网关访问凭据")
