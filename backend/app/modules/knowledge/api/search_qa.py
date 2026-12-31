"""AI 问答/副驾驶、ACL 保护与模拟器、403 权限申请、受控分享、保鲜运营与公开外链 API"""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.core.database import get_async_session
from app.models.user import User
from app.modules.knowledge import ai_copilot as copilot
from app.modules.knowledge import governance_service as gsvc
from app.modules.knowledge import service as svc

router = APIRouter()
public_router = APIRouter()


class AskReq(BaseModel):
    question: str = Field(..., min_length=1, max_length=1000)
    space_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None


class CopilotReq(BaseModel):
    action: Literal["beautify", "summarize", "mermaid", "extract_todos"]
    text: str = Field(default="", max_length=20000)
    instruction: str | None = Field(default=None, max_length=600)


class TodosToTasksIn(BaseModel):
    todos: list[str] = Field(..., min_length=1, max_length=20)
    project_id: uuid.UUID | None = None


class AclEntryIn(BaseModel):
    subject_type: Literal["user", "department", "group"]
    subject_id: uuid.UUID
    include_sub_depts: bool = True
    perm_level: Literal["view", "comment", "edit"] = "view"


class DocAclUpdate(BaseModel):
    acl_mode: Literal["inherit", "edit_restricted", "view_and_edit_restricted"]
    entries: list[AclEntryIn] | None = None


class SimulateReq(BaseModel):
    target_user_id: uuid.UUID
    space_id: uuid.UUID
    doc_id: uuid.UUID | None = None


class AccessRequestIn(BaseModel):
    space_id: uuid.UUID | None = None
    document_id: uuid.UUID | None = None
    requested_role: Literal["viewer", "commenter", "editor"] = "viewer"
    reason: str | None = Field(default=None, max_length=400)


class AccessReviewIn(BaseModel):
    approve: bool
    grant_role: Literal["viewer", "commenter", "editor"] | None = None


class ShareCreateIn(BaseModel):
    share_scope: Literal["tenant", "public"] = "tenant"
    passcode: str | None = Field(default=None, max_length=32)
    expires_days: int | None = 7
    allow_comment: bool = False


class ShareVerifyIn(BaseModel):
    passcode: str | None = None


class ReviewIn(BaseModel):
    review_cycle_days: int | None = None


class SupersedeIn(BaseModel):
    superseded_by_doc_id: uuid.UUID | None = None


class ShortcutCreateIn(BaseModel):
    space_id: uuid.UUID
    parent_id: uuid.UUID | None = None
    target_doc_id: uuid.UUID


class BatchDocsIn(BaseModel):
    doc_ids: list[uuid.UUID]
    action: Literal["delete", "move", "add_tag"]
    target_parent_id: uuid.UUID | None = None
    target_space_id: uuid.UUID | None = None
    tag: str | None = None


# -------------------------------------------------------- AI 问答与副驾驶 ---


