"""
独立飞书自建应用配置、用户 `open_id` 通讯录独立匹配、个人飞书文档 OAuth 与入站回调 API
挂载前缀：`/api/v1/ai-platform/im`
"""

from __future__ import annotations

import hashlib
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.core.config import settings
from app.core.crypto import (
    build_aad,
    encrypt_secret,
    is_masked_placeholder,
    mask_secret,
)
from app.core.database import async_session_factory, get_async_session
from app.models.api_test_integration_config import FeishuIntegrationConfig
from app.models.user import User
from app.modules.ai_platform.im.feishu_client import (
    FeishuAppClient,
    decrypt_feishu_callback_encrypt,
    load_tenant_feishu_client,
    verify_feishu_signature,
)
from app.modules.ai_platform.im.inbound_router import (
    dispatch_feishu_card_action,
    dispatch_feishu_inbound_message,
)
from app.modules.ai_platform.im.reminders import run_daily_personal_digest, run_due_reminders_scan
from app.modules.ai_platform.models.im import AIFeishuUserToken, AIUserImBinding

router = APIRouter(prefix="/im", tags=["AI Platform Feishu & IM"])

# 一次性 OAuth State 防 CSRF 内存表（state_hash -> (user_id, tenant_id, expire_ts)）
_OAUTH_STATES: dict[str, tuple[uuid.UUID, uuid.UUID, float]] = {}


def _require_im_admin(user: User) -> None:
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
    if not (perms & {"ai.admin", "settings:manage"}):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="需要管理员权限")


class FeishuAppConfigUpdateReq(BaseModel):
    enabled: bool = True
    bot_name: str = Field(default="NovaDev 智能研发助手", max_length=100)
    app_id: str = Field(..., min_length=2, max_length=100)
    app_secret: str | None = None  # 留空代表不修改已有密钥
    encrypt_key: str | None = None
    verification_token: str | None = None
    ws_enabled: bool = True
    daily_digest_time: str = Field(default="09:00", pattern=r"^\d{2}:\d{2}$")
    due_reminder_enabled: bool = True
    frontend_url: str | None = None


class FeishuAppConfigTestReq(BaseModel):
    app_id: str | None = None
    app_secret: str | None = None
    bot_name: str | None = None
    send_test_dm_to_me: bool = True


class ManualBindingReq(BaseModel):
    user_id: uuid.UUID
    open_id: str | None = None
    email: str | None = None
    mobile: str | None = None
    display_name: str | None = None
    notify_enabled: bool = True


class MyImPreferenceReq(BaseModel):
    notify_enabled: bool = True
    preference_overrides: dict[str, bool] = Field(default_factory=dict)


# ===================== 管理员：独立飞书自建应用配置 =====================


