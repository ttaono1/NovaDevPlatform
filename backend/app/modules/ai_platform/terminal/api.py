"""
多服务器多标签个人隔离 Web 终端 API（30s 一次性票据 + WebSocket 双向 PTY 代理）
挂载前缀：`/api/v1/ai-platform/terminal`
"""

from __future__ import annotations

import asyncio
import base64
import json
import secrets
import time
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect, status
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.core.database import async_session_factory, get_async_session
from app.core.redis import redis_client
from app.models.user import User
from app.modules.ai_platform.host.hub import host_agent_hub
from app.modules.ai_platform.models.gateway import AIUserProfile
from app.modules.ai_platform.models.host import AIServer, AITerminalSession, AIUserHostMapping

router = APIRouter(prefix="/terminal", tags=["AI Platform Web Terminal"])

MAX_TABS_PER_USER_SERVER = 8
TICKET_TTL_SECONDS = 30.0

# 一次性终端建连票据（优先 Redis SETEX/GETDEL 实现多 Worker 共享；Redis 不可达时自动降级本地内存）
_ONE_TIME_TICKETS_FALLBACK: dict[str, tuple[uuid.UUID, uuid.UUID, float]] = {}


async def _store_one_time_ticket(ticket: str, sess_id: uuid.UUID, user_id: uuid.UUID) -> None:
    payload = json.dumps({"sid": str(sess_id), "uid": str(user_id)})
    try:
        await redis_client.setex(f"ai:term_ticket:{ticket}", int(TICKET_TTL_SECONDS), payload)
        return
    except Exception:
        pass
    now_mono = time.monotonic()
    for k, (_, _, exp) in list(_ONE_TIME_TICKETS_FALLBACK.items()):
        if exp < now_mono:
            _ONE_TIME_TICKETS_FALLBACK.pop(k, None)
    _ONE_TIME_TICKETS_FALLBACK[ticket] = (sess_id, user_id, now_mono + TICKET_TTL_SECONDS)


async def _consume_one_time_ticket(ticket: str) -> tuple[uuid.UUID, uuid.UUID] | None:
    key = f"ai:term_ticket:{ticket}"
    try:
        raw = await redis_client.get(key)
        if raw:
            await redis_client.delete(key)
            obj = json.loads(raw)
            return uuid.UUID(obj["sid"]), uuid.UUID(obj["uid"])
    except Exception:
        pass
    entry = _ONE_TIME_TICKETS_FALLBACK.pop(ticket, None)
    if entry is None or entry[2] < time.monotonic():
        return None
    return entry[0], entry[1]


class TerminalSessionCreateReq(BaseModel):
    server_id: uuid.UUID
    title: str = Field(default="终端", max_length=120)
    cwd: str | None = None
    cols: int = Field(default=120, ge=20, le=500)
    rows: int = Field(default=36, ge=5, le=200)


class TerminalSessionUpdateReq(BaseModel):
    title: str = Field(..., min_length=1, max_length=120)


class TerminalTicketReq(BaseModel):
    terminal_session_id: uuid.UUID


