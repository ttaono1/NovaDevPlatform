"""知识库 REST API（空间 / 文档树 / 草稿与发布 / 版本 / 回收站 / 搜索 / 导出）"""

from __future__ import annotations

import uuid
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.core.database import get_async_session
from app.models.user import User
from app.modules.knowledge import content as kc
from app.modules.knowledge import service as svc
from app.modules.knowledge.permissions import can_admin, can_edit
from app.modules.knowledge.schemas import (
    DocCreate,
    DocMetaUpdate,
    DraftSave,
    MemberSet,
    MoveReq,
    PublishReq,
    RevertReq,
    SpaceCreate,
    SpaceUpdate,
)

router = APIRouter()

QUICK_TEMPLATES: dict[str, list[str]] = {
    "prd": ["背景与目标", "用户与场景", "需求详述", "验收标准（DoD）", "风险与依赖"],
    "design": ["背景", "目标与非目标", "总体方案", "关键设计", "风险与回滚", "测试策略"],
    "postmortem": ["现象", "影响范围", "根因分析", "修复方案", "预防与改进"],
    "troubleshoot": ["问题现象", "环境信息", "排查步骤", "解决方案", "相关链接"],
    "meeting": ["会议信息", "议题与结论", "行动项（Todo）"],
}


def _template_json(key: str | None) -> dict[str, Any] | None:
    heads = QUICK_TEMPLATES.get(key or "")
    if not heads:
        return None
    content: list[dict[str, Any]] = []
    for h in heads:
        content.append({"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": h}]})
        content.append({"type": "paragraph"})
    return {"type": "doc", "content": content}


# ------------------------------------------------------------------ home ---


