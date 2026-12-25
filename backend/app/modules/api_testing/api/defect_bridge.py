"""
接口测试执行失败一键转缺陷桥接路由（POST /api/v1/executions/{execution_id}/create-defect）

通过 `api_testing.facade.create_defect_from_api_failure` -> `work_items.facade.create_defect`
创建缺陷并自动落 `work_item_links` 双向关联，不直接操作 defects 表。
"""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.core.database import get_async_session
from app.models.user import User
from app.modules.api_testing.facade import create_defect_from_api_failure

router = APIRouter()


class ExecutionCreateDefectReq(BaseModel):
    project_id: uuid.UUID = Field(..., description="缺陷归属项目 ID")
    title: Optional[str] = Field(None, max_length=200, description="缺陷标题（不传则自动从执行记录生成）")
    description: Optional[str] = Field(None, description="缺陷描述（不传则自动拼装失败摘要）")
    severity: str = Field("P2", description="严重程度：P0/P1/P2/P3")


@router.post("/{execution_id}/create-defect")
async def create_defect_from_execution(
    execution_id: uuid.UUID,
    body: ExecutionCreateDefectReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """基于接口测试执行失败记录一键创建缺陷并写入 work_item_links"""
    try:
        return await create_defect_from_api_failure(
            db,
            actor=current_user,
            execution_id=execution_id,
            project_id=body.project_id,
            title=body.title,
            description=body.description,
            severity=body.severity,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
