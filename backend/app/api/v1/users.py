"""
用户路由

提供用户 CRUD 操作
"""

from typing import Any, List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_user_role
from app.core.database import get_async_session
from app.core.security import get_password_hash, verify_password
from app.models.user import User
from app.models.sys_admin import Group
from app.schemas.user import UserCreate, UserRead, UserUpdate, PasswordUpdate
from app.schemas.sys_admin import UserWithPermissions

router = APIRouter()


@router.get("", response_model=list[UserRead])
async def list_users(
    skip: int = 0,
    limit: int = 1000,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
) -> list[UserRead]:
    """
    获取用户列表
    """
    result = await db.execute(
        select(User)
        .where(User.tenant_id == current_user.tenant_id)
        .options(selectinload(User.groups))
        .offset(skip)
        .limit(limit)
    )
    return result.scalars().all()


@router.get("/by-group/{group_code}", response_model=list[UserRead])
async def list_users_by_group(
    group_code: str,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
) -> list[UserRead]:
    """
    根据职能组编码获取人员列表
    """
    stmt = (
        select(User)
        .join(User.groups)
        .where(Group.group_code == group_code)
        .where(User.tenant_id == current_user.tenant_id)
    )
    result = await db.execute(stmt)
    return result.scalars().all()


@router.get("/me", response_model=UserWithPermissions)
async def get_my_info(
    current_user: User = Depends(get_current_user),
) -> Any:
    """
    获取当前用户信息 (含权限)
    """
    print(f"DEBUG BACKEND: get_my_info for user {current_user.username}")
    print(f"DEBUG BACKEND: user is_superuser = {current_user.is_superuser}")
    print(f"DEBUG BACKEND: user all_permissions = {current_user.all_permissions}")
    data = UserWithPermissions.model_validate(current_user)
    data.role = get_user_role(current_user)
    return data


@router.put("/me/password")
async def update_my_password(
    password_in: PasswordUpdate,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
) -> Any:
    """
    修改当前用户密码
    """
    if not verify_password(password_in.old_password, current_user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="原密码错误"
        )
    
    current_user.hashed_password = get_password_hash(password_in.new_password)
    db.add(current_user)
    await db.commit()
    return {"message": "密码修改成功"}


@router.get("/{user_id}", response_model=UserRead)
async def get_user(user_id: UUID) -> UserRead:
    """
    获取用户详情
    
    Args:
        user_id: 用户 ID
    
    Returns:
        用户详情
    """
    # TODO: 从数据库查询
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="用户不存在",
    )


@router.put("/{user_id}", response_model=UserRead)
async def update_user(
    user_id: UUID,
    user_update: UserUpdate,
) -> UserRead:
    """
    更新用户信息
    
    Args:
        user_id: 用户 ID
        user_update: 更新数据
    
    Returns:
        更新后的用户信息
    """
    # TODO: 实现更新逻辑
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail="待实现",
    )


@router.delete("/{user_id}")
async def delete_user(user_id: UUID) -> dict:
    """
    删除用户
    
    Args:
        user_id: 用户 ID
    
    Returns:
        删除结果
    """
    # TODO: 实现删除逻辑
    return {"message": "用户已删除", "id": str(user_id)}
