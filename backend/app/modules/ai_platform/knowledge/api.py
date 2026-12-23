"""
P1-4 统一知识库检索 REST API
挂载前缀：`/api/v1/ai-platform/knowledge`
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.core.database import get_async_session
from app.models.user import User
from app.modules.ai_platform.knowledge.service import (
    list_registered_knowledge_sources,
    search_unified_knowledge,
)

router = APIRouter(prefix="/knowledge", tags=["AI Platform Knowledge"])


class KnowledgeSearchReq(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    project_id: uuid.UUID | None = None
    source_types: list[str] | None = None
    top_k: int = Field(default=12, ge=1, le=30)
    include_vector: bool = True


@router.get("/sources")
async def get_knowledge_sources(_current_user: User = Depends(get_current_active_user)):
    """返回当前宿主已注册的所有知识源（未来新增项目 Wiki 后将自动出现在此列表中）。"""
    return {"sources": list_registered_knowledge_sources()}


@router.post("/search")
async def search_knowledge_api(
    req: KnowledgeSearchReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    try:
        return await search_unified_knowledge(
            db,
            current_user,
            req.query,
            project_id=req.project_id,
            source_types=req.source_types,
            top_k=req.top_k,
            include_vector=req.include_vector,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
