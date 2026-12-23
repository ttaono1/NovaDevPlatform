"""
平台统一无状态 JSON-RPC 2.0 over HTTP MCP 服务端
挂载路径：
- `POST /api/v1/mcp`（供 Claude 会话台 `--mcp-config`、内联 `novadev` 子 Agent 及个人终端 `claude` 直接调用）
- `/api/v1/ai-platform/mcp/tokens*`（个人终端 90 天 `wtx_` MCP 令牌自助签发与吊销）

安全与治理保障：
1. 双类专用令牌鉴权：
   - `clm_`：24h 会话令牌（绑定Claude 会话 ID，删会话级联失效）
   - `wtx_`：90 天个人终端令牌（仅限 `scope=mcp`）
   - 同时兼容短期 `tpsess_` 与平台登录 JWT
2. 每次 `tools/call` 实时重查数据库验证用户 `is_active`、RBAC 角色与项目可见性；CLI 侧审批绝不绕过服务端权限。
3. 三态工具策略过滤（`allow` / `ask` / `deny`）+ 分桶限流（只读 120 次/分钟，写操作 30 次/分钟）。
"""

from __future__ import annotations

import secrets
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import desc, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_active_user
from app.core.crypto import generate_opaque_token, hash_token, verify_short_lived_session_token
from app.core.database import get_async_session
from app.core.security import decode_access_token
from app.models.user import User
from app.modules.ai_platform.adapters.testops_tools import (
     PLATFORM_TOOLS,
    JobWorkingMemory,
    invoke_platform_tool,
)
from app.modules.ai_platform.models.assistant import AIMcpToken

mcp_rpc_router = APIRouter(tags=["Platform Unified MCP"])
mcp_admin_router = APIRouter(prefix="/mcp", tags=["AI Platform MCP Tokens"])

# 内存滑动窗口限流器：(user_id, bucket_kind) -> timestamps
_RATE_BUCKETS: dict[tuple[uuid.UUID, str], list[float]] = {}
READ_LIMIT_PER_MIN = 120
WRITE_LIMIT_PER_MIN = 30


@dataclass
class McpAuthenticatedCaller:
    user: User
    token_kind: str  # "session" | "personal_terminal" | "jwt"
    token_prefix: str
    bound_session_id: uuid.UUID | None = None
    policy_overrides: dict[str, str] = field(default_factory=dict)


def _check_mcp_rate_limit(user_id: uuid.UUID, is_write: bool) -> bool:
    kind = "write" if is_write else "read"
    cap = WRITE_LIMIT_PER_MIN if is_write else READ_LIMIT_PER_MIN
    now = time.monotonic()
    key = (user_id, kind)
    arr = [ts for ts in _RATE_BUCKETS.get(key, []) if now - ts < 60.0]
    if len(arr) >= cap:
        _RATE_BUCKETS[key] = arr
        return False
    arr.append(now)
    _RATE_BUCKETS[key] = arr
    return True


async def authenticate_mcp_caller(request: Request, db: AsyncSession) -> McpAuthenticatedCaller:
    auth = (request.headers.get("Authorization") or "").strip()
    raw_tok = auth[7:].strip() if auth.lower().startswith("bearer ") else (request.headers.get("x-mcp-token") or "").strip()
    if not raw_tok:
        raise HTTPException(status_code=401, detail="Missing MCP Bearer token")

    # 1. clm_ 会话令牌 或 wtx_ 个人终端令牌
    if raw_tok.startswith(("clm_", "wtx_")):
        digest = hash_token(raw_tok)
        rec = (await db.execute(select(AIMcpToken).where(AIMcpToken.token_hash == digest))).scalars().first()
        if rec is None or not rec.is_active:
            raise HTTPException(status_code=401, detail="MCP token invalid or revoked")
        now = datetime.now(timezone.utc)
        if rec.expires_at < now:
            raise HTTPException(status_code=401, detail="MCP token expired")

        user = (
            await db.execute(select(User).where(User.id == rec.user_id).options(selectinload(User.groups)))
        ).scalars().first()
        if user is None or not user.is_active:
            raise HTTPException(status_code=401, detail="MCP caller account disabled")

        await db.execute(update(AIMcpToken).where(AIMcpToken.id == rec.id).values(last_used_at=now))
        await db.commit()
        return McpAuthenticatedCaller(
            user=user,
            token_kind=rec.token_kind,
            token_prefix=rec.token_prefix,
            bound_session_id=rec.bound_claude_session_id,
            policy_overrides=dict(rec.tool_policy_overrides or {}),
        )

    # 2. tpsess_ 短期会话签名令牌
    if raw_tok.startswith("tpsess_"):
        payload = verify_short_lived_session_token(raw_tok)
        if not payload:
            raise HTTPException(status_code=401, detail="Session token expired")
        user = (
            await db.execute(
                select(User).where(User.id == uuid.UUID(payload["uid"])).options(selectinload(User.groups))
            )
        ).scalars().first()
        if user is None or not user.is_active:
            raise HTTPException(status_code=401, detail="User inactive")
        return McpAuthenticatedCaller(user=user, token_kind="session", token_prefix="tpsess")

    # 3. 平台登录 JWT
    jwt_payload = decode_access_token(raw_tok)
    if jwt_payload and jwt_payload.get("sub"):
        user = (
            await db.execute(
                select(User).where(User.id == uuid.UUID(str(jwt_payload["sub"]))).options(selectinload(User.groups))
            )
        ).scalars().first()
        if user and user.is_active:
            return McpAuthenticatedCaller(user=user, token_kind="jwt", token_prefix="jwt")

    raise HTTPException(status_code=401, detail="Unrecognized MCP token")


