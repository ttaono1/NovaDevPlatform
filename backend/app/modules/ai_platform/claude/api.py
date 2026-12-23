"""
Claude 会话台全能会话、审批、配置隔离、分享、Worktree 与批量派发 REST/SSE API
挂载前缀：`/api/v1/ai-platform/claude`
"""

from __future__ import annotations

import base64
import re
import secrets
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import asc, desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.core.crypto import build_aad, decrypt_secret
from app.core.database import get_async_session
from app.models.user import User
from app.modules.ai_platform.claude import reconcile as _claude_reconcile  # noqa: F401  # 注册 Host Agent 重连对账钩子
from app.modules.ai_platform.claude.batch_service import (
    create_claude_batch_task_core,
    try_advance_batch_task,
)
from app.modules.ai_platform.claude.runtime import (
    decide_claude_approval,
    enqueue_and_dispatch_prompt,
    interrupt_claude_session_runtime,
    open_or_attach_claude_session,
    resolve_session_access,
    restart_claude_session_runtime,
    stream_claude_run_sse,
    try_steer_active_run,
)
from app.modules.ai_platform.host.hub import host_agent_hub
from app.modules.ai_platform.models.assistant import AIPlatformSetting
from app.modules.ai_platform.models.claude import (
    AIClaudeApproval,
    AIClaudeBatchItem,
    AIClaudeBatchTask,
    AIClaudeFeishuBinding,
    AIClaudeQueueItem,
    AIClaudeRun,
    AIClaudeRunEvent,
    AIClaudeSession,
    AIClaudeSessionConfigItem,
    AIClaudeSessionShare,
)
from app.modules.ai_platform.models.gateway import AIUserProfile
from app.modules.ai_platform.models.host import AIServer, AIUserGitCredential, AIUserHostMapping

router = APIRouter(prefix="/claude", tags=["AI Platform Claude Code"])

MAX_WORKTREES_PER_PARENT = 4
MAX_CLAUDE_ATTACHMENT_BYTES = 10 * 1024 * 1024  # 10MB 单附件上限
SLUG_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_\-]{0,48}$")


class ClaudeSessionCreateReq(BaseModel):
    server_id: uuid.UUID
    project_id: uuid.UUID | None = None
    title: str = Field(default="新 Claude 会话", max_length=200)
    work_dir: str | None = None
    repo_url: str | None = None
    repo_branch: str | None = None
    permission_mode: str = Field(default="manual", pattern="^(manual|accept_edits|auto)$")
    model: str | None = None
    subagent_view: str = Field(default="text", pattern="^(off|lifecycle|text|full)$")
    project_config_mode: str = Field(default="off", pattern="^(off|default)$")
    mcp_carrier_mode: str = Field(default="inherit", pattern="^(inherit|main|agent)$")
    custom_instructions: str = Field(default="", max_length=8000)


