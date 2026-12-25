"""
认证路由（Phase 2A 安全加固版）

提供：
- POST /login：防爆破锁定（Redis）、账号生命周期状态校验、签发 Access + Refresh 双令牌、登录审计
- POST /refresh：校验并轮换 Refresh Token（支持多 Worker Redis 吊销校验）
- POST /logout：真正吊销当前 Access Token 与可选 Refresh Token
- POST /register：受 auth_registration_mode 开关控制并记录审计日志
"""

from __future__ import annotations

import hmac
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Body, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import oauth2_scheme
from app.core.config import settings
from app.core.database import get_async_session
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    get_password_hash,
    verify_password,
)
from app.models.user import User

DEFAULT_TENANT_ID = uuid.UUID("00000000-0000-0000-0000-000000000000")
from app.modules.iam.service import record_auth_audit
from app.modules.iam.token_store import (
    check_login_locked,
    clear_login_failures,
    is_jti_revoked,
    is_user_token_revoked,
    record_login_failure,
    revoke_jti,
)
from app.schemas.token import Token
from app.schemas.user import UserRead

router = APIRouter()


class RegisterRequest(BaseModel):
    """注册请求"""

    username: str
    email: str
    password: str
    full_name: str | None = None
    invite_code: str | None = None


async def _resolve_registration_mode(db: AsyncSession) -> str:
    """读取注册模式（优先 config_center 分级 KV `iam.registration_mode`，回退环境变量）"""
    from app.modules.config_center.kv_service import get_effective_kv

    raw = await get_effective_kv(
        db,
        "iam.registration_mode",
        tenant_id=DEFAULT_TENANT_ID,
        default=settings.auth_registration_mode,
    )
    mode = str(raw or "open").strip().lower()
    return mode if mode in ("open", "invite_only", "closed") else "open"


@router.get("/registration-policy")
async def get_registration_policy(
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, str]:
    """公开查询当前平台自助注册策略（open | invite_only | closed）"""
    mode = await _resolve_registration_mode(db)
    return {"mode": mode}


class RefreshTokenRequest(BaseModel):
    """刷新令牌请求"""

    refresh_token: str


class LogoutRequest(BaseModel):
    """登出请求（可选同时吊销 refresh_token）"""

    refresh_token: str | None = None


def _client_meta(request: Request) -> tuple[str | None, str | None]:
    xff = request.headers.get("x-forwarded-for")
    ip = xff.split(",")[0].strip() if xff else (request.client.host if request.client else None)
    ua = request.headers.get("user-agent")
    return ip, ua


