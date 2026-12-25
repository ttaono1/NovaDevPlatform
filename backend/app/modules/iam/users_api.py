"""
用户路由（统一收敛至 modules/iam/service.py，消除重复 CRUD 与未鉴权桩接口）
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import check_permission, get_current_active_user, get_current_user, get_user_role
from app.core.database import get_async_session
from app.core.security import get_password_hash, verify_password
from app.models.sys_admin import Group
from app.models.user import User
from app.modules.iam import service as iam_service
from app.schemas.sys_admin import UserWithPermissions
from app.schemas.user import PasswordUpdate, UserRead, UserUpdate

router = APIRouter()


@router.get("", response_model=list[UserRead])
async def list_users(
    skip: int = 0,
    limit: int = 1000,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
) -> list[UserRead]:
    """获取当前租户活跃/未删除用户列表"""
    return await iam_service.list_tenant_users(
        db,
        tenant_id=current_user.tenant_id,
        skip=skip,
        limit=limit,
        include_permissions=False,
    )


@router.get("/by-group/{group_code}", response_model=list[UserRead])
async def list_users_by_group(
    group_code: str,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
) -> list[UserRead]:
    """根据职能组编码获取同租户人员列表"""
    stmt = (
        select(User)
        .join(User.groups)
        .where(
            Group.group_code == group_code,
            User.tenant_id == current_user.tenant_id,
            User.is_deleted == False,  # noqa: E712
        )
    )
    result = await db.execute(stmt)
    return list(result.scalars().all())


@router.get("/me", response_model=UserWithPermissions)
async def get_my_info(
    current_user: User = Depends(get_current_user),
) -> Any:
    """获取当前用户信息（含聚合权限与空间角色）"""
    data = UserWithPermissions.model_validate(current_user)
    data.role = get_user_role(current_user)
    return data


@router.put("/me/password")
async def update_my_password(
    request: Request,
    password_in: PasswordUpdate,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
) -> Any:
    """修改当前用户密码（同步解除强制改密标记并记录审计日志）"""
    if not verify_password(password_in.old_password, current_user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="原密码错误",
        )

    current_user.hashed_password = get_password_hash(password_in.new_password)
    current_user.must_change_password = False
    db.add(current_user)
    ip = request.client.host if request.client else None
    await iam_service.record_auth_audit(
        db,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        username=current_user.username,
        action="password_change",
        ip_address=ip,
        user_agent=request.headers.get("user-agent"),
        success=True,
        detail="用户自助修改密码",
    )
    await db.commit()
    return {"message": "密码修改成功"}


@router.get("/{user_id}", response_model=UserRead)
async def get_user(
    user_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
) -> UserRead:
    """获取同租户指定用户详情"""
    user = await iam_service.get_tenant_user(
        db,
        tenant_id=current_user.tenant_id,
        user_id=user_id,
        include_permissions=False,
    )
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")
    return user


@router.put("/{user_id}", response_model=UserRead)
async def update_user(
    user_id: UUID,
    user_update: UserUpdate,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("sys:user:edit")),
) -> UserRead:
    """更新同租户用户信息（收敛至 iam_service）"""
    return await iam_service.update_tenant_user(
        db,
        actor=current_user,
        user_id=user_id,
        update_data=user_update.model_dump(exclude_unset=True),
    )


@router.delete("/{user_id}")
async def delete_user(
    user_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("sys:user:delete")),
) -> dict[str, str]:
    """删除同租户用户（收敛至 iam_service）"""
    await iam_service.delete_tenant_user(db, actor=current_user, user_id=user_id)
    return {"message": "用户已删除", "id": str(user_id)}
