"""
需求文档管理 API
"""
from datetime import datetime
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File
from fastapi.responses import FileResponse
from sqlalchemy import select, func, desc, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, joinedload
from pydantic import BaseModel, ConfigDict, Field

from app.core.database import get_async_session
from app.models.user import User
from app.api.deps import get_current_user
from app.models.requirement_document import RequirementDocument
from app.models.test_case import TestCase
from app.schemas.user import UserSimple

router = APIRouter()

# ============== Schemas ==============

class RequirementDocumentBase(BaseModel):
    name: str = Field(..., description="Document name")
    link: Optional[str] = Field(None, description="Document link (URL or ID)")
    project_id: Optional[UUID] = Field(None, description="Project ID")
    source: str = "library"
    is_folder: bool = Field(False, description="Is folder")
    parent_id: Optional[UUID] = Field(None, description="Parent folder ID")
    sort_order: int = Field(0, description="Sort order")

class RequirementDocumentCreate(RequirementDocumentBase):
    code: Optional[str] = None # Optional, if not provided, auto-generate

class RequirementDocumentUpdate(BaseModel):
    name: Optional[str] = None
    link: Optional[str] = None
    code: Optional[str] = None
    parent_id: Optional[UUID] = None # Support moving
    sort_order: Optional[int] = None

class RequirementDocumentResponse(RequirementDocumentBase):
    id: UUID
    code: str
    created_by_id: Optional[UUID]
    updated_by_id: Optional[UUID] = None
    created_at: datetime
    case_count: int = 0
    created_by: Optional[UserSimple] = None
    updated_by: Optional[UserSimple] = None

    model_config = ConfigDict(from_attributes=True)

# ============== Helper ==============

async def generate_document_code(session: AsyncSession, project_id: Optional[UUID]) -> str:
    """Generate a unique 4-character code for the document."""
    # Simple logic: DOC + serial, or random 4 chars.
    # Requirement says "4位编码 由代码生成". Let's use DOCxxxx is too long.
    # Let's use format: D001, D002. Or if user didn't provide.
    # If user provided, check uniqueness.
    # Let's simple use "D" + 3 digits for now if auto-generated, but "4位编码" usually implies "ABCD" or "AB12".
    # Let's generate a random 4-char alphanumeric string or sequential?
    # Sequential is better for readability.
    # Let's try to find the max code starting with 'D' and increment.
    # Actually, simpler: generate random 4 chars uppercase.
    import random
    import string
    
    for _ in range(10): # Retry 10 times
        code = ''.join(random.choices(string.ascii_uppercase + string.digits, k=4))
        # Check uniqueness in project (if project_id exists) or globally?
        # If project_id is None, check globally for docs with no project?
        # Or just check global uniqueness for simplicity?
        # Let's check against project_id if provided, otherwise check against project_id IS NULL
        
        stmt = select(RequirementDocument).where(RequirementDocument.code == code)
        
        if project_id:
            stmt = stmt.where(RequirementDocument.project_id == project_id)
        else:
            stmt = stmt.where(RequirementDocument.project_id.is_(None))
            
        result = await session.execute(stmt)
        if not result.scalar_one_or_none():
            return code
    
    raise HTTPException(status_code=400, detail="Failed to generate unique document code")

# ============== CRUD ==============

