"""缺陷跨实体关联 CRUD 路由（/api/v1/defects/{defect_id}/links）"""

from __future__ import annotations

import uuid
from typing import Any, List

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import check_permission, get_current_user
from app.core.database import get_async_session
from app.models.user import User
from app.modules.projects.facade import assert_project_access, get_visible_project_ids
from app.modules.work_items.defects.models import Defect as DefectModel
from app.modules.work_items.defects.schemas import WorkItemLinkCreate, WorkItemLinkRead
from app.modules.work_items.shared.link_service import create_link, delete_link, list_links_for_entity

router = APIRouter()


@router.get("/{defect_id}/links", response_model=List[WorkItemLinkRead])
async def list_defect_links(
    defect_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    defect = await db.get(DefectModel, defect_id)
    if not defect or defect.tenant_id != current_user.tenant_id:
        raise HTTPException(status_code=404, detail="缺陷不存在")
    try:
        await assert_project_access(db, current_user, defect.project_id, module="work_items", action="read")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))

    visible_pids = await get_visible_project_ids(db, current_user, module="work_items", action="read")
    return await list_links_for_entity(
        db,
        tenant_id=current_user.tenant_id,
        entity_type="defect",
        entity_id=defect.id,
        visible_project_ids=visible_pids,
    )


@router.post("/{defect_id}/links", response_model=WorkItemLinkRead, status_code=status.HTTP_201_CREATED)
async def create_defect_link(
    defect_id: uuid.UUID,
    data: WorkItemLinkCreate,
    current_user: User = Depends(check_permission("defect:list:edit")),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    defect = await db.get(DefectModel, defect_id)
    if not defect or defect.tenant_id != current_user.tenant_id:
        raise HTTPException(status_code=404, detail="缺陷不存在")
    try:
        await assert_project_access(db, current_user, defect.project_id, module="work_items", action="write")
        return await create_link(
            db,
            tenant_id=current_user.tenant_id,
            source_type="defect",
            source_id=defect.id,
            source_project_id=defect.project_id,
            target_type=data.target_type,
            target_id=data.target_id,
            relation_type=data.relation_type,
            target_project_id=data.target_project_id,
            target_meta=data.target_meta,
            created_by_id=current_user.id,
            auto_commit=True,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/{defect_id}/links/{link_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_defect_link(
    defect_id: uuid.UUID,
    link_id: uuid.UUID,
    current_user: User = Depends(check_permission("defect:list:edit")),
    db: AsyncSession = Depends(get_async_session),
) -> None:
    defect = await db.get(DefectModel, defect_id)
    if not defect or defect.tenant_id != current_user.tenant_id:
        raise HTTPException(status_code=404, detail="缺陷不存在")
    try:
        await assert_project_access(db, current_user, defect.project_id, module="work_items", action="write")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    deleted = await delete_link(
        db,
        tenant_id=current_user.tenant_id,
        link_id=link_id,
        entity_type="defect",
        entity_id=defect.id,
        auto_commit=True,
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="关联记录不存在")