class ClaudeSessionUpdateReq(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    permission_mode: str | None = Field(default=None, pattern="^(manual|accept_edits|auto)$")
    model: str | None = None
    subagent_view: str | None = Field(default=None, pattern="^(off|lifecycle|text|full)$")
    project_config_mode: str | None = Field(default=None, pattern="^(off|default)$")
    mcp_carrier_mode: str | None = Field(default=None, pattern="^(inherit|main|agent)$")
    custom_instructions: str | None = Field(default=None, max_length=8000)
    tool_policy_overrides: dict[str, str] | None = None
    child_default_config: dict[str, Any] | None = None


class ClaudePromptReq(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=32000)


class ClaudeApprovalDecideReq(BaseModel):
    decision: str = Field(..., pattern="^(allow|allow_session|deny)$")
    updated_input: dict[str, Any] | None = None
    note: str = Field(default="", max_length=280)


class ClaudeShareCreateReq(BaseModel):
    shared_with_user_id: uuid.UUID | None = None
    shared_with_group_id: uuid.UUID | None = None
    permission: str = Field(default="view", pattern="^(view|operate)$")


class ClaudeWorktreeCreateReq(BaseModel):
    slug: str = Field(..., min_length=1, max_length=48)
    title: str | None = None


class ClaudeConfigSyncReq(BaseModel):
    items: list[dict[str, Any]] = Field(default_factory=list)


class ClaudeBatchCreateReq(BaseModel):
    session_id: uuid.UUID | None = None
    entity_type: str = Field(..., min_length=1, max_length=40)
    entity_ids: list[str] = Field(..., min_length=1, max_length=50)
    strategy: str = Field(default="merged", pattern="^(merged|per_item)$")
    extra_prompt: str = Field(default="", max_length=4000)


class WritableDirsUpdateReq(BaseModel):
    dirs: list[str] = Field(default_factory=list, max_length=64)


class CarrierModeReq(BaseModel):
    mode: str = Field(..., pattern="^(main|agent)$")


def _clamp_permission_mode(requested: str, max_allowed: str) -> str:
    order = {"manual": 0, "accept_edits": 1, "auto": 2}
    if order.get(requested, 0) > order.get(max_allowed, 0):
        return max_allowed
    return requested


# ===================== 全局平台载体热切换（main | agent） =====================


@router.get("/settings/carrier-mode")
async def get_carrier_mode(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    st = (
        await db.execute(
            select(AIPlatformSetting).where(
                AIPlatformSetting.tenant_id == current_user.tenant_id,
                AIPlatformSetting.setting_key == "runtime",
            )
        )
    ).scalars().first()
    mode = (st.setting_value or {}).get("claude_platform_tools_mode", "main") if st else "main"
    return {"mode": mode}


@router.put("/settings/carrier-mode")
async def set_carrier_mode(
    req: CarrierModeReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    if not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="仅平台管理员可切换 MCP 载体模式")
    st = (
        await db.execute(
            select(AIPlatformSetting).where(
                AIPlatformSetting.tenant_id == current_user.tenant_id,
                AIPlatformSetting.setting_key == "runtime",
            )
        )
    ).scalars().first()
    if st is None:
        st = AIPlatformSetting(
            tenant_id=current_user.tenant_id,
            setting_key="runtime",
            setting_value={"claude_platform_tools_mode": req.mode},
            updated_by_id=current_user.id,
        )
        db.add(st)
    else:
        val = dict(st.setting_value or {})
        val["claude_platform_tools_mode"] = req.mode
        st.setting_value = val
        st.updated_by_id = current_user.id
    await db.commit()
    return {"mode": req.mode}


# ===================== 会话 CRUD / Clear / 运行控制 =====================


@router.get("/sessions")
async def list_claude_sessions(
    include_shared: bool = Query(default=True),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    own = list(
        (
            await db.execute(
                select(AIClaudeSession)
                .where(
                    AIClaudeSession.tenant_id == current_user.tenant_id,
                    AIClaudeSession.owner_id == current_user.id,
                    AIClaudeSession.status != "archived",
                )
                .order_by(desc(AIClaudeSession.created_at), asc(AIClaudeSession.id))
                .limit(100)
            )
        ).scalars().all()
    )
    out = [{**s.to_dict(), "access_role": "owner", "background_tasks": host_agent_hub.get_session_background_tasks(str(s.id))} for s in own]

    if include_shared:
        group_ids = [g.id for g in (getattr(current_user, "groups", []) or [])]
        share_rows = (
            await db.execute(
                select(AIClaudeSessionShare).where(
                    AIClaudeSessionShare.tenant_id == current_user.tenant_id,
                )
            )
        ).scalars().all()
        shared_map: dict[uuid.UUID, str] = {}
        own_ids = {s.id for s in own}
        for sh in share_rows:
            if sh.session_id in own_ids:
                continue
            if sh.shared_with_user_id == current_user.id or (sh.shared_with_group_id and sh.shared_with_group_id in group_ids):
                if sh.permission == "operate" or sh.session_id not in shared_map:
                    shared_map[sh.session_id] = sh.permission
        if shared_map:
            shared_sessions = (
                await db.execute(
                    select(AIClaudeSession)
                    .where(
                        AIClaudeSession.id.in_(list(shared_map.keys())),
                        AIClaudeSession.status != "archived",
                    )
                    .order_by(desc(AIClaudeSession.created_at), asc(AIClaudeSession.id))
                )
            ).scalars().all()
            for s in shared_sessions:
                out.append({**s.to_dict(), "access_role": shared_map[s.id], "background_tasks": host_agent_hub.get_session_background_tasks(str(s.id))})
    return out


@router.post("/sessions", status_code=status.HTTP_201_CREATED)
async def create_claude_session(
    req: ClaudeSessionCreateReq,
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
    if prof and not prof.claude_enabled:
        raise HTTPException(status_code=403, detail="管理员已禁用当前账号的Claude 会话台 权限")

    srv = (
        await db.execute(
            select(AIServer).where(AIServer.id == req.server_id, AIServer.tenant_id == current_user.tenant_id)
        )
    ).scalars().first()
    if srv is None or not srv.enabled:
        raise HTTPException(status_code=404, detail="目标执行服务器不存在或已停用")

    from app.modules.ai_platform.governance.policy_engine import check_server_access_allowed, load_user_policy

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
    if mapping is None:
        raise HTTPException(status_code=403, detail="您尚未在该服务器开通个人 Linux 账号")

    work_dir = (req.work_dir or "").strip() or mapping.default_work_dir
    home_norm = mapping.home_dir.rstrip("/")
    if not (work_dir == home_norm or work_dir.startswith(home_norm + "/")) or ".." in work_dir.split("/"):
        raise HTTPException(status_code=400, detail="工作目录必须位于您的个人隔离主目录内且不可包含 ..")

    # 如提供 repo_url 且执行机在线，则经鉴权 WS 透传个人加密 Git PAT 执行 clone
    if req.repo_url and await host_agent_hub.is_online_async(req.server_id):
        clone_url = req.repo_url.strip()
        try:
            from urllib.parse import urlparse

            parsed = urlparse(clone_url)
            if parsed.hostname:
                cred = (
                    await db.execute(
                        select(AIUserGitCredential).where(
                            AIUserGitCredential.tenant_id == current_user.tenant_id,
                            AIUserGitCredential.user_id == current_user.id,
                            AIUserGitCredential.host_domain == parsed.hostname.lower(),
                            AIUserGitCredential.auth_type == "pat",
                        )
                    )
                ).scalars().first()
                if cred:
                    aad = build_aad(current_user.tenant_id, "ai_user_git_credentials", cred.id, "secret")
                    pat = decrypt_secret(cred.secret_enc, aad=aad)
                    if pat and parsed.scheme in ("http", "https"):
                        clone_url = f"{parsed.scheme}://{cred.git_username}:{pat}@{parsed.netloc}{parsed.path}"
        except Exception:
            pass
        await host_agent_hub.send_rpc(
            req.server_id,
            "git.clone",
            {
                "linux_username": mapping.linux_username,
                "home_dir": mapping.home_dir,
                "dest_dir": work_dir,
                "repo_url": clone_url,
                "branch": req.repo_branch or "",
            },
            timeout=120.0,
        )

    user_pol = await load_user_policy(db, current_user.tenant_id, current_user.id)
    perm_max = prof.permission_mode_max if prof else "auto"
    if user_pol and user_pol.permission_mode_max:
        perm_max = _clamp_permission_mode(perm_max, user_pol.permission_mode_max)
    eff_perm = _clamp_permission_mode(req.permission_mode, perm_max)
    sess_uuid = uuid.uuid4()
    sess = AIClaudeSession(
        id=sess_uuid,
        tenant_id=current_user.tenant_id,
        owner_id=current_user.id,
        server_id=req.server_id,
        project_id=req.project_id,
        linux_user=mapping.linux_username,
        title=req.title.strip() or "新 Claude 会话",
        work_dir=work_dir,
        repo_url=req.repo_url,
        config_session_id=str(sess_uuid),
        current_cli_session_id=str(uuid.uuid4()),
        permission_mode=eff_perm,
        model=req.model,
        subagent_view=req.subagent_view,
        project_config_mode=req.project_config_mode,
        mcp_carrier_mode=req.mcp_carrier_mode,
        custom_instructions=req.custom_instructions.strip(),
        status="idle",
    )
    db.add(sess)
    from app.modules.ai_platform.governance.api import write_ai_audit_log

    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="claude.session_created",
        target_type="claude_session",
        target_id=str(sess.id),
        summary=f"新建 Claude 会话「{sess.title}」（模式={eff_perm}，目录={work_dir}）",
        detail={"server_id": str(req.server_id), "permission_mode": eff_perm, "work_dir": work_dir},
    )
    await db.commit()
    await db.refresh(sess)
    return sess.to_dict()


@router.patch("/sessions/{session_id}")
async def update_claude_session(
    session_id: uuid.UUID,
    req: ClaudeSessionUpdateReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    try:
        sess, role = await resolve_session_access(db, current_user, session_id)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if role != "owner":
        raise HTTPException(status_code=403, detail="仅会话 Owner 可修改配置")

    if req.title is not None:
        sess.title = req.title.strip()
    if req.permission_mode is not None:
        prof = (
            await db.execute(
                select(AIUserProfile).where(
                    AIUserProfile.tenant_id == current_user.tenant_id,
                    AIUserProfile.user_id == current_user.id,
                )
            )
        ).scalars().first()
        perm_max = prof.permission_mode_max if prof else "auto"
        try:
            from app.modules.ai_platform.models.governance import AIUserPolicy

            upol = (
                await db.execute(
                    select(AIUserPolicy).where(
                        AIUserPolicy.tenant_id == current_user.tenant_id,
                        AIUserPolicy.user_id == current_user.id,
                    )
                )
            ).scalars().first()
            if upol and upol.permission_mode_max:
                perm_max = _clamp_permission_mode(perm_max, upol.permission_mode_max)
        except Exception:
            pass
        sess.permission_mode = _clamp_permission_mode(req.permission_mode, perm_max)
    if req.model is not None:
        sess.model = req.model.strip() or None
    if req.subagent_view is not None:
        sess.subagent_view = req.subagent_view
    if req.project_config_mode is not None:
        sess.project_config_mode = req.project_config_mode
    if req.mcp_carrier_mode is not None:
        sess.mcp_carrier_mode = req.mcp_carrier_mode
    if req.custom_instructions is not None:
        sess.custom_instructions = req.custom_instructions.strip()
    policy_changed = False
    if req.tool_policy_overrides is not None:
        sess.tool_policy_overrides = req.tool_policy_overrides
        policy_changed = True
    if req.child_default_config is not None:
        sess.child_default_config = req.child_default_config
    await db.commit()
    await db.refresh(sess)
    if policy_changed:
        from app.modules.ai_platform.claude.runtime import sync_session_policy_to_agent

        await sync_session_policy_to_agent(db, sess)
    return sess.to_dict()


@router.put("/sessions/{session_id}/writable-dirs")
async def update_claude_session_writable_dirs(
    session_id: uuid.UUID,
    req: WritableDirsUpdateReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """更新会话可写目录白名单并经 `exec.update_policy` 热推至运行中的 Host Agent"""
    try:
        sess, role = await resolve_session_access(db, current_user, session_id)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if role != "owner" and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="仅会话 Owner 或管理员可配置可写目录白名单")

    from app.modules.ai_platform.claude.runtime import normalize_writable_dirs, sync_session_policy_to_agent
    from app.modules.ai_platform.governance.api import write_ai_audit_log

    try:
        cleaned = normalize_writable_dirs(req.dirs)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    sess.writable_dirs = cleaned
    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="claude.writable_dirs_updated",
        target_type="claude_session",
        target_id=str(sess.id),
        summary=f"更新会话可写目录白名单（{len(cleaned)} 项）",
        detail={"writable_dirs": cleaned},
    )
    await db.commit()
    await db.refresh(sess)
    sync_res = await sync_session_policy_to_agent(db, sess)
    return {"writable_dirs": sess.writable_dirs, "sync": sync_res}


@router.post("/sessions/{session_id}/clear")
async def clear_claude_session_context(
    session_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """清空对话上下文：保持 `config_session_id` 稳定不变，仅轮换 `current_cli_session_id` 并重启进程，同时写入明确的 /clear 轮次回复"""
    try:
        sess, role = await resolve_session_access(db, current_user, session_id)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if role != "owner":
        raise HTTPException(status_code=403, detail="仅 Owner 可清空会话上下文")

    if await host_agent_hub.is_online_async(sess.server_id):
        try:
            await host_agent_hub.send_rpc(sess.server_id, "exec.close", {"session_id": str(sess.id)}, timeout=10.0)
        except Exception:
            pass
    now = datetime.now(timezone.utc)
    sess.current_cli_session_id = str(uuid.uuid4())
    sess.has_started_cli = False
    sess.status = "idle"
    sess.last_active_at = now
    clear_run = AIClaudeRun(
        id=uuid.uuid4(),
        tenant_id=sess.tenant_id,
        session_id=sess.id,
        user_id=current_user.id,
        prompt="/clear",
        source="web",
        status="completed",
        result_text="已清空对话上下文（已保留当前会话配置目录与技能），下一轮将开启全新上下文。",
        started_at=now,
        finished_at=now,
    )
    db.add(clear_run)
    await db.commit()
    return {
        "cleared": True,
        "run_id": str(clear_run.id),
        "config_session_id": sess.config_session_id,
        "current_cli_session_id": sess.current_cli_session_id,
    }


@router.delete("/sessions/{session_id}")
async def archive_claude_session(
    session_id: uuid.UUID,
    force: bool = Query(default=False),
    discard_children: bool = Query(default=False),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """删除/归档会话。默认校验是否存在运行中轮次或活跃 Worktree 子会话；`force=true` 跳过门禁并强行收敛清理。"""
    try:
        sess, role = await resolve_session_access(db, current_user, session_id)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if role != "owner":
        raise HTTPException(status_code=403, detail="仅 Owner 可归档删除会话")

    now = datetime.now(timezone.utc)
    if not force:
        busy_cnt = (
            await db.execute(
                select(func.count(AIClaudeRun.id)).where(
                    AIClaudeRun.session_id == sess.id,
                    AIClaudeRun.status == "running",
                )
            )
        ).scalar_one()
        if int(busy_cnt or 0) > 0:
            raise HTTPException(status_code=409, detail="session_busy")

        if not sess.parent_session_id:
            child_cnt = (
                await db.execute(
                    select(func.count(AIClaudeSession.id)).where(
                        AIClaudeSession.parent_session_id == sess.id,
                        AIClaudeSession.status != "archived",
                        AIClaudeSession.worktree_status == "active",
                    )
                )
            ).scalar_one()
            if int(child_cnt or 0) > 0 and not discard_children:
                raise HTTPException(status_code=409, detail="worktree_children_open")

    # 收敛该会话的运行中轮次、待审批与排队项
    finalized_runs = 0
    running_runs = list(
        (
            await db.execute(
                select(AIClaudeRun).where(
                    AIClaudeRun.session_id == sess.id,
                    AIClaudeRun.status == "running",
                )
            )
        ).scalars().all()
    )
    for r in running_runs:
        r.status = "failed"
        r.error_message = "force_deleted" if force else "session_deleted"
        r.finished_at = now
        finalized_runs += 1

    pending_apprs = list(
        (
            await db.execute(
                select(AIClaudeApproval).where(
                    AIClaudeApproval.session_id == sess.id,
                    AIClaudeApproval.status == "pending",
                )
            )
        ).scalars().all()
    )
    for ap in pending_apprs:
        ap.status = "cancelled"
        ap.decided_by_id = current_user.id
        ap.decision_note = "强制删除会话" if force else "删除会话"
        ap.decided_at = now

    queued_items = list(
        (
            await db.execute(
                select(AIClaudeQueueItem).where(
                    AIClaudeQueueItem.session_id == sess.id,
                    AIClaudeQueueItem.status == "queued",
                )
            )
        ).scalars().all()
    )
    for q in queued_items:
        q.status = "cancelled"

    # 若删除父会话且开启 force 或 discard_children，则一并归档子会话
    if not sess.parent_session_id and (force or discard_children):
        children = list(
            (
                await db.execute(
                    select(AIClaudeSession).where(
                        AIClaudeSession.parent_session_id == sess.id,
                        AIClaudeSession.status != "archived",
                    )
                )
            ).scalars().all()
        )
        for ch in children:
            ch.status = "archived"
            if ch.worktree_status == "active":
                ch.worktree_status = "discarded"

    sess.status = "archived"
    from app.modules.ai_platform.governance.api import write_ai_audit_log

    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="claude.session_deleted",
        target_type="claude_session",
        target_id=str(sess.id),
        summary=f"{'强制' if force else ''}删除 Claude 会话「{sess.title}」",
        detail={"force": force, "finalized_runs": finalized_runs},
    )
    await db.commit()

    if await host_agent_hub.is_online_async(sess.server_id):
        try:
            await host_agent_hub.send_rpc(sess.server_id, "exec.close", {"session_id": str(sess.id)}, timeout=10.0)
            await host_agent_hub.send_rpc(
                sess.server_id,
                "config.cleanup",
                {"linux_username": sess.linux_user, "config_session_id": sess.config_session_id},
                timeout=10.0,
            )
        except Exception:
            pass
    return {"archived": True, "force": force, "finalized_runs": finalized_runs}


@router.post("/sessions/{session_id}/restart")
async def restart_claude_session(
    session_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """强制重启会话的 Claude 进程（仅 Owner，支持对卡死/异常会话一键重启拉起）"""
    try:
        sess, role = await resolve_session_access(db, current_user, session_id)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if role != "owner":
        raise HTTPException(status_code=403, detail="仅 Owner 可强制重启会话")
    try:
        res = await restart_claude_session_runtime(db, sess=sess, actor=current_user)
        from app.modules.ai_platform.governance.api import write_ai_audit_log

        await write_ai_audit_log(
            db,
            tenant_id=current_user.tenant_id,
            actor=current_user,
            event_type="claude.session_restarted",
            target_type="claude_session",
            target_id=str(sess.id),
            summary=f"强制重启 Claude 会话「{sess.title}」",
        )
        await db.commit()
        return res
    except ConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"强制重启失败: {exc}") from exc


# ===================== 提问、SSE 流、打断与后台任务单停 =====================


@router.post("/sessions/{session_id}/attachments")
async def upload_claude_session_attachment(
    session_id: uuid.UUID,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """会话端附件上传（单文件上限 10MB）：以会话 Owner Linux 身份写入隔离主目录 .novadev/attachments/ 下供 Read 工具读取"""
    try:
        sess, role = await resolve_session_access(db, current_user, session_id)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if role == "view":
        raise HTTPException(status_code=403, detail="只读分享者无法上传附件")
    if not await host_agent_hub.is_online_async(sess.server_id):
        raise HTTPException(status_code=503, detail="目标执行服务器当前离线，无法上传附件")

    raw = await file.read()
    if len(raw) == 0:
        raise HTTPException(status_code=400, detail="附件内容为空")
    if len(raw) > MAX_CLAUDE_ATTACHMENT_BYTES:
        raise HTTPException(status_code=413, detail="单个附件大小不能超过 10MB")

    mapping = (
        await db.execute(
            select(AIUserHostMapping).where(
                AIUserHostMapping.user_id == sess.owner_id,
                AIUserHostMapping.server_id == sess.server_id,
                AIUserHostMapping.status == "active",
            )
        )
    ).scalars().first()
    if mapping is None:
        raise HTTPException(status_code=400, detail="未找到会话所属用户的主机目录映射")

    orig_name = (file.filename or "attachment.bin").strip()
    safe_name = re.sub(r"[^a-zA-Z0-9._\-\u4e00-\u9fff]+", "_", orig_name).strip("._") or "attachment.bin"
    safe_name = safe_name[:120]
    ts_tag = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)
    dest_path = f"{mapping.home_dir.rstrip('/')}/.novadev/attachments/{sess.id}/{ts_tag}/{safe_name}"

    try:
        await host_agent_hub.send_rpc(
            sess.server_id,
            "fs.upload_b64",
            {
                "linux_username": mapping.linux_username,
                "home_dir": mapping.home_dir,
                "path": dest_path,
                "content_b64": base64.b64encode(raw).decode("ascii"),
            },
            timeout=60.0,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"附件上传失败: {exc}") from exc

    return {
        "path": dest_path,
        "name": safe_name,
        "size": len(raw),
        "content_type": file.content_type or "application/octet-stream",
    }


@router.post("/sessions/{session_id}/messages", status_code=status.HTTP_202_ACCEPTED)
async def submit_claude_message(
    session_id: uuid.UUID,
    req: ClaudePromptReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    try:
        sess, role = await resolve_session_access(db, current_user, session_id)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if role == "view":
        raise HTTPException(status_code=403, detail="只读分享者无法发送消息")

    # 快捷指令直通：手动输入 /clear 与点「清除」一致；无对话历史时 /compact 直接秒回友好提示
    stripped = req.prompt.strip()
    if stripped == "/clear":
        if role != "owner":
            raise HTTPException(status_code=403, detail="仅 Owner 可清空会话上下文")
        if await host_agent_hub.is_online_async(sess.server_id):
            try:
                await host_agent_hub.send_rpc(sess.server_id, "exec.close", {"session_id": str(sess.id)}, timeout=10.0)
            except Exception:
                pass
        now = datetime.now(timezone.utc)
        sess.current_cli_session_id = str(uuid.uuid4())
        sess.has_started_cli = False
        sess.status = "idle"
        sess.last_active_at = now
        clear_run = AIClaudeRun(
            id=uuid.uuid4(),
            tenant_id=sess.tenant_id,
            session_id=sess.id,
            user_id=current_user.id,
            prompt="/clear",
            source="web",
            status="completed",
            result_text="已清空对话上下文（已保留当前会话配置目录与技能），下一轮将开启全新上下文。",
            started_at=now,
            finished_at=now,
        )
        db.add(clear_run)
        await db.commit()
        return {
            "run_id": str(clear_run.id),
            "session_id": str(sess.id),
            "status": "completed",
            "steered": False,
            "instant": True,
            "stream_url": f"/api/v1/ai-platform/claude/runs/{clear_run.id}/stream",
        }

    if stripped.startswith("/compact") and not sess.has_started_cli:
        now = datetime.now(timezone.utc)
        compact_run = AIClaudeRun(
            id=uuid.uuid4(),
            tenant_id=sess.tenant_id,
            session_id=sess.id,
            user_id=current_user.id,
            prompt=stripped,
            source="web",
            status="completed",
            result_text="当前会话暂无足够对话记录可压缩。",
            started_at=now,
            finished_at=now,
        )
        db.add(compact_run)
        await db.commit()
        return {
            "run_id": str(compact_run.id),
            "session_id": str(sess.id),
            "status": "completed",
            "steered": False,
            "instant": True,
            "stream_url": f"/api/v1/ai-platform/claude/runs/{compact_run.id}/stream",
        }

    # 优先尝试单轮次追加提问（Steer）：若当前有运行中轮次且非斜杠指令、未卡审批，直接写入活跃 CLI stdin
    steered_run = await try_steer_active_run(db, sess=sess, actor=current_user, prompt=req.prompt)
    if steered_run is not None:
        return {
            "run_id": str(steered_run.id),
            "session_id": str(sess.id),
            "status": "running",
            "steered": True,
            "stream_url": f"/api/v1/ai-platform/claude/runs/{steered_run.id}/stream",
        }

    try:
        run = await enqueue_and_dispatch_prompt(db, sess=sess, actor=current_user, prompt=req.prompt, source="web")
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "run_id": str(run.id),
        "session_id": str(sess.id),
        "status": run.status,
        "steered": False,
        "stream_url": f"/api/v1/ai-platform/claude/runs/{run.id}/stream",
    }


def _extract_tool_result_text(content: Any) -> str:
    if isinstance(content, str):
        return content[:4000]
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("text"):
                parts.append(str(item["text"]))
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(parts)[:4000]
    if content is None:
        return ""
    return str(content)[:4000]


def _build_run_work_logs(
    events: list[AIClaudeRunEvent],
) -> tuple[dict[uuid.UUID, list[dict[str, Any]]], dict[uuid.UUID, list[dict[str, Any]]]]:
    """从持久化事件流还原每轮工作记录（含 parent_tool_use_id）与子 Agent/后台任务多 Tab 数据"""
    logs: dict[uuid.UUID, list[dict[str, Any]]] = {}
    tool_index: dict[tuple[uuid.UUID, str], dict[str, Any]] = {}
    seen_thinkings: dict[uuid.UUID, set[str]] = {}
    subagents: dict[uuid.UUID, dict[str, dict[str, Any]]] = {}

    def _ensure_subagent(rid: uuid.UUID, tid: str, *, kind: str = "subagent", name: str = "", desc: str = "") -> dict[str, Any]:
        rmap = subagents.setdefault(rid, {})
        obj = rmap.get(tid)
        if obj is None:
            obj = {
                "id": tid,
                "task_kind": kind,
                "name": name or (kind.capitalize() if kind != "subagent" else "子 Agent"),
                "description": desc,
                "status": "running",
                "exit_code": None,
                "output": "",
                "steps": [],
            }
            rmap[tid] = obj
        else:
            if name and (not obj["name"] or obj["name"] in ("子 Agent", "Subagent")):
                obj["name"] = name
            if desc and not obj["description"]:
                obj["description"] = desc
        return obj

    for ev in events:
        rid = ev.run_id
        raw = ev.raw_event if isinstance(ev.raw_event, dict) else {}

        # 保留 system 后台任务生命周期事件（task_started / task_progress / task_notification）
        if ev.event_type == "system":
            subtype = str(raw.get("subtype") or "")
            if subtype in ("task_started", "task_progress", "task_notification"):
                tid = str(raw.get("task_id") or raw.get("tool_use_id") or "")
                if not tid:
                    continue
                tkind = str(raw.get("task_type") or raw.get("kind") or "shell")
                desc_txt = str(raw.get("description") or raw.get("summary") or "")
                sa = _ensure_subagent(rid, tid, kind=tkind, name=str(raw.get("name") or tkind), desc=desc_txt)
                if raw.get("status"):
                    sa["status"] = str(raw["status"])
                elif subtype == "task_started":
                    sa["status"] = "running"
                if raw.get("exit_code") is not None:
                    sa["exit_code"] = raw.get("exit_code")
                if raw.get("output"):
                    sa["output"] = str(raw.get("output"))[:4000]
            continue

        msg = raw.get("message") if isinstance(raw.get("message"), dict) else {}
        content = msg.get("content")
        if not isinstance(content, list):
            continue

        parent_tid = str(raw.get("parent_tool_use_id") or "").strip() or None
        items = logs.setdefault(rid, [])
        if ev.event_type == "assistant":
            seen_th = seen_thinkings.setdefault(rid, set())
            for blk in content:
                if not isinstance(blk, dict):
                    continue
                btype = blk.get("type")
                if btype == "thinking":
                    text = str(blk.get("thinking") or "").strip()
                    if text and text not in seen_th:
                        seen_th.add(text)
                        entry = {
                            "kind": "thinking",
                            "id": f"th-{ev.seq}-{len(items)}",
                            "text": text[:6000],
                            **({"parent_tool_use_id": parent_tid} if parent_tid else {}),
                        }
                        items.append(entry)
                        if parent_tid:
                            _ensure_subagent(rid, parent_tid)["steps"].append(entry)
                elif btype == "tool_use":
                    tid = str(blk.get("id") or f"tu-{ev.seq}-{len(items)}")
                    tname = str(blk.get("name") or "tool")
                    tinput = blk.get("input") if isinstance(blk.get("input"), dict) else {}
                    key = (rid, tid)
                    if key not in tool_index:
                        entry = {
                            "kind": "tool",
                            "id": tid,
                            "name": tname,
                            "input": tinput,
                            "output": "",
                            "is_error": False,
                            **({"parent_tool_use_id": parent_tid} if parent_tid else {}),
                        }
                        items.append(entry)
                        tool_index[key] = entry
                        if parent_tid:
                            _ensure_subagent(rid, parent_tid)["steps"].append(entry)
                        # 识别 Task / Agent 子代理或后台 Bash
                        if tname in ("Task", "Agent"):
                            _ensure_subagent(
                                rid,
                                tid,
                                kind="subagent",
                                name=str(tinput.get("subagent_type") or tinput.get("name") or "子 Agent"),
                                desc=str(tinput.get("description") or tinput.get("prompt") or "")[:160],
                            )
                        elif tname == "Bash" and tinput.get("run_in_background"):
                            _ensure_subagent(
                                rid,
                                tid,
                                kind="shell",
                                name="Bash",
                                desc=str(tinput.get("description") or tinput.get("command") or "")[:160],
                            )
        elif ev.event_type == "user":
            for blk in content:
                if not isinstance(blk, dict) or blk.get("type") != "tool_result":
                    continue
                tid = str(blk.get("tool_use_id") or "")
                entry = tool_index.get((rid, tid))
                out_text = _extract_tool_result_text(blk.get("content"))
                is_err = bool(blk.get("is_error"))
                if entry is not None:
                    entry["output"] = out_text
                    entry["is_error"] = is_err
                rmap = subagents.get(rid)
                if rmap and tid in rmap:
                    rmap[tid]["output"] = out_text
                    rmap[tid]["status"] = "failed" if is_err else "completed"

    subagents_out = {rid: list(rmap.values()) for rid, rmap in subagents.items()}
    return logs, subagents_out


MAX_WORK_LOG_ITEMS_PER_RUN = 80


def _extract_run_stats(run: AIClaudeRun, result_raw: dict[str, Any] | None) -> dict[str, Any]:
    raw = result_raw if isinstance(result_raw, dict) else {}
    usage = raw.get("usage") if isinstance(raw.get("usage"), dict) else {}
    in_tok = int(run.input_tokens or usage.get("input_tokens") or 0)
    out_tok = int(run.output_tokens or usage.get("output_tokens") or 0)
    cache_read = int(usage.get("cache_read_input_tokens") or 0)
    cache_create = int(usage.get("cache_creation_input_tokens") or 0)

    ctx_window = 1_000_000
    model_usage = raw.get("modelUsage")
    if isinstance(model_usage, dict):
        for mv in model_usage.values():
            if isinstance(mv, dict) and mv.get("contextWindow"):
                ctx_window = int(mv["contextWindow"])
                break

    ctx_tokens = in_tok + cache_read + cache_create
    ctx_pct = min(100, round(ctx_tokens * 100 / ctx_window)) if (ctx_window > 0 and ctx_tokens > 0) else 0
    cost_usd = float(run.cost_usd or raw.get("total_cost_usd") or 0.0)
    return {
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "cache_read_tokens": cache_read,
        "cache_creation_tokens": cache_create,
        "context_tokens": ctx_tokens,
        "context_window": ctx_window,
        "context_pct": ctx_pct,
        "cost_usd": cost_usd,
    }


@router.get("/sessions/{session_id}/runs")
async def list_session_runs(
    session_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    try:
        await resolve_session_access(db, current_user, session_id)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    rows = (
        await db.execute(
            select(AIClaudeRun).where(AIClaudeRun.session_id == session_id).order_by(desc(AIClaudeRun.created_at)).limit(50)
        )
    ).scalars().all()
    run_ids = [r.id for r in rows]
    work_logs: dict[uuid.UUID, list[dict[str, Any]]] = {}
    subagent_tasks_map: dict[uuid.UUID, list[dict[str, Any]]] = {}
    run_steers: dict[uuid.UUID, list[dict[str, Any]]] = {}
    result_raws: dict[uuid.UUID, dict[str, Any]] = {}
    if run_ids:
        ev_rows = (
            await db.execute(
                select(AIClaudeRunEvent)
                .where(
                    AIClaudeRunEvent.run_id.in_(run_ids),
                    AIClaudeRunEvent.event_type.in_(["assistant", "user", "system", "steer", "result"]),
                )
                .order_by(asc(AIClaudeRunEvent.seq))
            )
        ).scalars().all()
        ev_list = list(ev_rows)
        work_logs, subagent_tasks_map = _build_run_work_logs(
            [e for e in ev_list if e.event_type in ("assistant", "user", "system")]
        )
        for e in ev_list:
            raw = e.raw_event if isinstance(e.raw_event, dict) else {}
            if e.event_type == "steer":
                run_steers.setdefault(e.run_id, []).append(
                    {
                        "seq": e.seq,
                        "prompt": str(raw.get("prompt") or ""),
                        "ts": raw.get("ts"),
                    }
                )
            elif e.event_type == "result":
                result_raws[e.run_id] = raw

    out = []
    for r in rows:
        full_log = work_logs.get(r.id, [])
        truncated = len(full_log) > MAX_WORK_LOG_ITEMS_PER_RUN
        trimmed_log = full_log[-MAX_WORK_LOG_ITEMS_PER_RUN:] if truncated else full_log
        out.append(
            {
                **r.to_dict(),
                "work_log": trimmed_log,
                "subagent_tasks": subagent_tasks_map.get(r.id, []),
                "events_truncated": truncated,
                "steers": run_steers.get(r.id, []),
                "stats": _extract_run_stats(r, result_raws.get(r.id)),
            }
        )
    return out


@router.get("/sessions/{session_id}/queue")
async def list_session_queue(
    session_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    try:
        await resolve_session_access(db, current_user, session_id)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    rows = (
        await db.execute(
            select(AIClaudeQueueItem)
            .where(AIClaudeQueueItem.session_id == session_id)
            .order_by(AIClaudeQueueItem.created_at.asc())
            .limit(100)
        )
    ).scalars().all()
    return [r.to_dict() for r in rows]


@router.delete("/sessions/{session_id}/queue/{queue_id}")
async def delete_session_queue_item(
    session_id: uuid.UUID,
    queue_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    try:
        _, role = await resolve_session_access(db, current_user, session_id)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if role not in ("owner", "operate"):
        raise HTTPException(status_code=403, detail="仅 Owner 或 operate 协作者可取消排队项")
    item = (
        await db.execute(
            select(AIClaudeQueueItem).where(
                AIClaudeQueueItem.id == queue_id,
                AIClaudeQueueItem.session_id == session_id,
            )
        )
    ).scalars().first()
    if item is None:
        raise HTTPException(status_code=404, detail="排队项不存在")
    if item.status == "dispatched":
        raise HTTPException(status_code=409, detail="正在执行的指令请使用中断按钮")
    item.status = "cancelled"
    await db.commit()
    return {"cancelled": True, "id": str(queue_id)}


@router.get("/runs/{run_id}/stream")
async def stream_claude_run(
    run_id: uuid.UUID,
    after_seq: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    run = (await db.execute(select(AIClaudeRun).where(AIClaudeRun.id == run_id))).scalars().first()
    if run is None:
        raise HTTPException(status_code=404, detail="Run 不存在")
    try:
        await resolve_session_access(db, current_user, run.session_id)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    return StreamingResponse(
        stream_claude_run_sse(run_id, current_user.tenant_id, after_seq=after_seq),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/sessions/{session_id}/interrupt")
async def interrupt_claude_session(
    session_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    try:
        sess, role = await resolve_session_access(db, current_user, session_id)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if role == "view":
        raise HTTPException(status_code=403, detail="无权打断执行")
    return await interrupt_claude_session_runtime(db, sess=sess, actor=current_user)


@router.post("/sessions/{session_id}/background-tasks/{task_id}/stop")
async def stop_claude_background_task(
    session_id: uuid.UUID,
    task_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    try:
        sess, role = await resolve_session_access(db, current_user, session_id)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if role != "owner":
        raise HTTPException(status_code=403, detail="仅 Owner 可停止后台任务")
    return await host_agent_hub.send_rpc(
        sess.server_id, "exec.stop_task", {"session_id": str(sess.id), "task_id": task_id}, timeout=10.0
    )


# ===================== 工具审批 =====================


@router.get("/approvals")
async def list_pending_claude_approvals(
    session_id: uuid.UUID | None = Query(default=None),
    status_filter: str = Query(default="pending", alias="status"),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    own_ids = [
        r[0]
        for r in (
            await db.execute(
                select(AIClaudeSession.id).where(
                    AIClaudeSession.tenant_id == current_user.tenant_id,
                    AIClaudeSession.owner_id == current_user.id,
                )
            )
        ).all()
    ]
    if not own_ids and not current_user.is_superuser:
        return []
    stmt = select(AIClaudeApproval).where(AIClaudeApproval.tenant_id == current_user.tenant_id)
    if not current_user.is_superuser:
        stmt = stmt.where(AIClaudeApproval.session_id.in_(own_ids))
    if session_id:
        stmt = stmt.where(AIClaudeApproval.session_id == session_id)
    if status_filter != "all":
        stmt = stmt.where(AIClaudeApproval.status == status_filter)
    rows = (await db.execute(stmt.order_by(desc(AIClaudeApproval.created_at)).limit(100))).scalars().all()
    return [r.to_dict() for r in rows]


@router.post("/approvals/{approval_id}/decide")
async def decide_claude_approval_endpoint(
    approval_id: uuid.UUID,
    req: ClaudeApprovalDecideReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    try:
        appr = await decide_claude_approval(
            db,
            user=current_user,
            approval_id=approval_id,
            decision=req.decision,
            updated_input=req.updated_input,
            note=req.note,
        )
        from app.modules.ai_platform.governance.api import write_ai_audit_log

        await write_ai_audit_log(
            db,
            tenant_id=current_user.tenant_id,
            actor=current_user,
            event_type="claude.approval_decided",
            target_type="claude_approval",
            target_id=str(appr.id),
            action_result="ok" if req.decision != "deny" else "denied",
            summary=f"Claude 工具审批 {appr.tool_name} -> {req.decision}",
            detail={"session_id": str(appr.session_id), "tool_name": appr.tool_name, "decision": req.decision},
        )
        await db.commit()
        return appr.to_dict()
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ===================== 四源配置目录扫描与勾选同步 =====================


@router.get("/sessions/{session_id}/config-catalog")
async def get_session_config_catalog(
    session_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    try:
        sess, _ = await resolve_session_access(db, current_user, session_id)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    remote_catalog = {"items": [], "stripped_project_warnings": []}
    if await host_agent_hub.is_online_async(sess.server_id):
        remote_catalog = await host_agent_hub.send_rpc(
            sess.server_id,
            "config.catalog",
            {"linux_username": sess.linux_user, "work_dir": sess.work_dir},
            timeout=15.0,
        )
    selected = (
        await db.execute(select(AIClaudeSessionConfigItem).where(AIClaudeSessionConfigItem.session_id == sess.id))
    ).scalars().all()
    from app.modules.ai_platform.skills.service import (
        list_effective_agents_for_surface,
        list_effective_skills_for_user,
    )

    plat_skills = await list_effective_skills_for_user(
        db,
        tenant_id=current_user.tenant_id,
        user_id=sess.owner_id,
        project_id=sess.project_id,
        surface="claude",
    )
    plat_agents = await list_effective_agents_for_surface(
        db,
        tenant_id=current_user.tenant_id,
        surface="claude",
        include_main=False,
    )
    return {
        "remote": remote_catalog,
        "selected": [s.to_dict() for s in selected],
        "platform_skills": [
            {"code": s.code, "name": s.name, "description": s.description, "scope": s.scope}
            for s in plat_skills
        ],
        "platform_agents": [
            {
                "code": a.code,
                "name": a.name,
                "layer": a.layer,
                "route_alias": a.route_alias,
                "tools_count": len(a.tools or []),
            }
            for a in plat_agents
        ],
    }


@router.put("/sessions/{session_id}/config-items")
async def sync_session_config_items(
    session_id: uuid.UUID,
    req: ClaudeConfigSyncReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    try:
        sess, role = await resolve_session_access(db, current_user, session_id)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if role != "owner":
        raise HTTPException(status_code=403, detail="仅 Owner 可调整配置项")

    old_rows = (
        await db.execute(select(AIClaudeSessionConfigItem).where(AIClaudeSessionConfigItem.session_id == sess.id))
    ).scalars().all()
    for r in old_rows:
        await db.delete(r)
    await db.flush()
    for item in req.items:
        db.add(
            AIClaudeSessionConfigItem(
                tenant_id=current_user.tenant_id,
                session_id=sess.id,
                source=str(item.get("source") or "platform"),
                category=str(item.get("category") or "skills"),
                name=str(item.get("name") or ""),
                enabled=bool(item.get("enabled", True)),
            )
        )
    await db.commit()
    return {"synced": len(req.items)}


# ===================== 会话分享（view / operate，撤销立即取消排队） =====================


@router.get("/sessions/{session_id}/shares")
async def list_session_shares(
    session_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    try:
        sess, role = await resolve_session_access(db, current_user, session_id)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if role != "owner":
        raise HTTPException(status_code=403, detail="仅 Owner 可查看分享列表")
    rows = (await db.execute(select(AIClaudeSessionShare).where(AIClaudeSessionShare.session_id == sess.id))).scalars().all()
    return [r.to_dict() for r in rows]


@router.post("/sessions/{session_id}/shares", status_code=status.HTTP_201_CREATED)
async def create_session_share(
    session_id: uuid.UUID,
    req: ClaudeShareCreateReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    try:
        sess, role = await resolve_session_access(db, current_user, session_id)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if role != "owner":
        raise HTTPException(status_code=403, detail="仅 Owner 可分享会话")
    if not req.shared_with_user_id and not req.shared_with_group_id:
        raise HTTPException(status_code=400, detail="必须指定分享目标用户或用户组")
    sh = AIClaudeSessionShare(
        tenant_id=current_user.tenant_id,
        session_id=sess.id,
        shared_with_user_id=req.shared_with_user_id,
        shared_with_group_id=req.shared_with_group_id,
        permission=req.permission,
        granted_by_id=current_user.id,
    )
    db.add(sh)
    await db.commit()
    await db.refresh(sh)
    return sh.to_dict()


@router.delete("/sessions/{session_id}/shares/{share_id}")
async def revoke_session_share(
    session_id: uuid.UUID,
    share_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    sess, role = await resolve_session_access(db, current_user, session_id)
    if role != "owner":
        raise HTTPException(status_code=403, detail="仅 Owner 可撤销分享")
    sh = (
        await db.execute(
            select(AIClaudeSessionShare).where(
                AIClaudeSessionShare.id == share_id, AIClaudeSessionShare.session_id == sess.id
            )
        )
    ).scalars().first()
    if sh is None:
        raise HTTPException(status_code=404, detail="分享记录不存在")
    revoked_uid = sh.shared_with_user_id
    await db.delete(sh)
    # 撤销分享后立即取消该被分享人在队列中的待执行消息（V3 §5.3）
    if revoked_uid:
        qitems = (
            await db.execute(
                select(AIClaudeQueueItem).where(
                    AIClaudeQueueItem.session_id == sess.id,
                    AIClaudeQueueItem.user_id == revoked_uid,
                    AIClaudeQueueItem.status == "queued",
                )
            )
        ).scalars().all()
        for q in qitems:
            q.status = "cancelled"
    await db.commit()
    return {"revoked": True}


# ===================== Worktree 隔离分支子会话（上限 4 + 无污染 merge-tree 预检） =====================


def _translate_worktree_rpc_error(exc: Exception, work_dir: str, action: str = "操作") -> HTTPException:
    """将 Host Agent 的 Git Worktree RPC 异常转译为可读的 400/503 HTTPException，避免透出裸 500。"""
    if isinstance(exc, (ConnectionError, TimeoutError)):
        return HTTPException(
            status_code=503,
            detail="目标执行服务器 Host Agent 离线或响应超时，请检查服务器连接状态后重试。",
        )
    raw = str(exc or "").strip()
    low = raw.lower()
    if "not a git repository" in low:
        return HTTPException(
            status_code=400,
            detail=(
                f"当前会话工作目录（{work_dir}）不是 Git 仓库，无法{action} Worktree 隔离分支。"
                "请先新建或切换到 Git 代码仓库目录的会话（或先在该目录 git clone / git init 并完成首次提交）。"
            ),
        )
    if (
        "not a valid object name" in low
        or "invalid reference" in low
        or "bad revision" in low
        or "ambiguous argument 'head'" in low
        or "does not have any commits yet" in low
    ):
        return HTTPException(
            status_code=400,
            detail=f"当前 Git 仓库（{work_dir}）尚无有效提交（HEAD 不存在），请先完成至少一次 git commit 后再创建 Worktree。",
        )
    if "already exists" in low or "already checked out" in low or "already used by worktree" in low:
        return HTTPException(
            status_code=400,
            detail="目标分支或 Worktree 目录已存在，请更换分支短名后重试。",
        )
    if "uncommitted changes" in low or "would be overwritten" in low or "local changes" in low:
        return HTTPException(
            status_code=400,
            detail="主仓库工作区存在未提交改动，无法执行合并，请先提交或暂存主目录改动后再试。",
        )
    if "离线" in raw or "offline" in low or "未连接" in raw:
        return HTTPException(status_code=503, detail=raw or "目标执行服务器 Host Agent 离线")
    return HTTPException(status_code=400, detail=raw or f"Worktree {action}失败")


@router.post("/sessions/{session_id}/worktrees", status_code=status.HTTP_201_CREATED)
async def create_worktree_child_session(
    session_id: uuid.UUID,
    req: ClaudeWorktreeCreateReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    if not SLUG_RE.match(req.slug):
        raise HTTPException(status_code=400, detail="slug 仅允许字母数字与短横线")
    try:
        parent, role = await resolve_session_access(db, current_user, session_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if role != "owner":
        raise HTTPException(status_code=403, detail="仅 Owner 可创建 Worktree 子会话")

    active_children = (
        await db.execute(
            select(func.count(AIClaudeSession.id)).where(
                AIClaudeSession.parent_session_id == parent.id,
                AIClaudeSession.status != "archived",
                AIClaudeSession.worktree_status == "active",
            )
        )
    ).scalar_one()
    if int(active_children or 0) >= MAX_WORKTREES_PER_PARENT:
        raise HTTPException(status_code=400, detail=f"单父会话最多同时开启 {MAX_WORKTREES_PER_PARENT} 个 Worktree 子会话")

    mapping = (
        await db.execute(
            select(AIUserHostMapping).where(
                AIUserHostMapping.user_id == parent.owner_id,
                AIUserHostMapping.server_id == parent.server_id,
            )
        )
    ).scalars().first()
    if mapping is None:
        raise HTTPException(status_code=400, detail="未找到用户主机目录映射")

    try:
        wt_res = await host_agent_hub.send_rpc(
            parent.server_id,
            "worktree.add",
            {
                "linux_username": parent.linux_user,
                "home_dir": mapping.home_dir,
                "repo_dir": parent.work_dir,
                "parent_short_id": str(parent.id)[:8],
                "slug": req.slug,
            },
            timeout=30.0,
        )
    except Exception as exc:
        raise _translate_worktree_rpc_error(exc, parent.work_dir, action="创建") from exc

    child_uuid = uuid.uuid4()
    defaults = parent.child_default_config or {}
    child = AIClaudeSession(
        id=child_uuid,
        tenant_id=parent.tenant_id,
        owner_id=parent.owner_id,
        server_id=parent.server_id,
        project_id=parent.project_id,
        linux_user=parent.linux_user,
        title=(req.title or f"{parent.title} [{req.slug}]")[:200],
        work_dir=wt_res["worktree_dir"],
        repo_url=parent.repo_url,
        config_session_id=str(child_uuid),
        current_cli_session_id=str(uuid.uuid4()),
        parent_session_id=parent.id,
        worktree_branch=wt_res["branch"],
        worktree_status="active",
        permission_mode=defaults.get("permission_mode") or parent.permission_mode,
        tool_policy_overrides=dict(defaults.get("tool_policy_overrides") or parent.tool_policy_overrides or {}),
        model=defaults.get("model") or parent.model,
        subagent_view=parent.subagent_view,
        project_config_mode=defaults.get("project_config_mode") or parent.project_config_mode,
        mcp_carrier_mode=defaults.get("mcp_carrier_mode") or getattr(parent, "mcp_carrier_mode", "inherit"),
        custom_instructions=defaults.get("custom_instructions")
        if defaults.get("custom_instructions") is not None
        else (getattr(parent, "custom_instructions", "") or ""),
        status="idle",
    )
    db.add(child)

    # 事务复制父会话的四源配置勾选
    parent_cfgs = (
        await db.execute(select(AIClaudeSessionConfigItem).where(AIClaudeSessionConfigItem.session_id == parent.id))
    ).scalars().all()
    for cfg in parent_cfgs:
        db.add(
            AIClaudeSessionConfigItem(
                tenant_id=parent.tenant_id,
                session_id=child_uuid,
                source=cfg.source,
                category=cfg.category,
                name=cfg.name,
                enabled=cfg.enabled,
            )
        )
    await db.commit()
    await db.refresh(child)
    return child.to_dict()


@router.get("/sessions/{session_id}/worktree/merge-check")
async def check_worktree_merge(
    session_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    try:
        child, _ = await resolve_session_access(db, current_user, session_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if not child.parent_session_id or not child.worktree_branch:
        raise HTTPException(status_code=400, detail="该会话不是 Worktree 子会话")
    parent = (await db.execute(select(AIClaudeSession).where(AIClaudeSession.id == child.parent_session_id))).scalars().first()
    mapping = (
        await db.execute(
            select(AIUserHostMapping).where(AIUserHostMapping.user_id == child.owner_id, AIUserHostMapping.server_id == child.server_id)
        )
    ).scalars().first()
    if not parent or not mapping:
        raise HTTPException(status_code=404, detail="父会话或目录映射不存在")
    try:
        return await host_agent_hub.send_rpc(
            child.server_id,
            "worktree.merge_check",
            {
                "linux_username": child.linux_user,
                "home_dir": mapping.home_dir,
                "repo_dir": parent.work_dir,
                "source_branch": child.worktree_branch,
            },
            timeout=30.0,
        )
    except Exception as exc:
        raise _translate_worktree_rpc_error(exc, parent.work_dir, action="预检合并") from exc


@router.post("/sessions/{session_id}/worktree/merge")
async def merge_worktree_child(
    session_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    try:
        child, role = await resolve_session_access(db, current_user, session_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if role != "owner" or not child.parent_session_id or not child.worktree_branch:
        raise HTTPException(status_code=403, detail="仅 Owner 可合并 Worktree 子会话")
    parent = (await db.execute(select(AIClaudeSession).where(AIClaudeSession.id == child.parent_session_id))).scalars().first()
    mapping = (
        await db.execute(
            select(AIUserHostMapping).where(AIUserHostMapping.user_id == child.owner_id, AIUserHostMapping.server_id == child.server_id)
        )
    ).scalars().first()
    if not parent or not mapping:
        raise HTTPException(status_code=404, detail="父会话或目录映射不存在")
    try:
        res = await host_agent_hub.send_rpc(
            child.server_id,
            "worktree.merge",
            {
                "linux_username": child.linux_user,
                "home_dir": mapping.home_dir,
                "repo_dir": parent.work_dir,
                "source_branch": child.worktree_branch,
            },
            timeout=60.0,
        )
    except Exception as exc:
        raise _translate_worktree_rpc_error(exc, parent.work_dir, action="合并") from exc
    child.worktree_status = "merged"
    await db.commit()
    return res


@router.post("/sessions/{session_id}/worktree/discard")
async def discard_worktree_child(
    session_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """丢弃 Worktree 子会话：停止进程、清理远程 worktree 与分支并归档子会话"""
    try:
        child, role = await resolve_session_access(db, current_user, session_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if role != "owner" or not child.parent_session_id or not child.worktree_branch:
        raise HTTPException(status_code=403, detail="仅 Owner 可丢弃 Worktree 子会话")
    parent = (await db.execute(select(AIClaudeSession).where(AIClaudeSession.id == child.parent_session_id))).scalars().first()
    mapping = (
        await db.execute(
            select(AIUserHostMapping).where(
                AIUserHostMapping.user_id == child.owner_id,
                AIUserHostMapping.server_id == child.server_id,
            )
        )
    ).scalars().first()

    if await host_agent_hub.is_online_async(child.server_id):
        try:
            await host_agent_hub.send_rpc(child.server_id, "exec.close", {"session_id": str(child.id)}, timeout=10.0)
        except Exception:
            pass
        if parent and mapping:
            try:
                await host_agent_hub.send_rpc(
                    child.server_id,
                    "worktree.remove",
                    {
                        "linux_username": child.linux_user,
                        "home_dir": mapping.home_dir,
                        "repo_dir": parent.work_dir,
                        "worktree_dir": child.work_dir,
                        "branch": child.worktree_branch,
                    },
                    timeout=30.0,
                )
            except Exception:
                pass
    child.worktree_status = "discarded"
    child.status = "archived"
    await db.commit()
    return {"discarded": True}


# ===================== 任务直派与批量派发 =====================


@router.get("/batch-tasks")
async def list_claude_batch_tasks(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    rows = (
        await db.execute(
            select(AIClaudeBatchTask)
            .where(
                AIClaudeBatchTask.tenant_id == current_user.tenant_id,
                AIClaudeBatchTask.creator_id == current_user.id,
            )
            .order_by(desc(AIClaudeBatchTask.created_at))
            .limit(50)
        )
    ).scalars().all()
    return [r.to_dict() for r in rows]


@router.post("/batch-tasks", status_code=status.HTTP_201_CREATED)
async def create_claude_batch_task_api(
    req: ClaudeBatchCreateReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    try:
        batch = await create_claude_batch_task_core(
            db=db,
            creator=current_user,
            session_id=req.session_id,
            entity_type=req.entity_type,
            entity_ids=req.entity_ids,
            strategy=req.strategy,
            extra_prompt=req.extra_prompt,
        )
        return batch.to_dict()
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/batch-tasks/{batch_id}")
async def get_claude_batch_task_detail(
    batch_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    batch = (
        await db.execute(
            select(AIClaudeBatchTask).where(
                AIClaudeBatchTask.id == batch_id,
                AIClaudeBatchTask.tenant_id == current_user.tenant_id,
            )
        )
    ).scalars().first()
    if batch is None:
        raise HTTPException(status_code=404, detail="批量任务不存在")
    if batch.creator_id != current_user.id and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="无权查看他人创建的批量任务")
    items = (
        await db.execute(
            select(AIClaudeBatchItem)
            .where(AIClaudeBatchItem.batch_task_id == batch.id)
            .order_by(asc(AIClaudeBatchItem.created_at))
        )
    ).scalars().all()
    return {**batch.to_dict(), "items": [i.to_dict() for i in items]}


@router.post("/batch-tasks/{batch_id}/items/{item_id}/retry")
async def retry_failed_batch_item(
    batch_id: uuid.UUID,
    item_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    batch = (
        await db.execute(
            select(AIClaudeBatchTask).where(
                AIClaudeBatchTask.id == batch_id,
                AIClaudeBatchTask.creator_id == current_user.id,
            )
        )
    ).scalars().first()
    if batch is None:
        raise HTTPException(status_code=404, detail="批量任务不存在")
    if batch.creator_id != current_user.id and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="无权查看他人创建的批量任务")
    item = (
        await db.execute(
            select(AIClaudeBatchItem).where(
                AIClaudeBatchItem.id == item_id,
                AIClaudeBatchItem.batch_task_id == batch.id,
            )
        )
    ).scalars().first()
    if item is None:
        raise HTTPException(status_code=404, detail="任务项不存在")
    item.status = "queued"
    item.error_message = None
    batch.status = "queued"
    await db.commit()
    await try_advance_batch_task(db, batch.id)
    return {"retried": True, "item_id": str(item.id)}


# ===================== 崩溃对账与 unknown 态人工解除（P2-2） =====================


class ResolveUnknownReq(BaseModel):
    resolution: str = Field(default="acknowledged", pattern="^(acknowledged|aborted)$")


@router.post("/sessions/{session_id}/reconcile")
async def reconcile_claude_session_api(
    session_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """手动触发当前会话所在执行机的权威状态对账（核验 Host Agent 进程并解除假死）。"""
    from app.modules.ai_platform.claude.reconcile import reconcile_server_runs

    try:
        sess, role = await resolve_session_access(db, current_user, session_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if role not in ("owner", "operate"):
        raise HTTPException(status_code=403, detail="无权对该会话执行对账恢复")
    summary = await reconcile_server_runs(sess.server_id)
    return {"ok": True, "session_id": str(sess.id), "summary": summary}


@router.post("/runs/{run_id}/resolve-unknown")
async def resolve_unknown_claude_run_api(
    run_id: uuid.UUID,
    req: ResolveUnknownReq | None = None,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """人工确认 unknown 态异常轮次，解除门禁并恢复后续排队指令。"""
    from app.modules.ai_platform.claude.reconcile import resolve_unknown_run

    resolution = req.resolution if req else "acknowledged"
    try:
        return await resolve_unknown_run(db, current_user, run_id, resolution=resolution)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