@router.get("", response_model=List[RequirementDocumentResponse])
async def list_documents(
    project_id: Optional[UUID] = Query(None),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """List requirement documents (optional filter by project)."""
    # TODO: Verify project access
    
    stmt = select(RequirementDocument).where(
        RequirementDocument.is_deleted == False,
        RequirementDocument.source == "library"
    ).options(
        selectinload(RequirementDocument.created_by),
        selectinload(RequirementDocument.updated_by)
    )
    if project_id:
        stmt = stmt.where(or_(
            RequirementDocument.project_id == project_id,
            RequirementDocument.project_id.is_(None)
        ))
    stmt = stmt.order_by(RequirementDocument.sort_order.asc(), desc(RequirementDocument.created_at))
    
    result = await db.execute(stmt)
    docs = result.scalars().all()
    
    # Calculate case counts (N+1 prob, but okay for small lists)
    # Better: join test_cases and count
    response_items = []
    for doc in docs:
        stmt_count = select(func.count(TestCase.id)).where(TestCase.document_id == doc.id)
        count_res = await db.execute(stmt_count)
        case_count = count_res.scalar_one()
        
        doc_resp = RequirementDocumentResponse.model_validate(doc)
        doc_resp.case_count = case_count
        response_items.append(doc_resp)
        
    return response_items

@router.post("", response_model=RequirementDocumentResponse)
async def create_document(
    data: RequirementDocumentCreate,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """Create a new requirement document."""
    # Check if code provided and unique
    if data.code:
        stmt = select(RequirementDocument).where(RequirementDocument.code == data.code)
        
        if data.project_id:
             stmt = stmt.where(RequirementDocument.project_id == data.project_id)
        else:
             stmt = stmt.where(RequirementDocument.project_id.is_(None))

        if (await db.execute(stmt)).scalar_one_or_none():
            raise HTTPException(status_code=400, detail="Document code already exists in this context")
        code = data.code
    else:
        code = await generate_document_code(db, data.project_id)
        
    doc = RequirementDocument(
        project_id=data.project_id,
        name=data.name,
        link=data.link,
        code=code,
        created_by_id=current_user.id,
        source="library",
        is_folder=data.is_folder,
        parent_id=data.parent_id,
        sort_order=data.sort_order
    )
    db.add(doc)
    await db.commit()
    await db.refresh(doc)
    return doc

@router.put("/{doc_id}", response_model=RequirementDocumentResponse)
async def update_document(
    doc_id: UUID,
    data: RequirementDocumentUpdate,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    doc = await db.get(RequirementDocument, doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
        
    if data.name is not None:
        doc.name = data.name
    if data.link is not None:
        doc.link = data.link
    if data.code is not None and data.code != doc.code:
        # Check uniqueness
        stmt = select(RequirementDocument).where(
            RequirementDocument.code == data.code,
            RequirementDocument.id != doc_id
        )
        if doc.project_id:
            stmt = stmt.where(RequirementDocument.project_id == doc.project_id)
        else:
            stmt = stmt.where(RequirementDocument.project_id.is_(None))

        if (await db.execute(stmt)).scalar_one_or_none():
            raise HTTPException(status_code=400, detail="Document code already exists")
        doc.code = data.code
        
    if "parent_id" in data.model_dump(exclude_unset=True):
        # Allow parent_id to be updated (moving)
        doc.parent_id = data.parent_id
        
    if data.sort_order is not None:
        doc.sort_order = data.sort_order
        
    doc.updated_by_id = current_user.id
        
    await db.commit()
    await db.refresh(doc)
    return doc

@router.delete("/{doc_id}")
async def delete_document(
    doc_id: UUID,
    force: bool = Query(False, description="Force delete even with associated cases"),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    doc = await db.get(RequirementDocument, doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
        
    # Check associated cases
    stmt = select(func.count(TestCase.id)).where(TestCase.document_id == doc_id)
    case_count = (await db.execute(stmt)).scalar_one()
    
    if case_count > 0 and not force:
        raise HTTPException(
            status_code=400, 
            detail=f"Document has {case_count} associated test cases. Please delete them first or use force=true."
        )
        
    await db.delete(doc)
    await db.commit()
    return {"message": "Document deleted successfully"}


import os
import shutil
import urllib.parse

_BACKEND_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
ANALYSIS_DIR = os.path.join(_BACKEND_ROOT, "storage", "analysis")
os.makedirs(ANALYSIS_DIR, exist_ok=True)

@router.post("/{doc_id}/analysis")
async def upload_analysis_document(
    doc_id: UUID,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """上传本地测试分析文档，覆盖或新建该文档的测试分析"""
    doc = await db.get(RequirementDocument, doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Requirement document not found")
        
    ext = os.path.splitext(file.filename or "")[1].lower()
    
    # 删除旧的本地分析文件（如果存在）
    if doc.link and doc.link.startswith("/api/v1/requirement-docs/"):
        for existing_ext in [".opml", ".xmind", ".pdf", ".docx", ".zip"]:
            old_path = os.path.join(ANALYSIS_DIR, f"{doc_id}{existing_ext}")
            if os.path.exists(old_path):
                os.remove(old_path)
                
    # 保存文件
    file_path = os.path.join(ANALYSIS_DIR, f"{doc_id}{ext}")
    content = await file.read()
    with open(file_path, "wb") as f:
        f.write(content)
        
    encoded_filename = urllib.parse.quote(file.filename)
    doc.link = f"/api/v1/requirement-docs/{doc_id}/analysis/download?filename={encoded_filename}"
    
    await db.commit()
    await db.refresh(doc)
    return {"message": "Analysis document uploaded successfully", "link": doc.link}

@router.get("/{doc_id}/analysis/download")
async def download_analysis_document(
    doc_id: UUID,
    filename: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """下载手动上传的测试分析文档"""
    doc = await db.get(RequirementDocument, doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Requirement document not found")
        
    # 查找物理文件
    file_path = None
    target_ext = ""
    for existing_ext in [".opml", ".xmind", ".pdf", ".docx", ".zip"]:
        path = os.path.join(ANALYSIS_DIR, f"{doc_id}{existing_ext}")
        if os.path.exists(path):
            file_path = path
            target_ext = existing_ext
            break
            
    if not file_path:
        raise HTTPException(status_code=404, detail="Analysis file not found")
        
    download_name = filename or f"{doc.name}_测试分析{target_ext}"
    
    return FileResponse(
        path=file_path,
        filename=download_name,
        media_type="application/octet-stream"
    )

@router.delete("/{doc_id}/analysis")
async def delete_analysis_document(
    doc_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """删除测试分析文档（包括物理文件和 link 字段）"""
    doc = await db.get(RequirementDocument, doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Requirement document not found")
        
    # 清理物理文件
    for existing_ext in [".opml", ".xmind", ".pdf", ".docx", ".zip"]:
        old_path = os.path.join(ANALYSIS_DIR, f"{doc_id}{existing_ext}")
        if os.path.exists(old_path):
            os.remove(old_path)
            
    doc.link = None
    await db.commit()
    await db.refresh(doc)
    return {"message": "Analysis document deleted successfully"}