@router.get("/sessions")
async def list_my_terminal_sessions(
    server_id: uuid.UUID | None = Query(default=None),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    stmt = (
        select(AITerminalSession)
        .where(
            AITerminalSession.tenant_id == current_user.tenant_id,
            AITerminalSession.user_id == current_user.id,
            AITerminalSession.status == "active",
        )
        .order_by(AITerminalSession.created_at)
    )
    if server_id:
        stmt = stmt.where(AITerminalSession.server_id == server_id)
    rows = (await db.execute(stmt)).scalars().all()
    return [r.to_dict() for r in rows]


@router.post("/sessions", status_code=status.HTTP_201_CREATED)
async def create_terminal_session(
    req: TerminalSessionCreateReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    prof = (
        await db.execute(
            select(AIUserProfile).where(
                AIUserProfile.tenant_id == current_user.tenant_id,
                AIUserProfile.user_id == current_user.id,
            )
        )
    ).scalars().first()
    if prof and not prof.terminal_enabled:
        raise HTTPException(status_code=403, detail="当前账号的 Web 终端权限已被管理员禁用")

    srv = (
        await db.execute(
            select(AIServer).where(AIServer.id == req.server_id, AIServer.tenant_id == current_user.tenant_id)
        )
    ).scalars().first()
    if srv is None or not srv.enabled:
        raise HTTPException(status_code=404, detail="目标执行服务器不存在或已停用")

    from app.modules.ai_platform.governance.policy_engine import check_server_access_allowed

    await check_server_access_allowed(db, user=current_user, server=srv)

    mapping = (
        await db.execute(
            select(AIUserHostMapping).where(
                AIUserHostMapping.tenant_id == current_user.tenant_id,
                AIUserHostMapping.user_id == current_user.id,
                AIUserHostMapping.server_id == req.server_id,
                AIUserHostMapping.status == "active",
            )
        )
    ).scalars().first()
    if not mapping:
        raise HTTPException(status_code=403, detail="您尚未在该服务器开通个人 Linux 账号")

    active_cnt = (
        await db.execute(
            select(func.count(AITerminalSession.id)).where(
                AITerminalSession.user_id == current_user.id,
                AITerminalSession.server_id == req.server_id,
                AITerminalSession.status == "active",
            )
        )
    ).scalar_one()
    if int(active_cnt or 0) >= MAX_TABS_PER_USER_SERVER:
        raise HTTPException(status_code=429, detail=f"单台服务器最多同时开启 {MAX_TABS_PER_USER_SERVER} 个终端标签")

    cwd = (req.cwd or "").strip() or mapping.home_dir
    home_norm = mapping.home_dir.rstrip("/")
    if not (cwd == home_norm or cwd.startswith(home_norm + "/")) or ".." in cwd.split("/"):
        cwd = mapping.home_dir

    existing_titles = {
        str(r[0] or "").strip()
        for r in (
            await db.execute(
                select(AITerminalSession.title).where(
                    AITerminalSession.user_id == current_user.id,
                    AITerminalSession.server_id == req.server_id,
                    AITerminalSession.status == "active",
                )
            )
        ).all()
    }
    raw_title = (req.title or "").strip()
    if not raw_title or raw_title in existing_titles:
        import re as _re

        max_idx = 0
        for t in existing_titles:
            m = _re.match(r"^终端\s*(\d+)$", t)
            if m:
                max_idx = max(max_idx, int(m.group(1)))
        cand_idx = max(max_idx + 1, 1)
        while f"终端 {cand_idx}" in existing_titles:
            cand_idx += 1
        final_title = f"终端 {cand_idx}"
    else:
        final_title = raw_title

    sess_id = uuid.uuid4()
    tmux_name = f"tp_{mapping.linux_username}_{str(sess_id)[:8]}"
    sess = AITerminalSession(
        id=sess_id,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        server_id=req.server_id,
        linux_username=mapping.linux_username,
        tmux_session_name=tmux_name,
        title=final_title,
        cwd=cwd,
        cols=req.cols,
        rows=req.rows,
        status="active",
        last_active_at=datetime.now(timezone.utc),
    )
    db.add(sess)
    from app.modules.ai_platform.governance.api import write_ai_audit_log

    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="terminal.session_created",
        target_type="terminal_session",
        target_id=str(sess.id),
        summary=f"开启 Web 终端「{sess.title}」（linux={mapping.linux_username}，cwd={cwd}）",
        detail={"server_id": str(req.server_id), "linux_username": mapping.linux_username, "cwd": cwd},
    )
    await db.commit()
    await db.refresh(sess)

    # 打开终端时自动增量同步勾选了「Web 终端 CLI」的平台 Skill 与子 Agent 到用户 ~/.claude/
    try:
        if await host_agent_hub.is_online_async(req.server_id):
            from app.modules.ai_platform.skills.api import build_terminal_platform_bundle_for_user

            bundle = await build_terminal_platform_bundle_for_user(
                db, tenant_id=current_user.tenant_id, user_id=current_user.id
            )
            await host_agent_hub.send_rpc(
                req.server_id,
                "config.sync_user_platform",
                {
                    "linux_username": mapping.linux_username,
                    "platform_skills": bundle["platform_skills"],
                    "platform_agents": bundle["platform_agents"],
                },
                timeout=8.0,
            )
    except Exception:
        pass

    return sess.to_dict()


@router.patch("/sessions/{terminal_session_id}")
async def rename_terminal_session(
    terminal_session_id: uuid.UUID,
    req: TerminalSessionUpdateReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """修改个人终端会话名称（同一服务器下不可重名）"""
    sess = (
        await db.execute(
            select(AITerminalSession).where(
                AITerminalSession.id == terminal_session_id,
                AITerminalSession.tenant_id == current_user.tenant_id,
                AITerminalSession.status == "active",
            )
        )
    ).scalars().first()
    if not sess:
        raise HTTPException(status_code=404, detail="终端会话不存在")
    if sess.user_id != current_user.id and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="无权修改他人终端")

    new_title = req.title.strip()
    if not new_title:
        raise HTTPException(status_code=400, detail="会话名称不能为空")

    dup = (
        await db.execute(
            select(AITerminalSession.id).where(
                AITerminalSession.user_id == sess.user_id,
                AITerminalSession.server_id == sess.server_id,
                AITerminalSession.status == "active",
                AITerminalSession.title == new_title,
                AITerminalSession.id != sess.id,
            )
        )
    ).first()
    if dup:
        raise HTTPException(status_code=400, detail=f"当前服务器已存在名为「{new_title}」的活跃会话，请换一个名称")

    sess.title = new_title
    await db.commit()
    await db.refresh(sess)
    return sess.to_dict()


@router.delete("/sessions/{terminal_session_id}")
async def close_terminal_session(
    terminal_session_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    sess = (
        await db.execute(
            select(AITerminalSession).where(
                AITerminalSession.id == terminal_session_id,
                AITerminalSession.tenant_id == current_user.tenant_id,
            )
        )
    ).scalars().first()
    if not sess:
        raise HTTPException(status_code=404, detail="终端会话不存在")
    if sess.user_id != current_user.id and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="无权关闭他人终端")

    sess.status = "closed"
    from app.modules.ai_platform.governance.api import write_ai_audit_log

    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="terminal.session_closed",
        target_type="terminal_session",
        target_id=str(sess.id),
        summary=f"关闭 Web 终端「{sess.title}」（linux={sess.linux_username}）",
    )
    await db.commit()
    if await host_agent_hub.is_online_async(sess.server_id):
        try:
            await host_agent_hub.send_fire_and_forget(
                sess.server_id,
                {
                    "type": "pty.close",
                    "pty_id": str(sess.id),
                    "linux_username": sess.linux_username,
                    "tmux_session_name": sess.tmux_session_name,
                    "kill_tmux": True,
                },
            )
        except Exception:
            pass
    return {"closed": True}