@router.get("/feishu/config")
async def get_feishu_app_config(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    _require_im_admin(current_user)
    cfg = (
        await db.execute(
            select(FeishuIntegrationConfig).where(FeishuIntegrationConfig.tenant_id == current_user.tenant_id)
        )
    ).scalars().first()
    if cfg is None:
        return {
            "configured": False,
            "enabled": False,
            "bot_name": "NovaDev 智能研发助手",
            "app_id": "",
            "app_secret_masked": "",
            "encrypt_key_masked": "",
            "verification_token_masked": "",
            "ws_enabled": True,
            "daily_digest_time": "09:00",
            "due_reminder_enabled": True,
            "frontend_url": settings.frontend_url,
        }

    return {
        "configured": bool(cfg.app_id and cfg.app_secret),
        "enabled": cfg.enabled,
        "bot_name": cfg.bot_name or "NovaDev 智能研发助手",
        "app_id": cfg.app_id or "",
        "app_secret_masked": "****" if cfg.app_secret else "",
        "encrypt_key_masked": "****" if cfg.encrypt_key_enc else "",
        "verification_token_masked": "****" if cfg.verification_token_enc else "",
        "ws_enabled": cfg.ws_enabled,
        "daily_digest_time": cfg.daily_digest_time or "09:00",
        "due_reminder_enabled": cfg.due_reminder_enabled,
        "frontend_url": cfg.frontend_url or settings.frontend_url,
    }


@router.put("/feishu/config")
async def update_feishu_app_config(
    req: FeishuAppConfigUpdateReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    _require_im_admin(current_user)
    for field_label, val in (
        ("app_secret", req.app_secret),
        ("encrypt_key", req.encrypt_key),
        ("verification_token", req.verification_token),
    ):
        if is_masked_placeholder(val):
            raise HTTPException(status_code=400, detail=f"{field_label} 禁止提交 **** 掩码，不修改请留空")

    cfg = (
        await db.execute(
            select(FeishuIntegrationConfig).where(FeishuIntegrationConfig.tenant_id == current_user.tenant_id)
        )
    ).scalars().first()
    if cfg is None:
        cfg = FeishuIntegrationConfig(id=uuid.uuid4(), tenant_id=current_user.tenant_id)
        db.add(cfg)

    cfg.enabled = req.enabled
    cfg.bot_name = req.bot_name.strip()
    cfg.app_id = req.app_id.strip()
    cfg.ws_enabled = req.ws_enabled
    cfg.daily_digest_time = req.daily_digest_time
    cfg.due_reminder_enabled = req.due_reminder_enabled
    cfg.frontend_url = (req.frontend_url or "").strip() or None

    if req.app_secret:
        cfg.app_secret = encrypt_secret(
            req.app_secret.strip(),
            aad=build_aad(current_user.tenant_id, "feishu_integration_configs", cfg.id, "app_secret"),
        )
    if req.encrypt_key:
        cfg.encrypt_key_enc = encrypt_secret(
            req.encrypt_key.strip(),
            aad=build_aad(current_user.tenant_id, "feishu_integration_configs", cfg.id, "encrypt_key"),
        )
    if req.verification_token:
        cfg.verification_token_enc = encrypt_secret(
            req.verification_token.strip(),
            aad=build_aad(current_user.tenant_id, "feishu_integration_configs", cfg.id, "verification_token"),
        )

    from app.modules.ai_platform.governance.api import write_ai_audit_log

    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="feishu.config_updated",
        target_type="feishu_config",
        target_id=str(cfg.id),
        summary=f"更新飞书自建应用配置（app_id={cfg.app_id}，enabled={cfg.enabled}）",
    )
    await db.commit()
    return {"saved": True, "enabled": cfg.enabled, "app_id": cfg.app_id}


@router.post("/feishu/config/test")
async def test_feishu_app_connectivity(
    req: FeishuAppConfigTestReq | None = None,
    send_test_dm_to_me: bool = True,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """
    测试飞书自建应用凭证有效性；支持直接测试表单中尚未保存的 App ID / App Secret，
    或留空自动回退使用数据库已加密保存的配置。若当前管理员已绑定 open_id，顺便发 1v1 测试私聊。
    """
    _require_im_admin(current_user)
    cfg = (
        await db.execute(
            select(FeishuIntegrationConfig).where(FeishuIntegrationConfig.tenant_id == current_user.tenant_id)
        )
    ).scalars().first()

    from app.core.crypto import decrypt_secret, is_encrypted

    input_app_id = (req.app_id.strip() if req and req.app_id else "")
    input_secret = (req.app_secret.strip() if req and req.app_secret else "")
    if is_masked_placeholder(input_secret):
        input_secret = ""

    resolved_app_id = input_app_id or (cfg.app_id.strip() if cfg and cfg.app_id else "")
    resolved_secret = input_secret
    if not resolved_secret and cfg and cfg.app_secret:
        aad = build_aad(current_user.tenant_id, "feishu_integration_configs", cfg.id, "app_secret")
        resolved_secret = decrypt_secret(cfg.app_secret, aad=aad) if is_encrypted(cfg.app_secret) else cfg.app_secret

    if not resolved_app_id or not resolved_secret:
        return {
            "ok": False,
            "token_acquired": False,
            "private_dm_sent": False,
            "detail": "请先填写飞书 App ID 与 App Secret（或在保存配置后再点击测试连通性）",
        }

    bot_name = (req.bot_name.strip() if req and req.bot_name else "") or (
        cfg.bot_name if cfg and cfg.bot_name else "NovaDev 智能研发助手"
    )
    should_dm = req.send_test_dm_to_me if req is not None else send_test_dm_to_me

    cli = FeishuAppClient(tenant_id=current_user.tenant_id, app_id=resolved_app_id, app_secret=resolved_secret)
    try:
        tok = await cli.get_tenant_access_token()
    except Exception as exc:
        return {
            "ok": False,
            "token_acquired": False,
            "private_dm_sent": False,
            "detail": f"凭证校验失败：{exc}",
        }

    dm_sent = False
    dm_warning: str | None = None
    if should_dm:
        bind = (
            await db.execute(
                select(AIUserImBinding).where(
                    AIUserImBinding.tenant_id == current_user.tenant_id,
                    AIUserImBinding.channel == "feishu",
                    AIUserImBinding.user_id == current_user.id,
                )
            )
        ).scalars().first()
        if bind and bind.open_id:
            try:
                await cli.send_private_text(
                    bind.open_id,
                    f"✅ [{bot_name}] 独立飞书自建应用 1v1 私聊连通性测试成功！（仅您本人可见）",
                )
                dm_sent = True
            except Exception as dm_exc:
                dm_warning = f"App 凭证有效，但发送 1v1 测试私聊失败（请检查机器人消息权限或应用可见范围）：{dm_exc}"

    return {
        "ok": True,
        "token_acquired": bool(tok),
        "private_dm_sent": dm_sent,
        "warning": dm_warning,
        "detail": (
            "飞书应用凭证验证成功，并已向您发送 1v1 测试私聊"
            if dm_sent
            else (
                dm_warning
                or "飞书应用凭证验证成功（当前管理员尚未绑定飞书 open_id，未发送测试私聊）"
            )
        ),
    }


# ===================== 管理员独占：用户飞书 open_id 绑定与自动匹配 =====================


@router.get("/feishu/bindings")
async def list_feishu_user_bindings(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """列出租户内所有平台用户及其飞书 1v1 绑定状态"""
    _require_im_admin(current_user)
    users = (
        await db.execute(
            select(User).where(User.tenant_id == current_user.tenant_id, User.is_deleted.is_(False))
        )
    ).scalars().all()
    bindings = {
        b.user_id: b
        for b in (
            await db.execute(
                select(AIUserImBinding).where(
                    AIUserImBinding.tenant_id == current_user.tenant_id,
                    AIUserImBinding.channel == "feishu",
                )
            )
        ).scalars().all()
    }
    out = []
    for u in users:
        b = bindings.get(u.id)
        out.append(
            {
                "user_id": str(u.id),
                "username": u.username,
                "full_name": u.full_name,
                "email": u.email,
                "mobile": u.mobile,
                "is_shadow_email": bool(u.email and u.email.endswith("@webtmux.shadow")),
                "bound": b is not None,
                "open_id": b.open_id if b else None,
                "display_name": b.display_name if b else None,
                "bind_method": b.bind_method if b else None,
                "notify_enabled": b.notify_enabled if b else True,
            }
        )
    return out


@router.put("/feishu/bindings")
async def upsert_manual_feishu_binding(
    req: ManualBindingReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """管理员手工绑定（可直接填 open_id，或填真实企业邮箱/手机号由飞书通讯录实时反查 open_id）"""
    _require_im_admin(current_user)
    target_user = (
        await db.execute(
            select(User).where(User.id == req.user_id, User.tenant_id == current_user.tenant_id)
        )
    ).scalars().first()
    if not target_user:
        raise HTTPException(status_code=404, detail="目标平台用户不存在")

    resolved_open_id = (req.open_id or "").strip()
    if not resolved_open_id:
        cli = await load_tenant_feishu_client(db, current_user.tenant_id)
        if cli is None:
            raise HTTPException(status_code=400, detail="请先启用并配置飞书自建应用，或直接输入员工飞书 open_id")
        lookup = await cli.batch_get_open_ids(
            emails=[req.email] if req.email else None,
            mobiles=[req.mobile] if req.mobile else None,
        )
        if req.email and req.email.strip().lower() in lookup:
            resolved_open_id = lookup[req.email.strip().lower()]
        elif req.mobile and req.mobile.strip() in lookup:
            resolved_open_id = lookup[req.mobile.strip()]
        if not resolved_open_id:
            raise HTTPException(status_code=404, detail="未能在飞书通讯录中匹配到该邮箱或手机号对应的活跃员工")

    # 同步修补用户真实邮箱/手机号，消除 @webtmux.shadow 占位符
    if req.email and not req.email.endswith("@webtmux.shadow"):
        target_user.email = req.email.strip()
    if req.mobile:
        target_user.mobile = req.mobile.strip()

    bind = (
        await db.execute(
            select(AIUserImBinding).where(
                AIUserImBinding.tenant_id == current_user.tenant_id,
                AIUserImBinding.channel == "feishu",
                AIUserImBinding.user_id == target_user.id,
            )
        )
    ).scalars().first()
    if bind is None:
        bind = AIUserImBinding(
            tenant_id=current_user.tenant_id,
            user_id=target_user.id,
            channel="feishu",
        )
        db.add(bind)

    bind.open_id = resolved_open_id
    bind.display_name = req.display_name or target_user.full_name or target_user.username
    bind.bind_method = "manual"
    bind.bound_by_id = current_user.id
    bind.notify_enabled = req.notify_enabled
    from app.modules.ai_platform.governance.api import write_ai_audit_log

    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="feishu.binding_updated",
        target_type="user",
        target_id=str(target_user.id),
        summary=f"手工绑定成员 {target_user.username} 的飞书账号",
    )
    await db.commit()
    return {"bound": True, "user_id": str(target_user.id), "open_id": bind.open_id, "bind_method": "manual"}


@router.post("/feishu/bindings/automatch")
async def automatch_feishu_bindings(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """
    一键扫描未绑定用户，按真实邮箱和手机号调飞书通讯录批量匹配 open_id。
    严格遵守：永不覆盖管理员手工（`bind_method='manual'`）锁定的绑定记录。
    """
    _require_im_admin(current_user)
    cli = await load_tenant_feishu_client(db, current_user.tenant_id)
    if cli is None:
        raise HTTPException(status_code=400, detail="请先启用并保存飞书自建应用配置")

    users = (
        await db.execute(
            select(User).where(
                User.tenant_id == current_user.tenant_id,
                User.is_active.is_(True),
                User.is_deleted.is_(False),
            )
        )
    ).scalars().all()
    existing_by_uid = {
        b.user_id: b
        for b in (
            await db.execute(
                select(AIUserImBinding).where(
                    AIUserImBinding.tenant_id == current_user.tenant_id,
                    AIUserImBinding.channel == "feishu",
                )
            )
        ).scalars().all()
    }
    used_open_ids = {b.open_id for b in existing_by_uid.values()}

    candidates = [
        u for u in users if u.id not in existing_by_uid or existing_by_uid[u.id].bind_method != "manual"
    ]
    emails = [u.email for u in candidates if u.email and not u.email.endswith("@webtmux.shadow")]
    mobiles = [u.mobile for u in candidates if u.mobile]

    try:
        lookup = await cli.batch_get_open_ids(emails=emails, mobiles=mobiles)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"调用飞书通讯录接口失败（请确认已开启通讯录权限并发布应用）：{exc}")
    matched_count = 0
    skipped_shadow = 0

    for u in candidates:
        if u.email and u.email.endswith("@webtmux.shadow") and not u.mobile:
            skipped_shadow += 1
            continue
        oid = None
        if u.email and u.email.strip().lower() in lookup:
            oid = lookup[u.email.strip().lower()]
        elif u.mobile and u.mobile.strip() in lookup:
            oid = lookup[u.mobile.strip()]

        if not oid or (oid in used_open_ids and (u.id not in existing_by_uid or existing_by_uid[u.id].open_id != oid)):
            continue

        bind = existing_by_uid.get(u.id)
        if bind is None:
            bind = AIUserImBinding(tenant_id=current_user.tenant_id, user_id=u.id, channel="feishu")
            db.add(bind)
        bind.open_id = oid
        bind.display_name = u.full_name or u.username
        bind.bind_method = "auto"
        bind.bound_by_id = current_user.id
        used_open_ids.add(oid)
        matched_count += 1

    await db.commit()
    return {
        "scanned": len(candidates),
        "matched": matched_count,
        "skipped_shadow_email_without_mobile": skipped_shadow,
    }


@router.delete("/feishu/bindings/{target_user_id}")
async def delete_feishu_binding(
    target_user_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    _require_im_admin(current_user)
    bind = (
        await db.execute(
            select(AIUserImBinding).where(
                AIUserImBinding.tenant_id == current_user.tenant_id,
                AIUserImBinding.channel == "feishu",
                AIUserImBinding.user_id == target_user_id,
            )
        )
    ).scalars().first()
    if not bind:
        raise HTTPException(status_code=404, detail="绑定记录不存在")
    await db.delete(bind)
    from app.modules.ai_platform.governance.api import write_ai_audit_log

    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="feishu.binding_deleted",
        target_type="user",
        target_id=str(target_user_id),
        summary=f"解除用户 {target_user_id} 的飞书绑定",
    )
    await db.commit()
    return {"deleted": True}


@router.post("/feishu/reminders/trigger")
async def manual_trigger_reminders(
    kind: str = Query(default="daily_digest", pattern="^(daily_digest|due_scan)$"),
    current_user: User = Depends(get_current_active_user),
):
    """管理员手动触发一次每日个人汇总或逾期提醒扫描（便于验收测试）"""
    _require_im_admin(current_user)
    if kind == "daily_digest":
        sent = await run_daily_personal_digest(force=True)
    else:
        sent = await run_due_reminders_scan()
    return {"kind": kind, "sent_count": sent}


# ===================== 个人接口：绑定状态、通知偏好与飞书文档个人 OAuth =====================


@router.get("/feishu/my-binding")
async def get_my_feishu_binding(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    bind = (
        await db.execute(
            select(AIUserImBinding).where(
                AIUserImBinding.tenant_id == current_user.tenant_id,
                AIUserImBinding.channel == "feishu",
                AIUserImBinding.user_id == current_user.id,
            )
        )
    ).scalars().first()
    doc_tok = (
        await db.execute(
            select(AIFeishuUserToken).where(
                AIFeishuUserToken.tenant_id == current_user.tenant_id,
                AIFeishuUserToken.user_id == current_user.id,
            )
        )
    ).scalars().first()
    return {
        "bound": bind is not None,
        "open_id_masked": f"{bind.open_id[:8]}****" if bind and bind.open_id else None,
        "display_name": bind.display_name if bind else None,
        "notify_enabled": bind.notify_enabled if bind else False,
        "preference_overrides": (bind.preference_overrides or {}) if bind else {},
        "doc_oauth_authorized": doc_tok is not None,
        "doc_oauth_expires_at": doc_tok.expires_at.isoformat() if doc_tok else None,
    }


@router.put("/feishu/my-binding/preferences")
async def update_my_im_preferences(
    req: MyImPreferenceReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    bind = (
        await db.execute(
            select(AIUserImBinding).where(
                AIUserImBinding.tenant_id == current_user.tenant_id,
                AIUserImBinding.channel == "feishu",
                AIUserImBinding.user_id == current_user.id,
            )
        )
    ).scalars().first()
    if not bind:
        raise HTTPException(status_code=400, detail="请先联系管理员完成飞书账号绑定")
    bind.notify_enabled = req.notify_enabled
    bind.preference_overrides = req.preference_overrides
    await db.commit()
    return {"saved": True}


@router.post("/feishu/docs/authorize/start")
async def start_feishu_doc_oauth(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    cli = await load_tenant_feishu_client(db, current_user.tenant_id)
    if cli is None:
        raise HTTPException(status_code=400, detail="平台尚未启用飞书自建应用")
    raw_state = secrets.token_urlsafe(24)
    state_hash = hashlib.sha256(raw_state.encode("utf-8")).hexdigest()
    _OAUTH_STATES[state_hash] = (current_user.id, current_user.tenant_id, time.time() + 600)
    redirect_uri = f"{settings.public_base_url.rstrip('/')}/api/v1/ai-platform/im/feishu/docs/authorize/callback"
    return {"authorize_url": cli.build_doc_oauth_authorize_url(redirect_uri=redirect_uri, state=raw_state)}


@router.get("/feishu/docs/authorize/callback")
async def feishu_doc_oauth_callback(
    code: str,
    state: str,
    db: AsyncSession = Depends(get_async_session),
):
    state_hash = hashlib.sha256(state.encode("utf-8")).hexdigest()
    entry = _OAUTH_STATES.pop(state_hash, None)
    if entry is None or entry[2] < time.time():
        raise HTTPException(status_code=400, detail="OAuth 授权会话不存在或已超时，请重新发起授权")
    user_id, tenant_id, _ = entry
    cli = await load_tenant_feishu_client(db, tenant_id)
    if cli is None:
        raise HTTPException(status_code=400, detail="飞书应用未启用")

    tok_data = await cli.exchange_doc_oauth_code(code)
    acc = tok_data.get("access_token") or ""
    ref = tok_data.get("refresh_token") or ""
    if not acc:
        raise HTTPException(status_code=400, detail="未获取到有效飞书用户令牌")

    aad_acc = build_aad(tenant_id, "ai_feishu_user_tokens", user_id, "access")
    aad_ref = build_aad(tenant_id, "ai_feishu_user_tokens", user_id, "refresh")
    now = datetime.now(timezone.utc)

    rec = (
        await db.execute(
            select(AIFeishuUserToken).where(
                AIFeishuUserToken.tenant_id == tenant_id,
                AIFeishuUserToken.user_id == user_id,
            )
        )
    ).scalars().first()
    if rec is None:
        rec = AIFeishuUserToken(tenant_id=tenant_id, user_id=user_id, access_token_enc="", refresh_token_enc="", expires_at=now)
        db.add(rec)
    rec.access_token_enc = encrypt_secret(acc, aad=aad_acc)
    rec.refresh_token_enc = encrypt_secret(ref, aad=aad_ref)
    rec.expires_at = now + timedelta(seconds=int(tok_data.get("expires_in") or 7000))
    if tok_data.get("refresh_expires_in"):
        rec.refresh_expires_at = now + timedelta(seconds=int(tok_data["refresh_expires_in"]))
    rec.scopes = str(tok_data.get("scope") or "")
    await db.commit()
    return {"authorized": True, "message": "飞书个人文档读取授权已完成，您可以关闭此窗口返回 NovaDev。"}


@router.delete("/feishu/docs/authorize")
async def revoke_feishu_doc_oauth(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    rec = (
        await db.execute(
            select(AIFeishuUserToken).where(
                AIFeishuUserToken.tenant_id == current_user.tenant_id,
                AIFeishuUserToken.user_id == current_user.id,
            )
        )
    ).scalars().first()
    if rec:
        await db.delete(rec)
        await db.commit()
    return {"revoked": True}


# ===================== 入站 HTTP Webhook / 卡片回调（免 JWT，按飞书签名/Token 校验） =====================


@router.post("/feishu/webhook")
async def feishu_inbound_webhook_endpoint(request: Request):
    """兼容飞书 HTTP 事件回调与卡片回调（支持 Encrypt Key 解密与 url_verification challenge）"""
    raw_bytes = await request.body()
    payload: dict[str, Any] = await request.json()

    async with async_session_factory() as db:
        cfg = (
            await db.execute(select(FeishuIntegrationConfig).where(FeishuIntegrationConfig.enabled.is_(True)))
        ).scalars().first()
        tenant_id = cfg.tenant_id if cfg else uuid.UUID("00000000-0000-0000-0000-000000000000")
        cli = await load_tenant_feishu_client(db, tenant_id) if cfg else None

    if "encrypt" in payload:
        if not cli or not cli.encrypt_key:
            raise HTTPException(status_code=400, detail="收到加密回调但未配置飞书 Encrypt Key")
        sig = request.headers.get("X-Lark-Signature") or ""
        ts = request.headers.get("X-Lark-Request-Timestamp") or ""
        nonce = request.headers.get("X-Lark-Request-Nonce") or ""
        if sig and not verify_feishu_signature(ts, nonce, cli.encrypt_key, raw_bytes, sig):
            raise HTTPException(status_code=401, detail="飞书回调签名校验失败")
        payload = decrypt_feishu_callback_encrypt(payload["encrypt"], cli.encrypt_key)

    if payload.get("type") == "url_verification" or "challenge" in payload:
        return {"challenge": payload.get("challenge")}

    ev_type = ((payload.get("header") or {}).get("event_type")) or ""
    if ev_type == "card.action.trigger" or "action" in payload:
        return await dispatch_feishu_card_action(tenant_id, payload)
    if ev_type == "im.message.receive_v1":
        await dispatch_feishu_inbound_message(tenant_id, payload)
        return {"ok": True}

    return {"ok": True}
