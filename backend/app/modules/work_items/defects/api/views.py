"""缺陷个人偏好与自定义视图路由"""

from __future__ import annotations

import uuid
from typing import Any, List

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.database import get_async_session
from app.models.user import User
from app.modules.work_items.defects.models import (
    UserDefectPreference as UserDefectPreferenceModel,
    UserDefectView as UserDefectViewModel,
)
from app.modules.work_items.defects.schemas import (
    UserDefectPreferenceRead,
    UserDefectPreferenceUpdate,
    UserDefectViewCreate,
    UserDefectViewRead,
    UserDefectViewUpdate,
)

router = APIRouter()


@router.get("/my-preference", response_model=UserDefectPreferenceRead)
async def get_my_preference(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    stmt = select(UserDefectPreferenceModel).where(
        UserDefectPreferenceModel.user_id == current_user.id,
        UserDefectPreferenceModel.tenant_id == current_user.tenant_id,
    )
    pref = (await db.execute(stmt)).scalars().first()
    if not pref:
        return {
            "user_id": current_user.id,
            "tenant_id": current_user.tenant_id,
            "todo_reminder_enabled": True,
        }
    return pref


@router.put("/my-preference", response_model=UserDefectPreferenceRead)
async def update_my_preference(
    data: UserDefectPreferenceUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    stmt = select(UserDefectPreferenceModel).where(
        UserDefectPreferenceModel.user_id == current_user.id,
        UserDefectPreferenceModel.tenant_id == current_user.tenant_id,
    )
    pref = (await db.execute(stmt)).scalars().first()
    try:
        if not pref:
            pref = UserDefectPreferenceModel(
                user_id=current_user.id,
                tenant_id=current_user.tenant_id,
                todo_reminder_enabled=data.todo_reminder_enabled,
                custom_views_config=data.custom_views_config,
            )
            db.add(pref)
        else:
            if data.todo_reminder_enabled is not None:
                pref.todo_reminder_enabled = data.todo_reminder_enabled
            if data.custom_views_config is not None:
                pref.custom_views_config = data.custom_views_config
        await db.commit()
    except IntegrityError:
        await db.rollback()
        pref = (await db.execute(stmt)).scalars().first()
        if pref:
            if data.todo_reminder_enabled is not None:
                pref.todo_reminder_enabled = data.todo_reminder_enabled
            if data.custom_views_config is not None:
                pref.custom_views_config = data.custom_views_config
            await db.commit()
    await db.refresh(pref)
    return pref


@router.get("/custom-views", response_model=List[UserDefectViewRead])
async def list_my_custom_views(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    stmt = (
        select(UserDefectViewModel)
        .where(
            or_(
                UserDefectViewModel.user_id == current_user.id,
                UserDefectViewModel.is_public.is_(True),
            ),
            UserDefectViewModel.tenant_id == current_user.tenant_id,
        )
        .order_by(UserDefectViewModel.created_at.asc())
    )
    return (await db.execute(stmt)).scalars().all()


@router.post("/custom-views", response_model=UserDefectViewRead)
async def create_custom_view(
    data: UserDefectViewCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    dup = (
        await db.execute(
            select(UserDefectViewModel).where(
                UserDefectViewModel.user_id == current_user.id,
                UserDefectViewModel.tenant_id == current_user.tenant_id,
                UserDefectViewModel.name == data.name,
            )
        )
    ).scalars().first()
    if dup:
        raise HTTPException(status_code=400, detail="视图名称已存在")

    view = UserDefectViewModel(
        user_id=current_user.id,
        tenant_id=current_user.tenant_id,
        name=data.name,
        filter_query=data.filter_query,
        is_public=data.is_public,
    )
    db.add(view)
    await db.commit()
    await db.refresh(view)
    return view


@router.get("/custom-views/{view_id}", response_model=UserDefectViewRead)
async def get_custom_view_detail(
    view_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    view = (
        await db.execute(
            select(UserDefectViewModel).where(
                UserDefectViewModel.id == view_id,
                UserDefectViewModel.tenant_id == current_user.tenant_id,
            )
        )
    ).scalars().first()
    if not view:
        raise HTTPException(status_code=404, detail="视图未找到")
    return view


@router.put("/custom-views/{view_id}", response_model=UserDefectViewRead)
async def update_custom_view(
    view_id: uuid.UUID,
    data: UserDefectViewUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    view = (
        await db.execute(
            select(UserDefectViewModel).where(
                UserDefectViewModel.id == view_id,
                UserDefectViewModel.tenant_id == current_user.tenant_id,
            )
        )
    ).scalars().first()
    if not view:
        raise HTTPException(status_code=404, detail="视图未找到")
    if view.user_id != current_user.id and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="您不是该视图的创建者，无权修改此视图")

    if data.name != view.name:
        dup = (
            await db.execute(
                select(UserDefectViewModel).where(
                    UserDefectViewModel.user_id == view.user_id,
                    UserDefectViewModel.tenant_id == current_user.tenant_id,
                    UserDefectViewModel.name == data.name,
                )
            )
        ).scalars().first()
        if dup:
            raise HTTPException(status_code=400, detail="视图名称已存在")

    view.name = data.name
    view.filter_query = data.filter_query
    view.is_public = data.is_public
    await db.commit()
    await db.refresh(view)
    return view


@router.delete("/custom-views/{view_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_custom_view(
    view_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> None:
    view = (
        await db.execute(
            select(UserDefectViewModel).where(
                UserDefectViewModel.id == view_id,
                UserDefectViewModel.tenant_id == current_user.tenant_id,
            )
        )
    ).scalars().first()
    if not view:
        raise HTTPException(status_code=404, detail="视图未找到")
    if view.user_id != current_user.id and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="您不是该视图的创建者，无权删除此视图")
    await db.delete(view)
    await db.commit()
