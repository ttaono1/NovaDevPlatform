"""
内置多轮快速对话助手、SSE 断线续传、写意图确认草稿与项目长期记忆 REST API
挂载前缀：`/api/v1/ai-platform/assistant`
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import asc, desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.core.database import get_async_session
from app.models.user import User
from app.modules.ai_platform.adapters.registry import domain_registry
from app.modules.ai_platform.adapters.testops_tools import (
    execute_confirmed_intent,
    get_visible_projects,
    update_pending_intent,
)
from app.modules.ai_platform.assistant.engine import (
    cancel_running_job,
    start_assistant_turn,
    stream_job_events_sse,
)
from app.modules.ai_platform.assistant.history_digest import (
    compact_conversation_history,
    get_latest_conversation_digest,
)
from app.modules.ai_platform.models.assistant import (
    AIConversation,
    AIIntent,
    AIJob,
    AIMessage,
    AIScopeMemory,
)

router = APIRouter(prefix="/assistant", tags=["AI Platform Assistant"])


# 仅约束合法标识符格式，具体支持的业务域由宿主注册到 domain_registry 动态决定（AI 核心不写死业务名）
SCOPE_TYPE_PATTERN = r"^[a-z][a-z0-9_]{1,39}$"


class ConversationCreateReq(BaseModel):
    scope_type: str = Field(default="personal", pattern=SCOPE_TYPE_PATTERN)
    scope_id: str | None = None
    title: str = Field(default="新对话", max_length=200)
    entry: str = Field(default="web", max_length=32)


class ConversationRenameReq(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    pinned: bool | None = None


class ChatTurnReq(BaseModel):
    conversation_id: uuid.UUID | None = None
    scope_type: str = Field(default="personal", pattern=SCOPE_TYPE_PATTERN)
    scope_id: str | None = None
    message: str = Field(..., min_length=1, max_length=32000)
    page_context: dict[str, Any] = Field(default_factory=dict)


class EntitySessionReq(BaseModel):
    entity_type: str = Field(..., min_length=1, max_length=40)
    entity_id: str = Field(..., min_length=1, max_length=64)
    title: str | None = Field(default=None, max_length=200)


class IntentUpdateReq(BaseModel):
    payload: dict[str, Any] = Field(default_factory=dict)


class IntentBatchDecideReq(BaseModel):
    intent_ids: list[uuid.UUID] = Field(..., min_length=1, max_length=50)
    action: str = Field(..., pattern="^(confirm|cancel)$")


class ScopeMemoryCreateReq(BaseModel):
    project_id: uuid.UUID
    category: str = Field(default="convention", max_length=32)
    title: str = Field(..., min_length=1, max_length=150)
    content: str = Field(..., min_length=1, max_length=4000)


@router.get("/scopes/projects")
async def list_conversable_projects(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """返回当前用户可开启「项目级对话」的可见项目列表"""
    projs = await get_visible_projects(db, current_user)
    return [{"id": str(p.id), "name": p.name} for p in projs]


@router.get("/context/{entity_type}/{entity_id}")
async def get_entity_ai_context(
    entity_type: str,
    entity_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """通过 DomainRegistry 获取任意业务实体的结构化 AI 上下文快照（含实时 RBAC 校验）"""
    provider = domain_registry.get_entity_provider(entity_type)
    if provider is None:
        raise HTTPException(status_code=400, detail=f"不支持的业务实体类型: {entity_type}")
    try:
        snap = await provider.get_snapshot(db, current_user, entity_id)
        return snap.to_dict()
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/entity-session")
async def ensure_entity_session(
    req: EntitySessionReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """幂等获取或创建某个业务实体的专属内嵌 AI 会话，并返回实体快照、历史消息与关联草稿"""
    provider = domain_registry.get_entity_provider(req.entity_type)
    if provider is None:
        raise HTTPException(status_code=400, detail=f"不支持的业务实体类型: {req.entity_type}")
    try:
        snap = await provider.get_snapshot(db, current_user, req.entity_id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    canonical_type = snap.entity_type
    conv = (
        await db.execute(
            select(AIConversation).where(
                AIConversation.tenant_id == current_user.tenant_id,
                AIConversation.owner_id == current_user.id,
                AIConversation.scope_type == canonical_type,
                AIConversation.scope_id == snap.entity_id,
            )
        )
    ).scalars().first()
    if conv is None:
        conv = AIConversation(
            tenant_id=current_user.tenant_id,
            owner_id=current_user.id,
            scope_type=canonical_type,
            scope_id=snap.entity_id,
            title=(req.title or f"{provider.display_label}：{snap.title}")[:200],
            entry="entity_panel",
        )
        db.add(conv)
        await db.commit()
        await db.refresh(conv)

    msgs = (
        await db.execute(
            select(AIMessage)
            .where(AIMessage.conversation_id == conv.id)
            .order_by(asc(AIMessage.created_at))
        )
    ).scalars().all()
    intents = (
        await db.execute(
            select(AIIntent)
            .where(AIIntent.conversation_id == conv.id)
            .order_by(desc(AIIntent.created_at))
        )
    ).scalars().all()
    active_job = (
        await db.execute(
            select(AIJob)
            .where(AIJob.conversation_id == conv.id, AIJob.status == "running")
            .order_by(desc(AIJob.created_at))
            .limit(1)
        )
    ).scalars().first()

    return {
        "context": snap.to_dict(),
        "conversation": conv.to_dict(),
        "messages": [m.to_dict() for m in msgs],
        "intents": [i.to_dict() for i in intents],
        "active_job_id": str(active_job.id) if active_job else None,
    }


@router.get("/conversations")
async def list_conversations(
    scope_type: str | None = Query(default=None),
    scope_id: str | None = Query(default=None),
    include_entity: bool = Query(default=False),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    stmt = (
        select(AIConversation)
        .where(
            AIConversation.tenant_id == current_user.tenant_id,
            AIConversation.owner_id == current_user.id,
        )
        .order_by(desc(AIConversation.pinned), desc(AIConversation.updated_at))
        .limit(100)
    )
    if scope_type:
        norm = domain_registry.normalize_entity_type(scope_type) if scope_type != "personal" else "personal"
        stmt = stmt.where(AIConversation.scope_type == norm)
    elif not include_entity:
        stmt = stmt.where(AIConversation.scope_type.in_(["personal", "project"]))
    if scope_id:
        stmt = stmt.where(AIConversation.scope_id == scope_id)
    rows = (await db.execute(stmt)).scalars().all()
    return [r.to_dict() for r in rows]


@router.post("/conversations", status_code=status.HTTP_201_CREATED)
async def create_conversation(
    req: ConversationCreateReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    if req.scope_type != "personal":
        if not domain_registry.is_supported_entity_type(req.scope_type):
            raise HTTPException(status_code=400, detail=f"未注册的业务域 scope_type: {req.scope_type}")
        if not req.scope_id:
            raise HTTPException(status_code=400, detail=f"{req.scope_type} 会话必须指定 scope_id")
        norm_scope = domain_registry.normalize_entity_type(req.scope_type)
        # 项目/实体个人上下文会话幂等复用
        existing = (
            await db.execute(
                select(AIConversation).where(
                    AIConversation.tenant_id == current_user.tenant_id,
                    AIConversation.owner_id == current_user.id,
                    AIConversation.scope_type == norm_scope,
                    AIConversation.scope_id == req.scope_id,
                )
            )
        ).scalars().first()
        if existing:
            return existing.to_dict()
        req.scope_type = norm_scope

    conv = AIConversation(
        tenant_id=current_user.tenant_id,
        owner_id=current_user.id,
        scope_type=req.scope_type,
        scope_id=req.scope_id,
        title=req.title.strip() or "新对话",
        entry=req.entry,
    )
    db.add(conv)
    await db.commit()
    await db.refresh(conv)
    return conv.to_dict()


@router.get("/conversations/{conversation_id}")
async def get_conversation_detail(
    conversation_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    conv = (
        await db.execute(
            select(AIConversation).where(
                AIConversation.id == conversation_id,
                AIConversation.tenant_id == current_user.tenant_id,
            )
        )
    ).scalars().first()
    if not conv:
        raise HTTPException(status_code=404, detail="会话不存在")
    if conv.owner_id != current_user.id and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="无权查看他人会话")

    msgs = (
        await db.execute(
            select(AIMessage)
            .where(AIMessage.conversation_id == conv.id)
            .order_by(asc(AIMessage.created_at))
        )
    ).scalars().all()

    intents = (
        await db.execute(
            select(AIIntent)
            .where(AIIntent.conversation_id == conv.id)
            .order_by(desc(AIIntent.created_at))
        )
    ).scalars().all()

    active_job = (
        await db.execute(
            select(AIJob)
            .where(AIJob.conversation_id == conv.id, AIJob.status == "running")
            .order_by(desc(AIJob.created_at))
            .limit(1)
        )
    ).scalars().first()

    latest_digest = await get_latest_conversation_digest(db, conv.id)
    return {
        "conversation": conv.to_dict(),
        "messages": [m.to_dict() for m in msgs],
        "intents": [i.to_dict() for i in intents],
        "active_job_id": str(active_job.id) if active_job else None,
        "digest": latest_digest.to_dict() if latest_digest else None,
    }


@router.get("/conversations/{conversation_id}/digest")
async def get_conversation_digest_endpoint(
    conversation_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    conv = (
        await db.execute(
            select(AIConversation).where(
                AIConversation.id == conversation_id,
                AIConversation.tenant_id == current_user.tenant_id,
            )
        )
    ).scalars().first()
    if not conv:
        raise HTTPException(status_code=404, detail="会话不存在")
    if conv.owner_id != current_user.id and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="无权查看他人会话摘要")
    digest = await get_latest_conversation_digest(db, conv.id)
    return {"digest": digest.to_dict() if digest else None}


@router.post("/conversations/{conversation_id}/digest/compact")
async def trigger_conversation_compact_endpoint(
    conversation_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    conv = (
        await db.execute(
            select(AIConversation).where(
                AIConversation.id == conversation_id,
                AIConversation.owner_id == current_user.id,
            )
        )
    ).scalars().first()
    if not conv:
        raise HTTPException(status_code=404, detail="会话不存在")
    try:
        return await compact_conversation_history(db, current_user, conv, force=True)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"摘要压缩失败: {exc}") from exc


@router.patch("/conversations/{conversation_id}")
async def update_conversation(
    conversation_id: uuid.UUID,
    req: ConversationRenameReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    conv = (
        await db.execute(
            select(AIConversation).where(
                AIConversation.id == conversation_id,
                AIConversation.owner_id == current_user.id,
            )
        )
    ).scalars().first()
    if not conv:
        raise HTTPException(status_code=404, detail="会话不存在")
    if req.title is not None:
        conv.title = req.title.strip() or conv.title
    if req.pinned is not None:
        conv.pinned = req.pinned
    await db.commit()
    return conv.to_dict()


@router.delete("/conversations/{conversation_id}")
async def delete_conversation(
    conversation_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    conv = (
        await db.execute(
            select(AIConversation).where(
                AIConversation.id == conversation_id,
                AIConversation.owner_id == current_user.id,
            )
        )
    ).scalars().first()
    if not conv:
        raise HTTPException(status_code=404, detail="会话不存在")
    await db.delete(conv)
    await db.commit()
    return {"deleted": True}


@router.post("/chat")
async def start_chat_turn_sse(
    req: ChatTurnReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """发起一轮对话并立即返回版本化 SSE 流（响应头带 `X-AI-Job-Id` 与 `X-AI-Conversation-Id` 便于断线重连）"""
    conv: AIConversation | None = None
    if req.conversation_id:
        conv = (
            await db.execute(
                select(AIConversation).where(
                    AIConversation.id == req.conversation_id,
                    AIConversation.owner_id == current_user.id,
                )
            )
        ).scalars().first()
        if not conv:
            raise HTTPException(status_code=404, detail="目标会话不存在")
    else:
        conv = AIConversation(
            tenant_id=current_user.tenant_id,
            owner_id=current_user.id,
            scope_type=req.scope_type,
            scope_id=req.scope_id,
            title=req.message.strip()[:40] or "新对话",
            entry="sidebar" if req.page_context.get("from_sidebar") else "web",
        )
        db.add(conv)
        await db.commit()
        await db.refresh(conv)

    job = await start_assistant_turn(
        db=db,
        user=current_user,
        conversation=conv,
        user_text=req.message,
        page_context=req.page_context,
    )
    headers = {
        "X-AI-Job-Id": str(job.id),
        "X-AI-Conversation-Id": str(conv.id),
        "Cache-Control": "no-cache",
    }
    return StreamingResponse(
        stream_job_events_sse(job_id=job.id, tenant_id=current_user.tenant_id, after_seq=0),
        media_type="text/event-stream",
        headers=headers,
    )


@router.get("/chat/events")
async def resume_chat_job_events_sse(
    job_id: uuid.UUID,
    after_seq: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_active_user),
):
    """刷新页面或网络闪断后，按 `job_id` + `after_seq` 零丢失续传 SSE 事件流"""
    return StreamingResponse(
        stream_job_events_sse(job_id=job_id, tenant_id=current_user.tenant_id, after_seq=after_seq),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache"},
    )


@router.post("/chat/{job_id}/cancel")
async def cancel_chat_job_endpoint(
    job_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    job = (
        await db.execute(
            select(AIJob).where(AIJob.id == job_id, AIJob.user_id == current_user.id)
        )
    ).scalars().first()
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    cancelled = cancel_running_job(job_id)
    return {"job_id": str(job_id), "cancelled": cancelled}


# ===================== 写意图草稿确认与项目长期记忆 =====================


@router.get("/intents")
async def list_my_pending_intents(
    status_filter: str = Query(default="pending", alias="status"),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    stmt = (
        select(AIIntent)
        .where(
            AIIntent.tenant_id == current_user.tenant_id,
            AIIntent.creator_id == current_user.id,
        )
        .order_by(desc(AIIntent.created_at))
        .limit(50)
    )
    if status_filter != "all":
        stmt = stmt.where(AIIntent.status == status_filter)
    rows = (await db.execute(stmt)).scalars().all()
    return [r.to_dict() for r in rows]


@router.get("/intents/{intent_id}")
async def get_intent_detail(
    intent_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    intent = (
        await db.execute(
            select(AIIntent).where(
                AIIntent.id == intent_id,
                AIIntent.tenant_id == current_user.tenant_id,
            )
        )
    ).scalars().first()
    if not intent:
        raise HTTPException(status_code=404, detail="写意图卡片不存在")
    if intent.creator_id != current_user.id and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="无权查看他人写意图卡片")
    d = intent.to_dict()
    creator = (await db.execute(select(User).where(User.id == intent.creator_id))).scalars().first()
    d["creator_name"] = (creator.full_name or creator.username) if creator else ""
    dp = dict(d.get("diff_preview") or {})
    ap = dict(d.get("action_payload") or {})
    pid_raw = str(ap.get("project_id") or dp.get("project_id") or "").strip()
    if pid_raw and not (ap.get("project_name") and dp.get("project_name")):
        try:
            from app.models.project import Project

            proj_obj = (
                await db.execute(
                    select(Project).where(Project.id == uuid.UUID(pid_raw), Project.tenant_id == current_user.tenant_id)
                )
            ).scalars().first()
            if proj_obj:
                dp.setdefault("project_name", proj_obj.name)
                ap.setdefault("project_name", proj_obj.name)
                d["diff_preview"] = dp
                d["action_payload"] = ap
        except Exception:
            pass
    return d


@router.patch("/intents/{intent_id}")
async def patch_pending_intent(
    intent_id: uuid.UUID,
    req: IntentUpdateReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    intent = (
        await db.execute(
            select(AIIntent).where(
                AIIntent.id == intent_id,
                AIIntent.tenant_id == current_user.tenant_id,
            )
        )
    ).scalars().first()
    if not intent:
        raise HTTPException(status_code=404, detail="写意图卡片不存在")
    if intent.creator_id != current_user.id and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="仅意图发起人本人或管理员可编辑草稿")
    try:
        updated = await update_pending_intent(db, current_user, intent, req.payload)
        from app.modules.ai_platform.governance.api import write_ai_audit_log

        await write_ai_audit_log(
            db,
            tenant_id=current_user.tenant_id,
            actor=current_user,
            event_type="assistant.intent_updated",
            target_type="ai_intent",
            target_id=str(updated.id),
            summary=f"编辑 AI 草稿：{updated.title or updated.intent_type}",
            detail={"intent_type": updated.intent_type, "title": updated.title},
        )
        await db.commit()
        await db.refresh(updated)
        d = updated.to_dict()
        creator = (await db.execute(select(User).where(User.id == updated.creator_id))).scalars().first()
        d["creator_name"] = (creator.full_name or creator.username) if creator else ""
        return d
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/intents/batch-decide")
async def batch_decide_intents(
    req: IntentBatchDecideReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    from app.modules.ai_platform.governance.api import write_ai_audit_log

    results: list[dict[str, Any]] = []
    ok_count = 0
    for iid in req.intent_ids:
        intent = (
            await db.execute(
                select(AIIntent).where(
                    AIIntent.id == iid,
                    AIIntent.tenant_id == current_user.tenant_id,
                )
            )
        ).scalars().first()
        if not intent:
            results.append({"id": str(iid), "ok": False, "error": "草稿不存在"})
            continue
        if intent.creator_id != current_user.id and not current_user.is_superuser:
            results.append({"id": str(iid), "ok": False, "error": "无权限操作他人草稿"})
            continue
        if intent.status != "pending":
            results.append({"id": str(iid), "ok": False, "error": f"当前状态为 {intent.status}，不可重复操作"})
            continue
        try:
            if req.action == "confirm":
                res = await execute_confirmed_intent(db, current_user, intent)
                await write_ai_audit_log(
                    db,
                    tenant_id=current_user.tenant_id,
                    actor=current_user,
                    event_type="assistant.intent_confirmed",
                    target_type="ai_intent",
                    target_id=str(intent.id),
                    summary=f"批量采纳 AI 写意图：{intent.title or intent.intent_type}",
                    detail={"intent_type": intent.intent_type, "title": intent.title, "result": res},
                )
                await db.commit()
                ok_count += 1
                results.append({"id": str(iid), "ok": True, "status": "executed", "result": res})
            else:
                intent.status = "cancelled"
                await write_ai_audit_log(
                    db,
                    tenant_id=current_user.tenant_id,
                    actor=current_user,
                    event_type="assistant.intent_cancelled",
                    target_type="ai_intent",
                    target_id=str(intent.id),
                    action_result="denied",
                    summary=f"批量跳过 AI 写意图：{intent.title or intent.intent_type}",
                    detail={"intent_type": intent.intent_type, "title": intent.title},
                )
                await db.commit()
                ok_count += 1
                results.append({"id": str(iid), "ok": True, "status": "cancelled"})
        except Exception as exc:
            await db.rollback()
            results.append({"id": str(iid), "ok": False, "error": str(exc)})
    return {"total": len(req.intent_ids), "ok_count": ok_count, "items": results}


@router.post("/intents/{intent_id}/confirm")
async def confirm_and_execute_intent(
    intent_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    intent = (
        await db.execute(
            select(AIIntent).where(
                AIIntent.id == intent_id,
                AIIntent.tenant_id == current_user.tenant_id,
            )
        )
    ).scalars().first()
    if not intent:
        raise HTTPException(status_code=404, detail="写意图卡片不存在")
    if intent.creator_id != current_user.id and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="仅意图发起人本人或管理员可确认执行")
    try:
        res = await execute_confirmed_intent(db, current_user, intent)
        from app.modules.ai_platform.governance.api import write_ai_audit_log

        await write_ai_audit_log(
            db,
            tenant_id=current_user.tenant_id,
            actor=current_user,
            event_type="assistant.intent_confirmed",
            target_type="ai_intent",
            target_id=str(intent.id),
            summary=f"确认执行 AI 写意图：{intent.title or intent.intent_type}",
            detail={"intent_type": intent.intent_type, "title": intent.title, "result": res},
        )
        await db.commit()
        return {"status": "executed", "result": res}
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/intents/{intent_id}/cancel")
async def cancel_intent(
    intent_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    intent = (
        await db.execute(
            select(AIIntent).where(
                AIIntent.id == intent_id,
                AIIntent.tenant_id == current_user.tenant_id,
            )
        )
    ).scalars().first()
    if not intent:
        raise HTTPException(status_code=404, detail="写意图卡片不存在")
    if intent.creator_id != current_user.id and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="仅意图发起人本人或管理员可跳过该草稿")
    if intent.status != "pending":
        raise HTTPException(status_code=400, detail=f"该草稿已处于 {intent.status} 状态，不可重复操作")
    intent.status = "cancelled"
    from app.modules.ai_platform.governance.api import write_ai_audit_log

    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="assistant.intent_cancelled",
        target_type="ai_intent",
        target_id=str(intent.id),
        action_result="denied",
        summary=f"驳回 AI 写意图：{intent.title or intent.intent_type}",
        detail={"intent_type": intent.intent_type, "title": intent.title},
    )
    await db.commit()
    return {"status": "cancelled"}


@router.get("/scope-memory")
async def list_project_scope_memory(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    projs = await get_visible_projects(db, current_user)
    if not current_user.is_superuser and all(p.id != project_id for p in projs):
        raise HTTPException(status_code=403, detail="无权访问该项目记忆")
    rows = (
        await db.execute(
            select(AIScopeMemory)
            .where(AIScopeMemory.tenant_id == current_user.tenant_id, AIScopeMemory.project_id == project_id)
            .order_by(desc(AIScopeMemory.updated_at))
        )
    ).scalars().all()
    return [r.to_dict() for r in rows]


@router.post("/scope-memory", status_code=status.HTTP_201_CREATED)
async def create_project_scope_memory(
    req: ScopeMemoryCreateReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    projs = await get_visible_projects(db, current_user)
    if not current_user.is_superuser and all(p.id != req.project_id for p in projs):
        raise HTTPException(status_code=403, detail="无权编辑该项目记忆")
    mem = AIScopeMemory(
        tenant_id=current_user.tenant_id,
        project_id=req.project_id,
        category=req.category,
        title=req.title.strip(),
        content=req.content.strip(),
        created_by_id=current_user.id,
        enabled=True,
    )
    db.add(mem)
    await db.commit()
    await db.refresh(mem)
    return mem.to_dict()


@router.delete("/scope-memory/{memory_id}")
async def delete_project_scope_memory(
    memory_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    mem = (
        await db.execute(
            select(AIScopeMemory).where(
                AIScopeMemory.id == memory_id,
                AIScopeMemory.tenant_id == current_user.tenant_id,
            )
        )
    ).scalars().first()
    if not mem:
        raise HTTPException(status_code=404, detail="项目记忆不存在")
    await db.delete(mem)
    await db.commit()
    return {"deleted": True}
