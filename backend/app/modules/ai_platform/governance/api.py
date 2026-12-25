"""
AI 平台治理、三层统一审批中心、个人策略配置与安全审计日志 API
挂载前缀：`/api/v1/ai-platform/governance`
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.core.crypto import redact_sensitive_text
from app.core.database import get_async_session
from app.models.user import User
from app.modules.ai_platform.adapters.testops_tools import execute_confirmed_intent
from app.modules.ai_platform.claude.runtime import decide_claude_approval
from app.modules.ai_platform.models.assistant import AIIntent
from app.modules.ai_platform.models.claude import AIClaudeApproval, AIClaudeSession
from app.modules.ai_platform.models.governance import AIApprovalRecord, AIAuditLog, AIUserPolicy

router = APIRouter(prefix="/governance", tags=["AI Platform Governance & Approvals"])

# 系统硬禁止工具/命令基线（最高优先级，永不可被个人或项目策略覆盖）
SYSTEM_HARD_DENY_BASH_PREFIXES = (
    "rm -rf /",
    "mkfs",
    "dd if=",
    ":(){",
    "shutdown",
    "reboot",
    "chmod -R 777 /",
)


def _require_gov_admin(user: User) -> None:
    if user.is_superuser:
        return
    perms = {
        p.code
        for g in (getattr(user, "groups", []) or [])
        for p in (getattr(g, "permissions", []) or [])
        if getattr(p, "code", None)
    } | {p.code for p in (getattr(user, "direct_permissions", []) or []) if getattr(p, "code", None)}
    if not (perms & {"ai.admin", "settings:manage"}):
        raise HTTPException(status_code=403, detail="需要平台管理员权限")


async def write_ai_audit_log(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    actor: User | None,
    event_type: str,
    target_type: str = "",
    target_id: str = "",
    action_result: str = "ok",
    summary: str = "",
    detail: dict[str, Any] | None = None,
) -> AIAuditLog:
    """脱敏写入全链路安全审计日志"""
    log_row = AIAuditLog(
        tenant_id=tenant_id,
        actor_id=actor.id if actor else None,
        actor_username=(actor.username if actor else "system"),
        event_type=event_type,
        target_type=target_type,
        target_id=str(target_id or ""),
        action_result=action_result,
        summary=redact_sensitive_text(summary)[:1000],
        detail=detail or {},
    )
    db.add(log_row)
    await db.flush()
    return log_row


class UserPolicyUpsertReq(BaseModel):
    permission_mode_max: str = Field(default="auto", pattern="^(manual|accept_edits|auto)$")
    allowed_server_ids: list[str] = Field(default_factory=list)
    builtin_tool_policies: dict[str, str] = Field(default_factory=dict)
    bash_prefix_policies: dict[str, str] = Field(default_factory=dict)
    platform_mcp_policies: dict[str, str] = Field(default_factory=dict)


class GovernanceApprovalCreateReq(BaseModel):
    category: str = Field(..., pattern="^(test_review|self_healing|quota_request|high_risk_batch)$")
    title: str = Field(..., min_length=1, max_length=240)
    detail: dict[str, Any] = Field(default_factory=dict)
    ref_type: str | None = None
    ref_id: str | None = None
    expires_hours: int = Field(default=24, ge=1, le=168)


class GovernanceApprovalDecideReq(BaseModel):
    decision: str = Field(..., pattern="^(approved|rejected)$")
    comment: str = Field(default="", max_length=500)


# ===================== 1. 管理员个人策略配置 =====================


@router.get("/policies")
async def list_user_policies(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    _require_gov_admin(current_user)
    rows = (
        await db.execute(
            select(AIUserPolicy, User.username, User.full_name)
            .outerjoin(User, User.id == AIUserPolicy.user_id)
            .where(AIUserPolicy.tenant_id == current_user.tenant_id)
            .order_by(desc(AIUserPolicy.updated_at))
        )
    ).all()
    policies_out = []
    for r, uname, fname in rows:
        d = r.to_dict()
        d["username"] = uname or "unknown"
        d["full_name"] = fname or uname or "未知用户"
        policies_out.append(d)
    from app.modules.ai_platform.governance.policy_engine import load_global_default_policy

    global_policy = await load_global_default_policy(db, current_user.tenant_id)
    return {
        "system_hard_deny_bash": list(SYSTEM_HARD_DENY_BASH_PREFIXES),
        "global_policy": global_policy,
        "policies": policies_out,
    }


@router.get("/policies/me")
async def get_my_effective_policy(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    from app.modules.ai_platform.governance.policy_engine import load_global_default_policy

    global_policy = await load_global_default_policy(db, current_user.tenant_id)
    row = (
        await db.execute(
            select(AIUserPolicy).where(
                AIUserPolicy.tenant_id == current_user.tenant_id,
                AIUserPolicy.user_id == current_user.id,
            )
        )
    ).scalars().first()
    return {
        "system_hard_deny_bash": list(SYSTEM_HARD_DENY_BASH_PREFIXES),
        "global_policy": global_policy,
        "policy": row.to_dict() if row else None,
    }


@router.put("/policies/global")
async def upsert_global_policy(
    req: UserPolicyUpsertReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """配置租户级全局默认 AI 安全执行策略（全员兜底，成员未单独覆盖时生效）"""
    _require_gov_admin(current_user)
    from app.modules.ai_platform.governance.policy_engine import GLOBAL_DEFAULT_POLICY_KV_KEY
    from app.modules.config_center.kv_service import set_kv

    payload = {
        "permission_mode_max": req.permission_mode_max,
        "allowed_server_ids": req.allowed_server_ids,
        "builtin_tool_policies": req.builtin_tool_policies,
        "bash_prefix_policies": req.bash_prefix_policies,
        "platform_mcp_policies": req.platform_mcp_policies,
    }
    await set_kv(
        db,
        tenant_id=current_user.tenant_id,
        scope_type="tenant",
        scope_id=str(current_user.tenant_id),
        key=GLOBAL_DEFAULT_POLICY_KV_KEY,
        value=payload,
        description="AI 平台租户级全局默认安全执行策略",
        actor_id=current_user.id,
        is_superuser=bool(current_user.is_superuser),
    )
    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="policy.global_updated",
        target_type="tenant",
        target_id=str(current_user.tenant_id),
        summary=f"更新全局默认 AI 执行策略 (max_mode={req.permission_mode_max})",
    )
    await db.commit()
    try:
        from app.modules.ai_platform.host.api import sync_global_policy_to_all_hosts

        await sync_global_policy_to_all_hosts(db, current_user.tenant_id)
    except Exception:
        pass
    return payload


@router.put("/policies/{target_user_id}")
async def upsert_user_policy(
    target_user_id: uuid.UUID,
    req: UserPolicyUpsertReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    _require_gov_admin(current_user)
    row = (
        await db.execute(
            select(AIUserPolicy).where(
                AIUserPolicy.tenant_id == current_user.tenant_id,
                AIUserPolicy.user_id == target_user_id,
            )
        )
    ).scalars().first()
    if row is None:
        row = AIUserPolicy(tenant_id=current_user.tenant_id, user_id=target_user_id)
        db.add(row)

    row.permission_mode_max = req.permission_mode_max
    row.allowed_server_ids = req.allowed_server_ids
    row.builtin_tool_policies = req.builtin_tool_policies
    row.bash_prefix_policies = req.bash_prefix_policies
    row.platform_mcp_policies = req.platform_mcp_policies
    row.updated_by_id = current_user.id
    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="policy.updated",
        target_type="user",
        target_id=str(target_user_id),
        summary=f"更新用户 AI 执行策略 (max_mode={req.permission_mode_max})",
    )
    await db.commit()
    await db.refresh(row)
    # 同步热推最新策略禁令至该用户所有活跃 Claude 会话进程，杜绝旧进程缓存绕过
    try:
        from app.modules.ai_platform.claude.runtime import broadcast_user_policy_to_active_sessions

        await broadcast_user_policy_to_active_sessions(db, current_user.tenant_id, target_user_id)
    except Exception:
        pass
    # 同步将权限放行/禁止规则写入宿主机 ~/.claude/settings.json，使终端 claude（含 auto 模式）同步生效
    try:
        from app.modules.ai_platform.host.api import sync_user_policy_to_hosts

        await sync_user_policy_to_hosts(db, current_user.tenant_id, target_user_id)
    except Exception:
        pass
    return row.to_dict()


# ===================== 2. 统一三层审批中心（汇聚 Claude 工具审批 + AI 写意图 + 高危/复核） =====================


@router.get("/approvals/unified")
async def list_unified_approvals(
    status_filter: str = Query(default="pending", alias="status"),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """三层审批统一聚合视图：1) Claude 工具审批 2) 助手写意图草稿 3) 高危与质量复核申请"""
    # 层 1：Claude 工具审批
    own_sess_ids = [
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
    cc_stmt = select(AIClaudeApproval).where(AIClaudeApproval.tenant_id == current_user.tenant_id)
    if not current_user.is_superuser:
        if own_sess_ids:
            cc_stmt = cc_stmt.where(AIClaudeApproval.session_id.in_(own_sess_ids))
        else:
            cc_stmt = cc_stmt.where(AIClaudeApproval.id.is_(None))
    if status_filter != "all":
        cc_stmt = cc_stmt.where(AIClaudeApproval.status == status_filter)
    cc_rows = (await db.execute(cc_stmt.order_by(desc(AIClaudeApproval.created_at)).limit(50))).scalars().all()

    # 层 2：AI 写意图草稿
    intent_stmt = select(AIIntent).where(AIIntent.tenant_id == current_user.tenant_id)
    if not current_user.is_superuser:
        intent_stmt = intent_stmt.where(AIIntent.creator_id == current_user.id)
    if status_filter != "all":
        intent_stmt = intent_stmt.where(AIIntent.status == status_filter)
    intent_rows = (await db.execute(intent_stmt.order_by(desc(AIIntent.created_at)).limit(50))).scalars().all()

    # 层 3：高危与质量复核/超额申请
    gov_stmt = select(AIApprovalRecord).where(AIApprovalRecord.tenant_id == current_user.tenant_id)
    if not current_user.is_superuser:
        gov_stmt = gov_stmt.where(
            (AIApprovalRecord.requester_id == current_user.id) | (AIApprovalRecord.approver_id == current_user.id)
        )
    if status_filter != "all":
        gov_stmt = gov_stmt.where(AIApprovalRecord.status == status_filter)
    gov_rows = (await db.execute(gov_stmt.order_by(desc(AIApprovalRecord.created_at)).limit(50))).scalars().all()

    from app.modules.ai_platform.governance.policy_engine import classify_tool_risk

    sess_title_map = {
        sid: title
        for sid, title in (
            await db.execute(
                select(AIClaudeSession.id, AIClaudeSession.title).where(
                    AIClaudeSession.tenant_id == current_user.tenant_id
                )
            )
        ).all()
    }
    cc_out = []
    for r in cc_rows:
        d = r.to_dict()
        d["risk_level"] = classify_tool_risk(r.tool_name, r.tool_input)
        d["session_title"] = sess_title_map.get(r.session_id) or ""
        cc_out.append(d)

    # 聚合用户姓名与项目名称，避免前端展示裸 UUID
    user_ids: set[uuid.UUID] = set()
    for r in intent_rows:
        if r.creator_id:
            user_ids.add(r.creator_id)
        if r.confirmed_by_id:
            user_ids.add(r.confirmed_by_id)
    for r in gov_rows:
        if r.requester_id:
            user_ids.add(r.requester_id)
        if r.approver_id:
            user_ids.add(r.approver_id)
    user_name_map: dict[uuid.UUID, str] = {}
    if user_ids:
        u_rows = (
            await db.execute(select(User.id, User.full_name, User.username).where(User.id.in_(user_ids)))
        ).all()
        user_name_map = {uid: (fn or un or "") for uid, fn, un in u_rows}

    from app.models.project import Project

    proj_name_map = {
        str(pid): pname
        for pid, pname in (
            await db.execute(select(Project.id, Project.name).where(Project.tenant_id == current_user.tenant_id))
        ).all()
    }

    intents_out = []
    for r in intent_rows:
        d = r.to_dict()
        d["creator_name"] = user_name_map.get(r.creator_id, "")
        d["confirmed_by_name"] = user_name_map.get(r.confirmed_by_id, "") if r.confirmed_by_id else ""
        # 兼容早期草稿缺少 project_name 的情况，动态回填项目名
        dp = dict(d.get("diff_preview") or {})
        ap = dict(d.get("action_payload") or {})
        pid_str = str(ap.get("project_id") or dp.get("project_id") or "")
        if pid_str and pid_str in proj_name_map:
            if not dp.get("project_name"):
                dp["project_name"] = proj_name_map[pid_str]
            if not ap.get("project_name"):
                ap["project_name"] = proj_name_map[pid_str]
        d["diff_preview"] = dp
        d["action_payload"] = ap
        intents_out.append(d)

    gov_out = []
    for r in gov_rows:
        d = r.to_dict()
        d["requester_name"] = user_name_map.get(r.requester_id, "")
        d["approver_name"] = user_name_map.get(r.approver_id, "") if r.approver_id else ""
        gov_out.append(d)

    return {
        "claude_tool_approvals": cc_out,
        "ai_intent_drafts": intents_out,
        "governance_approvals": gov_out,
    }


@router.post("/approvals", status_code=status.HTTP_201_CREATED)
async def create_governance_approval(
    req: GovernanceApprovalCreateReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    rec = AIApprovalRecord(
        tenant_id=current_user.tenant_id,
        category=req.category,
        requester_id=current_user.id,
        title=req.title,
        detail=req.detail,
        ref_type=req.ref_type,
        ref_id=req.ref_id,
        status="pending",
        expires_at=datetime.now(timezone.utc) + timedelta(hours=req.expires_hours),
    )
    db.add(rec)
    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="approval.created",
        target_type=req.category,
        target_id=str(req.ref_id or ""),
        summary=req.title,
    )
    await db.commit()
    await db.refresh(rec)
    return rec.to_dict()


@router.post("/approvals/{approval_id}/decide")
async def decide_governance_approval(
    approval_id: uuid.UUID,
    req: GovernanceApprovalDecideReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    rec = (
        await db.execute(
            select(AIApprovalRecord).where(
                AIApprovalRecord.id == approval_id,
                AIApprovalRecord.tenant_id == current_user.tenant_id,
            )
        )
    ).scalars().first()
    if rec is None:
        raise HTTPException(status_code=404, detail="审批单不存在")
    if rec.status != "pending":
        raise HTTPException(status_code=400, detail=f"审批单已处于 {rec.status} 状态")
    # 严禁申请人自审；未指定审批人时仅允许管理员审批
    if rec.requester_id == current_user.id and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="禁止自行审批本人提交的申请单")
    if rec.approver_id is not None:
        if rec.approver_id != current_user.id and not current_user.is_superuser:
            raise HTTPException(status_code=403, detail="无权审批该申请单")
    else:
        _require_gov_admin(current_user)

    now = datetime.now(timezone.utc)
    if rec.expires_at and rec.expires_at < now:
        rec.status = "expired"
        rec.decided_at = now
        await db.commit()
        raise HTTPException(status_code=400, detail="审批单已超时，已自动拒绝")

    rec.status = req.decision
    rec.approver_id = current_user.id
    rec.decision_comment = req.comment
    rec.decided_at = now
    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type=f"approval.{req.decision}",
        target_type=rec.category,
        target_id=str(rec.id),
        summary=f"{rec.title} -> {req.decision}",
    )
    await db.commit()
    await db.refresh(rec)
    return rec.to_dict()


# ===================== 3. 安全审计日志查询 =====================


@router.get("/audit-logs")
async def list_ai_audit_logs(
    event_type: str | None = Query(default=None),
    keyword: str | None = Query(default=None),
    days: int = Query(default=30, ge=1, le=365),
    limit: int = Query(default=150, ge=1, le=500),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    _require_gov_admin(current_user)
    since = datetime.now(timezone.utc) - timedelta(days=days)
    stmt = select(AIAuditLog).where(
        AIAuditLog.tenant_id == current_user.tenant_id,
        AIAuditLog.created_at >= since,
    )
    if event_type:
        ev = event_type.strip()
        if ev.endswith("."):
            stmt = stmt.where(AIAuditLog.event_type.startswith(ev))
        else:
            stmt = stmt.where(AIAuditLog.event_type == ev)
    if keyword and keyword.strip():
        kw = f"%{keyword.strip()}%"
        stmt = stmt.where(
            AIAuditLog.summary.ilike(kw)
            | AIAuditLog.actor_username.ilike(kw)
            | AIAuditLog.event_type.ilike(kw)
            | AIAuditLog.target_type.ilike(kw)
        )
    rows = (await db.execute(stmt.order_by(desc(AIAuditLog.created_at)).limit(limit))).scalars().all()
    return [r.to_dict() for r in rows]


# ===================== 4. 管理员全员对话审计（智能助手 + Claude 会话台 + 终端 CLI） =====================


@router.post("/audit/conversations/sync-terminal")
async def trigger_sync_terminal_cli_audits(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """管理员手动触发一次在线执行机终端 CLI 对话摘要增量同步"""
    _require_gov_admin(current_user)
    from app.modules.ai_platform.governance.cli_audit_sync import sync_terminal_cli_audits

    stat = await sync_terminal_cli_audits(db, tenant_id=current_user.tenant_id)
    return stat


@router.get("/audit/conversations")
async def list_all_users_conversations_for_audit(
    kind: str = Query(default="all", pattern="^(all|assistant|claude|terminal_cli)$"),
    user_id: uuid.UUID | None = Query(default=None),
    keyword: str | None = Query(default=None),
    days: int = Query(default=30, ge=1, le=365),
    limit: int = Query(default=100, ge=1, le=300),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """管理员全员对话监控列表：汇总租户内所有用户的智能助手对话、Claude 会话台与终端 CLI 会话"""
    _require_gov_admin(current_user)
    from sqlalchemy import func
    from app.modules.ai_platform.models.assistant import AIConversation, AIMessage
    from app.modules.ai_platform.models.claude import AIClaudeRun, AIClaudeSession
    from app.modules.ai_platform.models.governance import AITerminalCliAudit

    since = datetime.now(timezone.utc) - timedelta(days=days)
    kw = (keyword or "").strip().lower()
    items: list[dict[str, Any]] = []

    if kind in ("all", "assistant"):
        msg_cnt_sub = (
            select(AIMessage.conversation_id, func.count(AIMessage.id).label("cnt"))
            .group_by(AIMessage.conversation_id)
            .subquery()
        )
        stmt = (
            select(AIConversation, User.username, User.full_name, func.coalesce(msg_cnt_sub.c.cnt, 0))
            .outerjoin(User, User.id == AIConversation.owner_id)
            .outerjoin(msg_cnt_sub, msg_cnt_sub.c.conversation_id == AIConversation.id)
            .where(AIConversation.tenant_id == current_user.tenant_id, AIConversation.updated_at >= since)
        )
        if user_id is not None:
            stmt = stmt.where(AIConversation.owner_id == user_id)
        stmt = stmt.order_by(desc(AIConversation.updated_at)).limit(limit)
        for conv, uname, fname, mcnt in (await db.execute(stmt)).all():
            title = conv.title or "未命名对话"
            if kw and kw not in title.lower() and kw not in (uname or "").lower() and kw not in (fname or "").lower():
                continue
            items.append(
                {
                    "id": str(conv.id),
                    "kind": "assistant",
                    "title": title,
                    "owner_id": str(conv.owner_id) if conv.owner_id else None,
                    "owner_username": uname or "unknown",
                    "owner_name": fname or uname or "未知用户",
                    "scope_type": conv.scope_type,
                    "turns_count": int(mcnt),
                    "status": "archived" if getattr(conv, "is_archived", False) else "active",
                    "work_dir": "",
                    "model": "",
                    "created_at": conv.created_at.isoformat() if conv.created_at else None,
                    "updated_at": conv.updated_at.isoformat() if conv.updated_at else None,
                }
            )

    if kind in ("all", "claude"):
        run_cnt_sub = (
            select(AIClaudeRun.session_id, func.count(AIClaudeRun.id).label("cnt"))
            .group_by(AIClaudeRun.session_id)
            .subquery()
        )
        stmt = (
            select(AIClaudeSession, User.username, User.full_name, func.coalesce(run_cnt_sub.c.cnt, 0))
            .outerjoin(User, User.id == AIClaudeSession.owner_id)
            .outerjoin(run_cnt_sub, run_cnt_sub.c.session_id == AIClaudeSession.id)
            .where(AIClaudeSession.tenant_id == current_user.tenant_id, AIClaudeSession.updated_at >= since)
        )
        if user_id is not None:
            stmt = stmt.where(AIClaudeSession.owner_id == user_id)
        stmt = stmt.order_by(desc(AIClaudeSession.updated_at)).limit(limit)
        for sess, uname, fname, rcnt in (await db.execute(stmt)).all():
            title = sess.title or "Claude 会话"
            if (
                kw
                and kw not in title.lower()
                and kw not in (sess.work_dir or "").lower()
                and kw not in (uname or "").lower()
                and kw not in (fname or "").lower()
            ):
                continue
            items.append(
                {
                    "id": str(sess.id),
                    "kind": "claude",
                    "title": title,
                    "owner_id": str(sess.owner_id) if sess.owner_id else None,
                    "owner_username": uname or "unknown",
                    "owner_name": fname or uname or "未知用户",
                    "scope_type": sess.permission_mode,
                    "turns_count": int(rcnt),
                    "status": sess.status,
                    "work_dir": sess.work_dir or "",
                    "model": sess.model or "",
                    "created_at": sess.created_at.isoformat() if sess.created_at else None,
                    "updated_at": sess.updated_at.isoformat() if sess.updated_at else None,
                }
            )

    if kind in ("all", "terminal_cli"):
        stmt = (
            select(AITerminalCliAudit, User.username, User.full_name)
            .outerjoin(User, User.id == AITerminalCliAudit.owner_id)
            .where(
                AITerminalCliAudit.tenant_id == current_user.tenant_id,
                AITerminalCliAudit.last_active_at >= since,
            )
        )
        if user_id is not None:
            stmt = stmt.where(AITerminalCliAudit.owner_id == user_id)
        stmt = stmt.order_by(desc(AITerminalCliAudit.last_active_at)).limit(limit)
        for row, uname, fname in (await db.execute(stmt)).all():
            title = row.title or f"终端 CLI ({row.cli_session_id[:8]})"
            if (
                kw
                and kw not in title.lower()
                and kw not in (row.project_dir or "").lower()
                and kw not in (uname or "").lower()
                and kw not in (fname or "").lower()
                and kw not in (row.linux_username or "").lower()
            ):
                continue
            items.append(
                {
                    "id": str(row.id),
                    "kind": "terminal_cli",
                    "title": title,
                    "owner_id": str(row.owner_id) if row.owner_id else None,
                    "owner_username": uname or row.linux_username or "unknown",
                    "owner_name": fname or uname or row.linux_username or "未知用户",
                    "scope_type": row.linux_username,
                    "turns_count": int(row.turns_count or len(row.turns_summary or [])),
                    "status": "synced",
                    "work_dir": row.project_dir or "",
                    "model": row.model or "",
                    "created_at": row.created_at.isoformat() if row.created_at else None,
                    "updated_at": row.last_active_at.isoformat() if row.last_active_at else None,
                }
            )

    items.sort(key=lambda x: x.get("updated_at") or "", reverse=True)
    return items[:limit]


@router.get("/audit/conversations/{kind}/{session_id}")
async def get_audit_conversation_detail(
    kind: str,
    session_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """管理员查看单条全员对话的脱敏完整记录（支持 assistant 与 claude）"""
    _require_gov_admin(current_user)
    from app.modules.ai_platform.models.assistant import AIConversation, AIMessage
    from app.modules.ai_platform.models.claude import AIClaudeRun, AIClaudeSession

    if kind == "assistant":
        conv = (
            await db.execute(
                select(AIConversation).where(
                    AIConversation.id == session_id,
                    AIConversation.tenant_id == current_user.tenant_id,
                )
            )
        ).scalars().first()
        if conv is None:
            raise HTTPException(status_code=404, detail="对话不存在")
        owner = (await db.execute(select(User).where(User.id == conv.owner_id))).scalars().first()
        msgs = (
            await db.execute(
                select(AIMessage)
                .where(AIMessage.conversation_id == conv.id)
                .order_by(AIMessage.created_at.asc())
                .limit(200)
            )
        ).scalars().all()
        return {
            "kind": "assistant",
            "id": str(conv.id),
            "title": conv.title,
            "owner_username": owner.username if owner else "unknown",
            "owner_name": (owner.full_name or owner.username) if owner else "未知用户",
            "messages": [
                {
                    "id": str(m.id),
                    "role": m.role,
                    "content": redact_sensitive_text(m.content or ""),
                    "tool_calls": m.tool_traces or [],
                    "created_at": m.created_at.isoformat() if m.created_at else None,
                }
                for m in msgs
            ],
        }

    if kind == "claude":
        sess = (
            await db.execute(
                select(AIClaudeSession).where(
                    AIClaudeSession.id == session_id,
                    AIClaudeSession.tenant_id == current_user.tenant_id,
                )
            )
        ).scalars().first()
        if sess is None:
            raise HTTPException(status_code=404, detail="Claude 会话不存在")
        owner = (await db.execute(select(User).where(User.id == sess.owner_id))).scalars().first()
        runs = (
            await db.execute(
                select(AIClaudeRun)
                .where(AIClaudeRun.session_id == sess.id)
                .order_by(AIClaudeRun.created_at.asc())
                .limit(100)
            )
        ).scalars().all()
        messages = []
        for r in runs:
            messages.append(
                {
                    "id": f"{r.id}-prompt",
                    "role": "user",
                    "content": redact_sensitive_text(r.prompt or ""),
                    "status": r.status,
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                }
            )
            if r.result_text or r.error_message:
                messages.append(
                    {
                        "id": f"{r.id}-result",
                        "role": "assistant",
                        "content": redact_sensitive_text(r.result_text or r.error_message or ""),
                        "status": r.status,
                        "created_at": r.updated_at.isoformat() if r.updated_at else None,
                    }
                )
        return {
            "kind": "claude",
            "id": str(sess.id),
            "title": sess.title,
            "work_dir": sess.work_dir,
            "model": sess.model or "default",
            "owner_username": owner.username if owner else "unknown",
            "owner_name": (owner.full_name or owner.username) if owner else "未知用户",
            "messages": messages,
        }

    if kind == "terminal_cli":
        from app.modules.ai_platform.models.governance import AITerminalCliAudit

        rec = (
            await db.execute(
                select(AITerminalCliAudit).where(
                    AITerminalCliAudit.id == session_id,
                    AITerminalCliAudit.tenant_id == current_user.tenant_id,
                )
            )
        ).scalars().first()
        if rec is None:
            raise HTTPException(status_code=404, detail="终端 CLI 审计记录不存在")
        owner = (
            (await db.execute(select(User).where(User.id == rec.owner_id))).scalars().first()
            if rec.owner_id
            else None
        )
        return {
            "kind": "terminal_cli",
            "id": str(rec.id),
            "title": rec.title,
            "work_dir": rec.project_dir,
            "model": rec.model or "default",
            "linux_username": rec.linux_username,
            "cli_session_id": rec.cli_session_id,
            "owner_username": owner.username if owner else rec.linux_username,
            "owner_name": (owner.full_name or owner.username) if owner else rec.linux_username,
            "messages": [
                {
                    "id": str(m.get("id") or idx),
                    "role": m.get("role") or "user",
                    "content": redact_sensitive_text(str(m.get("content") or "")),
                    "tools": m.get("tools") or [],
                    "created_at": m.get("created_at"),
                }
                for idx, m in enumerate(rec.turns_summary or [])
            ],
        }

    raise HTTPException(status_code=400, detail="不支持的会话类型")


# ===================== 5. 管理员全员目录空间与服务器磁盘水位统计 =====================

_STORAGE_USAGE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_STORAGE_CACHE_TTL_SEC = 60.0


@router.get("/audit/storage-usage")
async def get_all_users_storage_usage(
    server_id: uuid.UUID | None = Query(default=None),
    force_refresh: bool = Query(default=False),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """管理员查看所有执行服务器磁盘水位与全员个人隔离目录空间占用排行"""
    _require_gov_admin(current_user)
    import time as _time
    from app.modules.ai_platform.host.hub import host_agent_hub
    from app.modules.ai_platform.models.host import AIServer, AIUserHostMapping

    cache_key = f"{current_user.tenant_id}:{server_id or 'all'}"
    now_mono = _time.monotonic()
    if not force_refresh and cache_key in _STORAGE_USAGE_CACHE:
        cached_at, cached_payload = _STORAGE_USAGE_CACHE[cache_key]
        if now_mono - cached_at < _STORAGE_CACHE_TTL_SEC:
            return cached_payload

    srv_stmt = (
        select(AIServer)
        .where(AIServer.tenant_id == current_user.tenant_id, AIServer.enabled.is_(True))
        .order_by(AIServer.scope.asc(), AIServer.name.asc())
    )
    if server_id is not None:
        srv_stmt = srv_stmt.where(AIServer.id == server_id)
    servers = (await db.execute(srv_stmt)).scalars().all()

    server_items: list[dict[str, Any]] = []
    user_items: list[dict[str, Any]] = []

    total_disk_bytes = 0
    total_disk_used = 0
    total_disk_free = 0
    total_user_bytes = 0
    online_servers = 0

    for srv in servers:
        mappings = (
            await db.execute(
                select(AIUserHostMapping, User.username, User.full_name)
                .outerjoin(User, User.id == AIUserHostMapping.user_id)
                .where(
                    AIUserHostMapping.tenant_id == current_user.tenant_id,
                    AIUserHostMapping.server_id == srv.id,
                    AIUserHostMapping.status == "active",
                )
            )
        ).all()

        online = await host_agent_hub.is_online_async(srv.id)
        if online:
            online_servers += 1

        rpc_resp: dict[str, Any] | None = None
        if online:
            users_payload = [
                {"linux_username": m.linux_username, "home_dir": m.home_dir}
                for m, _, _ in mappings
                if m.linux_username and m.home_dir
            ]
            try:
                rpc_resp = await host_agent_hub.send_rpc(
                    srv.id,
                    "storage.usage",
                    {"home_base_dir": srv.home_base_dir or "/archive/home", "users": users_payload},
                    timeout=30.0,
                )
            except Exception:
                rpc_resp = None

        disk_total = int((rpc_resp or {}).get("disk_total_bytes") or 0)
        disk_used = int((rpc_resp or {}).get("disk_used_bytes") or 0)
        disk_free = int((rpc_resp or {}).get("disk_free_bytes") or 0)
        disk_pct = float((rpc_resp or {}).get("disk_used_pct") or 0.0)
        srv_users_bytes = int((rpc_resp or {}).get("users_total_bytes") or 0)

        total_disk_bytes += disk_total
        total_disk_used += disk_used
        total_disk_free += disk_free
        total_user_bytes += srv_users_bytes

        server_items.append(
            {
                "server_id": str(srv.id),
                "server_name": srv.name,
                "host": srv.host,
                "scope": srv.scope or "global",
                "online": online,
                "home_base_dir": srv.home_base_dir,
                "disk_total_bytes": disk_total,
                "disk_used_bytes": disk_used,
                "disk_free_bytes": disk_free,
                "disk_used_pct": disk_pct,
                "users_total_bytes": srv_users_bytes,
                "users_count": len(mappings),
            }
        )

        stat_by_linux = {
            str(item.get("linux_username") or ""): item
            for item in ((rpc_resp or {}).get("users") or [])
        }
        for m, uname, fname in mappings:
            st = stat_by_linux.get(m.linux_username) or {}
            used_b = int(st.get("used_bytes") or 0)
            pct = round((used_b / disk_total) * 100.0, 2) if disk_total > 0 else 0.0
            user_items.append(
                {
                    "id": f"{srv.id}:{m.user_id}",
                    "user_id": str(m.user_id),
                    "username": uname or m.linux_username,
                    "full_name": fname or uname or m.linux_username,
                    "server_id": str(srv.id),
                    "server_name": srv.name,
                    "linux_username": m.linux_username,
                    "home_dir": m.home_dir,
                    "used_bytes": used_b,
                    "disk_total_bytes": disk_total,
                    "pct_of_disk": pct,
                    "top_subdirs": st.get("top_subdirs") or [],
                    "exists": bool(st.get("exists", False)) if online else None,
                    "online": online,
                }
            )

    user_items.sort(key=lambda x: (x["used_bytes"], x["username"]), reverse=True)
    result = {
        "scanned_at": datetime.now(timezone.utc).isoformat(),
        "summary": {
            "total_servers": len(server_items),
            "online_servers": online_servers,
            "total_users_provisioned": len(user_items),
            "total_user_bytes": total_user_bytes,
            "disk_total_bytes": total_disk_bytes,
            "disk_used_bytes": total_disk_used,
            "disk_free_bytes": total_disk_free,
        },
        "servers": server_items,
        "by_user": user_items,
    }
    _STORAGE_USAGE_CACHE[cache_key] = (now_mono, result)
    return result


# ===================== 6. 宿主机实时 CPU/内存/进程监控与高危用户安全查杀 =====================


class ResourceKillReq(BaseModel):
    server_id: uuid.UUID
    user_id: uuid.UUID
    scope: str = Field(..., pattern="^(pid|ai_sessions|all_user_procs)$")
    pid: int | None = Field(default=None, ge=2)
    reason: str = Field(default="", max_length=500)


def _evaluate_user_resource_risk(
    *,
    mem_pct: float,
    mem_rss_bytes: int,
    cpu_pct: float,
    proc_count: int,
    mem_warn_pct: float,
    mem_crit_pct: float,
    cpu_warn_pct: float,
    cpu_crit_pct: float,
    proc_crit_count: int,
) -> tuple[str, list[str]]:
    """按阈值判定单用户在某服务器上的资源风险等级（critical / warning / normal）及原因列表"""
    reasons: list[str] = []
    level = "normal"

    mem_gb = mem_rss_bytes / (1024 ** 3)
    if mem_pct >= mem_crit_pct:
        level = "critical"
        reasons.append(f"内存占比 {mem_pct:.1f}% ({mem_gb:.2f} GB) ≥ 高危阈值 {mem_crit_pct:.0f}%")
    elif mem_pct >= mem_warn_pct:
        if level != "critical":
            level = "warning"
        reasons.append(f"内存占比 {mem_pct:.1f}% ({mem_gb:.2f} GB) ≥ 预警阈值 {mem_warn_pct:.0f}%")

    if cpu_pct >= cpu_crit_pct:
        level = "critical"
        reasons.append(f"CPU 占用 {cpu_pct:.0f}% ≥ 高危阈值 {cpu_crit_pct:.0f}%")
    elif cpu_pct >= cpu_warn_pct:
        if level != "critical":
            level = "warning"
        reasons.append(f"CPU 占用 {cpu_pct:.0f}% ≥ 预警阈值 {cpu_warn_pct:.0f}%")

    if proc_count >= proc_crit_count:
        level = "critical"
        reasons.append(f"活跃进程数 {proc_count} ≥ 高危阈值 {proc_crit_count}")

    return level, reasons


@router.get("/audit/resource-usage")
async def get_all_users_resource_usage(
    server_id: uuid.UUID | None = Query(default=None),
    mem_warn_pct: float = Query(default=20.0, ge=1.0, le=95.0),
    mem_crit_pct: float = Query(default=35.0, ge=2.0, le=100.0),
    cpu_warn_pct: float = Query(default=150.0, ge=10.0, le=6400.0),
    cpu_crit_pct: float = Query(default=300.0, ge=20.0, le=6400.0),
    proc_crit_count: int = Query(default=50, ge=5, le=2000),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """管理员实时查看各执行服务器 CPU/内存水位，以及每个具体用户在各服务器上的资源占用、进程明细与高危预警标记"""
    _require_gov_admin(current_user)
    import asyncio as _asyncio
    from collections import Counter as _Counter
    from app.modules.ai_platform.host.hub import host_agent_hub
    from app.modules.ai_platform.models.host import AIServer, AITerminalSession, AIUserHostMapping

    srv_stmt = (
        select(AIServer)
        .where(AIServer.tenant_id == current_user.tenant_id, AIServer.enabled.is_(True))
        .order_by(AIServer.scope.asc(), AIServer.name.asc())
    )
    if server_id is not None:
        srv_stmt = srv_stmt.where(AIServer.id == server_id)
    servers = (await db.execute(srv_stmt)).scalars().all()

    # 预加载活跃 Claude 会话数与 Web 终端数（按 server_id, user_id 聚合）
    cc_rows = (
        await db.execute(
            select(AIClaudeSession.server_id, AIClaudeSession.owner_id).where(
                AIClaudeSession.tenant_id == current_user.tenant_id,
                AIClaudeSession.status.notin_(["archived", "deleted"]),
            )
        )
    ).all()
    cc_count_map = _Counter((sid, uid) for sid, uid in cc_rows)

    term_rows = (
        await db.execute(
            select(AITerminalSession.server_id, AITerminalSession.user_id).where(
                AITerminalSession.tenant_id == current_user.tenant_id,
                AITerminalSession.status == "active",
            )
        )
    ).all()
    term_count_map = _Counter((sid, uid) for sid, uid in term_rows)

    # 读取每台服务器的已开通用户映射
    srv_mappings: dict[uuid.UUID, list[tuple[AIUserHostMapping, str | None, str | None]]] = {}
    for srv in servers:
        rows = (
            await db.execute(
                select(AIUserHostMapping, User.username, User.full_name)
                .outerjoin(User, User.id == AIUserHostMapping.user_id)
                .where(
                    AIUserHostMapping.tenant_id == current_user.tenant_id,
                    AIUserHostMapping.server_id == srv.id,
                    AIUserHostMapping.status == "active",
                )
            )
        ).all()
        srv_mappings[srv.id] = list(rows)

    async def _probe_server(srv: AIServer) -> tuple[AIServer, bool, dict[str, Any] | None]:
        online = await host_agent_hub.is_online_async(srv.id)
        if not online:
            return srv, False, None
        users_payload = [
            {"linux_username": m.linux_username}
            for m, _, _ in srv_mappings.get(srv.id, [])
            if m.linux_username
        ]
        try:
            resp = await host_agent_hub.send_rpc(
                srv.id,
                "resource.usage",
                {"users": users_payload},
                timeout=15.0,
            )
            return srv, True, resp if isinstance(resp, dict) else None
        except Exception:
            return srv, True, None

    probe_results = await _asyncio.gather(*(_probe_server(s) for s in servers))

    server_items: list[dict[str, Any]] = []
    user_items: list[dict[str, Any]] = []
    online_servers = 0
    total_user_mem_bytes = 0
    total_user_procs = 0
    critical_users = 0
    warning_users = 0

    for srv, online, rpc_resp in probe_results:
        if online:
            online_servers += 1
        host_info = (rpc_resp or {}).get("host") or {}
        cpu_cores = int(host_info.get("cpu_cores") or 0)
        cpu_used_pct = float(host_info.get("cpu_used_pct") or 0.0)
        load1 = float(host_info.get("load1") or 0.0)
        load5 = float(host_info.get("load5") or 0.0)
        load15 = float(host_info.get("load15") or 0.0)
        mem_total = int(host_info.get("mem_total_bytes") or 0)
        mem_used = int(host_info.get("mem_used_bytes") or 0)
        mem_avail = int(host_info.get("mem_available_bytes") or 0)
        mem_pct = float(host_info.get("mem_used_pct") or 0.0)
        swap_total = int(host_info.get("swap_total_bytes") or 0)
        swap_used = int(host_info.get("swap_used_bytes") or 0)
        active_ptys = int(host_info.get("active_ptys") or 0)
        active_claude_procs = int(host_info.get("active_claude_procs") or 0)

        host_risk = "normal"
        if online and (mem_pct >= 85.0 or cpu_used_pct >= 90.0 or (cpu_cores > 0 and load1 >= cpu_cores * 1.5)):
            host_risk = "critical"
        elif online and (mem_pct >= 70.0 or cpu_used_pct >= 75.0 or (cpu_cores > 0 and load1 >= cpu_cores)):
            host_risk = "warning"

        stat_by_linux = {
            str(item.get("linux_username") or ""): item
            for item in ((rpc_resp or {}).get("users") or [])
        }
        mappings = srv_mappings.get(srv.id, [])

        srv_high_risk_users = 0
        for m, uname, fname in mappings:
            st = stat_by_linux.get(m.linux_username) or {}
            u_mem = int(st.get("mem_rss_bytes") or 0)
            u_mem_pct = float(st.get("mem_pct") or 0.0)
            u_cpu = float(st.get("cpu_pct") or 0.0)
            u_procs = int(st.get("proc_count") or 0)

            risk_level, risk_reasons = (
                _evaluate_user_resource_risk(
                    mem_pct=u_mem_pct,
                    mem_rss_bytes=u_mem,
                    cpu_pct=u_cpu,
                    proc_count=u_procs,
                    mem_warn_pct=mem_warn_pct,
                    mem_crit_pct=mem_crit_pct,
                    cpu_warn_pct=cpu_warn_pct,
                    cpu_crit_pct=cpu_crit_pct,
                    proc_crit_count=proc_crit_count,
                )
                if online
                else ("normal", [])
            )
            if risk_level == "critical":
                critical_users += 1
                srv_high_risk_users += 1
            elif risk_level == "warning":
                warning_users += 1

            total_user_mem_bytes += u_mem
            total_user_procs += u_procs

            user_items.append(
                {
                    "id": f"{srv.id}:{m.user_id}",
                    "user_id": str(m.user_id),
                    "username": uname or m.linux_username,
                    "full_name": fname or uname or m.linux_username,
                    "server_id": str(srv.id),
                    "server_name": srv.name,
                    "server_host": srv.host,
                    "linux_username": m.linux_username,
                    "online": online,
                    "agent_supported": bool(rpc_resp is not None) if online else False,
                    "proc_count": u_procs,
                    "cpu_pct": u_cpu,
                    "mem_rss_bytes": u_mem,
                    "mem_pct": u_mem_pct,
                    "host_mem_total_bytes": mem_total,
                    "claude_proc_count": int(st.get("claude_proc_count") or 0),
                    "terminal_proc_count": int(st.get("terminal_proc_count") or 0),
                    "build_proc_count": int(st.get("build_proc_count") or 0),
                    "claude_sessions_count": int(cc_count_map.get((srv.id, m.user_id), 0)),
                    "terminal_sessions_count": int(term_count_map.get((srv.id, m.user_id), 0)),
                    "risk_level": risk_level,
                    "risk_reasons": risk_reasons,
                    "top_processes": st.get("top_processes") or [],
                }
            )

        server_items.append(
            {
                "server_id": str(srv.id),
                "server_name": srv.name,
                "host": srv.host,
                "scope": srv.scope or "global",
                "online": online,
                "agent_supported": bool(rpc_resp is not None) if online else False,
                "cpu_cores": cpu_cores,
                "cpu_used_pct": cpu_used_pct,
                "load1": load1,
                "load5": load5,
                "load15": load15,
                "mem_total_bytes": mem_total,
                "mem_used_bytes": mem_used,
                "mem_available_bytes": mem_avail,
                "mem_used_pct": mem_pct,
                "swap_total_bytes": swap_total,
                "swap_used_bytes": swap_used,
                "active_ptys": active_ptys,
                "active_claude_procs": active_claude_procs,
                "users_count": len(mappings),
                "high_risk_users": srv_high_risk_users,
                "risk_level": host_risk,
            }
        )

    risk_rank = {"critical": 2, "warning": 1, "normal": 0}
    user_items.sort(
        key=lambda x: (risk_rank.get(x["risk_level"], 0), x["mem_rss_bytes"], x["cpu_pct"], x["proc_count"]),
        reverse=True,
    )

    return {
        "scanned_at": datetime.now(timezone.utc).isoformat(),
        "thresholds": {
            "mem_warn_pct": mem_warn_pct,
            "mem_crit_pct": mem_crit_pct,
            "cpu_warn_pct": cpu_warn_pct,
            "cpu_crit_pct": cpu_crit_pct,
            "proc_crit_count": proc_crit_count,
        },
        "summary": {
            "total_servers": len(server_items),
            "online_servers": online_servers,
            "critical_users": critical_users,
            "warning_users": warning_users,
            "total_user_procs": total_user_procs,
            "total_user_mem_bytes": total_user_mem_bytes,
        },
        "servers": server_items,
        "by_user": user_items,
    }


@router.post("/audit/resource-kill")
async def kill_user_server_resources(
    req: ResourceKillReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """管理员安全查杀指定用户在某服务器上的高耗进程 / AI 会话 / 全部用户进程，强制写入审计日志"""
    _require_gov_admin(current_user)
    from app.modules.ai_platform.host.hub import host_agent_hub
    from app.modules.ai_platform.models.claude import AIClaudeRun
    from app.modules.ai_platform.models.host import AIServer, AITerminalSession, AIUserHostMapping

    if req.scope == "pid" and req.pid is None:
        raise HTTPException(status_code=400, detail="单进程查杀必须指定 pid")

    srv = (
        await db.execute(
            select(AIServer).where(
                AIServer.id == req.server_id,
                AIServer.tenant_id == current_user.tenant_id,
            )
        )
    ).scalars().first()
    if srv is None:
        raise HTTPException(status_code=404, detail="目标服务器不存在")

    mapping = (
        await db.execute(
            select(AIUserHostMapping).where(
                AIUserHostMapping.tenant_id == current_user.tenant_id,
                AIUserHostMapping.server_id == req.server_id,
                AIUserHostMapping.user_id == req.user_id,
                AIUserHostMapping.status == "active",
            )
        )
    ).scalars().first()
    if mapping is None or not mapping.linux_username:
        raise HTTPException(status_code=404, detail="该用户在此服务器上未开通账号映射")

    target_user = (await db.execute(select(User).where(User.id == req.user_id))).scalars().first()
    target_label = (
        f"{target_user.full_name or target_user.username} ({target_user.username})"
        if target_user
        else mapping.linux_username
    )

    if not await host_agent_hub.is_online_async(req.server_id):
        raise HTTPException(status_code=503, detail=f"服务器 {srv.name} 当前离线，无法执行清理")

    # 收集该用户在该服务器上的活跃 Claude 会话 ID（供 Agent 优雅停止）
    session_ids: list[str] = []
    user_sessions: list[AIClaudeSession] = []
    if req.scope in ("ai_sessions", "all_user_procs"):
        user_sessions = list(
            (
                await db.execute(
                    select(AIClaudeSession).where(
                        AIClaudeSession.tenant_id == current_user.tenant_id,
                        AIClaudeSession.server_id == req.server_id,
                        AIClaudeSession.owner_id == req.user_id,
                        AIClaudeSession.status.notin_(["archived", "deleted"]),
                    )
                )
            )
            .scalars()
            .all()
        )
        session_ids = [str(s.id) for s in user_sessions]

    try:
        rpc_res = await host_agent_hub.send_rpc(
            req.server_id,
            "resource.kill",
            {
                "linux_username": mapping.linux_username,
                "scope": req.scope,
                "pid": req.pid,
                "session_ids": session_ids,
            },
            timeout=25.0,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"执行查杀失败：{exc}") from exc

    # 同步修正平台数据库中的运行状态，避免界面残留假“运行中”
    now_utc = datetime.now(timezone.utc)
    if req.scope in ("ai_sessions", "all_user_procs") and user_sessions:
        sess_uuids = [s.id for s in user_sessions]
        for s in user_sessions:
            if s.status in ("running", "waiting_approval"):
                s.status = "idle"
        running_runs = (
            await db.execute(
                select(AIClaudeRun).where(
                    AIClaudeRun.session_id.in_(sess_uuids),
                    AIClaudeRun.status.in_(["running", "waiting_approval"]),
                )
            )
        ).scalars().all()
        for r in running_runs:
            r.status = "cancelled"
            r.error_message = f"管理员资源治理终止：{req.reason or req.scope}"
            r.finished_at = now_utc

    if req.scope == "all_user_procs":
        active_terms = (
            await db.execute(
                select(AITerminalSession).where(
                    AITerminalSession.tenant_id == current_user.tenant_id,
                    AITerminalSession.server_id == req.server_id,
                    AITerminalSession.user_id == req.user_id,
                    AITerminalSession.status == "active",
                )
            )
        ).scalars().all()
        for t in active_terms:
            t.status = "closed"

    scope_labels = {
        "pid": f"查杀单进程 PID={req.pid}",
        "ai_sessions": "中止全部 AI 会话进程",
        "all_user_procs": "一键清理全部用户进程（紧急止血）",
    }
    killed_count = int((rpc_res or {}).get("killed_count") or 0)
    freed_bytes = int((rpc_res or {}).get("freed_mem_bytes") or 0)
    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="resource.process_killed",
        target_type="host_user",
        target_id=f"{req.server_id}:{req.user_id}",
        action_result="ok",
        summary=(
            f"在服务器「{srv.name}」对用户 {target_label}（{mapping.linux_username}）"
            f"执行「{scope_labels.get(req.scope, req.scope)}」，"
            f"终止 {killed_count} 个进程，释放约 {round(freed_bytes / (1024 * 1024), 1)} MB 内存"
            f"{f'；原因：{req.reason}' if req.reason else ''}"
        ),
        detail={
            "server_id": str(req.server_id),
            "server_name": srv.name,
            "user_id": str(req.user_id),
            "linux_username": mapping.linux_username,
            "scope": req.scope,
            "pid": req.pid,
            "reason": req.reason,
            "result": rpc_res,
        },
    )
    await db.commit()
    return {
        "ok": True,
        "server_name": srv.name,
        "target_user": target_label,
        "linux_username": mapping.linux_username,
        **(rpc_res or {}),
    }
