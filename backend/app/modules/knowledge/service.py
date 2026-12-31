"""
知识库核心业务服务（K1A-1：空间/文档树/草稿与发布/版本/回收站/收藏/检索）

注：所有函数仅 flush 不 commit，由 API 层统一提交。
"""

from __future__ import annotations

import re
import uuid
from datetime import timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from app.models.base import utc_now
from app.models.sys_admin import Group
from app.models.user import User
from app.modules.iam.models import IAMDepartment
from app.modules.knowledge import assets_service as asvc
from app.modules.knowledge import content as kc
from app.modules.knowledge import indexer as idx
from app.modules.knowledge.collab_hub import collab_hub
from app.modules.knowledge.models import (
    KbCollabState,
    KbDocComment,
    KbDocFavorite,
    KbDocUserState,
    KbDocument,
    KbDocumentAcl,
    KbDocumentAsset,
    KbDocumentRevision,
    KbSearchLog,
    KbSpace,
    KbSpaceMember,
)
from app.modules.knowledge.permissions import (
    can_admin,
    can_comment,
    can_edit,
    filter_readable_doc_ids,
    resolve_doc_role,
    resolve_space_role,
    role_rank,
)

AUTO_MERGE_WINDOW = timedelta(minutes=10)
MAX_REVISIONS = 50
TRASH_RETENTION_DAYS = 30
SORT_STEP = 1024.0

DEFAULT_PROJECT_FOLDERS = ("📋 PRD 需求", "🏗️ 技术方案", "🧪 测试与复盘")

WELCOME_DOC_JSON: dict[str, Any] = {
    "type": "doc",
    "content": [
        {"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": "3 分钟上手"}]},
        {
            "type": "bulletList",
            "content": [
                {
                    "type": "listItem",
                    "content": [
                        {"type": "paragraph", "content": [{"type": "text", "text": "点目录旁的 + 立即新建，光标直接停在标题上"}]}
                    ],
                },
                {
                    "type": "listItem",
                    "content": [
                        {"type": "paragraph", "content": [{"type": "text", "text": "点「编辑」开始写，退出编辑后自动发布，无需手动点发布"}]}
                    ],
                },
                {
                    "type": "listItem",
                    "content": [
                        {"type": "paragraph", "content": [{"type": "text", "text": "规范类文档可在设置里改为「手动发布」，保留草稿与发布双轨"}]}
                    ],
                },
            ],
        },
    ],
}


# ------------------------------------------------------------------ helpers ---


def _tenant(user: User) -> uuid.UUID:
    return user.tenant_id


def effective_publish_mode(space: KbSpace, doc: KbDocument) -> str:
    return doc.publish_mode or space.default_publish_mode or "auto"


async def get_space(db: AsyncSession, user: User, space_id: uuid.UUID) -> tuple[KbSpace, str]:
    sp = (
        await db.execute(
            select(KbSpace).where(
                KbSpace.id == space_id, KbSpace.tenant_id == _tenant(user), KbSpace.is_deleted.is_(False)
            )
        )
    ).scalars().first()
    if not sp:
        raise HTTPException(status_code=404, detail="知识空间不存在")
    role = await resolve_space_role(db, user, sp)
    if not role:
        raise HTTPException(status_code=403, detail="您暂无该知识空间的访问权限")
    return sp, role


async def get_doc(db: AsyncSession, user: User, doc_id: uuid.UUID, *, include_deleted: bool = False) -> tuple[KbDocument, KbSpace, str]:
    cond = [KbDocument.id == doc_id, KbDocument.tenant_id == _tenant(user)]
    if not include_deleted:
        cond.append(KbDocument.is_deleted.is_(False))
    doc = (
        await db.execute(
            select(KbDocument)
            .where(*cond)
            .options(undefer(KbDocument.content_json), undefer(KbDocument.content_md))
        )
    ).scalars().first()
    if not doc:
        raise HTTPException(status_code=404, detail="文档不存在或已被删除")
    sp = (
        await db.execute(
            select(KbSpace).where(
                KbSpace.id == doc.space_id, KbSpace.tenant_id == _tenant(user), KbSpace.is_deleted.is_(False)
            )
        )
    ).scalars().first()
    if not sp:
        raise HTTPException(status_code=404, detail="知识空间不存在")
    eff_role = await resolve_doc_role(db, user, sp, doc)
    if not eff_role:
        can_req = sp.space_type != "personal"
        raise HTTPException(
            status_code=403,
            detail={
                "code": "KB_ACCESS_DENIED",
                "message": "您暂无此文档的访问权限",
                "can_request_access": can_req,
                "space_id": str(sp.id) if can_req else None,
                "space_name": sp.name if can_req else None,
                "document_id": str(doc.id) if can_req else None,
            },
        )
    if doc.status == "draft" and not can_edit(eff_role) and doc.author_id != user.id:
        raise HTTPException(status_code=404, detail="文档不存在或已被删除")
    return doc, sp, eff_role


def _slug_code(prefix: str, raw: str) -> str:
    base = re.sub(r"[^a-zA-Z0-9\-]+", "-", raw).strip("-").lower() or "space"
    return f"{prefix}-{base}"[:70] + "-" + uuid.uuid4().hex[:6]


def _doc_dict(doc: KbDocument) -> dict[str, Any]:
    return {
        "id": str(doc.id),
        "space_id": str(doc.space_id),
        "parent_id": str(doc.parent_id) if doc.parent_id else None,
        "doc_type": doc.doc_type,
        "title": doc.title,
        "icon": doc.icon,
        "summary": doc.summary,
        "status": doc.status,
        "has_unpublished_changes": doc.has_unpublished_changes,
        "acl_mode": doc.acl_mode,
        "publish_mode": doc.publish_mode,
        "tags": doc.tags or [],
        "is_pinned": doc.is_pinned,
        "sort_order": doc.sort_order,
        "version_no": doc.version_no,
        "word_count": doc.word_count,
        "view_count": doc.view_count,
        "author_id": str(doc.author_id) if doc.author_id else None,
        "maintainer_id": str(doc.maintainer_id) if doc.maintainer_id else None,
        "updated_by_id": str(doc.updated_by_id) if doc.updated_by_id else None,
        "doc_settings": doc.doc_settings_json or {},
        "published_at": doc.published_at.isoformat() if doc.published_at else None,
        "updated_at": doc.updated_at.isoformat() if doc.updated_at else None,
        "created_at": doc.created_at.isoformat() if doc.created_at else None,
    }


def space_dict(sp: KbSpace, role: str | None = None, doc_count: int | None = None) -> dict[str, Any]:
    return {
        "id": str(sp.id),
        "name": sp.name,
        "code": sp.code,
        "description": sp.description,
        "icon": sp.icon,
        "space_type": sp.space_type,
        "visibility": sp.visibility,
        "default_tenant_role": sp.default_tenant_role,
        "department_id": str(sp.department_id) if sp.department_id else None,
        "project_id": str(sp.project_id) if sp.project_id else None,
        "owner_id": str(sp.owner_id) if sp.owner_id else None,
        "home_doc_id": str(sp.home_doc_id) if sp.home_doc_id else None,
        "default_publish_mode": sp.default_publish_mode,
        "watermark_enabled": sp.watermark_enabled,
        "allow_export": sp.allow_export,
        "allow_share": sp.allow_share,
        "is_archived": sp.is_archived,
        "my_role": role,
        "doc_count": doc_count,
    }


# ------------------------------------------------------------------- spaces ---


async def ensure_personal_space(db: AsyncSession, user: User) -> KbSpace:
    sp = (
        await db.execute(
            select(KbSpace).where(
                KbSpace.tenant_id == _tenant(user),
                KbSpace.space_type == "personal",
                KbSpace.owner_id == user.id,
                KbSpace.is_deleted.is_(False),
            )
        )
    ).scalars().first()
    if sp:
        return sp
    name = getattr(user, "full_name", None) or getattr(user, "username", "我")
    sp = KbSpace(
        tenant_id=_tenant(user),
        name=f"{name}的个人空间",
        code=_slug_code("my", str(user.id)[:8]),
        icon="📝",
        space_type="personal",
        visibility="private",
        default_tenant_role="none",
        owner_id=user.id,
        default_publish_mode="auto",
    )
    try:
        async with db.begin_nested():
            db.add(sp)
            await db.flush()
    except IntegrityError:
        existing = (
            await db.execute(
                select(KbSpace).where(
                    KbSpace.tenant_id == _tenant(user),
                    KbSpace.space_type == "personal",
                    KbSpace.owner_id == user.id,
                    KbSpace.is_deleted.is_(False),
                )
            )
        ).scalars().first()
        if existing:
            return existing
        raise
    return sp


