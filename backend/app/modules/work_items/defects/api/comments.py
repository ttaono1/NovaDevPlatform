"""缺陷 3 级线程评论 CRUD 路由"""

from __future__ import annotations

import uuid
from typing import Any, List

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.database import get_async_session
from app.models.user import User
from app.modules.work_items.defects.models import (
    Defect as DefectModel,
    DefectComment as DefectCommentModel,
)
from app.modules.work_items.defects.schemas import DefectCommentCreate, DefectCommentRead
from app.modules.work_items.defects.service import (
    create_comment_service,
    delete_comment_service,
    update_comment_service,
)
from app.modules.work_items.defects.workflow import WorkflowValidationError

router = APIRouter()


@router.post("/{defect_id}/comments", response_model=DefectCommentRead)
async def create_comment(
    defect_id: uuid.UUID,
    data: DefectCommentCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    try:
        comment, _ = await create_comment_service(
            db,
            actor=current_user,
            defect_id=defect_id,
            content=data.content,
            parent_id=data.parent_id,
            auto_commit=True,
        )
    except WorkflowValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))

    if comment is None:
        raise HTTPException(status_code=404, detail="缺陷不存在")
    return comment


@router.get("/{defect_id}/comments", response_model=List[DefectCommentRead])
async def list_comments(
    defect_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    defect = await db.get(DefectModel, defect_id)
    if not defect or defect.tenant_id != current_user.tenant_id:
        raise HTTPException(status_code=404, detail="缺陷不存在")
    result = await db.execute(
        select(DefectCommentModel)
        .where(DefectCommentModel.defect_id == defect_id)
        .order_by(DefectCommentModel.created_at.asc())
    )
    return result.scalars().all()


@router.put("/{defect_id}/comments/{comment_id}", response_model=DefectCommentRead)
async def update_comment(
    defect_id: uuid.UUID,
    comment_id: uuid.UUID,
    data: DefectCommentCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    try:
        comment, _ = await update_comment_service(
            db,
            actor=current_user,
            defect_id=defect_id,
            comment_id=comment_id,
            content=data.content,
            auto_commit=True,
        )
    except WorkflowValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
    if comment is None:
        raise HTTPException(status_code=404, detail="缺陷不存在")
    return comment


@router.delete("/{defect_id}/comments/{comment_id}", response_model=DefectCommentRead)
async def delete_comment(
    defect_id: uuid.UUID,
    comment_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    try:
        comment = await delete_comment_service(
            db,
            actor=current_user,
            defect_id=defect_id,
            comment_id=comment_id,
            auto_commit=True,
        )
    except WorkflowValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
    if comment is None:
        raise HTTPException(status_code=404, detail="缺陷不存在")
    return comment