@router.post("/login", response_model=Token)
async def login(
    request: Request,
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: AsyncSession = Depends(get_async_session),
) -> Token:
    """用户登录（含 Redis 防爆破锁定、生命周期状态检查、双令牌签发与审计日志）"""
    ip, ua = _client_meta(request)
    username = (form_data.username or "").strip()

    try:
        # 1. 检查防爆破锁定
        locked_sec = await check_login_locked(username)
        if locked_sec > 0:
            mins = max(1, (locked_sec + 59) // 60)
            await record_auth_audit(
                db,
                tenant_id=DEFAULT_TENANT_ID,
                username=username,
                action="login_failed",
                ip_address=ip,
                user_agent=ua,
                success=False,
                detail=f"账号因连续输错密码已临时锁定（剩余约 {mins} 分钟）",
                auto_commit=True,
            )
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"连续输错密码次数过多，请约 {mins} 分钟后再试或联系管理员重置密码",
                headers={"Retry-After": str(locked_sec)},
            )

        # 2. 查询用户（排除已软删）
        result = await db.execute(
            select(User).where(User.username == username, User.is_deleted == False)  # noqa: E712
        )
        user = result.scalars().first()

        # 3. 校验密码
        if not user or not verify_password(form_data.password, user.hashed_password):
            fail_cnt, now_locked = await record_login_failure(username)
            await record_auth_audit(
                db,
                tenant_id=user.tenant_id if user else DEFAULT_TENANT_ID,
                user_id=user.id if user else None,
                username=username,
                action="login_failed",
                ip_address=ip,
                user_agent=ua,
                success=False,
                detail=f"用户名或密码错误（连续失败 {fail_cnt} 次{'，已触发锁定' if now_locked else ''}）",
                auto_commit=True,
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="用户名或密码错误",
                headers={"WWW-Authenticate": "Bearer"},
            )

        # 4. 校验账号生命周期状态
        user_status = getattr(user, "status", "active") or "active"
        if not user.is_active or user_status in ("disabled", "locked", "offboarded"):
            status_msg = {
                "offboarded": "该账号已办理离职停用，无法登录",
                "locked": "该账号已被锁定，请联系管理员解锁或重置密码",
                "disabled": "该账号已被禁用，请联系管理员",
            }.get(user_status, "用户未激活")
            await record_auth_audit(
                db,
                tenant_id=user.tenant_id,
                user_id=user.id,
                username=user.username,
                action="login_failed",
                ip_address=ip,
                user_agent=ua,
                success=False,
                detail=status_msg,
                auto_commit=True,
            )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=status_msg,
            )

        # 5. 登录成功：清理失败计数、更新最后登录时间/IP、签发双令牌、记录审计
        await clear_login_failures(username)
        user.last_login = datetime.now(timezone.utc)
        user.last_login_ip = ip
        await record_auth_audit(
            db,
            tenant_id=user.tenant_id,
            user_id=user.id,
            username=user.username,
            action="login_success",
            ip_address=ip,
            user_agent=ua,
            success=True,
            detail="账号密码登录成功",
        )
        await db.commit()

        access_token_expires = timedelta(minutes=settings.access_token_expire_minutes)
        access_token = create_access_token(
            subject=user.id,
            expires_delta=access_token_expires,
            tenant_id=user.tenant_id,
        )
        refresh_token = create_refresh_token(
            subject=user.id,
            tenant_id=user.tenant_id,
        )
        return Token(
            access_token=access_token,
            refresh_token=refresh_token,
            token_type="bearer",
            expires_in=settings.access_token_expire_minutes * 60,
            must_change_password=bool(getattr(user, "must_change_password", False)),
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"登录失败: {str(exc)}",
        ) from exc


@router.post("/register", response_model=UserRead)
async def register(
    request: Request,
    payload: RegisterRequest,
    db: AsyncSession = Depends(get_async_session),
) -> UserRead:
    """用户注册（受 config_center `iam.registration_mode` 动态控制：open / invite_only / closed）"""
    ip, ua = _client_meta(request)
    mode = await _resolve_registration_mode(db)
    if mode == "closed":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="平台已关闭自助注册，请联系管理员创建账号",
        )
    if mode == "invite_only":
        from app.modules.config_center.kv_service import get_effective_kv

        expected_code = await get_effective_kv(
            db,
            "iam.invite_code",
            tenant_id=DEFAULT_TENANT_ID,
            default="",
            reveal_secret=True,
        )
        provided = (payload.invite_code or "").strip()
        expected = str(expected_code or "").strip()
        if not expected or not provided or not hmac.compare_digest(provided, expected):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="注册邀请码无效或未配置，请联系管理员获取有效邀请码",
            )
    try:
        if (await db.execute(select(User).where(User.username == payload.username))).scalars().first():
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="用户名已存在")
        if (await db.execute(select(User).where(User.email == payload.email))).scalars().first():
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="邮箱已注册")

        db_user = User(
            username=payload.username,
            email=payload.email,
            hashed_password=get_password_hash(payload.password),
            full_name=payload.full_name,
            is_active=True,
            status="active",
            is_superuser=False,
        )
        db.add(db_user)
        await db.flush()
        await record_auth_audit(
            db,
            tenant_id=db_user.tenant_id,
            user_id=db_user.id,
            username=db_user.username,
            action="register",
            ip_address=ip,
            user_agent=ua,
            success=True,
            detail="自助注册成功",
        )
        await db.commit()
        await db.refresh(db_user)
        return db_user
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"注册失败: {str(exc)}",
        ) from exc