async def ensure_default_global_space(db: AsyncSession, user: User) -> KbSpace:
    sp = (
        await db.execute(
            select(KbSpace).where(
                KbSpace.tenant_id == _tenant(user),
                KbSpace.space_type == "global",
                KbSpace.code == "team-public",
                KbSpace.is_deleted.is_(False),
            )
        )
    ).scalars().first()
    if sp:
        return sp
    sp = KbSpace(
        tenant_id=_tenant(user),
        name="🏢 团队公共知识库",
        code="team-public",
        description="全员可读可评论的公共知识空间：规范、指南、公共方案",
        icon="🏢",
        space_type="global",
        visibility="tenant_open",
        default_tenant_role="commenter",
        owner_id=user.id,
    )
    try:
        async with db.begin_nested():
            db.add(sp)
            await db.flush()
            welcome = await create_doc(db, user, sp, None, "👋 欢迎使用知识库（3 分钟上手）", "doc", role="space_admin")
            await _publish_content(db, user, welcome, sp, WELCOME_DOC_JSON, title=welcome.title, summary_note="初始化示例")
            sp.home_doc_id = welcome.id
            await db.flush()
    except IntegrityError:
        existing = (
            await db.execute(
                select(KbSpace).where(
                    KbSpace.tenant_id == _tenant(user),
                    KbSpace.space_type == "global",
                    KbSpace.code == "team-public",
                    KbSpace.is_deleted.is_(False),
                )
            )
        ).scalars().first()
        if existing:
            return existing
        raise
    return sp


async def ensure_project_space(db: AsyncSession, user: User, project_id: uuid.UUID) -> KbSpace:
    """项目知识空间零配置懒初始化（首次进入项目知识库 Tab 或归档报告时触发）"""
    existing = (
        await db.execute(
            select(KbSpace).where(
                KbSpace.tenant_id == _tenant(user),
                KbSpace.space_type == "project",
                KbSpace.project_id == project_id,
                KbSpace.is_deleted.is_(False),
            )
        )
    ).scalars().first()
    if existing:
        return existing
    from app.modules.projects import facade as projects_facade

    try:
        await projects_facade.assert_project_access(db, user, project_id, module="knowledge", action="read")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    pmap = await projects_facade.get_projects_map(db, _tenant(user), [project_id])
    brief = pmap.get(project_id)
    if not brief:
        raise HTTPException(status_code=404, detail="关联项目不存在")
    sp = KbSpace(
        tenant_id=_tenant(user),
        name=f"{brief.name} · 知识空间",
        code=f"proj-{project_id.hex[:12]}",
        icon="📁",
        space_type="project",
        visibility="inherit_project",
        default_tenant_role="commenter",
        project_id=project_id,
        owner_id=user.id,
    )
    try:
        async with db.begin_nested():
            db.add(sp)
            await db.flush()
            for i, title in enumerate(DEFAULT_PROJECT_FOLDERS):
                f = await create_doc(db, user, sp, None, title, "folder", role="space_admin")
                f.status = "published"
                f.sort_order = SORT_STEP * (i + 1)
            await db.flush()
    except IntegrityError:
        existing2 = (
            await db.execute(
                select(KbSpace).where(
                    KbSpace.tenant_id == _tenant(user),
                    KbSpace.space_type == "project",
                    KbSpace.project_id == project_id,
                    KbSpace.is_deleted.is_(False),
                )
            )
        ).scalars().first()
        if existing2:
            return existing2
        raise
    return sp


async def list_spaces(db: AsyncSession, user: User) -> list[dict[str, Any]]:
    await ensure_personal_space(db, user)
    await ensure_default_global_space(db, user)
    rows = list(
        (
            await db.execute(
                select(KbSpace).where(
                    KbSpace.tenant_id == _tenant(user), KbSpace.is_deleted.is_(False)
                ).order_by(KbSpace.space_type, KbSpace.name)
            )
        )
        .scalars()
        .all()
    )
    counts = dict(
        (
            await db.execute(
                select(KbDocument.space_id, func.count(KbDocument.id))
                .where(
                    KbDocument.tenant_id == _tenant(user),
                    KbDocument.is_deleted.is_(False),
                    KbDocument.doc_type == "doc",
                    KbDocument.status != "archived",
                )
                .group_by(KbDocument.space_id)
            )
        ).all()
    )
    out = []
    for sp in rows:
        role = await resolve_space_role(db, user, sp)
        if role:
            out.append(space_dict(sp, role, int(counts.get(sp.id, 0))))
    order = {"personal": 0, "project": 1, "department": 2, "global": 3}
    out.sort(key=lambda s: (order.get(s["space_type"], 9), s["name"]))
    return out


async def create_space(db: AsyncSession, user: User, data: dict[str, Any]) -> KbSpace:
    space_type = data.get("space_type") or "global"
    if space_type not in ("global", "department", "project"):
        raise HTTPException(status_code=400, detail="仅支持创建公共/部门/项目空间（个人空间自动创建）")
    if space_type == "project":
        pid = data.get("project_id")
        if not pid:
            raise HTTPException(status_code=400, detail="项目空间需指定 project_id")
        return await ensure_project_space(db, user, uuid.UUID(str(pid)))
    sp = KbSpace(
        tenant_id=_tenant(user),
        name=data["name"].strip(),
        code=_slug_code(space_type[:4], data.get("code") or data["name"]),
        description=data.get("description"),
        icon=data.get("icon") or ("🏬" if space_type == "department" else "📚"),
        space_type=space_type,
        visibility=data.get("visibility") or ("dept_members" if space_type == "department" else "tenant_open"),
        default_tenant_role=data.get("default_tenant_role") or "commenter",
        department_id=uuid.UUID(str(data["department_id"])) if data.get("department_id") else None,
        owner_id=user.id,
        default_publish_mode=data.get("default_publish_mode") or "auto",
    )
    db.add(sp)
    await db.flush()
    return sp


async def update_space(db: AsyncSession, user: User, space_id: uuid.UUID, data: dict[str, Any]) -> KbSpace:
    sp, role = await get_space(db, user, space_id)
    if not can_admin(role):
        raise HTTPException(status_code=403, detail="仅空间管理员可修改空间设置")
    for k in (
        "name",
        "description",
        "icon",
        "visibility",
        "default_tenant_role",
        "default_publish_mode",
        "watermark_enabled",
        "allow_export",
        "allow_share",
        "is_archived",
        "home_doc_id",
    ):
        if k in data:
            if k == "home_doc_id":
                sp.home_doc_id = uuid.UUID(str(data[k])) if data[k] else None
            elif data[k] is not None:
                setattr(sp, k, data[k])
    await db.flush()
    return sp