@router.post("/ask")
async def ask_kb(body: AskReq, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    res = await copilot.ask_knowledge(db, user, body.question, space_id=body.space_id, project_id=body.project_id)
    await db.commit()
    return res


@router.post("/ai/copilot")
async def ai_copilot(body: CopilotReq, user: User = Depends(get_current_active_user)):
    return await copilot.run_editor_copilot(user, action=body.action, text=body.text, instruction=body.instruction)


@router.post("/docs/{doc_id}/ai/todos-to-tasks")
async def todos_to_tasks(
    doc_id: uuid.UUID,
    body: TodosToTasksIn,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    doc, sp, _role = await svc.get_doc(db, user, doc_id)
    res = await copilot.create_tasks_from_todos(db, user, doc=doc, space=sp, todos=body.todos, project_id=body.project_id)
    await db.commit()
    return res


# -------------------------------------------------------- 快捷引用 / 有帮助 / 批量治理 ---


@router.post("/shortcuts")
async def create_shortcut(body: ShortcutCreateIn, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    sc = await svc.create_shortcut(db, user, space_id=body.space_id, parent_id=body.parent_id, target_doc_id=body.target_doc_id)
    await db.commit()
    return {"id": str(sc.id), "title": sc.title, "shortcut_target_id": str(sc.shortcut_target_id)}


@router.post("/docs/{doc_id}/helpful")
async def toggle_helpful(doc_id: uuid.UUID, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    res = await svc.toggle_helpful(db, user, doc_id)
    await db.commit()
    return res


@router.post("/docs/batch")
async def batch_docs(body: BatchDocsIn, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    done = 0
    for did in body.doc_ids[:50]:
        if body.action == "delete":
            await svc.soft_delete_doc(db, user, did)
            done += 1
        elif body.action == "move":
            await svc.move_doc(db, user, did, body.target_parent_id, None, target_space_id=body.target_space_id)
            done += 1
        elif body.action == "add_tag" and body.tag:
            doc, _sp, _r = await svc.get_doc(db, user, did)
            tags = list(dict.fromkeys([*(doc.tags or []), body.tag.strip()]))
            await svc.rename_or_update_meta(db, user, did, {"tags": tags})
            done += 1
    await db.commit()
    return {"processed": done}


# -------------------------------------------------------- L3 ACL 与权限模拟器 ---


@router.get("/docs/{doc_id}/acl")
async def get_doc_acl(doc_id: uuid.UUID, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    return await gsvc.get_doc_acl_detail(db, user, doc_id)


@router.put("/docs/{doc_id}/acl")
async def set_doc_acl(doc_id: uuid.UUID, body: DocAclUpdate, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    res = await gsvc.update_doc_acl(
        db,
        user,
        doc_id,
        acl_mode=body.acl_mode,
        entries=[e.model_dump(mode="json") for e in body.entries] if body.entries is not None else None,
    )
    await db.commit()
    return res


@router.post("/permissions/simulate")
async def simulate_perm(body: SimulateReq, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    return await gsvc.simulate_permission(db, user, target_user_id=body.target_user_id, space_id=body.space_id, doc_id=body.doc_id)


# -------------------------------------------------------- L4 403 权限申请闭环 ---


@router.post("/access-requests")
async def request_access(body: AccessRequestIn, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    res = await gsvc.create_access_request(
        db, user, doc_id=body.document_id, space_id=body.space_id, requested_role=body.requested_role, reason=body.reason
    )
    await db.commit()
    return res


@router.get("/access-requests/pending")
async def pending_access_requests(space_id: uuid.UUID | None = None, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    return await gsvc.list_pending_access_requests(db, user, space_id=space_id)


@router.post("/access-requests/{request_id}/review")
async def review_access_request(request_id: uuid.UUID, body: AccessReviewIn, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    res = await gsvc.review_access_request(db, user, request_id, approve=body.approve, grant_role=body.grant_role)
    await db.commit()
    return res


# -------------------------------------------------------- 受控分享与公开外链 ---


@router.get("/docs/{doc_id}/shares")
async def list_shares(doc_id: uuid.UUID, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    return await gsvc.list_share_links(db, user, doc_id)


@router.post("/docs/{doc_id}/shares")
async def create_share(doc_id: uuid.UUID, body: ShareCreateIn, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    res = await gsvc.create_share_link(
        db, user, doc_id, share_scope=body.share_scope, passcode=body.passcode, expires_days=body.expires_days, allow_comment=body.allow_comment
    )
    await db.commit()
    return res


@router.delete("/shares/{share_id}")
async def revoke_share(share_id: uuid.UUID, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    await gsvc.revoke_share_link(db, user, share_id)
    await db.commit()
    return {"ok": True}


@router.get("/shares/tenant/{token}")
async def tenant_share_read(
    token: str,
    request: Request,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    ip = request.client.host if request.client else "0.0.0.0"
    return await gsvc.resolve_tenant_share(db, user, token, passcode=None, client_ip=ip)


@router.post("/shares/tenant/{token}/verify")
async def tenant_share_verify(
    token: str,
    body: ShareVerifyIn,
    request: Request,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    ip = request.client.host if request.client else "0.0.0.0"
    return await gsvc.resolve_tenant_share(db, user, token, passcode=body.passcode, client_ip=ip)


@public_router.get("/{token}")
async def public_share_read(token: str, request: Request, db: AsyncSession = Depends(get_async_session)):
    ip = request.client.host if request.client else "0.0.0.0"
    return await gsvc.resolve_public_share(db, token, passcode=None, client_ip=ip)


@public_router.post("/{token}/verify")
async def public_share_verify(token: str, body: ShareVerifyIn, request: Request, db: AsyncSession = Depends(get_async_session)):
    ip = request.client.host if request.client else "0.0.0.0"
    return await gsvc.resolve_public_share(db, token, passcode=body.passcode, client_ip=ip)


# -------------------------------------------------------- K3 保鲜与运营看板 ---


@router.post("/docs/{doc_id}/review")
async def review_doc(doc_id: uuid.UUID, body: ReviewIn | None = None, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    res = await gsvc.mark_doc_reviewed(db, user, doc_id, review_cycle_days=body.review_cycle_days if body else None)
    await db.commit()
    return res


@router.post("/docs/{doc_id}/supersede")
async def supersede_doc(doc_id: uuid.UUID, body: SupersedeIn, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    res = await gsvc.supersede_doc(db, user, doc_id, body.superseded_by_doc_id)
    await db.commit()
    return res


@router.get("/ops/insights")
async def ops_insights(space_id: uuid.UUID | None = None, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    return await gsvc.get_ops_insights(db, user, space_id=space_id)
