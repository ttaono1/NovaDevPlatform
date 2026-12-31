"""受控图片附件流（HMAC 时间桶签名）+ 统一附件管理 + 评论与 W3C 防漂移划词批注 API"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.core.database import get_async_session
from app.models.user import User
from app.modules.knowledge import assets_service as asvc
from app.modules.knowledge import governance_service as gsvc
from app.modules.knowledge import service as svc
from app.modules.knowledge.models import KbAsset, KbDocumentAsset
from app.modules.knowledge.permissions import can_admin, can_edit

router = APIRouter()


class CommentCreate(BaseModel):
    content: str = Field(..., min_length=1, max_length=4000)
    parent_id: uuid.UUID | None = None
    quote_text: str | None = None
    prefix_text: str | None = None
    suffix_text: str | None = None
    mentions: list[str] = Field(default_factory=list)


class CommentResolve(BaseModel):
    is_resolved: bool = True


class CommentUpdate(BaseModel):
    content: str = Field(..., min_length=1, max_length=4000)


# ------------------------------------------------------ 受控图片与附件 ---


@router.post("/spaces/{space_id}/assets")
async def upload_asset(
    space_id: uuid.UUID,
    file: UploadFile = File(...),
    document_id: uuid.UUID | None = Form(None),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    sp, role = await svc.get_space(db, user, space_id)
    if not can_edit(role) or sp.is_archived:
        raise HTTPException(status_code=403, detail="无权向该空间上传图片或附件")
    data = await file.read()
    asset = await asvc.save_asset_bytes(
        db, user, space=sp, document_id=document_id, file_name=file.filename or "image.png", data=data, mime_type=file.content_type
    )
    await db.commit()
    return asvc.asset_dict(asset)


@router.get("/assets/{asset_id}")
async def serve_signed_asset(
    asset_id: uuid.UUID,
    exp: int = Query(...),
    sig: str = Query(...),
    w: int | None = Query(None, ge=64, le=2560),
    db: AsyncSession = Depends(get_async_session),
):
    """HMAC 短期时间桶签名受控附件流（兼容原生 <img> 零 JWT 401，支持 ?w=1280 轻量缩略图，SVG 强加 CSP sandbox）"""
    asset = (await db.execute(select(KbAsset).where(KbAsset.id == asset_id))).scalars().first()
    if not asset:
        raise HTTPException(status_code=404, detail="附件不存在")
    if not asvc.verify_asset_signature(asset.id, asset.tenant_id, exp, sig):
        raise HTTPException(status_code=403, detail="附件访问签名无效或已过期")
    fpath = asvc.resolve_asset_file_path(asset)
    headers = {
        "Cache-Control": "private, max-age=3600",
        "X-Content-Type-Options": "nosniff",
    }
    if "svg" in (asset.mime_type or "").lower() or asset.file_name.lower().endswith(".svg"):
        headers["Content-Security-Policy"] = "sandbox; default-src 'none'; style-src 'unsafe-inline'"
    elif w is not None:
        thumb = asvc.build_thumbnail_bytes(fpath, asset.mime_type, w)
        if thumb is not None:
            raw_bytes, out_mt = thumb
            return Response(content=raw_bytes, media_type=out_mt, headers=headers)
    return FileResponse(
        path=str(fpath),
        media_type=asset.mime_type,
        filename=asset.file_name,
        headers=headers,
    )


@router.post("/docs/{doc_id}/refresh-asset-urls")
async def refresh_doc_asset_urls(
    doc_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """挂机过夜图片签名过期静默续签端点"""
    doc, _sp, _role = await svc.get_doc(db, user, doc_id)
    rows = (
        await db.execute(
            select(KbAsset)
            .join(KbDocumentAsset, KbDocumentAsset.asset_id == KbAsset.id)
            .where(KbDocumentAsset.document_id == doc.id)
        )
    ).scalars().all()
    return {"urls": {str(a.id): asvc.sign_asset_url(a.id, a.tenant_id) for a in rows}}


@router.get("/spaces/{space_id}/assets")
async def list_space_assets(
    space_id: uuid.UUID,
    document_id: uuid.UUID | None = None,
    orphan_only: bool = False,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    sp, _role = await svc.get_space(db, user, space_id)
    await asvc.refresh_orphan_flags(db, sp.id)
    stmt = select(KbAsset).where(KbAsset.space_id == sp.id, KbAsset.tenant_id == user.tenant_id)
    if document_id:
        stmt = stmt.join(KbDocumentAsset, KbDocumentAsset.asset_id == KbAsset.id).where(
            KbDocumentAsset.document_id == document_id
        )
    if orphan_only:
        stmt = stmt.where(KbAsset.is_orphan.is_(True))
    rows = (await db.execute(stmt.order_by(KbAsset.created_at.desc()).limit(300))).scalars().all()
    await db.commit()
    return [asvc.asset_dict(a) for a in rows]


@router.put("/assets/{asset_id}/replace")
async def replace_asset(
    asset_id: uuid.UUID,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """一键替换图片/附件（保持 asset_id 与文档内排版尺寸不变）"""
    asset = (
        await db.execute(select(KbAsset).where(KbAsset.id == asset_id, KbAsset.tenant_id == user.tenant_id))
    ).scalars().first()
    if not asset:
        raise HTTPException(status_code=404, detail="附件不存在")
    sp, role = await svc.get_space(db, user, asset.space_id)
    if not can_edit(role) or sp.is_archived:
        raise HTTPException(status_code=403, detail="无权替换该空间附件")
    updated = await asvc.replace_asset_bytes(
        db, user, asset, file_name=file.filename or asset.file_name, data=await file.read(), mime_type=file.content_type
    )
    await db.commit()
    return asvc.asset_dict(updated)


@router.post("/spaces/{space_id}/assets/clean-orphans")
async def clean_orphan_assets(
    space_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    sp, role = await svc.get_space(db, user, space_id)
    if not can_admin(role):
        raise HTTPException(status_code=403, detail="仅空间管理员可清理孤儿附件")
    cnt, freed = await asvc.purge_orphan_assets_for_space(db, sp.id)
    await db.commit()
    return {"cleaned": cnt, "freed_bytes": freed}


# ------------------------------------------------ 评论与划词批注 ---


@router.get("/docs/{doc_id}/comments")
async def list_comments(
    doc_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    return await gsvc.list_comments(db, user, doc_id)


@router.post("/docs/{doc_id}/comments")
async def add_comment(
    doc_id: uuid.UUID,
    body: CommentCreate,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    res = await gsvc.create_comment(
        db,
        user,
        doc_id,
        content=body.content,
        parent_id=body.parent_id,
        quote_text=body.quote_text,
        prefix_text=body.prefix_text,
        suffix_text=body.suffix_text,
        mentions=body.mentions,
    )
    await db.commit()
    return res


@router.patch("/comments/{comment_id}/resolve")
async def toggle_resolve_comment(
    comment_id: uuid.UUID,
    body: CommentResolve,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    res = await gsvc.resolve_comment(db, user, comment_id, body.is_resolved)
    await db.commit()
    return res


@router.patch("/comments/{comment_id}")
async def edit_comment(
    comment_id: uuid.UUID,
    body: CommentUpdate,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    res = await gsvc.update_comment(db, user, comment_id, body.content)
    await db.commit()
    return res


@router.delete("/comments/{comment_id}")
async def remove_comment(
    comment_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    await gsvc.delete_comment(db, user, comment_id)
    await db.commit()
    return {"ok": True}