async def _user_names(db: AsyncSession, ids: list[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    clean = {i for i in ids if i is not None}
    if not clean:
        return {}
    rows = (await db.execute(select(User.id, User.full_name, User.username).where(User.id.in_(clean)))).all()
    return {r.id: (r.full_name or r.username) for r in rows}


async def list_members(db: AsyncSession, user: User, space_id: uuid.UUID) -> list[dict[str, Any]]:
    sp, role = await get_space(db, user, space_id)
    if not can_admin(role):
        raise HTTPException(status_code=403, detail="仅空间管理员可查看授权名单")
    rows = (
        await db.execute(select(KbSpaceMember).where(KbSpaceMember.space_id == sp.id).order_by(KbSpaceMember.created_at))
    ).scalars().all()
    u_ids = [m.subject_id for m in rows if m.subject_type == "user"]
    d_ids = [m.subject_id for m in rows if m.subject_type == "department"]
    g_ids = [m.subject_id for m in rows if m.subject_type == "group"]
    u_map = await _user_names(db, u_ids)
    d_map = (
        dict((await db.execute(select(IAMDepartment.id, IAMDepartment.name).where(IAMDepartment.id.in_(d_ids)))).all())
        if d_ids
        else {}
    )
    g_map = (
        dict((await db.execute(select(Group.id, Group.name).where(Group.id.in_(g_ids)))).all())
        if g_ids
        else {}
    )

    def _name(m: KbSpaceMember) -> str:
        if m.subject_type == "user":
            return u_map.get(m.subject_id, str(m.subject_id)[:8])
        if m.subject_type == "department":
            return d_map.get(m.subject_id, str(m.subject_id)[:8])
        return g_map.get(m.subject_id, str(m.subject_id)[:8])

    return [
        {
            "id": str(m.id),
            "subject_type": m.subject_type,
            "subject_id": str(m.subject_id),
            "subject_name": _name(m),
            "include_sub_depts": m.include_sub_depts,
            "role": m.role,
        }
        for m in rows
    ]


async def set_member(db: AsyncSession, user: User, space_id: uuid.UUID, data: dict[str, Any]) -> KbSpaceMember:
    sp, role = await get_space(db, user, space_id)
    if not can_admin(role):
        raise HTTPException(status_code=403, detail="仅空间管理员可调整授权")
    if sp.space_type == "personal":
        raise HTTPException(status_code=400, detail="个人空间不支持授权他人，请迁移发布至团队空间")
    sid = uuid.UUID(str(data["subject_id"]))
    m = (
        await db.execute(
            select(KbSpaceMember).where(
                KbSpaceMember.space_id == sp.id,
                KbSpaceMember.subject_type == data["subject_type"],
                KbSpaceMember.subject_id == sid,
            )
        )
    ).scalars().first()
    if m:
        m.role = data["role"]
        m.include_sub_depts = bool(data.get("include_sub_depts", True))
    else:
        m = KbSpaceMember(
            tenant_id=_tenant(user),
            space_id=sp.id,
            subject_type=data["subject_type"],
            subject_id=sid,
            include_sub_depts=bool(data.get("include_sub_depts", True)),
            role=data["role"],
            granted_by_id=user.id,
        )
        db.add(m)
    await db.flush()
    return m


async def remove_member(db: AsyncSession, user: User, space_id: uuid.UUID, member_id: uuid.UUID) -> None:
    sp, role = await get_space(db, user, space_id)
    if not can_admin(role):
        raise HTTPException(status_code=403, detail="仅空间管理员可调整授权")
    m = (
        await db.execute(select(KbSpaceMember).where(KbSpaceMember.id == member_id, KbSpaceMember.space_id == sp.id))
    ).scalars().first()
    if m:
        await db.delete(m)
        await db.flush()


# ---------------------------------------------------------------- documents ---


async def build_tree(db: AsyncSession, user: User, space_id: uuid.UUID) -> dict[str, Any]:
    """窄投影目录树（严禁 SELECT 正文大字段）"""
    sp, role = await get_space(db, user, space_id)
    stmt = select(
        KbDocument.id,
        KbDocument.parent_id,
        KbDocument.doc_type,
        KbDocument.shortcut_target_id,
        KbDocument.title,
        KbDocument.icon,
        KbDocument.status,
        KbDocument.is_pinned,
        KbDocument.sort_order,
        KbDocument.has_unpublished_changes,
        KbDocument.acl_mode,
        KbDocument.author_id,
        KbDocument.updated_at,
    ).where(
        KbDocument.space_id == sp.id,
        KbDocument.tenant_id == _tenant(user),
        KbDocument.is_deleted.is_(False),
        KbDocument.status != "archived",
    )
    if not can_edit(role):
        stmt = stmt.where(or_(KbDocument.status == "published", KbDocument.doc_type == "folder"))
    rows = (await db.execute(stmt.order_by(KbDocument.is_pinned.desc(), KbDocument.sort_order, KbDocument.created_at))).all()
    readable_ids = await filter_readable_doc_ids(db, user, [r.id for r in rows])
    nodes = [
        {
            "id": str(r.id),
            "parent_id": str(r.parent_id) if r.parent_id else None,
            "doc_type": r.doc_type,
            "shortcut_target_id": str(r.shortcut_target_id) if r.shortcut_target_id else None,
            "title": r.title,
            "icon": r.icon,
            "status": r.status,
            "is_pinned": r.is_pinned,
            "sort_order": r.sort_order,
            "has_unpublished_changes": r.has_unpublished_changes,
            "acl_mode": r.acl_mode,
            "updated_at": r.updated_at.isoformat() if r.updated_at else None,
        }
        for r in rows
        if r.id in readable_ids
    ]
    return {"space": space_dict(sp, role), "nodes": nodes}


async def create_doc(
    db: AsyncSession,
    user: User,
    space: KbSpace,
    parent_id: uuid.UUID | None,
    title: str,
    doc_type: str = "doc",
    *,
    role: str | None = None,
    template_json: dict[str, Any] | None = None,
    source_type: str = "manual",
    source_ref: str | None = None,
) -> KbDocument:
    role = role or await resolve_space_role(db, user, space)
    if not can_edit(role):
        raise HTTPException(status_code=403, detail="您在该空间无新建文档权限")
    if space.is_archived:
        raise HTTPException(status_code=409, detail="空间已归档，当前为只读")
    path = "/"
    if parent_id:
        parent = (
            await db.execute(
                select(KbDocument).where(
                    KbDocument.id == parent_id, KbDocument.space_id == space.id, KbDocument.is_deleted.is_(False)
                )
            )
        ).scalars().first()
        if not parent:
            raise HTTPException(status_code=404, detail="父目录不存在")
        p_role = await resolve_doc_role(db, user, space, parent, space_role=role)
        if not can_edit(p_role):
            raise HTTPException(status_code=403, detail="您在该受保护或私密目录下无新建文档权限")
        path = f"{parent.materialized_path}{parent.id}/"
    last = (
        await db.execute(
            select(func.max(KbDocument.sort_order)).where(KbDocument.space_id == space.id, KbDocument.parent_id == parent_id)
        )
    ).scalar()
    doc = KbDocument(
        tenant_id=_tenant(user),
        space_id=space.id,
        parent_id=parent_id,
        materialized_path=path,
        doc_type=doc_type,
        title=(title or "无标题文档").strip()[:300] or "无标题文档",
        status="draft" if doc_type == "doc" else "published",
        source_type=source_type or "manual",
        source_ref=source_ref,
        author_id=user.id,
        maintainer_id=user.id,
        updated_by_id=user.id,
        sort_order=(float(last) if last is not None else 0.0) + SORT_STEP,
        content_json=None,
    )
    db.add(doc)
    await db.flush()
    if template_json and doc_type == "doc":
        db.add(
            KbCollabState(
                tenant_id=_tenant(user),
                document_id=doc.id,
                draft_title=doc.title,
                draft_content_json=template_json,
                draft_content_md=kc.json_to_markdown(template_json),
                last_editor_id=user.id,
            )
        )
        doc.has_unpublished_changes = True
        await db.flush()
    return doc


async def _get_state(db: AsyncSession, doc: KbDocument) -> KbCollabState | None:
    return (
        await db.execute(
            select(KbCollabState)
            .where(KbCollabState.document_id == doc.id)
            .options(undefer(KbCollabState.draft_content_json), undefer(KbCollabState.draft_content_md))
        )
    ).scalars().first()


async def read_document(db: AsyncSession, user: User, doc_id: uuid.UUID, *, touch: bool = False) -> dict[str, Any]:
    doc, sp, role = await get_doc(db, user, doc_id)
    # 快捷引用节点穿透读取目标原文档内容（get_doc 已经按原文档完成权限裁决，绝不提权）
    target_doc: KbDocument | None = None
    if doc.doc_type == "shortcut" and doc.shortcut_target_id:
        target_doc = (
            await db.execute(
                select(KbDocument)
                .where(
                    KbDocument.id == doc.shortcut_target_id,
                    KbDocument.tenant_id == _tenant(user),
                    KbDocument.is_deleted.is_(False),
                )
                .options(undefer(KbDocument.content_json), undefer(KbDocument.content_md))
            )
        ).scalars().first()
    content_src = target_doc or doc
    if touch and content_src.doc_type == "doc":
        await touch_read(db, user, content_src)
    out = _doc_dict(doc)
    out["my_role"] = role
    out["space"] = {"id": str(sp.id), "name": sp.name, "space_type": sp.space_type, "project_id": str(sp.project_id) if sp.project_id else None}
    out["can_edit"] = can_edit(role) and not sp.is_archived and doc.doc_type != "shortcut"
    out["effective_publish_mode"] = effective_publish_mode(sp, doc)
    out["content_json"] = content_src.content_json
    out["content_md"] = content_src.content_md
    out["outline"] = kc.extract_headings(content_src.content_json)
    if target_doc is not None:
        out["is_shortcut"] = True
        out["shortcut_target_title"] = target_doc.title
        out["shortcut_target_space_id"] = str(target_doc.space_id)
        out["version_no"] = target_doc.version_no
        out["word_count"] = target_doc.word_count
        out["published_at"] = target_doc.published_at.isoformat() if target_doc.published_at else None
    out["draft"] = None
    last_ed_id: uuid.UUID | None = None
    if can_edit(role) and doc.doc_type != "shortcut":
        st = await _get_state(db, doc)
        if st and (doc.has_unpublished_changes or doc.status == "draft"):
            last_ed_id = st.last_editor_id
            out["draft"] = {
                "title": st.draft_title,
                "content_json": st.draft_content_json,
                "last_editor_id": str(st.last_editor_id) if st.last_editor_id else None,
                "updated_at": st.updated_at.isoformat() if st.updated_at else None,
                "collab_epoch": st.collab_epoch,
            }
    unames = await _user_names(db, [doc.author_id, doc.maintainer_id, doc.updated_by_id, last_ed_id])
    out["author_name"] = unames.get(doc.author_id) if doc.author_id else None
    out["maintainer_name"] = unames.get(doc.maintainer_id) if doc.maintainer_id else None
    out["updated_by_name"] = unames.get(doc.updated_by_id) if doc.updated_by_id else None
    if out["draft"] is not None:
        out["draft"]["last_editor_name"] = unames.get(last_ed_id) if last_ed_id else None
    # 子文档卡片（严格过私密子树 filter_readable_doc_ids 防标题泄露）
    child_stmt = select(
        KbDocument.id,
        KbDocument.title,
        KbDocument.icon,
        KbDocument.doc_type,
        KbDocument.summary,
        KbDocument.status,
        KbDocument.updated_at,
    ).where(
        KbDocument.space_id == sp.id,
        KbDocument.parent_id == doc.id,
        KbDocument.is_deleted.is_(False),
        KbDocument.status != "archived",
    )
    if not can_edit(role):
        child_stmt = child_stmt.where(or_(KbDocument.status == "published", KbDocument.doc_type == "folder"))
    crows = (await db.execute(child_stmt.order_by(KbDocument.is_pinned.desc(), KbDocument.sort_order, KbDocument.created_at))).all()
    readable_children = await filter_readable_doc_ids(db, user, [c.id for c in crows]) if crows else set()
    out["children"] = [
        {
            "id": str(c.id),
            "title": c.title,
            "icon": c.icon,
            "doc_type": c.doc_type,
            "summary": c.summary,
            "status": c.status,
            "updated_at": c.updated_at.isoformat() if c.updated_at else None,
        }
        for c in crows
        if c.id in readable_children
    ]
    # 面包屑
    crumbs: list[dict[str, str]] = []
    ids = [uuid.UUID(x) for x in doc.materialized_path.strip("/").split("/") if x]
    if ids:
        rows = (await db.execute(select(KbDocument.id, KbDocument.title).where(KbDocument.id.in_(ids)))).all()
        m = {r.id: r.title for r in rows}
        crumbs = [{"id": str(i), "title": m.get(i, "")} for i in ids if i in m]
    out["breadcrumbs"] = crumbs
    fav = (
        await db.execute(select(KbDocFavorite.id).where(KbDocFavorite.user_id == user.id, KbDocFavorite.document_id == doc.id))
    ).first()
    out["is_favorite"] = bool(fav)
    out["shortcut_target_id"] = str(doc.shortcut_target_id) if doc.shortcut_target_id else None
    out["source_type"] = doc.source_type
    out["source_ref"] = doc.source_ref
    out["helpful_count"] = doc.helpful_count
    out["review_cycle_days"] = doc.review_cycle_days
    out["last_reviewed_at"] = doc.last_reviewed_at.isoformat() if doc.last_reviewed_at else None
    out["superseded_by_doc_id"] = str(doc.superseded_by_doc_id) if doc.superseded_by_doc_id else None
    out["watermark_enabled"] = bool(sp.watermark_enabled)
    out["online_peers"] = collab_hub.room_peers(str(doc.id))
    ust = (
        await db.execute(select(KbDocUserState).where(KbDocUserState.user_id == user.id, KbDocUserState.document_id == doc.id))
    ).scalars().first()
    out["last_read_version_no"] = ust.last_read_version_no if ust else None
    out["has_new_updates_since_last_read"] = bool(ust and ust.last_read_version_no and doc.version_no > ust.last_read_version_no)
    out["is_helpful"] = bool(ust and ust.is_helpful)
    out["backlinks"] = await idx.get_backlinks_filtered(db, user, doc.id)
    sibs_raw = (
        await db.execute(
            select(KbDocument.id, KbDocument.title)
            .where(
                KbDocument.space_id == sp.id,
                KbDocument.parent_id == doc.parent_id,
                KbDocument.doc_type == "doc",
                KbDocument.is_deleted.is_(False),
                KbDocument.status == "published",
            )
            .order_by(KbDocument.is_pinned.desc(), KbDocument.sort_order, KbDocument.created_at)
        )
    ).all()
    readable_sibs = await filter_readable_doc_ids(db, user, [s.id for s in sibs_raw]) if sibs_raw else set()
    sibs = [s for s in sibs_raw if s.id in readable_sibs]
    sib_idx = next((i for i, s in enumerate(sibs) if s.id == doc.id), -1)
    out["prev_doc"] = {"id": str(sibs[sib_idx - 1].id), "title": sibs[sib_idx - 1].title} if sib_idx > 0 else None
    out["next_doc"] = {"id": str(sibs[sib_idx + 1].id), "title": sibs[sib_idx + 1].title} if 0 <= sib_idx < len(sibs) - 1 else None
    return out


async def touch_read(db: AsyncSession, user: User, doc: KbDocument) -> None:
    st = (
        await db.execute(select(KbDocUserState).where(KbDocUserState.user_id == user.id, KbDocUserState.document_id == doc.id))
    ).scalars().first()
    if st:
        st.last_read_version_no = doc.version_no
        st.last_read_at = utc_now()
    else:
        db.add(
            KbDocUserState(
                tenant_id=_tenant(user), user_id=user.id, document_id=doc.id, last_read_version_no=doc.version_no, last_read_at=utc_now()
            )
        )
    await db.execute(update(KbDocument).where(KbDocument.id == doc.id).values(view_count=KbDocument.view_count + 1))


async def rename_or_update_meta(db: AsyncSession, user: User, doc_id: uuid.UUID, data: dict[str, Any]) -> KbDocument:
    doc, sp, role = await get_doc(db, user, doc_id)
    if not can_edit(role) or sp.is_archived:
        raise HTTPException(status_code=403, detail="无编辑权限")
    for k in ("title", "icon", "is_pinned", "publish_mode", "maintainer_id", "tags", "review_cycle_days"):
        if k in data:
            v = data[k]
            if k == "title" and v is not None:
                v = str(v).strip()[:300] or doc.title
            if k == "is_pinned" and not can_admin(role):
                continue
            if k == "maintainer_id" and v:
                v = uuid.UUID(str(v))
            setattr(doc, k, v)
    if "doc_settings" in data and isinstance(data["doc_settings"], dict):
        doc.doc_settings_json = {**(doc.doc_settings_json or {}), **data["doc_settings"]}
    doc.updated_by_id = user.id
    await db.flush()
    return doc


async def move_doc(
    db: AsyncSession,
    user: User,
    doc_id: uuid.UUID,
    new_parent_id: uuid.UUID | None,
    before_id: uuid.UUID | None,
    target_space_id: uuid.UUID | None = None,
) -> KbDocument:
    doc, sp, role = await get_doc(db, user, doc_id)
    if not can_edit(role) or sp.is_archived:
        raise HTTPException(status_code=403, detail="无移动权限")
    dest_sp = sp
    dest_role = role
    cross_space = bool(target_space_id and target_space_id != sp.id)
    if cross_space and target_space_id:
        dest_sp, dest_role = await get_space(db, user, target_space_id)
        if not can_edit(dest_role) or dest_sp.is_archived:
            raise HTTPException(status_code=403, detail="对目标空间无写入权限")
    new_path = "/"
    if new_parent_id:
        parent = (
            await db.execute(
                select(KbDocument).where(
                    KbDocument.id == new_parent_id, KbDocument.space_id == dest_sp.id, KbDocument.is_deleted.is_(False)
                )
            )
        ).scalars().first()
        if not parent:
            raise HTTPException(status_code=404, detail="目标目录不存在")
        p_role = await resolve_doc_role(db, user, dest_sp, parent, space_role=dest_role)
        if not can_edit(p_role):
            raise HTTPException(status_code=403, detail="对目标受保护/私密目录无写入权限")
        if parent.id == doc.id or f"/{doc.id}/" in parent.materialized_path:
            raise HTTPException(status_code=400, detail="不能把目录移动到自己的子级（防环路）")
        new_path = f"{parent.materialized_path}{parent.id}/"
    old_prefix = f"{doc.materialized_path}{doc.id}/"
    new_prefix = f"{new_path}{doc.id}/"
    descendants = list(
        (
            await db.execute(
                select(KbDocument).where(KbDocument.space_id == sp.id, KbDocument.materialized_path.like(old_prefix + "%"))
            )
        )
        .scalars()
        .all()
    )
    doc.space_id = dest_sp.id
    doc.parent_id = new_parent_id
    doc.materialized_path = new_path
    siblings = (
        await db.execute(
            select(KbDocument.id, KbDocument.sort_order)
            .where(KbDocument.space_id == dest_sp.id, KbDocument.parent_id == new_parent_id, KbDocument.id != doc.id, KbDocument.is_deleted.is_(False))
            .order_by(KbDocument.sort_order)
        )
    ).all()
    if before_id and any(s.id == before_id for s in siblings):
        idx_pos = next(i for i, s in enumerate(siblings) if s.id == before_id)
        hi = siblings[idx_pos].sort_order
        lo = siblings[idx_pos - 1].sort_order if idx_pos > 0 else hi - 2 * SORT_STEP
        doc.sort_order = (lo + hi) / 2
    else:
        doc.sort_order = (siblings[-1].sort_order if siblings else 0.0) + SORT_STEP
    for d in descendants:
        if cross_space:
            d.space_id = dest_sp.id
            d.acl_mode = "inherit"
        if old_prefix != new_prefix:
            d.materialized_path = new_prefix + d.materialized_path[len(old_prefix) :]
    if cross_space:
        from sqlalchemy import delete as sql_delete

        doc.acl_mode = "inherit"
        moved_docs = [doc, *descendants]
        moved_ids = [d.id for d in moved_docs]
        await db.execute(sql_delete(KbDocumentAcl).where(KbDocumentAcl.document_id.in_(moved_ids)))
        # 跨空间搬家同步校验/保留附件引用并对所有移动子节点重算检索分块 space_id / project_id
        for md_doc in moved_docs:
            if md_doc.doc_type == "doc":
                await db.refresh(md_doc, attribute_names=["content_md"])
                if md_doc.content_md:
                    await asvc.sync_document_asset_refs(db, user, md_doc, md_doc.content_md)
                await idx.reindex_document_chunks(db, md_doc, dest_sp)
    await db.flush()
    return doc


async def duplicate_doc_tree(db: AsyncSession, user: User, doc_id: uuid.UUID) -> KbDocument:
    """整树克隆文档或目录（连带子文档、元信息与附件引用授权；git_repo 镜像克隆自动转为可编辑 manual 副本）"""
    src_root, sp, role = await get_doc(db, user, doc_id)
    if not can_edit(role) or sp.is_archived:
        raise HTTPException(status_code=403, detail="您在该空间无克隆权限")
    if src_root.doc_type == "shortcut":
        raise HTTPException(status_code=400, detail="快捷引用暂不支持克隆，请克隆原文档")

    async def _clone_one(src: KbDocument, new_parent_id: uuid.UUID | None, is_root: bool) -> KbDocument:
        st = await _get_state(db, src) if src.doc_type == "doc" else None
        content_json = (st.draft_content_json if st and st.draft_content_json else src.content_json) if src.doc_type == "doc" else None
        new_title = f"{src.title}（副本）" if is_root else src.title
        copy = await create_doc(
            db,
            user,
            sp,
            new_parent_id,
            new_title,
            src.doc_type,
            role=role,
            template_json=content_json,
            source_type="manual",
            source_ref=None,
        )
        copy.icon = src.icon
        copy.tags = list(src.tags or [])
        copy.doc_settings_json = dict(src.doc_settings_json or {})
        if src.doc_type == "folder":
            copy.status = "published"
        if src.doc_type == "doc":
            md_src = kc.json_to_markdown(content_json) if content_json else (src.content_md or "")
            if md_src:
                await asvc.sync_document_asset_refs(db, user, copy, md_src)
        await db.flush()
        return copy

    root_copy = await _clone_one(src_root, src_root.parent_id, True)
    # 若为目录或包含子文档，按祖先顺序克隆所有可读后代
    desc_rows = list(
        (
            await db.execute(
                select(KbDocument)
                .where(
                    KbDocument.space_id == sp.id,
                    KbDocument.materialized_path.like(f"{src_root.materialized_path}{src_root.id}/%"),
                    KbDocument.is_deleted.is_(False),
                )
                .options(undefer(KbDocument.content_json), undefer(KbDocument.content_md))
                .order_by(func.length(KbDocument.materialized_path), KbDocument.sort_order)
            )
        )
        .scalars()
        .all()
    )
    if desc_rows:
        readable = await filter_readable_doc_ids(db, user, [d.id for d in desc_rows])
        id_map: dict[uuid.UUID, uuid.UUID] = {src_root.id: root_copy.id}
        for child in desc_rows:
            if child.id not in readable or child.doc_type == "shortcut":
                continue
            mapped_parent = id_map.get(child.parent_id) if child.parent_id else root_copy.id
            if not mapped_parent:
                continue
            c_copy = await _clone_one(child, mapped_parent, False)
            id_map[child.id] = c_copy.id
    return root_copy


async def create_shortcut(
    db: AsyncSession,
    user: User,
    *,
    space_id: uuid.UUID,
    parent_id: uuid.UUID | None,
    target_doc_id: uuid.UUID,
) -> KbDocument:
    target, _t_sp, _t_role = await get_doc(db, user, target_doc_id)
    dest_sp, dest_role = await get_space(db, user, space_id)
    if not can_edit(dest_role) or dest_sp.is_archived:
        raise HTTPException(status_code=403, detail="无权在目标空间创建快捷引用")
    sc = await create_doc(db, user, dest_sp, parent_id, f"↗ {target.title}", "shortcut", role=dest_role)
    sc.shortcut_target_id = target.id
    sc.status = "published"
    await db.flush()
    return sc


async def toggle_helpful(db: AsyncSession, user: User, doc_id: uuid.UUID) -> dict[str, Any]:
    doc, _sp, _role = await get_doc(db, user, doc_id)
    ust = (
        await db.execute(select(KbDocUserState).where(KbDocUserState.user_id == user.id, KbDocUserState.document_id == doc.id))
    ).scalars().first()
    if not ust:
        ust = KbDocUserState(tenant_id=_tenant(user), user_id=user.id, document_id=doc.id, last_read_version_no=doc.version_no, is_helpful=True)
        db.add(ust)
        doc.helpful_count = (doc.helpful_count or 0) + 1
    else:
        ust.is_helpful = not ust.is_helpful
        doc.helpful_count = max(0, (doc.helpful_count or 0) + (1 if ust.is_helpful else -1))
    await db.flush()
    return {"is_helpful": ust.is_helpful, "helpful_count": doc.helpful_count}


# ---------------------------------------------------- draft / publish / revs ---


async def save_draft(
    db: AsyncSession,
    user: User,
    doc_id: uuid.UUID,
    *,
    title: str | None,
    content_json: dict[str, Any] | None,
    base_epoch: int | None = None,
    finalize: bool = False,
    change_summary: str | None = None,
) -> dict[str, Any]:
    doc, sp, role = await get_doc(db, user, doc_id)
    if not can_edit(role) or sp.is_archived:
        raise HTTPException(status_code=403, detail="您无权编辑该文档")
    if doc.doc_type != "doc":
        raise HTTPException(status_code=400, detail="目录节点没有正文")
    if doc.source_type == "git_repo":
        raise HTTPException(status_code=409, detail="代码仓镜像文档为只读，请复制为可编辑副本")
    st = await _get_state(db, doc)
    if st is None:
        st = KbCollabState(tenant_id=_tenant(user), document_id=doc.id, collab_epoch=1)
        db.add(st)
    if base_epoch is not None and base_epoch < st.collab_epoch:
        raise HTTPException(status_code=409, detail="文档已被重置或回滚，请刷新后重新编辑")
    if title is not None:
        st.draft_title = title.strip()[:300] or doc.title
    if content_json is not None:
        st.draft_content_json = content_json
        st.draft_content_md = kc.json_to_markdown(content_json) if finalize else None  # 高频打字不序列化，退出/发布时生成
    st.last_editor_id = user.id
    doc.has_unpublished_changes = True
    doc.updated_by_id = user.id
    await db.flush()
    published = False
    if finalize and effective_publish_mode(sp, doc) == "auto":
        await publish_document(db, user, doc.id, change_summary=change_summary, auto=True)
        published = True
    return {"saved": True, "published": published, "collab_epoch": st.collab_epoch, "version_no": doc.version_no}


async def _publish_content(
    db: AsyncSession,
    user: User,
    doc: KbDocument,
    sp: KbSpace,
    content_json: dict[str, Any] | None,
    *,
    title: str,
    summary_note: str | None = None,
    auto: bool = False,
) -> KbDocument:
    prev_md = doc.content_md or ""
    plain = kc.extract_plain_text(content_json)
    md = kc.json_to_markdown(content_json)
    doc.title = title
    doc.content_json = content_json or {"type": "doc", "content": []}
    doc.content_md = md
    doc.summary = kc.make_summary(plain)
    doc.word_count = kc.count_words(plain)
    doc.search_tokens = kc.tokenize_for_search(f"{title} {plain}")
    doc.status = "published"
    doc.has_unpublished_changes = False
    doc.published_at = utc_now()
    doc.updated_by_id = user.id
    doc.index_status = "indexed"
    # 版本：auto 模式下同一作者 10 分钟内合并进上一个版本
    last = None
    if doc.version_no > 0:
        last = (
            await db.execute(
                select(KbDocumentRevision)
                .where(KbDocumentRevision.document_id == doc.id, KbDocumentRevision.version_no == doc.version_no)
                .options(undefer(KbDocumentRevision.content_json), undefer(KbDocumentRevision.content_md))
            )
        ).scalars().first()
    if auto and last and last.editor_id == user.id and (utc_now() - last.created_at) < AUTO_MERGE_WINDOW:
        last.title = title
        last.content_json = doc.content_json
        last.content_md = md
        last.word_count = doc.word_count
        last.change_summary = summary_note or last.change_summary
    else:
        doc.version_no = (doc.version_no or 0) + 1
        db.add(
            KbDocumentRevision(
                tenant_id=_tenant(user),
                document_id=doc.id,
                version_no=doc.version_no,
                title=title,
                content_json=doc.content_json,
                content_md=md,
                change_summary=(summary_note or ("自动发布" if auto else None)),
                word_count=doc.word_count,
                editor_id=user.id,
            )
        )
        await db.flush()
        await _trim_revisions(db, doc.id)
    await db.flush()
    await asvc.sync_document_asset_refs(db, user, doc, md)
    await idx.reindex_document_chunks(db, doc, sp)
    await idx.sync_document_links(db, doc)
    # 正文 @提及 发布时差量去重通知（避免草稿阶段半成品轰炸）
    new_mentions = kc.extract_mentions(md) - kc.extract_mentions(prev_md)
    if new_mentions:
        try:
            mentioned_users = list(
                (
                    await db.execute(
                        select(User).where(
                            User.tenant_id == _tenant(user),
                            User.is_active.is_(True),
                            or_(User.username.in_(new_mentions), User.full_name.in_(new_mentions)),
                        )
                    )
                )
                .scalars()
                .all()
            )
            from app.modules.knowledge import governance_service as gsvc

            recips = [mu.id for mu in mentioned_users if mu.id != user.id]
            if recips:
                await gsvc._send_kb_notification(
                    db,
                    tenant_id=_tenant(user),
                    actor_id=user.id,
                    recipients=recips,
                    event_type="kb_doc_mention",
                    title=f"{user.full_name or user.username} 在《{title}》中提到了你",
                    summary=doc.summary or f"文档《{title}》已发布并提及了你",
                    link_id=str(doc.id),
                    action_url=f"/knowledge/docs/{doc.id}",
                )
        except Exception:
            pass
    return doc


async def _trim_revisions(db: AsyncSession, doc_id: uuid.UUID) -> None:
    total = (
        await db.execute(select(func.count(KbDocumentRevision.id)).where(KbDocumentRevision.document_id == doc_id))
    ).scalar() or 0
    if total <= MAX_REVISIONS:
        return
    old = (
        await db.execute(
            select(KbDocumentRevision)
            .where(KbDocumentRevision.document_id == doc_id)
            .order_by(KbDocumentRevision.version_no)
            .limit(total - MAX_REVISIONS)
        )
    ).scalars().all()
    for r in old:
        await db.delete(r)


async def publish_document(db: AsyncSession, user: User, doc_id: uuid.UUID, *, change_summary: str | None = None, auto: bool = False) -> dict[str, Any]:
    doc, sp, role = await get_doc(db, user, doc_id)
    if not can_edit(role) or sp.is_archived:
        raise HTTPException(status_code=403, detail="您无权发布该文档")
    st = await _get_state(db, doc)
    if st is None or (st.draft_content_json is None and st.draft_title is None):
        if doc.status == "published" and not doc.has_unpublished_changes:
            return {"published": False, "version_no": doc.version_no, "message": "没有需要发布的修改"}
    title = (st.draft_title if st and st.draft_title else doc.title) or doc.title
    cj = st.draft_content_json if st and st.draft_content_json is not None else doc.content_json
    await _publish_content(db, user, doc, sp, cj, title=title, summary_note=change_summary, auto=auto)
    if st:
        st.draft_title = None
        st.draft_content_json = None
        st.draft_content_md = None
    return {"published": True, "version_no": doc.version_no, "status": doc.status}


async def discard_draft(db: AsyncSession, user: User, doc_id: uuid.UUID) -> dict[str, Any]:
    doc, sp, role = await get_doc(db, user, doc_id)
    if not can_edit(role):
        raise HTTPException(status_code=403, detail="无编辑权限")
    st = await _get_state(db, doc)
    if st:
        st.draft_title = None
        st.draft_content_json = None
        st.draft_content_md = None
        st.yjs_state = None
        st.collab_epoch = (st.collab_epoch or 1) + 1
    doc.has_unpublished_changes = False
    await db.flush()
    if st:
        await collab_hub.broadcast_epoch_reset(doc.id, st.collab_epoch)
    return {"collab_epoch": st.collab_epoch if st else 1, "version_no": doc.version_no}


async def list_revisions(db: AsyncSession, user: User, doc_id: uuid.UUID) -> list[dict[str, Any]]:
    doc, _sp, _role = await get_doc(db, user, doc_id)
    rows = (
        await db.execute(
            select(
                KbDocumentRevision.id,
                KbDocumentRevision.version_no,
                KbDocumentRevision.title,
                KbDocumentRevision.change_summary,
                KbDocumentRevision.word_count,
                KbDocumentRevision.editor_id,
                KbDocumentRevision.created_at,
            )
            .where(KbDocumentRevision.document_id == doc.id)
            .order_by(KbDocumentRevision.version_no.desc())
        )
    ).all()
    unames = await _user_names(db, [r.editor_id for r in rows])
    return [
        {
            "id": str(r.id),
            "version_no": r.version_no,
            "title": r.title,
            "change_summary": r.change_summary,
            "word_count": r.word_count,
            "editor_id": str(r.editor_id) if r.editor_id else None,
            "editor_name": unames.get(r.editor_id) if r.editor_id else None,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


async def _get_revision(db: AsyncSession, doc: KbDocument, version_no: int) -> KbDocumentRevision:
    rev = (
        await db.execute(
            select(KbDocumentRevision)
            .where(KbDocumentRevision.document_id == doc.id, KbDocumentRevision.version_no == version_no)
            .options(undefer(KbDocumentRevision.content_json), undefer(KbDocumentRevision.content_md))
        )
    ).scalars().first()
    if not rev:
        raise HTTPException(status_code=404, detail="历史版本不存在")
    return rev


async def diff_revisions(db: AsyncSession, user: User, doc_id: uuid.UUID, from_v: int, to_v: int | None) -> dict[str, Any]:
    """to_v=None 表示与当前协同草稿对比"""
    doc, _sp, role = await get_doc(db, user, doc_id)
    a = await _get_revision(db, doc, from_v)
    if to_v is None:
        if not can_edit(role):
            raise HTTPException(status_code=403, detail="仅编辑者可对比草稿")
        st = await _get_state(db, doc)
        new_md = kc.json_to_markdown(st.draft_content_json) if st and st.draft_content_json else (doc.content_md or "")
        label = "当前草稿"
    else:
        b = await _get_revision(db, doc, to_v)
        new_md = b.content_md or ""
        label = f"v{to_v}"
    d = kc.line_diff(a.content_md or "", new_md)
    d.update({"from": f"v{from_v}", "to": label})
    return d


async def revert_to_revision(db: AsyncSession, user: User, doc_id: uuid.UUID, version_no: int) -> dict[str, Any]:
    doc, sp, role = await get_doc(db, user, doc_id)
    if not can_edit(role) or sp.is_archived:
        raise HTTPException(status_code=403, detail="您无权回滚该文档")
    rev = await _get_revision(db, doc, version_no)
    await _publish_content(db, user, doc, sp, rev.content_json, title=rev.title, summary_note=f"恢复自 v{version_no}")
    st = await _get_state(db, doc)
    if st is None:
        st = KbCollabState(tenant_id=_tenant(user), document_id=doc.id, collab_epoch=2)
        db.add(st)
    else:
        st.draft_title = None
        st.draft_content_json = None
        st.draft_content_md = None
        st.yjs_state = None
        st.collab_epoch = (st.collab_epoch or 1) + 1
    await db.flush()
    await collab_hub.broadcast_epoch_reset(doc.id, st.collab_epoch)
    return {"version_no": doc.version_no, "collab_epoch": st.collab_epoch}


# ------------------------------------------------------------ trash / fav ---


async def soft_delete_doc(db: AsyncSession, user: User, doc_id: uuid.UUID) -> int:
    doc, sp, role = await get_doc(db, user, doc_id)
    descendants = (
        await db.execute(
            select(KbDocument).where(
                KbDocument.space_id == sp.id,
                KbDocument.materialized_path.like(f"{doc.materialized_path}{doc.id}/%"),
                KbDocument.is_deleted.is_(False),
            )
        )
    ).scalars().all()
    if not can_admin(role):
        if not can_edit(role) or doc.author_id != user.id or descendants:
            raise HTTPException(status_code=403, detail="仅可删除本人创建且无子文档的文档（其余请联系空间管理员）")
    for d in (doc, *descendants):
        d.soft_delete()
    await db.flush()
    return 1 + len(descendants)


async def list_trash(db: AsyncSession, user: User, space_id: uuid.UUID) -> list[dict[str, Any]]:
    sp, role = await get_space(db, user, space_id)
    if not can_edit(role):
        raise HTTPException(status_code=403, detail="无权查看回收站")
    rows = (
        await db.execute(
            select(KbDocument.id, KbDocument.title, KbDocument.doc_type, KbDocument.deleted_at, KbDocument.author_id)
            .where(KbDocument.space_id == sp.id, KbDocument.is_deleted.is_(True))
            .order_by(KbDocument.deleted_at.desc())
            .limit(200)
        )
    ).all()
    return [
        {
            "id": str(r.id),
            "title": r.title,
            "doc_type": r.doc_type,
            "deleted_at": r.deleted_at.isoformat() if r.deleted_at else None,
            "author_id": str(r.author_id) if r.author_id else None,
            "days_left": max(0, TRASH_RETENTION_DAYS - (utc_now() - r.deleted_at).days) if r.deleted_at else TRASH_RETENTION_DAYS,
        }
        for r in rows
    ]


async def restore_doc(db: AsyncSession, user: User, doc_id: uuid.UUID) -> KbDocument:
    doc, sp, role = await get_doc(db, user, doc_id, include_deleted=True)
    if not doc.is_deleted:
        return doc
    if not (can_admin(role) or (can_edit(role) and doc.author_id == user.id)):
        raise HTTPException(status_code=403, detail="无恢复权限")
    # 整树恢复：同一删除时刻的后代一并恢复
    subtree = (
        await db.execute(
            select(KbDocument).where(
                KbDocument.space_id == sp.id,
                KbDocument.is_deleted.is_(True),
                or_(KbDocument.id == doc.id, KbDocument.materialized_path.like(f"{doc.materialized_path}{doc.id}/%")),
            )
        )
    ).scalars().all()
    for d in subtree:
        d.is_deleted = False
        d.deleted_at = None
    # 原父目录已删 → 安全挂回根
    if doc.parent_id:
        parent_alive = (
            await db.execute(select(KbDocument.id).where(KbDocument.id == doc.parent_id, KbDocument.is_deleted.is_(False)))
        ).first()
        if not parent_alive:
            old_prefix = f"{doc.materialized_path}{doc.id}/"
            doc.parent_id = None
            doc.materialized_path = "/"
            for d in subtree:
                if d.id != doc.id:
                    d.materialized_path = f"/{doc.id}/" + d.materialized_path[len(old_prefix):]
    await db.flush()
    return doc


async def purge_expired_trash(db: AsyncSession) -> int:
    """物理清理超期（默认 30 天）回收站文档，并同步回收孤儿附件引用计数与磁盘文件"""
    cutoff = utc_now() - timedelta(days=TRASH_RETENTION_DAYS)
    rows = (
        await db.execute(select(KbDocument).where(KbDocument.is_deleted.is_(True), KbDocument.deleted_at < cutoff))
    ).scalars().all()
    affected_spaces = {d.space_id for d in rows}
    for d in rows:
        await db.delete(d)
    await db.flush()
    for sid in affected_spaces:
        try:
            await asvc.refresh_orphan_flags(db, sid)
            await asvc.purge_orphan_assets_for_space(db, sid)
        except Exception:
            pass
    return len(rows)


async def toggle_favorite(db: AsyncSession, user: User, doc_id: uuid.UUID) -> bool:
    doc, _sp, _role = await get_doc(db, user, doc_id)
    fav = (
        await db.execute(select(KbDocFavorite).where(KbDocFavorite.user_id == user.id, KbDocFavorite.document_id == doc.id))
    ).scalars().first()
    if fav:
        await db.delete(fav)
        await db.flush()
        return False
    db.add(KbDocFavorite(tenant_id=_tenant(user), user_id=user.id, document_id=doc.id))
    await db.flush()
    return True


async def home_overview(db: AsyncSession, user: User) -> dict[str, Any]:
    """知识库首页：最近访问、收藏、我的草稿（待处理）"""
    spaces = await list_spaces(db, user)
    space_ids = [uuid.UUID(s["id"]) for s in spaces]
    space_name = {s["id"]: s["name"] for s in spaces}

    def brief(r: Any) -> dict[str, Any]:
        return {
            "id": str(r.id),
            "title": r.title,
            "icon": r.icon,
            "space_id": str(r.space_id),
            "space_name": space_name.get(str(r.space_id), ""),
            "status": r.status,
            "updated_at": r.updated_at.isoformat() if r.updated_at else None,
        }

    base_cols = (KbDocument.id, KbDocument.title, KbDocument.icon, KbDocument.space_id, KbDocument.status, KbDocument.updated_at)
    recent = (
        await db.execute(
            select(*base_cols)
            .join(KbDocUserState, KbDocUserState.document_id == KbDocument.id)
            .where(KbDocUserState.user_id == user.id, KbDocument.is_deleted.is_(False), KbDocument.space_id.in_(space_ids))
            .order_by(KbDocUserState.last_read_at.desc())
            .limit(10)
        )
    ).all() if space_ids else []
    favs = (
        await db.execute(
            select(*base_cols)
            .join(KbDocFavorite, KbDocFavorite.document_id == KbDocument.id)
            .where(KbDocFavorite.user_id == user.id, KbDocument.is_deleted.is_(False), KbDocument.space_id.in_(space_ids))
            .order_by(KbDocFavorite.created_at.desc())
            .limit(20)
        )
    ).all() if space_ids else []
    drafts = (
        await db.execute(
            select(*base_cols)
            .where(
                KbDocument.space_id.in_(space_ids),
                KbDocument.is_deleted.is_(False),
                KbDocument.doc_type == "doc",
                KbDocument.updated_by_id == user.id,
                or_(KbDocument.status == "draft", KbDocument.has_unpublished_changes.is_(True)),
            )
            .order_by(KbDocument.updated_at.desc())
            .limit(20)
        )
    ).all() if space_ids else []
    from app.modules.knowledge import governance_service as gsvc

    pending_reqs = await gsvc.list_pending_access_requests(db, user)
    # 待我复核（保鲜到期且由我维护/创建的已发布文档）
    now = utc_now()
    review_due: list[dict[str, Any]] = []
    if space_ids:
        cand_review = (
            await db.execute(
                select(
                    KbDocument.id,
                    KbDocument.title,
                    KbDocument.icon,
                    KbDocument.space_id,
                    KbDocument.review_cycle_days,
                    KbDocument.last_reviewed_at,
                    KbDocument.published_at,
                    KbDocument.updated_at,
                ).where(
                    KbDocument.space_id.in_(space_ids),
                    KbDocument.is_deleted.is_(False),
                    KbDocument.status == "published",
                    KbDocument.review_cycle_days.is_not(None),
                    or_(KbDocument.maintainer_id == user.id, KbDocument.author_id == user.id),
                )
            )
        ).all()
        for r in cand_review:
            base_dt = r.last_reviewed_at or r.published_at or r.updated_at
            if base_dt and (now - base_dt).days >= int(r.review_cycle_days or 90):
                review_due.append(
                    {
                        "id": str(r.id),
                        "title": r.title,
                        "icon": r.icon,
                        "space_id": str(r.space_id),
                        "space_name": space_name.get(str(r.space_id), ""),
                        "days_since": (now - base_dt).days,
                        "review_cycle_days": r.review_cycle_days,
                    }
                )
    # @我的未解决批注/评论
    mentioned_comments: list[dict[str, Any]] = []
    if space_ids:
        c_rows = (
            await db.execute(
                select(KbDocComment, KbDocument.title, KbDocument.space_id)
                .join(KbDocument, KbDocument.id == KbDocComment.document_id)
                .where(
                    KbDocComment.tenant_id == _tenant(user),
                    KbDocComment.is_resolved.is_(False),
                    KbDocument.is_deleted.is_(False),
                    KbDocument.space_id.in_(space_ids),
                )
                .order_by(KbDocComment.created_at.desc())
                .limit(100)
            )
        ).all()
        uid_str = str(user.id)
        for cm, dtitle, sid in c_rows:
            mentions = cm.mentions_json or []
            if uid_str in [str(x) for x in mentions]:
                mentioned_comments.append(
                    {
                        "id": str(cm.id),
                        "document_id": str(cm.document_id),
                        "document_title": dtitle,
                        "space_id": str(sid),
                        "space_name": space_name.get(str(sid), ""),
                        "content": (cm.content or "")[:120],
                        "quote_text": (cm.quote_text or "")[:80],
                        "created_at": cm.created_at.isoformat() if cm.created_at else None,
                    }
                )
                if len(mentioned_comments) >= 20:
                    break
    return {
        "spaces": spaces,
        "recent": [brief(r) for r in recent],
        "favorites": [brief(r) for r in favs],
        "my_drafts": [brief(r) for r in drafts],
        "pending_requests": pending_reqs,
        "review_due_docs": review_due[:20],
        "mentioned_comments": mentioned_comments,
        "todo_count": len(drafts) + len(pending_reqs) + len(review_due) + len(mentioned_comments),
    }


# ------------------------------------------------------------------- search ---


async def search_docs(
    db: AsyncSession,
    user: User,
    q: str,
    *,
    space_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """仅检索已发布文档（草稿绝不入库检索）；标题前缀优先；短词走 ILIKE 兜底"""
    q = (q or "").strip()
    if not q:
        return []
    stmt_spaces = select(KbSpace).where(KbSpace.tenant_id == _tenant(user), KbSpace.is_deleted.is_(False))
    if space_id:
        stmt_spaces = stmt_spaces.where(KbSpace.id == space_id)
    if project_id:
        stmt_spaces = stmt_spaces.where(KbSpace.project_id == project_id)
    spaces = list((await db.execute(stmt_spaces)).scalars().all())
    allowed: dict[uuid.UUID, KbSpace] = {}
    for sp in spaces:
        if await resolve_space_role(db, user, sp):
            allowed[sp.id] = sp
    if not allowed:
        return []
    terms = kc.query_terms(q)
    like_q = f"%{q.lower()}%"
    conds = [func.lower(KbDocument.title).like(like_q)]
    for t in terms[:8]:
        conds.append(KbDocument.search_tokens.like(f"%{t}%"))
    stmt = (
        select(
            KbDocument.id,
            KbDocument.title,
            KbDocument.icon,
            KbDocument.space_id,
            KbDocument.summary,
            KbDocument.updated_at,
            KbDocument.is_pinned,
            KbDocument.source_ref,
        )
        .where(
            KbDocument.space_id.in_(allowed.keys()),
            KbDocument.tenant_id == _tenant(user),
            KbDocument.is_deleted.is_(False),
            KbDocument.doc_type == "doc",
            KbDocument.status == "published",
            or_(*conds),
        )
        .limit(limit * 3)
    )
    rows = (await db.execute(stmt)).all()
    readable_ids = await filter_readable_doc_ids(db, user, [r.id for r in rows])
    rows = [r for r in rows if r.id in readable_ids]
    ql = q.lower()
    scored = []
    for r in rows:
        title = (r.title or "").lower()
        score = 0.0
        if title.startswith(ql):
            score += 100
        elif ql in title:
            score += 60
        if r.is_pinned:
            score += 10
        scored.append((score, r))
    scored.sort(key=lambda x: (-x[0], -(x[1].updated_at.timestamp() if x[1].updated_at else 0)))
    out = [
        {
            "id": str(r.id),
            "title": r.title,
            "icon": r.icon,
            "space_id": str(r.space_id),
            "space_name": allowed[r.space_id].name,
            "snippet": r.summary or "",
            "source_ref": r.source_ref,
            "score": s,
            "updated_at": r.updated_at.isoformat() if r.updated_at else None,
        }
        for s, r in scored[:limit]
    ]
    db.add(KbSearchLog(tenant_id=_tenant(user), user_id=user.id, query_text=q[:200], hit_count=len(out)))
    await db.flush()
    return out


