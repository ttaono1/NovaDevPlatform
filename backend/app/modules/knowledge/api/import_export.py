"""多格式导入导出（.md/.docx/.pdf/.html/.xmind/.opml/.zip）与代码仓镜像同步 API"""

from __future__ import annotations

import uuid
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.core.database import get_async_session
from app.models.user import User
from app.modules.knowledge import ai_copilot as copilot
from app.modules.knowledge import assets_service as asvc
from app.modules.knowledge import importer_exporter as ie
from app.modules.knowledge import service as svc
from app.modules.knowledge.models import KbAsset
from app.modules.knowledge.permissions import can_admin, can_edit, has_export_permission

router = APIRouter()


class DocxExportReq(BaseModel):
    diagram_pngs: list[str] = Field(default_factory=list)


@router.post("/spaces/{space_id}/import")
async def import_file(
    space_id: uuid.UUID,
    file: UploadFile = File(...),
    parent_id: uuid.UUID | None = Form(None),
    xmind_mode: str = Form("doc"),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    sp, role = await svc.get_space(db, user, space_id)
    if not can_edit(role) or sp.is_archived:
        raise HTTPException(status_code=403, detail="无权向该空间导入文档")
    data = await file.read()
    report = await ie.import_file_into_space(
        db, user, sp, parent_id=parent_id, file_name=file.filename or "import.md", data=data, xmind_mode=xmind_mode
    )
    await db.commit()
    return report


@router.post("/docs/{doc_id}/export-docx")
async def export_doc_docx(
    doc_id: uuid.UUID,
    body: DocxExportReq | None = None,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """Word (.docx) 导出（支持前端直传 Mermaid/脑图 2x PNG 预渲染快路径 + 站内受控图片内嵌）"""
    doc, sp, role = await svc.get_doc(db, user, doc_id)
    if not has_export_permission(user) and not can_admin(role):
        raise HTTPException(status_code=403, detail="RBAC_ERROR: Permission 'kb:doc:export' missing")
    if not sp.allow_export and not can_admin(role):
        raise HTTPException(status_code=403, detail="该空间已禁止导出")
    ref_ids = asvc.extract_referenced_asset_ids(doc.content_md)
    asset_bytes: dict[str, bytes] = {}
    if ref_ids:
        rows = list(
            (await db.execute(select(KbAsset).where(KbAsset.id.in_(ref_ids), KbAsset.tenant_id == user.tenant_id)))
            .scalars()
            .all()
        )
        for a in rows:
            if (a.mime_type or "").startswith("image/") and "svg" not in (a.mime_type or "").lower():
                try:
                    asset_bytes[str(a.id)] = asvc.resolve_asset_file_path(a).read_bytes()
                except Exception:
                    continue
    raw = ie.export_docx_bytes(
        doc.title,
        doc.content_md,
        diagram_pngs=body.diagram_pngs if body else None,
        asset_bytes_by_id=asset_bytes,
    )
    fname = quote(f"{doc.title}.docx")
    return Response(
        content=raw,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{fname}"},
    )


@router.get("/spaces/{space_id}/export-zip")
async def export_space_zip(
    space_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    sp, role = await svc.get_space(db, user, space_id)
    if not has_export_permission(user) and not can_admin(role):
        raise HTTPException(status_code=403, detail="RBAC_ERROR: Permission 'kb:doc:export' missing")
    if not sp.allow_export and not can_admin(role):
        raise HTTPException(status_code=403, detail="该空间已禁止导出")
    raw = await ie.export_space_zip_bytes(db, user, sp)
    fname = quote(f"{sp.name}.zip")
    return Response(
        content=raw,
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{fname}"},
    )


@router.post("/spaces/{space_id}/sync-repo/{repo_id}")
async def sync_code_repo(
    space_id: uuid.UUID,
    repo_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    sp, role = await svc.get_space(db, user, space_id)
    if not can_edit(role) or sp.is_archived:
        raise HTTPException(status_code=403, detail="无权同步代码仓文档到该空间")
    res = await copilot.sync_code_repo_docs_to_space(db, user, sp, repo_id)
    await db.commit()
    return res
