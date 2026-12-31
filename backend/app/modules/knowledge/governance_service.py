"""
知识库治理与互动服务（ACL 精细覆写、权限模拟器、403 一键申请闭环、划词批注评论、三级分享、保鲜巡检与运营看板）
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
import uuid
from datetime import timedelta
from typing import Any

from fastapi import HTTPException
from passlib.hash import pbkdf2_sha256
from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis import redis_client
from app.models.base import utc_now
from app.models.sys_admin import Group
from app.models.user import User
from app.modules.iam.models import IAMDepartment
from app.modules.knowledge import assets_service as asvc
from app.modules.knowledge.collab_hub import collab_hub
from app.modules.knowledge.models import (
    KbAccessRequest,
    KbAsset,
    KbDocComment,
    KbDocument,
    KbDocumentAcl,
    KbDocumentLink,
    KbSearchLog,
    KbShareLink,
    KbSpace,
    KbSpaceMember,
)
from app.modules.knowledge.permissions import (
    can_admin,
    can_comment,
    can_edit,
    resolve_doc_role_explain,
    resolve_space_role,
    role_rank,
)

logger = logging.getLogger(__name__)

_LOCAL_PASSCODE_FAILS: dict[str, tuple[int, float]] = {}
MAX_PASSCODE_ATTEMPTS = 5
PASSCODE_LOCK_SECONDS = 900


async def _send_kb_notification(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    recipients: list[uuid.UUID],
    event_type: str,
    title: str,
    summary: str,
    link_id: str | None = None,
    action_url: str | None = None,
) -> None:
    clean_recips = [r for r in dict.fromkeys(recipients) if r and r != actor_id]
    if not clean_recips:
        return
    try:
        from app.modules.notification_center.facade import notification_center
        from app.modules.notification_center.types import NotificationMessage

        await notification_center.send(
            db,
            NotificationMessage(
                tenant_id=tenant_id,
                source="knowledge",
                event_type=event_type,
                title=title,
                summary=summary,
                recipients=clean_recips,
                actor_id=actor_id,
                channels=("in_app",),
                link_type="kb_doc",
                link_id=link_id,
                action_url=action_url,
            ),
        )
    except Exception as exc:
        logger.debug("KB notification skipped: %s", exc)


async def _user_names(db: AsyncSession, ids: list[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    clean = {i for i in ids if i is not None}
    if not clean:
        return {}
    rows = (await db.execute(select(User.id, User.full_name, User.username).where(User.id.in_(clean)))).all()
    return {r.id: (r.full_name or r.username) for r in rows}


# ------------------------------------------- L3 文档 ACL 覆写 & 权限模拟器 ---


async def get_doc_acl_detail(db: AsyncSession, user: User, doc_id: uuid.UUID) -> dict[str, Any]:
    from app.modules.knowledge import service as svc

    doc, sp, role = await svc.get_doc(db, user, doc_id)
    if not (can_admin(role) or doc.author_id == user.id):
        raise HTTPException(status_code=403, detail="仅文档作者或空间管理员可配置文档保护与私密权限")
    rows = list((await db.execute(select(KbDocumentAcl).where(KbDocumentAcl.document_id == doc.id))).scalars().all())
    u_ids = [r.subject_id for r in rows if r.subject_type == "user"]
    d_ids = [r.subject_id for r in rows if r.subject_type == "department"]
    g_ids = [r.subject_id for r in rows if r.subject_type == "group"]
    u_map = await _user_names(db, u_ids)
    d_map = dict((await db.execute(select(IAMDepartment.id, IAMDepartment.name).where(IAMDepartment.id.in_(d_ids)))).all()) if d_ids else {}
    g_map = dict((await db.execute(select(Group.id, Group.name).where(Group.id.in_(g_ids)))).all()) if g_ids else {}

    def _nm(r: KbDocumentAcl) -> str:
        if r.subject_type == "user":
            return u_map.get(r.subject_id, str(r.subject_id)[:8])
        if r.subject_type == "department":
            return d_map.get(r.subject_id, str(r.subject_id)[:8])
        return g_map.get(r.subject_id, str(r.subject_id)[:8])

    return {
        "document_id": str(doc.id),
        "acl_mode": doc.acl_mode,
        "entries": [
            {
                "id": str(r.id),
                "subject_type": r.subject_type,
                "subject_id": str(r.subject_id),
                "subject_name": _nm(r),
                "include_sub_depts": r.include_sub_depts,
                "perm_level": r.perm_level,
            }
            for r in rows
        ],
    }


async def update_doc_acl(
    db: AsyncSession,
    user: User,
    doc_id: uuid.UUID,
    *,
    acl_mode: str,
    entries: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    from app.modules.knowledge import service as svc

    doc, sp, role = await svc.get_doc(db, user, doc_id)
    if not (can_admin(role) or doc.author_id == user.id):
        raise HTTPException(status_code=403, detail="仅文档作者或空间管理员可调整文档权限")
    if acl_mode not in ("inherit", "edit_restricted", "view_and_edit_restricted"):
        raise HTTPException(status_code=400, detail="非法的 acl_mode")
    doc.acl_mode = acl_mode
    if entries is not None:
        await db.execute(delete(KbDocumentAcl).where(KbDocumentAcl.document_id == doc.id))
        for e in entries:
            db.add(
                KbDocumentAcl(
                    tenant_id=user.tenant_id,
                    document_id=doc.id,
                    subject_type=e["subject_type"],
                    subject_id=uuid.UUID(str(e["subject_id"])),
                    include_sub_depts=bool(e.get("include_sub_depts", True)),
                    perm_level=e.get("perm_level", "view"),
                )
            )
    await db.flush()
    # 权限收紧时实时通知在线协作者
    if acl_mode != "inherit":
        await collab_hub.publish_event(str(doc.id), {"type": "acl_changed", "acl_mode": acl_mode})
    return await get_doc_acl_detail(db, user, doc.id)


async def simulate_permission(
    db: AsyncSession,
    user: User,
    *,
    target_user_id: uuid.UUID,
    space_id: uuid.UUID,
    doc_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """👁️ 权限模拟器：输入任意同事，1 秒算出其最终有效角色与命中规则来源"""
    from app.modules.knowledge import service as svc

    sp, my_role = await svc.get_space(db, user, space_id)
    if not can_admin(my_role):
        raise HTTPException(status_code=403, detail="仅空间管理员可使用权限模拟器")
    target = (
        await db.execute(select(User).where(User.id == target_user_id, User.tenant_id == user.tenant_id))
    ).scalars().first()
    if not target:
        raise HTTPException(status_code=404, detail="目标用户不存在")
    if doc_id:
        doc = (
            await db.execute(select(KbDocument).where(KbDocument.id == doc_id, KbDocument.space_id == sp.id))
        ).scalars().first()
        if not doc:
            raise HTTPException(status_code=404, detail="文档不存在")
        eff, reasons = await resolve_doc_role_explain(db, target, sp, doc)
    else:
        from app.modules.knowledge.permissions import resolve_space_role_explain

        eff, reasons = await resolve_space_role_explain(db, target, sp)
    return {
        "user_id": str(target.id),
        "user_name": target.full_name or target.username,
        "effective_role": eff,
        "can_read": eff is not None,
        "can_comment": can_comment(eff),
        "can_edit": can_edit(eff),
        "reasons": reasons or ["无匹配授权规则（不可见）"],
    }


# ----------------------------------------- L4 友好 403 一键申请权限审批闭环 ---


async def create_access_request(
    db: AsyncSession,
    user: User,
    *,
    doc_id: uuid.UUID | None,
    space_id: uuid.UUID | None,
    requested_role: str = "viewer",
    reason: str | None = None,
) -> dict[str, Any]:
    doc: KbDocument | None = None
    sp: KbSpace | None = None
    if doc_id:
        doc = (
            await db.execute(
                select(KbDocument).where(
                    KbDocument.id == doc_id, KbDocument.tenant_id == user.tenant_id, KbDocument.is_deleted.is_(False)
                )
            )
        ).scalars().first()
        if not doc:
            raise HTTPException(status_code=404, detail="目标文档不存在")
        space_id = doc.space_id
    if not space_id:
        raise HTTPException(status_code=400, detail="请指定 space_id 或 doc_id")
    sp = (
        await db.execute(
            select(KbSpace).where(
                KbSpace.id == space_id, KbSpace.tenant_id == user.tenant_id, KbSpace.is_deleted.is_(False)
            )
        )
    ).scalars().first()
    if not sp or sp.space_type == "personal":
        raise HTTPException(status_code=403, detail="该个人空间不支持外部申请访问")
    if requested_role not in ("viewer", "commenter", "editor"):
        requested_role = "viewer"

    existing = (
        await db.execute(
            select(KbAccessRequest).where(
                KbAccessRequest.applicant_id == user.id,
                KbAccessRequest.space_id == sp.id,
                KbAccessRequest.document_id == (doc.id if doc else None),
                KbAccessRequest.status == "pending",
            )
        )
    ).scalars().first()
    if existing:
        existing.requested_role = requested_role
        existing.reason = reason
        req = existing
    else:
        req = KbAccessRequest(
            tenant_id=user.tenant_id,
            space_id=sp.id,
            document_id=doc.id if doc else None,
            applicant_id=user.id,
            requested_role=requested_role,
            reason=(reason or "")[:400] or None,
            status="pending",
        )
        db.add(req)
    await db.flush()

    # 通知空间管理员与文档作者
    admin_ids = [
        m.subject_id
        for m in (
            await db.execute(
                select(KbSpaceMember).where(
                    KbSpaceMember.space_id == sp.id,
                    KbSpaceMember.subject_type == "user",
                    KbSpaceMember.role == "space_admin",
                )
            )
        )
        .scalars()
        .all()
    ]
    if sp.owner_id:
        admin_ids.append(sp.owner_id)
    if doc and doc.author_id:
        admin_ids.append(doc.author_id)
    applicant_name = user.full_name or user.username
    target_label = f"《{doc.title}》" if doc else f"空间「{sp.name}」"
    await _send_kb_notification(
        db,
        tenant_id=user.tenant_id,
        actor_id=user.id,
        recipients=admin_ids,
        event_type="kb_access_request",
        title=f"{applicant_name} 申请访问{target_label}",
        summary=f"申请角色：{requested_role}" + (f" · 说明：{reason}" if reason else ""),
        link_id=str(doc.id) if doc else None,
        action_url=f"/knowledge/spaces/{sp.id}",
    )
    return {"id": str(req.id), "status": req.status}


async def list_pending_access_requests(db: AsyncSession, user: User, space_id: uuid.UUID | None = None) -> list[dict[str, Any]]:
    stmt = select(KbAccessRequest).where(
        KbAccessRequest.tenant_id == user.tenant_id, KbAccessRequest.status == "pending"
    )
    if space_id:
        stmt = stmt.where(KbAccessRequest.space_id == space_id)
    rows = list((await db.execute(stmt.order_by(KbAccessRequest.created_at.desc()).limit(50))).scalars().all())
    if not rows:
        return []
    sp_ids = {r.space_id for r in rows}
    spaces = {s.id: s for s in (await db.execute(select(KbSpace).where(KbSpace.id.in_(sp_ids)))).scalars().all()}
    doc_ids = {r.document_id for r in rows if r.document_id}
    docs = {d.id: d for d in (await db.execute(select(KbDocument).where(KbDocument.id.in_(doc_ids)))).scalars().all()} if doc_ids else {}
    unames = await _user_names(db, [r.applicant_id for r in rows])

    out = []
    for r in rows:
        sp = spaces.get(r.space_id)
        if not sp:
            continue
        my_role = await resolve_space_role(db, user, sp)
        doc = docs.get(r.document_id) if r.document_id else None
        if not (can_admin(my_role) or (doc and doc.author_id == user.id)):
            continue
        out.append(
            {
                "id": str(r.id),
                "space_id": str(r.space_id),
                "space_name": sp.name,
                "document_id": str(r.document_id) if r.document_id else None,
                "document_title": doc.title if doc else None,
                "applicant_id": str(r.applicant_id),
                "applicant_name": unames.get(r.applicant_id, str(r.applicant_id)[:8]),
                "requested_role": r.requested_role,
                "reason": r.reason,
                "status": r.status,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
        )
    return out


async def review_access_request(
    db: AsyncSession,
    user: User,
    request_id: uuid.UUID,
    *,
    approve: bool,
    grant_role: str | None = None,
) -> dict[str, Any]:
    req = (
        await db.execute(
            select(KbAccessRequest).where(KbAccessRequest.id == request_id, KbAccessRequest.tenant_id == user.tenant_id)
        )
    ).scalars().first()
    if not req:
        raise HTTPException(status_code=404, detail="权限申请单不存在")
    sp = (await db.execute(select(KbSpace).where(KbSpace.id == req.space_id))).scalars().first()
    if not sp:
        raise HTTPException(status_code=404, detail="空间不存在")
    doc = (
        (await db.execute(select(KbDocument).where(KbDocument.id == req.document_id))).scalars().first()
        if req.document_id
        else None
    )
    my_role = await resolve_space_role(db, user, sp)
    if not (can_admin(my_role) or (doc and doc.author_id == user.id)):
        raise HTTPException(status_code=403, detail="仅空间管理员或文档作者可审批")

    final_role = grant_role or req.requested_role
    req.status = "approved" if approve else "rejected"
    req.reviewer_id = user.id
    req.reviewed_at = utc_now()

    if approve:
        if doc and doc.acl_mode != "inherit":
            perm = "edit" if final_role == "editor" else ("comment" if final_role == "commenter" else "view")
            ex = (
                await db.execute(
                    select(KbDocumentAcl).where(
                        KbDocumentAcl.document_id == doc.id,
                        KbDocumentAcl.subject_type == "user",
                        KbDocumentAcl.subject_id == req.applicant_id,
                    )
                )
            ).scalars().first()
            if ex:
                ex.perm_level = perm
            else:
                db.add(
                    KbDocumentAcl(
                        tenant_id=user.tenant_id,
                        document_id=doc.id,
                        subject_type="user",
                        subject_id=req.applicant_id,
                        perm_level=perm,
                    )
                )
        # 若申请人本身还没有空间可读权，一并授空间成员权限
        ex_m = (
            await db.execute(
                select(KbSpaceMember).where(
                    KbSpaceMember.space_id == sp.id,
                    KbSpaceMember.subject_type == "user",
                    KbSpaceMember.subject_id == req.applicant_id,
                )
            )
        ).scalars().first()
        if not ex_m:
            db.add(
                KbSpaceMember(
                    tenant_id=user.tenant_id,
                    space_id=sp.id,
                    subject_type="user",
                    subject_id=req.applicant_id,
                    role=final_role,
                    granted_by_id=user.id,
                )
            )
        elif role_rank(final_role) > role_rank(ex_m.role):
            ex_m.role = final_role

    await db.flush()
    await _send_kb_notification(
        db,
        tenant_id=user.tenant_id,
        actor_id=user.id,
        recipients=[req.applicant_id],
        event_type="kb_access_reviewed",
        title=f"您的知识库权限申请已{'通过' if approve else '拒绝'}",
        summary=f"目标：{doc.title if doc else sp.name}" + (f" · 授予角色：{final_role}" if approve else ""),
        link_id=str(doc.id) if doc else None,
        action_url=f"/knowledge/docs/{doc.id}" if doc else f"/knowledge/spaces/{sp.id}",
    )
    return {"id": str(req.id), "status": req.status}


# ----------------------------------------- 评论与无侵入防漂移划词批注 ---


async def list_comments(db: AsyncSession, user: User, doc_id: uuid.UUID) -> list[dict[str, Any]]:
    from app.modules.knowledge import service as svc

    doc, _sp, _role = await svc.get_doc(db, user, doc_id)
    rows = list(
        (
            await db.execute(
                select(KbDocComment)
                .where(KbDocComment.document_id == doc.id, KbDocComment.is_deleted.is_(False))
                .order_by(KbDocComment.created_at)
            )
        )
        .scalars()
        .all()
    )
    unames = await _user_names(db, [r.author_id for r in rows] + [r.resolved_by_id for r in rows])
    return [
        {
            "id": str(r.id),
            "document_id": str(r.document_id),
            "parent_id": str(r.parent_id) if r.parent_id else None,
            "anchor_version_no": r.anchor_version_no,
            "quote_text": r.quote_text,
            "prefix_text": r.prefix_text,
            "suffix_text": r.suffix_text,
            "content": r.content,
            "author_id": str(r.author_id),
            "author_name": unames.get(r.author_id, "成员"),
            "mentions": r.mentions_json or [],
            "is_resolved": r.is_resolved,
            "resolved_by_name": unames.get(r.resolved_by_id) if r.resolved_by_id else None,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


async def create_comment(
    db: AsyncSession,
    user: User,
    doc_id: uuid.UUID,
    *,
    content: str,
    parent_id: uuid.UUID | None = None,
    quote_text: str | None = None,
    prefix_text: str | None = None,
    suffix_text: str | None = None,
    mentions: list[str] | None = None,
) -> dict[str, Any]:
    from app.modules.knowledge import service as svc

    doc, _sp, role = await svc.get_doc(db, user, doc_id)
    if not can_comment(role):
        raise HTTPException(status_code=403, detail="当前角色仅只读，无评论与划词批注权限")
    text = (content or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="评论内容不能为空")
    c = KbDocComment(
        tenant_id=user.tenant_id,
        document_id=doc.id,
        parent_id=parent_id,
        anchor_version_no=doc.version_no if quote_text else None,
        quote_text=(quote_text or "").strip()[:1000] or None,
        prefix_text=(prefix_text or "")[-60:] or None,
        suffix_text=(suffix_text or "")[:60] or None,
        content=text,
        author_id=user.id,
        mentions_json=mentions or [],
    )
    db.add(c)
    await db.flush()

    # 批注与评论的 @提及 立即发通知，并通知文档作者
    recips: list[uuid.UUID] = []
    for mid in mentions or []:
        try:
            recips.append(uuid.UUID(str(mid)))
        except ValueError:
            pass
    if doc.author_id:
        recips.append(doc.author_id)
    actor_name = user.full_name or user.username
    await _send_kb_notification(
        db,
        tenant_id=user.tenant_id,
        actor_id=user.id,
        recipients=recips,
        event_type="kb_comment",
        title=f"{actor_name} {'划词批注了' if quote_text else '评论了'}《{doc.title}》",
        summary=text[:140],
        link_id=str(doc.id),
        action_url=f"/knowledge/docs/{doc.id}?comment={c.id}",
    )
    return {
        "id": str(c.id),
        "document_id": str(c.document_id),
        "parent_id": str(c.parent_id) if c.parent_id else None,
        "anchor_version_no": c.anchor_version_no,
        "quote_text": c.quote_text,
        "prefix_text": c.prefix_text,
        "suffix_text": c.suffix_text,
        "content": c.content,
        "author_id": str(c.author_id),
        "author_name": actor_name,
        "mentions": c.mentions_json,
        "is_resolved": False,
        "created_at": c.created_at.isoformat() if c.created_at else None,
    }


async def resolve_comment(db: AsyncSession, user: User, comment_id: uuid.UUID, is_resolved: bool) -> dict[str, Any]:
    from app.modules.knowledge import service as svc

    c = (
        await db.execute(
            select(KbDocComment).where(
                KbDocComment.id == comment_id, KbDocComment.tenant_id == user.tenant_id, KbDocComment.is_deleted.is_(False)
            )
        )
    ).scalars().first()
    if not c:
        raise HTTPException(status_code=404, detail="评论不存在")
    _doc, _sp, role = await svc.get_doc(db, user, c.document_id)
    if not can_comment(role):
        raise HTTPException(status_code=403, detail="无权操作评论状态")
    c.is_resolved = is_resolved
    c.resolved_by_id = user.id if is_resolved else None
    await db.flush()
    return {"id": str(c.id), "is_resolved": c.is_resolved}


async def update_comment(db: AsyncSession, user: User, comment_id: uuid.UUID, content: str) -> dict[str, Any]:
    from app.modules.knowledge import service as svc

    c = (
        await db.execute(
            select(KbDocComment).where(
                KbDocComment.id == comment_id, KbDocComment.tenant_id == user.tenant_id, KbDocComment.is_deleted.is_(False)
            )
        )
    ).scalars().first()
    if not c:
        raise HTTPException(status_code=404, detail="评论不存在")
    _doc, _sp, role = await svc.get_doc(db, user, c.document_id)
    if c.author_id != user.id and not can_admin(role):
        raise HTTPException(status_code=403, detail="仅评论作者或空间管理员可编辑")
    text = (content or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="评论内容不能为空")
    c.content = text
    await db.flush()
    return {"id": str(c.id), "content": c.content}


async def delete_comment(db: AsyncSession, user: User, comment_id: uuid.UUID) -> None:
    from app.modules.knowledge import service as svc

    c = (
        await db.execute(
            select(KbDocComment).where(
                KbDocComment.id == comment_id, KbDocComment.tenant_id == user.tenant_id, KbDocComment.is_deleted.is_(False)
            )
        )
    ).scalars().first()
    if not c:
        return
    _doc, _sp, role = await svc.get_doc(db, user, c.document_id)
    if c.author_id != user.id and not can_admin(role):
        raise HTTPException(status_code=403, detail="仅评论作者或空间管理员可删除")
    c.soft_delete()
    await db.flush()


# ----------------------------------------- L4 受控分享链接（租户内 / 外链脱敏） ---


async def create_share_link(
    db: AsyncSession,
    user: User,
    doc_id: uuid.UUID,
    *,
    share_scope: str = "tenant",
    passcode: str | None = None,
    expires_days: int | None = 7,
    allow_comment: bool = False,
) -> dict[str, Any]:
    from app.modules.knowledge import service as svc

    doc, sp, role = await svc.get_doc(db, user, doc_id)
    if not sp.allow_share and not can_admin(role):
        raise HTTPException(status_code=403, detail="该空间已关闭分享链接功能")
    if share_scope == "public":
        allow_public = False
        try:
            from app.modules.config_center.kv_service import resolve_kv

            kv = await resolve_kv(db, "kb.allow_public_share", tenant_id=user.tenant_id, default=False)
            val = kv.get("value") if isinstance(kv, dict) else kv
            allow_public = val is True or str(val).strip().lower() in ("true", "1", "yes")
        except Exception:
            allow_public = False
        if not allow_public:
            raise HTTPException(
                status_code=403,
                detail="全局外部公开分享总开关（kb.allow_public_share）未开启，请联系管理员在配置中心启用",
            )
        if not user.is_superuser and "kb:doc:share_external" not in user.all_permissions:
            raise HTTPException(status_code=403, detail="缺少外部公开分享权限 kb:doc:share_external")
    token = secrets.token_urlsafe(18)
    link = KbShareLink(
        tenant_id=user.tenant_id,
        document_id=doc.id,
        share_scope=share_scope,
        token=token,
        passcode_hash=pbkdf2_sha256.hash(passcode) if passcode else None,
        allow_comment=bool(allow_comment and share_scope == "tenant"),
        expires_at=(utc_now() + timedelta(days=expires_days)) if expires_days and expires_days > 0 else None,
        created_by_id=user.id,
    )
    db.add(link)
    await db.flush()
    return _share_dict(link)


def _share_dict(link: KbShareLink) -> dict[str, Any]:
    return {
        "id": str(link.id),
        "document_id": str(link.document_id),
        "share_scope": link.share_scope,
        "token": link.token,
        "has_passcode": bool(link.passcode_hash),
        "allow_comment": link.allow_comment,
        "expires_at": link.expires_at.isoformat() if link.expires_at else None,
        "is_revoked": link.is_revoked,
        "share_url": f"/share/kb/{link.token}",
        "created_at": link.created_at.isoformat() if link.created_at else None,
    }


async def list_share_links(db: AsyncSession, user: User, doc_id: uuid.UUID) -> list[dict[str, Any]]:
    from app.modules.knowledge import service as svc

    doc, _sp, _role = await svc.get_doc(db, user, doc_id)
    rows = (
        await db.execute(
            select(KbShareLink)
            .where(KbShareLink.document_id == doc.id, KbShareLink.is_revoked.is_(False))
            .order_by(KbShareLink.created_at.desc())
        )
    ).scalars().all()
    return [_share_dict(r) for r in rows]


async def revoke_share_link(db: AsyncSession, user: User, share_id: uuid.UUID) -> None:
    from app.modules.knowledge import service as svc

    link = (
        await db.execute(select(KbShareLink).where(KbShareLink.id == share_id, KbShareLink.tenant_id == user.tenant_id))
    ).scalars().first()
    if not link:
        return
    _doc, _sp, role = await svc.get_doc(db, user, link.document_id)
    if link.created_by_id != user.id and not can_admin(role):
        raise HTTPException(status_code=403, detail="仅创建人或空间管理员可撤销分享链接")
    link.is_revoked = True
    await db.flush()


async def _check_passcode_rate_limit(key: str) -> None:
    try:
        cnt = int((await asyncio.wait_for(redis_client.get(f"kb:share:fail:{key}"), timeout=0.5)) or 0)
        if cnt >= MAX_PASSCODE_ATTEMPTS:
            raise HTTPException(status_code=429, detail="访问密码错误次数过多，请 15 分钟后再试")
        return
    except HTTPException:
        raise
    except Exception:
        pass
    cnt, exp = _LOCAL_PASSCODE_FAILS.get(key, (0, 0.0))
    if time.monotonic() < exp and cnt >= MAX_PASSCODE_ATTEMPTS:
        raise HTTPException(status_code=429, detail="访问密码错误次数过多，请 15 分钟后再试")


async def _record_passcode_fail(key: str) -> None:
    try:
        k = f"kb:share:fail:{key}"
        cnt = await asyncio.wait_for(redis_client.incr(k), timeout=0.5)
        if cnt == 1:
            await asyncio.wait_for(redis_client.expire(k, PASSCODE_LOCK_SECONDS), timeout=0.5)
        return
    except Exception:
        pass
    cnt, exp = _LOCAL_PASSCODE_FAILS.get(key, (0, 0.0))
    if time.monotonic() >= exp:
        cnt = 0
    _LOCAL_PASSCODE_FAILS[key] = (cnt + 1, time.monotonic() + PASSCODE_LOCK_SECONDS)


async def resolve_public_share(
    db: AsyncSession,
    token: str,
    *,
    passcode: str | None = None,
    client_ip: str = "0.0.0.0",
) -> dict[str, Any]:
    """外部公开脱敏分享读取：自动剥离内部评论、协作者邮箱与草稿"""
    from sqlalchemy.orm import undefer

    link = (await db.execute(select(KbShareLink).where(KbShareLink.token == token))).scalars().first()
    if not link or link.is_revoked or link.share_scope != "public":
        raise HTTPException(status_code=404, detail="分享链接无效或已撤销")
    if link.expires_at and link.expires_at < utc_now():
        raise HTTPException(status_code=410, detail="分享链接已过期")

    rate_key = f"{token}:{client_ip}"
    if link.passcode_hash:
        await _check_passcode_rate_limit(rate_key)
        if not passcode:
            return {"requires_passcode": True, "title": "受保护的分享文档"}
        if not pbkdf2_sha256.verify(passcode, link.passcode_hash):
            await _record_passcode_fail(rate_key)
            raise HTTPException(status_code=403, detail="访问密码错误")

    doc = (
        await db.execute(
            select(KbDocument)
            .where(KbDocument.id == link.document_id, KbDocument.is_deleted.is_(False), KbDocument.status == "published")
            .options(undefer(KbDocument.content_md))
        )
    ).scalars().first()
    if not doc:
        raise HTTPException(status_code=404, detail="文档不存在或尚未发布")
    sp = (await db.execute(select(KbSpace).where(KbSpace.id == doc.space_id))).scalars().first()
    # 实时重签受控图片 URL，彻底避免外链分享 4 小时后图片失效裂图
    fresh_md = asvc.resign_asset_urls_in_text(doc.content_md or "", doc.tenant_id)
    return {
        "requires_passcode": False,
        "id": str(doc.id),
        "title": doc.title,
        "content_md": fresh_md,
        "word_count": doc.word_count,
        "published_at": doc.published_at.isoformat() if doc.published_at else None,
        "watermark_enabled": bool(sp and sp.watermark_enabled),
        "allow_copy": bool(sp and sp.allow_export),
        "space_name": sp.name if sp else "",
    }


async def resolve_tenant_share(
    db: AsyncSession,
    user: User,
    token: str,
    *,
    passcode: str | None = None,
    client_ip: str = "0.0.0.0",
) -> dict[str, Any]:
    """L2 租户内凭链接可访问：需本租户已登录账号，凭有效分享链接获得只读或可评论视图"""
    from sqlalchemy.orm import undefer

    link = (
        await db.execute(
            select(KbShareLink).where(
                KbShareLink.token == token,
                KbShareLink.tenant_id == user.tenant_id,
            )
        )
    ).scalars().first()
    if not link or link.is_revoked:
        raise HTTPException(status_code=404, detail="分享链接无效或已撤销")
    if link.expires_at and link.expires_at < utc_now():
        raise HTTPException(status_code=410, detail="分享链接已过期")

    rate_key = f"tenant:{token}:{client_ip}"
    if link.passcode_hash:
        await _check_passcode_rate_limit(rate_key)
        if not passcode:
            return {"requires_passcode": True, "title": "受保护的租户内分享文档"}
        if not pbkdf2_sha256.verify(passcode, link.passcode_hash):
            await _record_passcode_fail(rate_key)
            raise HTTPException(status_code=403, detail="访问密码错误")

    doc = (
        await db.execute(
            select(KbDocument)
            .where(KbDocument.id == link.document_id, KbDocument.is_deleted.is_(False), KbDocument.status == "published")
            .options(undefer(KbDocument.content_md), undefer(KbDocument.content_json))
        )
    ).scalars().first()
    if not doc:
        raise HTTPException(status_code=404, detail="文档不存在或尚未发布")
    sp = (await db.execute(select(KbSpace).where(KbSpace.id == doc.space_id))).scalars().first()
    fresh_md = asvc.resign_asset_urls_in_text(doc.content_md or "", doc.tenant_id)
    return {
        "requires_passcode": False,
        "id": str(doc.id),
        "space_id": str(doc.space_id),
        "title": doc.title,
        "content_md": fresh_md,
        "word_count": doc.word_count,
        "published_at": doc.published_at.isoformat() if doc.published_at else None,
        "watermark_enabled": bool(sp and sp.watermark_enabled),
        "allow_copy": bool(sp and sp.allow_export),
        "allow_comment": bool(link.allow_comment),
        "share_scope": link.share_scope,
        "space_name": sp.name if sp else "",
    }


# ----------------------------------------- K3 知识保鲜与运营看板洞察 ---


async def mark_doc_reviewed(db: AsyncSession, user: User, doc_id: uuid.UUID, *, review_cycle_days: int | None = None) -> dict[str, Any]:
    from app.modules.knowledge import service as svc

    doc, _sp, role = await svc.get_doc(db, user, doc_id)
    if not can_edit(role):
        raise HTTPException(status_code=403, detail="无权执行保鲜复核")
    doc.last_reviewed_at = utc_now()
    if review_cycle_days is not None:
        doc.review_cycle_days = review_cycle_days
    await db.flush()
    return {"id": str(doc.id), "last_reviewed_at": doc.last_reviewed_at.isoformat(), "review_cycle_days": doc.review_cycle_days}


async def supersede_doc(db: AsyncSession, user: User, doc_id: uuid.UUID, new_doc_id: uuid.UUID | None) -> dict[str, Any]:
    from app.modules.knowledge import service as svc

    doc, _sp, role = await svc.get_doc(db, user, doc_id)
    if not can_edit(role):
        raise HTTPException(status_code=403, detail="无权归档或标记过时")
    doc.status = "archived"
    doc.superseded_by_doc_id = new_doc_id
    await db.flush()
    return {"id": str(doc.id), "status": doc.status, "superseded_by_doc_id": str(new_doc_id) if new_doc_id else None}


async def get_ops_insights(db: AsyncSession, user: User, space_id: uuid.UUID | None = None) -> dict[str, Any]:
    """知识保鲜运营看板：到期复核文档、高频无结果搜索词 Top 10、孤儿附件统计与索引健康度"""
    now = utc_now()
    doc_cond = [KbDocument.tenant_id == user.tenant_id, KbDocument.is_deleted.is_(False), KbDocument.doc_type == "doc"]
    if space_id:
        doc_cond.append(KbDocument.space_id == space_id)

    total_docs = (await db.execute(select(func.count(KbDocument.id)).where(*doc_cond))).scalar() or 0
    published_docs = (
        await db.execute(select(func.count(KbDocument.id)).where(*doc_cond, KbDocument.status == "published"))
    ).scalar() or 0
    indexed_docs = (
        await db.execute(select(func.count(KbDocument.id)).where(*doc_cond, KbDocument.index_status == "indexed"))
    ).scalar() or 0

    # 到期需复核文档
    review_candidates = list(
        (
            await db.execute(
                select(KbDocument.id, KbDocument.title, KbDocument.space_id, KbDocument.review_cycle_days, KbDocument.last_reviewed_at, KbDocument.published_at, KbDocument.maintainer_id)
                .where(*doc_cond, KbDocument.status == "published", KbDocument.review_cycle_days.is_not(None))
                .limit(200)
            )
        ).all()
    )
    stale_docs = []
    for d in review_candidates:
        base_dt = d.last_reviewed_at or d.published_at
        if base_dt and (now - base_dt).days >= (d.review_cycle_days or 90):
            stale_docs.append(
                {
                    "id": str(d.id),
                    "title": d.title,
                    "space_id": str(d.space_id),
                    "days_since_review": (now - base_dt).days,
                    "review_cycle_days": d.review_cycle_days,
                    "is_mine": d.maintainer_id == user.id,
                }
            )

    # 高频无结果搜索词 Top 10（Knowledge Gaps）
    gap_rows = (
        await db.execute(
            select(KbSearchLog.query_text, func.count(KbSearchLog.id).label("cnt"))
            .where(KbSearchLog.tenant_id == user.tenant_id, KbSearchLog.hit_count == 0)
            .group_by(KbSearchLog.query_text)
            .order_by(func.count(KbSearchLog.id).desc())
            .limit(10)
        )
    ).all()

    # 孤儿附件统计
    asset_cond = [KbAsset.tenant_id == user.tenant_id]
    if space_id:
        asset_cond.append(KbAsset.space_id == space_id)
    orphan_count = (await db.execute(select(func.count(KbAsset.id)).where(*asset_cond, KbAsset.is_orphan.is_(True)))).scalar() or 0
    total_asset_bytes = (await db.execute(select(func.coalesce(func.sum(KbAsset.file_size), 0)).where(*asset_cond))).scalar() or 0

    # 损坏站内双链统计（源文档未删但目标文档已进回收站或不存在）
    link_stmt = (
        select(KbDocumentLink.source_doc_id, KbDocumentLink.target_id, KbDocument.title)
        .join(KbDocument, KbDocument.id == KbDocumentLink.source_doc_id)
        .where(
            KbDocumentLink.tenant_id == user.tenant_id,
            KbDocumentLink.target_type == "kb_doc",
            KbDocument.is_deleted.is_(False),
        )
    )
    if space_id:
        link_stmt = link_stmt.where(KbDocument.space_id == space_id)
    link_rows = (await db.execute(link_stmt.limit(500))).all()
    target_uuids: set[uuid.UUID] = set()
    for lr in link_rows:
        try:
            target_uuids.add(uuid.UUID(str(lr.target_id)))
        except ValueError:
            continue
    alive_targets = (
        set(
            (
                await db.execute(
                    select(KbDocument.id).where(
                        KbDocument.id.in_(target_uuids),
                        KbDocument.tenant_id == user.tenant_id,
                        KbDocument.is_deleted.is_(False),
                    )
                )
            )
            .scalars()
            .all()
        )
        if target_uuids
        else set()
    )
    broken_links = []
    for lr in link_rows:
        try:
            tid = uuid.UUID(str(lr.target_id))
        except ValueError:
            continue
        if tid not in alive_targets:
            broken_links.append(
                {
                    "source_doc_id": str(lr.source_doc_id),
                    "source_title": lr.title,
                    "target_doc_id": str(tid),
                }
            )

    return {
        "total_docs": int(total_docs),
        "published_docs": int(published_docs),
        "indexed_docs": int(indexed_docs),
        "stale_docs": stale_docs[:30],
        "zero_hit_queries": [{"query": r.query_text, "count": int(r.cnt)} for r in gap_rows],
        "orphan_assets_count": int(orphan_count),
        "total_assets_bytes": int(total_asset_bytes),
        "broken_links_count": len(broken_links),
        "broken_links": broken_links[:20],
    }