@router.post("/tickets")
async def issue_one_time_terminal_ws_ticket(
    req: TerminalTicketReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """签发 30 秒一次性终端 WebSocket 建连票据（避免 JWT 暴露在 URL / Nginx 访问日志中）"""
    sess = (
        await db.execute(
            select(AITerminalSession).where(
                AITerminalSession.id == req.terminal_session_id,
                AITerminalSession.user_id == current_user.id,
                AITerminalSession.status == "active",
            )
        )
    ).scalars().first()
    if not sess:
        raise HTTPException(status_code=404, detail="终端会话不存在或已关闭")
    if not await host_agent_hub.is_online_async(sess.server_id):
        raise HTTPException(status_code=503, detail="目标服务器 Host Agent 当前离线")

    ticket = f"tptkt_{secrets.token_urlsafe(24)}"
    await _store_one_time_ticket(ticket, sess.id, current_user.id)
    return {"ticket": ticket, "expires_in": int(TICKET_TTL_SECONDS)}


@router.websocket("/ws")
async def browser_terminal_ws_endpoint(
    ws: WebSocket,
    ticket: str = Query(...),
):
    """前端 xterm.js <-> Master <-> Host Agent PTY(tmux) 双向实时代理（多 Worker 安全）"""
    entry = await _consume_one_time_ticket(ticket)
    if entry is None:
        await ws.close(code=4401)
        return

    term_sess_id, user_id = entry
    async with async_session_factory() as db:
        sess = (
            await db.execute(
                select(AITerminalSession).where(
                    AITerminalSession.id == term_sess_id,
                    AITerminalSession.user_id == user_id,
                    AITerminalSession.status == "active",
                )
            )
        ).scalars().first()
        if sess is None or not await host_agent_hub.is_online_async(sess.server_id):
            await ws.close(code=4404)
            return
        server_id = sess.server_id
        linux_user = sess.linux_username
        tmux_name = sess.tmux_session_name
        cwd = sess.cwd
        cols, rows = sess.cols, sess.rows

    await ws.accept()
    pty_id = str(term_sess_id)
    out_q = host_agent_hub.subscribe_pty(pty_id)

    try:
        open_res = await host_agent_hub.send_rpc(
            server_id,
            "pty.open",
            {
                "pty_id": pty_id,
                "linux_username": linux_user,
                "tmux_session_name": tmux_name,
                "cwd": cwd,
                "cols": cols,
                "rows": rows,
            },
            timeout=15.0,
        )

        # 多端接入或刷新重连时，先将 128KB 历史屏幕与当前输入现场回放给当前浏览器
        replay_b64 = (open_res or {}).get("replay_b64") or ""
        if replay_b64:
            replay_bytes = base64.b64decode(replay_b64)
            await ws.send_text(json.dumps({"type": "output", "data": replay_bytes.decode("utf-8", errors="replace")}))

        async def _pump_agent_to_browser() -> None:
            while True:
                evt = await out_q.get()
                if evt["type"] == "output":
                    raw_bytes = base64.b64decode(evt["data_b64"])
                    await ws.send_text(json.dumps({"type": "output", "data": raw_bytes.decode("utf-8", errors="replace")}))
                elif evt["type"] == "exit":
                    await ws.send_text(json.dumps({"type": "exit", "code": evt.get("code", 0)}))
                    break

        pump_task = asyncio.create_task(_pump_agent_to_browser())
        try:
            while True:
                browser_msg = await ws.receive_text()
                msg_obj = json.loads(browser_msg)
                mtype = msg_obj.get("type")
                if mtype == "input":
                    data_str = str(msg_obj.get("data") or "")
                    await host_agent_hub.send_pty_input_bytes(server_id, pty_id, data_str.encode("utf-8"))
                elif mtype == "resize":
                    await host_agent_hub.send_fire_and_forget(
                        server_id,
                        {
                            "type": "pty.resize",
                            "pty_id": pty_id,
                            "cols": int(msg_obj.get("cols") or 120),
                            "rows": int(msg_obj.get("rows") or 36),
                        },
                    )
        except WebSocketDisconnect:
            pass
        finally:
            pump_task.cancel()
            # 断开前端连接时仅 detach PTY，不杀底层 tmux 会话，以便刷新重连恢复现场
            if await host_agent_hub.is_online_async(server_id):
                try:
                    await host_agent_hub.send_fire_and_forget(
                        server_id, {"type": "pty.close", "pty_id": pty_id, "kill_tmux": False}
                    )
                except Exception:
                    pass
    finally:
        host_agent_hub.unsubscribe_pty(pty_id, out_q)