def _jsonrpc_ok(rpc_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rpc_id, "result": result}


def _jsonrpc_err(rpc_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": code, "message": message}}


@mcp_rpc_router.post("/mcp")
async def unified_http_mcp_endpoint(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_async_session),
):
    """标准 JSON-RPC 2.0 over HTTP MCP 入口（Server Name: `novadev`）"""
    caller = await authenticate_mcp_caller(request, db)
    body = await request.json()
    rpc_id = body.get("id")
    method = str(body.get("method") or "")
    params = body.get("params") or {}

    if method == "initialize":
        mcp_sess_id = f"mcps_{secrets.token_hex(12)}"
        response.headers["Mcp-Session-Id"] = mcp_sess_id
        return _jsonrpc_ok(
            rpc_id,
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "novadev", "version": "1.0.0"},
            },
        )

    if method in ("notifications/initialized", "notifications/cancelled"):
        return Response(status_code=status.HTTP_202_ACCEPTED)

    if method == "ping":
        return _jsonrpc_ok(rpc_id, {})

    if method == "tools/list":
        from app.modules.ai_platform.governance.policy_engine import load_user_policy

        user_pol = await load_user_policy(db, caller.user.tenant_id, caller.user.id)
        admin_mcp_pol = (user_pol.platform_mcp_policies if user_pol and isinstance(user_pol.platform_mcp_policies, dict) else {})
        tools_out = []
        for tname in sorted(PLATFORM_TOOLS.keys()):
            tdef = PLATFORM_TOOLS[tname]
            eff_policy = admin_mcp_pol.get(tname) or caller.policy_overrides.get(tname, tdef.default_policy)
            if eff_policy == "deny":
                continue
            tools_out.append(
                {
                    "name": tdef.name,
                    "description": tdef.description,
                    "inputSchema": tdef.input_schema,
                }
            )
        return _jsonrpc_ok(rpc_id, {"tools": tools_out})

    if method == "tools/call":
        tool_name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        tdef = PLATFORM_TOOLS.get(tool_name)
        if tdef is None:
            return _jsonrpc_err(rpc_id, -32602, f"Unknown tool: {tool_name}")

        from app.modules.ai_platform.governance.policy_engine import load_user_policy

        user_pol = await load_user_policy(db, caller.user.tenant_id, caller.user.id)
        admin_mcp_pol = (user_pol.platform_mcp_policies if user_pol and isinstance(user_pol.platform_mcp_policies, dict) else {})
        eff_policy = admin_mcp_pol.get(tool_name) or caller.policy_overrides.get(tool_name, tdef.default_policy)
        if eff_policy == "deny":
            from app.modules.ai_platform.governance.api import write_ai_audit_log

            await write_ai_audit_log(
                db,
                tenant_id=caller.user.tenant_id,
                actor=caller.user,
                event_type="mcp.policy_blocked",
                target_type="mcp_tool",
                target_id=tool_name,
                action_result="denied",
                summary=f"策略拦截：禁止调用平台 MCP 工具 {tool_name}",
            )
            await db.commit()
            return _jsonrpc_ok(
                rpc_id,
                {
                    "isError": True,
                    "content": [{"type": "text", "text": f"策略拦截：当前账号/会话已禁止调用工具 {tool_name}"}],
                },
            )

        if not _check_mcp_rate_limit(caller.user.id, is_write=tdef.is_write):
            return _jsonrpc_ok(
                rpc_id,
                {
                    "isError": True,
                    "content": [{"type": "text", "text": "触发 MCP 调用速率限制，请稍后重试"}],
                },
            )

        mem = JobWorkingMemory(surface="mcp")
        try:
            rendered = await invoke_platform_tool(
                db,
                user=caller.user,
                tool_name=tool_name,
                arguments=arguments,
                memory=mem,
            )
            return _jsonrpc_ok(
                rpc_id,
                {"isError": False, "content": [{"type": "text", "text": rendered}]},
            )
        except PermissionError as perm_err:
            return _jsonrpc_ok(
                rpc_id,
                {"isError": True, "content": [{"type": "text", "text": f"权限拒绝: {perm_err}"}]},
            )
        except Exception as exc:
            return _jsonrpc_ok(
                rpc_id,
                {"isError": True, "content": [{"type": "text", "text": f"工具执行异常: {exc}"}]},
            )

    return _jsonrpc_err(rpc_id, -32601, f"Method not found: {method}")