@router.get("/home")
async def knowledge_home(db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    data = await svc.home_overview(db, user)
    await db.commit()
    return data


@router.get("/templates")
async def list_templates(user: User = Depends(get_current_active_user)):
    labels = {
        "prd": "📋 PRD 需求",
        "design": "🏗️ 技术方案",
        "postmortem": "🐛 缺陷复盘",
        "troubleshoot": "🔌 接口排障",
        "meeting": "📝 会议纪要",
    }
    return [{"key": k, "label": labels.get(k, k)} for k in QUICK_TEMPLATES]


# ---------------------------------------------------------------- spaces ---


@router.get("/spaces")
async def list_spaces(db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    data = await svc.list_spaces(db, user)
    await db.commit()
    return data


@router.post("/spaces")
async def create_space(body: SpaceCreate, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    if body.space_type != "project" and not body.name.strip():
        raise HTTPException(status_code=400, detail="空间名称不能为空")
    if body.space_type in ("global", "department") and not user.is_superuser:
        if "kb:space:create" not in user.all_permissions:
            raise HTTPException(status_code=403, detail="RBAC_ERROR: Permission 'kb:space:create' missing")
    sp = await svc.create_space(db, user, body.model_dump(mode="json", exclude_none=True) | {"name": body.name})
    await db.commit()
    return svc.space_dict(sp, "space_admin")


@router.get("/project-space/{project_id}")
async def get_project_space(project_id: uuid.UUID, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    """项目知识空间零配置懒初始化（首次进入项目知识库 Tab 自动创建）"""
    sp = await svc.ensure_project_space(db, user, project_id)
    await db.commit()
    sp2, role = await svc.get_space(db, user, sp.id)
    return svc.space_dict(sp2, role)


@router.put("/spaces/{space_id}")
async def update_space(space_id: uuid.UUID, body: SpaceUpdate, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    sp = await svc.update_space(db, user, space_id, body.model_dump(exclude_unset=True))
    await db.commit()
    return svc.space_dict(sp, "space_admin")


@router.get("/spaces/{space_id}/tree")
async def space_tree(space_id: uuid.UUID, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    return await svc.build_tree(db, user, space_id)


@router.get("/spaces/{space_id}/members")
async def space_members(space_id: uuid.UUID, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    return await svc.list_members(db, user, space_id)


@router.post("/spaces/{space_id}/members")
async def set_space_member(space_id: uuid.UUID, body: MemberSet, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    m = await svc.set_member(db, user, space_id, body.model_dump(mode="json"))
    await db.commit()
    return {"id": str(m.id)}


@router.delete("/spaces/{space_id}/members/{member_id}")
async def remove_space_member(space_id: uuid.UUID, member_id: uuid.UUID, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    await svc.remove_member(db, user, space_id, member_id)
    await db.commit()
    return {"ok": True}


@router.get("/spaces/{space_id}/trash")
async def space_trash(space_id: uuid.UUID, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    return await svc.list_trash(db, user, space_id)


# ------------------------------------------------------------------ docs ---


@router.get("/search")
async def search(
    q: str = Query(..., min_length=1),
    space_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    limit: int = Query(20, ge=1, le=50),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    hits = await svc.search_docs(db, user, q, space_id=space_id, project_id=project_id, limit=limit)
    await db.commit()
    return hits


@router.post("/docs")
async def create_doc(body: DocCreate, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    sp, role = await svc.get_space(db, user, body.space_id)
    doc = await svc.create_doc(
        db,
        user,
        sp,
        body.parent_id,
        body.title,
        body.doc_type,
        role=role,
        template_json=body.content_json or _template_json(body.template),
        source_type=body.source_type or "manual",
        source_ref=body.source_ref,
    )
    await db.commit()
    return {"id": str(doc.id), "title": doc.title, "doc_type": doc.doc_type, "space_id": str(doc.space_id), "parent_id": str(doc.parent_id) if doc.parent_id else None}


@router.get("/docs/{doc_id}")
async def get_doc(doc_id: uuid.UUID, touch: bool = False, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    data = await svc.read_document(db, user, doc_id)
    if touch and data["doc_type"] == "doc":
        doc, _sp, _r = await svc.get_doc(db, user, doc_id)
        await svc.touch_read(db, user, doc)
        await db.commit()
    return data


@router.patch("/docs/{doc_id}")
async def update_doc_meta(doc_id: uuid.UUID, body: DocMetaUpdate, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    doc = await svc.rename_or_update_meta(db, user, doc_id, body.model_dump(exclude_unset=True, mode="json"))
    await db.commit()
    return {"id": str(doc.id), "title": doc.title}


@router.put("/docs/{doc_id}/draft")
async def save_draft(doc_id: uuid.UUID, body: DraftSave, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    data = await svc.save_draft(
        db,
        user,
        doc_id,
        title=body.title,
        content_json=body.content_json,
        base_epoch=body.base_epoch,
        finalize=body.finalize,
        change_summary=body.change_summary,
    )
    await db.commit()
    return data


@router.post("/docs/{doc_id}/publish")
async def publish(doc_id: uuid.UUID, body: PublishReq | None = None, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    data = await svc.publish_document(db, user, doc_id, change_summary=body.change_summary if body else None)
    await db.commit()
    return data


@router.post("/docs/{doc_id}/discard-draft")
async def discard_draft(doc_id: uuid.UUID, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    data = await svc.discard_draft(db, user, doc_id)
    await db.commit()
    return data


@router.get("/docs/{doc_id}/revisions")
async def revisions(doc_id: uuid.UUID, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    return await svc.list_revisions(db, user, doc_id)


@router.get("/docs/{doc_id}/diff")
async def diff(
    doc_id: uuid.UUID,
    from_version: int = Query(..., alias="from"),
    to_version: int | None = Query(None, alias="to"),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    return await svc.diff_revisions(db, user, doc_id, from_version, to_version)


@router.post("/docs/{doc_id}/revert")
async def revert(doc_id: uuid.UUID, body: RevertReq, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    data = await svc.revert_to_revision(db, user, doc_id, body.version_no)
    await db.commit()
    return data


@router.post("/docs/{doc_id}/move")
async def move(doc_id: uuid.UUID, body: MoveReq, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    doc = await svc.move_doc(db, user, doc_id, body.parent_id, body.before_id, target_space_id=body.target_space_id)
    await db.commit()
    return {
        "id": str(doc.id),
        "space_id": str(doc.space_id),
        "parent_id": str(doc.parent_id) if doc.parent_id else None,
        "sort_order": doc.sort_order,
    }


@router.post("/docs/{doc_id}/duplicate")
async def duplicate(doc_id: uuid.UUID, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    doc, sp, role = await svc.get_doc(db, user, doc_id)
    if doc.doc_type != "doc":
        raise HTTPException(status_code=400, detail="仅文档支持克隆")
    st = await svc._get_state(db, doc)
    src = st.draft_content_json if st and st.draft_content_json else doc.content_json
    copy = await svc.create_doc(db, user, sp, doc.parent_id, f"{doc.title}（副本）", "doc", role=role, template_json=src or None)
    await db.commit()
    return {"id": str(copy.id), "title": copy.title}


@router.delete("/docs/{doc_id}")
async def delete_doc(doc_id: uuid.UUID, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    n = await svc.soft_delete_doc(db, user, doc_id)
    await db.commit()
    return {"deleted": n}


@router.post("/docs/{doc_id}/restore")
async def restore(doc_id: uuid.UUID, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    doc = await svc.restore_doc(db, user, doc_id)
    await db.commit()
    return {"id": str(doc.id), "parent_id": str(doc.parent_id) if doc.parent_id else None}


@router.post("/docs/{doc_id}/favorite")
async def favorite(doc_id: uuid.UUID, db: AsyncSession = Depends(get_async_session), user: User = Depends(get_current_active_user)):
    on = await svc.toggle_favorite(db, user, doc_id)
    await db.commit()
    return {"is_favorite": on}


@router.get("/docs/{doc_id}/export")
async def export_doc(
    doc_id: uuid.UUID,
    fmt: str = Query("md", pattern="^(md|html|xmind)$"),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    from app.modules.knowledge import importer_exporter as ie

    doc, sp, role = await svc.get_doc(db, user, doc_id)
    if not sp.allow_export and not can_admin(role):
        raise HTTPException(status_code=403, detail="该空间已禁止导出")
    if fmt == "html":
        wm = f"{user.full_name or user.username} ({user.username})" if sp.watermark_enabled else None
        html_out = ie.export_html_standalone(doc.title, doc.content_md, watermark_text=wm)
        fname = quote(f"{doc.title}.html")
        return Response(
            content=html_out,
            media_type="text/html; charset=utf-8",
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{fname}"},
        )
    if fmt == "xmind":
        raw = ie.build_xmind_bytes(doc.title, doc.content_json, doc.content_md)
        fname = quote(f"{doc.title}.xmind")
        return Response(
            content=raw,
            media_type="application/octet-stream",
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{fname}"},
        )
    md = f"# {doc.title}\n\n" + (doc.content_md or "")
    fname = quote(f"{doc.title}.md")
    return Response(
        content=md,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{fname}"},
    )


def register_knowledge_routes(api_router: APIRouter) -> None:
    from app.modules.knowledge.api import assets_comments, collab_ws, import_export, search_qa

    root = APIRouter()
    root.include_router(router)
    root.include_router(collab_ws.router)
    root.include_router(assets_comments.router)
    root.include_router(import_export.router)
    root.include_router(search_qa.router)
    api_router.include_router(root, prefix="/knowledge", tags=["Knowledge"])
    api_router.include_router(search_qa.public_router, prefix="/public/share/kb", tags=["Public Shared Knowledge"])