@router.post("/refresh", response_model=Token)
async def refresh_token(
    request: Request,
    body: RefreshTokenRequest = Body(...),
    db: AsyncSession = Depends(get_async_session),
) -> Token:
    """使用 Refresh Token 轮换签发新的 Access + Refresh Token"""
    ip, ua = _client_meta(request)
    payload = decode_token(body.refresh_token, expected_type="refresh")
    if payload is None or not payload.get("sub"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="刷新令牌无效或已过期，请重新登录",
        )

    old_jti = payload.get("jti")
    user_id_str = str(payload["sub"])
    if await is_jti_revoked(old_jti) or await is_user_token_revoked(user_id_str, payload.get("iat")):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="刷新令牌已被吊销，请重新登录",
        )

    try:
        uid = uuid.UUID(user_id_str)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="刷新令牌无效") from exc

    user = (
        await db.execute(select(User).where(User.id == uid, User.is_deleted == False))  # noqa: E712
    ).scalars().first()
    if user is None or not user.is_active or getattr(user, "status", "active") in ("disabled", "locked", "offboarded"):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="账号已停用或不存在")

    # 轮换：吊销已使用的旧 refresh token，防止重放
    exp_ts = payload.get("exp")
    remain_ttl = max(60, int(exp_ts - datetime.now(timezone.utc).timestamp())) if isinstance(exp_ts, (int, float)) else 86400 * 7
    await revoke_jti(old_jti, ttl_seconds=remain_ttl)

    new_access = create_access_token(
        subject=user.id,
        expires_delta=timedelta(minutes=settings.access_token_expire_minutes),
        tenant_id=user.tenant_id,
    )
    new_refresh = create_refresh_token(subject=user.id, tenant_id=user.tenant_id)
    await record_auth_audit(
        db,
        tenant_id=user.tenant_id,
        user_id=user.id,
        username=user.username,
        action="refresh",
        ip_address=ip,
        user_agent=ua,
        success=True,
        detail="刷新令牌轮换成功",
        auto_commit=True,
    )
    return Token(
        access_token=new_access,
        refresh_token=new_refresh,
        token_type="bearer",
        expires_in=settings.access_token_expire_minutes * 60,
        must_change_password=bool(getattr(user, "must_change_password", False)),
    )


@router.post("/logout")
async def logout(
    request: Request,
    body: LogoutRequest | None = Body(default=None),
    token: str | None = Depends(oauth2_scheme),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, str]:
    """主动登出并吊销当前 Access Token（及可选 Refresh Token）"""
    ip, ua = _client_meta(request)
    now_ts = datetime.now(timezone.utc).timestamp()
    user_id: uuid.UUID | None = None
    username = ""
    tenant_id = DEFAULT_TENANT_ID

    if token:
        payload = decode_token(token, expected_type="access")
        if payload:
            exp_ts = payload.get("exp")
            ttl = max(60, int(exp_ts - now_ts)) if isinstance(exp_ts, (int, float)) else 3600
            await revoke_jti(payload.get("jti"), ttl_seconds=ttl)
            if payload.get("sub"):
                try:
                    user_id = uuid.UUID(str(payload["sub"]))
                    u = await db.get(User, user_id)
                    if u:
                        username = u.username
                        tenant_id = u.tenant_id
                except Exception:
                    pass

    if body and body.refresh_token:
        r_payload = decode_token(body.refresh_token, expected_type="refresh")
        if r_payload:
            exp_ts = r_payload.get("exp")
            ttl = max(60, int(exp_ts - now_ts)) if isinstance(exp_ts, (int, float)) else 86400 * 7
            await revoke_jti(r_payload.get("jti"), ttl_seconds=ttl)

    if user_id or username:
        await record_auth_audit(
            db,
            tenant_id=tenant_id,
            user_id=user_id,
            username=username,
            action="logout",
            ip_address=ip,
            user_agent=ua,
            success=True,
            detail="主动退出登录并吊销令牌",
            auto_commit=True,
        )

    return {"status": "ok", "message": "已退出登录"}