# ===================== 个人终端 MCP 令牌（`wtx_`）与会话 MCP 令牌（`clm_`）管理 =====================


class PersonalMcpTokenCreateReq(BaseModel):
    name: str = Field(default="个人终端 Claude MCP 令牌", min_length=1, max_length=100)
    expires_days: int = Field(default=90, ge=1, le=365)


async def issue_claude_session_mcp_token(
    db: AsyncSession,
    *,
    user: User,
    claude_session_id: uuid.UUID,
    policy_overrides: dict[str, str] | None = None,
) -> str:
    """为Claude 会话台 Web 会话签发 24h 短期 `clm_` MCP 令牌（仅传给 Host Agent 写入 0600 临时配置）"""
    raw, prefix, digest = generate_opaque_token("clm")
    rec = AIMcpToken(
        tenant_id=user.tenant_id,
        user_id=user.id,
        name=f"session:{str(claude_session_id)[:8]}",
        token_kind="session",
        token_prefix=prefix,
        token_hash=digest,
        bound_claude_session_id=claude_session_id,
        tool_policy_overrides=policy_overrides or {},
        is_active=True,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=24),
    )
    db.add(rec)
    await db.commit()
    return raw


@mcp_admin_router.get("/tokens")
async def list_my_personal_mcp_tokens(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    rows = (
        await db.execute(
            select(AIMcpToken)
            .where(
                AIMcpToken.tenant_id == current_user.tenant_id,
                AIMcpToken.user_id == current_user.id,
                AIMcpToken.token_kind == "personal_terminal",
            )
            .order_by(desc(AIMcpToken.created_at))
        )
    ).scalars().all()
    return [
        {
            "id": str(r.id),
            "name": r.name,
            "token_prefix": r.token_prefix,
            "token_masked": f"{r.token_prefix}_****",
            "is_active": r.is_active,
            "expires_at": r.expires_at.isoformat(),
            "last_used_at": r.last_used_at.isoformat() if r.last_used_at else None,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


@mcp_admin_router.post("/tokens", status_code=status.HTTP_201_CREATED)
async def create_my_personal_mcp_token(
    req: PersonalMcpTokenCreateReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """签发 90 天有效期的 `wtx_` 个人终端 MCP 令牌（明文仅回显一次）"""
    raw, prefix, digest = generate_opaque_token("wtx")
    rec = AIMcpToken(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        name=req.name.strip(),
        token_kind="personal_terminal",
        token_prefix=prefix,
        token_hash=digest,
        is_active=True,
        expires_at=datetime.now(timezone.utc) + timedelta(days=req.expires_days),
    )
    db.add(rec)
    from app.modules.ai_platform.governance.api import write_ai_audit_log

    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="mcp_token.created",
        target_type="mcp_token",
        target_id=str(rec.id),
        summary=f"签发个人终端 MCP 令牌「{rec.name}」（{prefix}_****，有效期 {req.expires_days} 天）",
    )
    await db.commit()
    await db.refresh(rec)
    return {
        "id": str(rec.id),
        "name": rec.name,
        "token_prefix": rec.token_prefix,
        "mcp_token": raw,
        "once": True,
        "expires_at": rec.expires_at.isoformat(),
    }


@mcp_admin_router.delete("/tokens/{token_id}")
async def revoke_my_personal_mcp_token(
    token_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    rec = (
        await db.execute(
            select(AIMcpToken).where(AIMcpToken.id == token_id, AIMcpToken.user_id == current_user.id)
        )
    ).scalars().first()
    if not rec:
        raise HTTPException(status_code=404, detail="MCP 令牌不存在")
    tok_name = rec.name
    await db.delete(rec)
    from app.modules.ai_platform.governance.api import write_ai_audit_log

    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="mcp_token.revoked",
        target_type="mcp_token",
        target_id=str(token_id),
        summary=f"吊销个人终端 MCP 令牌「{tok_name}」",
    )
    await db.commit()
    return {"revoked": True}
