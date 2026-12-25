"""
UI 元素库 API
"""

import uuid
from typing import List
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api import deps
from app.core.database import get_async_session
from app.models.ui_element import UIElement, UIElementLocator
from app.schemas.ui_element import (
    UIElementCreate, UIElementRead, UIElementUpdate,
    UIElementLocatorCreate, UIElementLocatorRead
)

router = APIRouter()


@router.get("/", response_model=List[UIElementRead])
async def list_elements(
    module_id: uuid.UUID | None = None,
    db: AsyncSession = Depends(get_async_session),
    current_user = Depends(deps.get_current_active_user)
):
    """获取元素列表（基于当前租户）"""
    from app.models.api_asset import ApiModule
    
    query = (
        select(UIElement, ApiModule.name.label("module_name"))
        .outerjoin(ApiModule, UIElement.module_id == ApiModule.id)
        .where(UIElement.tenant_id == current_user.tenant_id)
    )
    if module_id:
        query = query.where(UIElement.module_id == module_id)
    
    query = query.options(selectinload(UIElement.locators))
    result = await db.execute(query)
    
    elements = []
    for row in result.all():
        el = row[0]
        el.module_name = row[1]
        elements.append(el)
    return elements


@router.post("/", response_model=UIElementRead)
async def create_element(
    obj_in: UIElementCreate,
    db: AsyncSession = Depends(get_async_session),
    current_user = Depends(deps.get_current_active_user)
):
    """创建元素（自动绑定当前租户）"""
    # 1. 创建元素
    db_obj = UIElement(
        name=obj_in.name,
        description=obj_in.description,
        module_id=obj_in.module_id,
        page_url=obj_in.page_url,
        tenant_id=current_user.tenant_id,
        created_by_id=current_user.id
    )
    db.add(db_obj)
    await db.flush()

    # 2. 创建定位器
    for loc in obj_in.locators:
        db_loc = UIElementLocator(
            element_id=db_obj.id,
            type=loc.type,
            value=loc.value,
            priority=loc.priority,
            confidence=loc.confidence,
            tenant_id=current_user.tenant_id
        )
        db.add(db_loc)
    
    await db.commit()
    await db.refresh(db_obj)
    return db_obj


@router.get("/{element_id}", response_model=UIElementRead)
async def get_element(
    element_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user = Depends(deps.get_current_active_user)
):
    """获取单个元素详情（带权限校验）"""
    query = select(UIElement).where(
        UIElement.id == element_id,
        UIElement.tenant_id == current_user.tenant_id
    ).options(selectinload(UIElement.locators))
    
    result = await db.execute(query)
    db_obj = result.scalar_one_or_none()
    if not db_obj:
        raise HTTPException(status_code=404, detail="Element not found or access denied")
    return db_obj


@router.put("/{element_id}", response_model=UIElementRead)
async def update_element(
    element_id: uuid.UUID,
    obj_in: UIElementUpdate,
    db: AsyncSession = Depends(get_async_session),
    current_user = Depends(deps.get_current_active_user)
):
    """更新元素基础信息（带权限校验）"""
    query = select(UIElement).where(
        UIElement.id == element_id,
        UIElement.tenant_id == current_user.tenant_id
    )
    result = await db.execute(query)
    db_obj = result.scalar_one_or_none()
    
    if not db_obj:
        raise HTTPException(status_code=404, detail="Element not found or access denied")
    
    update_data = obj_in.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(db_obj, field, value)
    
    db_obj.updated_by_id = current_user.id
    await db.commit()
    await db.refresh(db_obj)
    
    # Reload with locators
    query = select(UIElement).where(UIElement.id == element_id).options(selectinload(UIElement.locators))
    result = await db.execute(query)
    return result.scalar_one()


@router.delete("/{element_id}")
async def delete_element(
    element_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user = Depends(deps.get_current_active_user)
):
    """删除元素（带权限校验）"""
    query = select(UIElement).where(
        UIElement.id == element_id,
        UIElement.tenant_id == current_user.tenant_id
    )
    result = await db.execute(query)
    db_obj = result.scalar_one_or_none()
    
    if not db_obj:
        raise HTTPException(status_code=404, detail="Element not found or access denied")
    
    await db.delete(db_obj)
    await db.commit()
    return {"message": "Deleted"}


# ================= 定位器子接口 =================

@router.post("/{element_id}/locators", response_model=UIElementLocatorRead)
async def add_locator(
    element_id: uuid.UUID,
    obj_in: UIElementLocatorCreate,
    db: AsyncSession = Depends(get_async_session)
):
    """为元素添加新定位器"""
    db_loc = UIElementLocator(
        element_id=element_id,
        **obj_in.model_dump()
    )
    db.add(db_loc)
    await db.commit()
    await db.refresh(db_loc)
    return db_loc


@router.delete("/locators/{locator_id}")
async def delete_locator(
    locator_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session)
):
    """删除定位器"""
    db_loc = await db.get(UIElementLocator, locator_id)
    if not db_loc:
        raise HTTPException(status_code=404, detail="Locator not found")
    
    await db.delete(db_loc)
    await db.commit()
    return {"message": "Deleted"}
