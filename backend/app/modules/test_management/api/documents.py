from typing import Any, List, Optional
import os
import uuid
import shutil
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select, func, delete
from sqlalchemy.orm import joinedload
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_async_session
from app.api.deps import get_current_user
from app.models.user import User
from app.models.requirement_document import RequirementDocument

router = APIRouter(redirect_slashes=False)

# 文档存储目录
_BACKEND_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
UPLOAD_DIR = os.path.join(_BACKEND_ROOT, "storage", "documents")
os.makedirs(UPLOAD_DIR, exist_ok=True)


# ============== Pydantic 模型 ==============

class DocumentRead(BaseModel):
    id: uuid.UUID
    name: str
    filename: Optional[str] = None
    file_type: Optional[str] = None
    file_size: Optional[int] = 0
    created_by_name: Optional[str] = "Unknown"
    updated_by_name: Optional[str] = None
    status: Optional[str] = None
    chunk_count: Optional[int] = 0
    source: str = "library"
    is_ai: bool = False
    created_at: datetime
    updated_at: datetime
    description: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)

class DocumentListResponse(BaseModel):
    total: int
    items: List[DocumentRead]


@router.get("", response_model=DocumentListResponse)
async def list_documents(
    project_id: Optional[str] = Query(None, description="UUID 按项目过滤; 'none' 筛出未关联项目的文档"),
    keyword: str | None = None,
    is_ai: bool | None = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """获取文档列表"""
    base_stmt = select(RequirementDocument).where(
        RequirementDocument.is_deleted == False,
        RequirementDocument.source == "ai"
    )
    if project_id == "none":
        base_stmt = base_stmt.where(RequirementDocument.project_id.is_(None))
    elif project_id:
        try:
            base_stmt = base_stmt.where(RequirementDocument.project_id == uuid.UUID(project_id))
        except ValueError:
            pass

    if is_ai is not None:
        base_stmt = base_stmt.where(RequirementDocument.is_ai == is_ai)
    
    if keyword:
        base_stmt = base_stmt.where(RequirementDocument.name.ilike(f"%{keyword}%"))
    
    # 获取总数
    count_stmt = select(func.count()).select_from(base_stmt.subquery())
    total = await db.scalar(count_stmt) or 0
    
    # 获取分页数据
    stmt = base_stmt.options(joinedload(RequirementDocument.created_by), joinedload(RequirementDocument.updated_by))
    stmt = stmt.offset(skip).limit(limit).order_by(RequirementDocument.created_at.desc())
    result = await db.execute(stmt)
    return {"total": total, "items": items if (items := result.scalars().all()) else []}


@router.get("/{doc_id}", response_model=DocumentRead)
async def get_document(
    doc_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """获取文档详情"""
    doc = await db.get(RequirementDocument, doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="文档不存在")
    return doc


@router.get("/{doc_id}/download")
async def download_document(
    doc_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """下载文档"""
    doc = await db.get(RequirementDocument, doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="文档不存在")
    
    ext = os.path.splitext(doc.filename or "")[1].lower()
    file_path = os.path.join(UPLOAD_DIR, f"{doc.id}{ext}")
    
    if not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="文件物理路径不存在")

    return FileResponse(
        path=file_path,
        filename=doc.filename,
        media_type="application/octet-stream"
    )


@router.get("/{doc_id}/preview")
async def preview_document(
    doc_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """预览文档内容 (返回文本)"""
    doc = await db.get(RequirementDocument, doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="文档不存在")
    
    ext = os.path.splitext(doc.filename or "")[1].lower()
    file_path = os.path.join(UPLOAD_DIR, f"{doc.id}{ext}")
    
    if not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="文件物理路径不存在")

    try:
        from app.services.ai.ingestion import DocumentLoader
        content = DocumentLoader.load_file(file_path)
        return {"content": content}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"无法读取文件内容: {str(e)}")


@router.post("/upload", response_model=DocumentRead)
async def upload_document(
    project_id: Optional[uuid.UUID] = Form(None),
    file: UploadFile = File(...),
    description: str = Form(default=""),
    overwrite: bool = Form(default=False),
    is_ai: bool = Form(default=False),
    source: str = Form(default="ai"),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """上传文档"""
    # 验证文件类型
    allowed_types = {".pdf", ".docx", ".doc", ".txt", ".md"}
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in allowed_types:
        raise HTTPException(400, detail=f"不支持的文件类型: {ext}")

    # 检查同名文件
    stmt = select(RequirementDocument).where(
        RequirementDocument.project_id == project_id,
        RequirementDocument.name == os.path.splitext(file.filename)[0]
    )
    result = await db.execute(stmt)
    existing_doc = result.scalar_one_or_none()

    if existing_doc and not overwrite:
        raise HTTPException(409, detail="同名文件已存在，请选择覆盖上传")

    doc_id = uuid.uuid4()
    if existing_doc:
        doc_id = existing_doc.id
        # Remove old file if exists
        if existing_doc.filename:
            old_path = os.path.join(UPLOAD_DIR, str(existing_doc.id) + os.path.splitext(existing_doc.filename)[1])
            if os.path.exists(old_path):
                os.remove(old_path)

    # 保存文件
    file_path = os.path.join(UPLOAD_DIR, f"{doc_id}{ext}")
    content = await file.read()
    with open(file_path, "wb") as f:
        f.write(content)

    if existing_doc:
        existing_doc.filename = file.filename
        existing_doc.name = os.path.splitext(file.filename)[0]
        existing_doc.status = "completed"
        existing_doc.file_size = len(content)
        existing_doc.updated_by_id = current_user.id
        existing_doc.updated_at = datetime.now(timezone.utc)
        # If it's an update, we might want to update is_ai/source too? 
        # Usually manual upload over an AI doc should probably clear is_ai.
        existing_doc.is_ai = is_ai
        existing_doc.source = source
        db_doc = existing_doc
    else:
        # 记录元数据
        db_doc = RequirementDocument(
            id=doc_id,
            project_id=project_id,
            name=os.path.splitext(file.filename)[0],
            filename=file.filename,
            code=str(uuid.uuid4())[:4].upper(),
            created_by_id=None if is_ai else current_user.id,
            updated_by_id=current_user.id,
            status="completed",
            chunk_count=0,
            file_size=len(content),
            source=source if source != "library" else "ai",
            is_ai=is_ai,
        )
        db.add(db_doc)
    
    await db.commit()
    
    # Eagerly load relationships for the response
    stmt = select(RequirementDocument).where(RequirementDocument.id == db_doc.id).options(
        joinedload(RequirementDocument.created_by),
        joinedload(RequirementDocument.updated_by)
    )
    result = await db.execute(stmt)
    db_doc = result.scalar_one()
    
    return db_doc


class DocumentUpdate(BaseModel):
    """编辑需求文档,目前主要用于修改/清空所属项目(此前上传后无任何编辑入口的缺口修复)。
    未传的字段不动;显式传 null 表示清空归属(靠 exclude_unset 区分"未传"和"传了null")。"""
    project_id: Optional[uuid.UUID] = None


@router.put("/{doc_id}", response_model=DocumentRead)
async def update_document(
    doc_id: uuid.UUID,
    payload: DocumentUpdate,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """编辑文档,目前只支持修改/清空所属项目"""
    doc = await db.get(RequirementDocument, doc_id)
    if not doc:
        raise HTTPException(404, detail="文档不存在")

    update_data = payload.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(doc, key, value)

    doc.updated_by_id = current_user.id
    doc.updated_at = datetime.now(timezone.utc)
    await db.commit()

    stmt = select(RequirementDocument).where(RequirementDocument.id == doc.id).options(
        joinedload(RequirementDocument.created_by),
        joinedload(RequirementDocument.updated_by)
    )
    result = await db.execute(stmt)
    return result.scalar_one()


@router.post("/{doc_id}/ingest")
async def ingest_document(
    doc_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """将文档摄入向量库"""
    doc = await db.get(RequirementDocument, doc_id)
    if not doc:
        raise HTTPException(404, detail="文档不存在")

    doc.status = "processing"
    await db.commit()

    try:
        from app.services.ai.ingestion import IngestionService
        ingestion = IngestionService()
        ext = os.path.splitext(doc.filename or "")[1].lower()
        file_path = os.path.join(UPLOAD_DIR, f"{doc.id}{ext}")
        
        chunks_data = await ingestion.ingest_file(file_path, project_id=str(doc.project_id))
        doc.chunk_count = len(chunks_data.chunks)
        doc.status = "completed"
        await db.commit()
        return {"message": f"文档已索引，共 {len(chunks_data.chunks)} 个分块", "chunk_count": len(chunks_data.chunks)}
    except Exception as e:
        doc.status = "failed"
        await db.commit()
        raise HTTPException(500, detail=f"文档摄入失败: {str(e)}")


@router.delete("/{doc_id}")
async def delete_document(
    doc_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """删除文档"""
    doc = await db.get(RequirementDocument, doc_id)
    if not doc:
        raise HTTPException(404, detail="文档不存在")

    # 删除物理文件
    ext = os.path.splitext(doc.filename or "")[1].lower()
    file_path = os.path.join(UPLOAD_DIR, f"{doc.id}{ext}")
    if os.path.exists(file_path):
        os.remove(file_path)
    
    await db.delete(doc)
    await db.commit()
    return {"message": "删除成功"}


@router.post("/batch-delete")
async def batch_delete_documents(
    doc_ids: list[uuid.UUID],
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """批量删除文档"""
    deleted = 0
    for doc_id in doc_ids:
        doc = await db.get(RequirementDocument, doc_id)
        if doc:
            ext = os.path.splitext(doc.filename or "")[1].lower()
            file_path = os.path.join(UPLOAD_DIR, f"{doc.id}{ext}")
            if os.path.exists(file_path):
                os.remove(file_path)
            await db.delete(doc)
            deleted += 1
    await db.commit()
    return {"message": f"已删除 {deleted} 个文档"}
