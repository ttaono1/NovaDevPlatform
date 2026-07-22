"""
版本管理 API
"""

import uuid
from typing import Any
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_user
from app.core.database import get_async_session
from app.models.user import User
from app.models.version import Version as VersionModel
from app.models.project import Project as ProjectModel
from app.schemas.version import Version, VersionCreate, VersionUpdate

router = APIRouter()

@router.get("", response_model=list[Version])
async def list_versions(
    project_id: uuid.UUID | None = Query(None, description="按项目筛选"),
    skip: int = 0,
    limit: int = 100,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """
    获取版本列表
    """
    query = (
        select(VersionModel)
        .options(
            selectinload(VersionModel.created_by),
            selectinload(VersionModel.updated_by)
        )
    )
    if project_id:
        query = query.where(VersionModel.project_id == project_id)
    
    query = query.offset(skip).limit(limit).order_by(VersionModel.created_at.desc())
    result = await db.execute(query)
    return result.scalars().all()

@router.post("", response_model=Version, status_code=status.HTTP_201_CREATED)
async def create_version(
    *,
    version_in: VersionCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """
    创建新版本
    """
    # 检查项目是否存在
    project = await db.get(ProjectModel, version_in.project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    
    db_obj = VersionModel(
        **version_in.model_dump(),
        id=uuid.uuid4(),
        created_by_id=current_user.id
    )
    db.add(db_obj)
    await db.commit()
    await db.refresh(db_obj)
    return db_obj

@router.get("/{id}", response_model=Version)
async def get_version(
    *,
    id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """
    获取版本详情
    """
    stmt = (
        select(VersionModel)
        .options(
            selectinload(VersionModel.created_by),
            selectinload(VersionModel.updated_by)
        )
        .where(VersionModel.id == id)
    )
    result = await db.execute(stmt)
    version = result.scalars().first()
    if not version:
        raise HTTPException(status_code=404, detail="Version not found")
    return version

@router.put("/{id}", response_model=Version)
async def update_version(
    *,
    id: uuid.UUID,
    version_in: VersionUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """
    更新版本信息
    """
    db_obj = await db.get(VersionModel, id)
    if not db_obj:
        raise HTTPException(status_code=404, detail="Version not found")
    
    update_data = version_in.model_dump(exclude_unset=True)
    if "project_id" in update_data and update_data["project_id"] is not None:
        project = await db.get(ProjectModel, update_data["project_id"])
        if not project:
            raise HTTPException(status_code=404, detail="Project not found")
            
    for field, value in update_data.items():
        setattr(db_obj, field, value)
    
    db_obj.updated_by_id = current_user.id
    
    db.add(db_obj)
    await db.commit()
    await db.refresh(db_obj)
    
    # Reload with metadata for response
    stmt = (
        select(VersionModel)
        .options(
            selectinload(VersionModel.created_by),
            selectinload(VersionModel.updated_by)
        )
        .where(VersionModel.id == id)
    )
    result = await db.execute(stmt)
    return result.scalars().first()

@router.delete("/{id}")
async def delete_version(
    *,
    id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """
    删除版本
    """
    version = await db.get(VersionModel, id)
    if not version:
        raise HTTPException(status_code=404, detail="Version not found")
    
    await db.delete(version)
    await db.commit()
    return {"status": "success"}

@router.post("/{id}/copy", response_model=list[Version], status_code=status.HTTP_201_CREATED)
async def copy_version(
    *,
    id: uuid.UUID,
    count: int = Query(1, ge=1, le=10, description="复制数量 (1-10)"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """
    批量复制版本
    """
    import re
    
    source_version = await db.get(VersionModel, id)
    if not source_version:
        raise HTTPException(status_code=404, detail="Source version not found")
    
    new_versions = []
    current_number = source_version.version_number
    
    def increment_version(version_str: str) -> str:
        # 查找最后的数字序列
        match = re.search(r'(.*?)([0-9]+)([^0-9]*)$', version_str)
        if match:
            prefix, digits, suffix = match.groups()
            new_digits = str(int(digits) + 1).zfill(len(digits))
            return f"{prefix}{new_digits}{suffix}"
        else:
            # 如果没有数字，则添加 .1
            return f"{version_str}.1"

    last_number = current_number
    for _ in range(count):
        last_number = increment_version(last_number)
        
        new_v = VersionModel(
            id=uuid.uuid4(),
            version_number=last_number,
            version_name=source_version.version_name,
            project_id=source_version.project_id,
            product_name=source_version.product_name,
            project_manager=source_version.project_manager,
            product_manager=source_version.product_manager,
            dev_manager=source_version.dev_manager,
            test_manager=source_version.test_manager,
            status="new",
            created_by_id=current_user.id
        )
        db.add(new_v)
        new_versions.append(new_v)
    
    await db.commit()
    for v in new_versions:
        await db.refresh(v)
        
    return new_versions
