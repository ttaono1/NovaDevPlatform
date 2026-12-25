"""
用户与权限管理 API (RBAC — Phase 2A 全链路 tenant_id 隔离 + 账号生命周期操作)
"""

from __future__ import annotations

import io
from typing import Any, List
from uuid import UUID

import pandas as pd
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import check_permission, get_current_active_user, get_current_superuser
from app.core.database import get_async_session
from app.core.security import get_password_hash
from app.models.sys_admin import Group as GroupModel, Permission as PermissionModel
from app.models.user import User as UserModel
from app.modules.iam import service as iam_service
from app.schemas.sys_admin import (
    Group as GroupSchema,
    GroupCreate,
    GroupUpdate,
    Permission as PermissionSchema,
    User as UserSchema,
    UserCreate,
    UserUpdate,
)

router = APIRouter()


class AdminResetPasswordRequest(BaseModel):
    new_password: str = Field(..., min_length=6, max_length=100)
    must_change_password: bool = True


class AdminOffboardRequest(BaseModel):
    handover_to_user_id: UUID | None = None
    reason: str = Field("", max_length=300)


# ============== User Management ==============

@router.get("/users", response_model=List[UserSchema])
async def list_users(
    status_filter: str | None = None,
    department_id: UUID | None = None,
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(check_permission("sys:user:view")),
) -> Any:
    """获取当前租户所有用户列表（强制 tenant_id 与软删隔离）"""
    return await iam_service.list_tenant_users(
        db,
        tenant_id=current_user.tenant_id,
        status_filter=status_filter,
        department_id=department_id,
        include_permissions=True,
    )


@router.post("/users", response_model=UserSchema)
async def create_user(
    user_in: UserCreate,
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(check_permission("sys:user:edit")),
) -> Any:
    """创建同租户新用户"""
    return await iam_service.create_tenant_user(
        db,
        actor=current_user,
        username=user_in.username,
        email=user_in.email,
        password=user_in.password,
        full_name=user_in.full_name,
        mobile=user_in.mobile,
        job_title=user_in.job_title,
        department_id=user_in.department_id,
        is_active=user_in.is_active,
        is_superuser=user_in.is_superuser,
        status_val=user_in.status,
        must_change_password=user_in.must_change_password,
        group_ids=user_in.group_ids,
        direct_permission_ids=user_in.direct_permission_ids,
    )


@router.put("/users/{user_id}", response_model=UserSchema)
async def update_user(
    user_id: UUID,
    user_in: UserUpdate,
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(check_permission("sys:user:edit")),
) -> Any:
    """更新同租户用户信息"""
    return await iam_service.update_tenant_user(
        db,
        actor=current_user,
        user_id=user_id,
        update_data=user_in.model_dump(exclude_unset=True),
        group_ids=user_in.group_ids,
        direct_permission_ids=user_in.direct_permission_ids,
    )


@router.post("/users/{user_id}/reset-password")
async def reset_user_password_api(
    user_id: UUID,
    payload: AdminResetPasswordRequest,
    request: Request,
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(check_permission("sys:user:edit")),
) -> Any:
    """管理员一键重置用户密码并强制现有会话失效"""
    ip = request.client.host if request.client else None
    await iam_service.reset_user_password(
        db,
        actor=current_user,
        user_id=user_id,
        new_password=payload.new_password,
        must_change_password=payload.must_change_password,
        ip_address=ip,
    )
    return {"status": "ok", "message": "密码已重置，该用户需使用新密码重新登录"}


@router.post("/users/{user_id}/force-logout")
async def force_logout_user_api(
    user_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(check_permission("sys:user:edit")),
) -> Any:
    """管理员强制踢下线（多 Worker Redis 实时生效）"""
    ip = request.client.host if request.client else None
    return await iam_service.force_logout_user(
        db,
        actor=current_user,
        user_id=user_id,
        ip_address=ip,
    )


@router.post("/users/{user_id}/offboard")
async def offboard_user_api(
    user_id: UUID,
    payload: AdminOffboardRequest,
    request: Request,
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(check_permission("sys:user:edit")),
) -> Any:
    """账号离职交接与资源回收闭环（停用+踢下线+发布 UserOffboardedEvent）"""
    ip = request.client.host if request.client else None
    return await iam_service.offboard_user(
        db,
        actor=current_user,
        user_id=user_id,
        handover_to_user_id=payload.handover_to_user_id,
        reason=payload.reason,
        ip_address=ip,
    )


@router.delete("/users/{user_id}")
async def delete_user(
    user_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(check_permission("sys:user:delete")),
) -> Any:
    """删除同租户用户"""
    await iam_service.delete_tenant_user(db, actor=current_user, user_id=user_id)
    return {"message": "User deleted successfully"}


@router.get("/users/import-template")
async def download_import_template(
    current_user: UserModel = Depends(check_permission("sys:user:edit")),
):
    """下载用户导入模板 (Excel)"""
    df = pd.DataFrame(columns=["用户名*", "姓名*", "邮箱*", "初始密码", "职能团队"])
    example_data = [
        ["zhangsan", "张三", "zhangsan@example.com", "NovaDev@2026", "开发组, 测试组"],
        ["lisi", "李四", "lisi@example.com", "", "产品组"],
    ]
    df = pd.concat([df, pd.DataFrame(example_data, columns=df.columns)], ignore_index=True)

    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="用户导入模板")
    output.seek(0)

    headers = {"Content-Disposition": 'attachment; filename="user_import_template.xlsx"'}
    return StreamingResponse(
        output,
        headers=headers,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@router.post("/users/import")
async def import_users(
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(check_permission("sys:user:edit")),
):
    """从 Excel 批量导入同租户用户"""
    if not file.filename or not file.filename.endswith((".xlsx", ".xls")):
        raise HTTPException(status_code=400, detail="Only Excel files are supported")

    try:
        contents = await file.read()
        df = pd.read_excel(io.BytesIO(contents))

        required_cols = ["用户名*", "姓名*", "邮箱*"]
        for col in required_cols:
            if col not in df.columns:
                raise HTTPException(status_code=400, detail=f"Missing required column: {col}")

        # 仅加载当前租户职能组
        result = await db.execute(select(GroupModel).where(GroupModel.tenant_id == current_user.tenant_id))
        all_groups = {g.name: g for g in result.scalars().all()}

        results: dict[str, Any] = {"success": 0, "failure": 0, "errors": []}

        for index, row in df.iterrows():
            row_num = index + 2
            username = str(row["用户名*"]).strip() if not pd.isna(row.get("用户名*")) else ""
            full_name = str(row["姓名*"]).strip() if not pd.isna(row.get("姓名*")) else ""
            email = str(row["邮箱*"]).strip() if not pd.isna(row.get("邮箱*")) else ""

            raw_pwd = row.get("初始密码")
            password = "NovaDev@2026" if (pd.isna(raw_pwd) or str(raw_pwd).strip() == "") else str(raw_pwd).strip()
            group_names = str(row.get("职能团队", "")).strip() if not pd.isna(row.get("职能团队")) else ""

            if not username or not full_name or not email:
                results["failure"] += 1
                results["errors"].append(f"Row {row_num}: Username, Name, and Email are required")
                continue

            user_check = await db.execute(
                select(UserModel).where((UserModel.username == username) | (UserModel.email == email))
            )
            if user_check.scalars().first():
                results["failure"] += 1
                results["errors"].append(f"Row {row_num}: Username or Email already exists")
                continue

            new_user = UserModel(
                tenant_id=current_user.tenant_id,
                username=username,
                full_name=full_name,
                email=email,
                hashed_password=get_password_hash(password),
                is_active=True,
                status="active",
                is_superuser=False,
            )

            if group_names:
                names = [n.strip() for n in group_names.replace("，", ",").split(",")]
                new_user.groups = [all_groups[g_name] for g_name in names if g_name in all_groups]

            db.add(new_user)
            results["success"] += 1

        await db.commit()
        return results
    except HTTPException:
        raise
    except Exception as exc:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"Import failed: {str(exc)}") from exc


# ============== Group Management (严格 tenant_id 隔离) ==============

@router.get("/groups", response_model=List[GroupSchema])
async def list_groups(
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(check_permission("sys:group:view")),
) -> Any:
    """获取当前租户全部职能组"""
    result = await db.execute(
        select(GroupModel)
        .where(GroupModel.tenant_id == current_user.tenant_id)
        .options(selectinload(GroupModel.permissions))
    )
    return result.scalars().all()


@router.post("/groups", response_model=GroupSchema)
async def create_group(
    group_in: GroupCreate,
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(check_permission("sys:group:edit")),
) -> Any:
    """创建同租户职能组"""
    group = GroupModel(
        tenant_id=current_user.tenant_id,
        name=group_in.name,
        group_code=group_in.group_code,
        description=group_in.description,
    )
    if group_in.permission_ids:
        result = await db.execute(select(PermissionModel).where(PermissionModel.id.in_(group_in.permission_ids)))
        group.permissions = list(result.scalars().all())

    db.add(group)
    await db.commit()
    await db.refresh(group)
    return group


@router.put("/groups/{group_id}", response_model=GroupSchema)
async def update_group(
    group_id: UUID,
    group_in: GroupUpdate,
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(check_permission("sys:group:edit")),
) -> Any:
    """更新同租户职能组"""
    result = await db.execute(
        select(GroupModel)
        .where(GroupModel.id == group_id, GroupModel.tenant_id == current_user.tenant_id)
        .options(selectinload(GroupModel.permissions))
    )
    group = result.scalars().first()
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")

    update_data = group_in.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        if field != "permission_ids":
            setattr(group, field, value)

    if group_in.permission_ids is not None:
        result = await db.execute(select(PermissionModel).where(PermissionModel.id.in_(group_in.permission_ids)))
        group.permissions = list(result.scalars().all())

    await db.commit()
    await db.refresh(group)
    return group


@router.delete("/groups/{group_id}")
async def delete_group(
    group_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(check_permission("sys:group:delete")),
) -> Any:
    """删除同租户职能组"""
    result = await db.execute(
        select(GroupModel).where(GroupModel.id == group_id, GroupModel.tenant_id == current_user.tenant_id)
    )
    group = result.scalars().first()
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")

    await db.delete(group)
    await db.commit()
    return {"message": "Group deleted successfully"}


@router.post("/groups/init", response_model=List[GroupSchema])
async def init_groups(
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(get_current_superuser),
) -> Any:
    """初始化核心职能组 (DEV, QA, BA, PM)"""
    default_groups = [
        {"name": "开发组", "group_code": "DEV", "description": "负责系统开发与单元测试"},
        {"name": "测试组", "group_code": "QA", "description": "负责系统质量保证与自动化测试"},
        {"name": "产品组", "group_code": "BA", "description": "负责需求分析与产品规划"},
        {"name": "项目管理组", "group_code": "PM", "description": "负责项目执行、进度管理与团队协调"},
    ]

    results = []
    for g_data in default_groups:
        stmt = select(GroupModel).where(
            and_(
                GroupModel.group_code == g_data["group_code"],
                GroupModel.tenant_id == current_user.tenant_id,
            )
        )
        existing = (await db.execute(stmt)).scalars().first()
        if not existing:
            new_group = GroupModel(
                name=g_data["name"],
                group_code=g_data["group_code"],
                description=g_data["description"],
                tenant_id=current_user.tenant_id,
            )
            db.add(new_group)
            results.append(new_group)
        else:
            results.append(existing)

    await db.commit()

    test_edit_perm = (
        await db.execute(select(PermissionModel).where(PermissionModel.code == "api:asset:test:edit"))
    ).scalars().first()
    if test_edit_perm is not None:
        qa_group = (
            await db.execute(
                select(GroupModel)
                .where(
                    and_(
                        GroupModel.group_code == "QA",
                        GroupModel.tenant_id == current_user.tenant_id,
                    )
                )
                .options(selectinload(GroupModel.permissions))
            )
        ).scalars().first()
        if qa_group is not None and test_edit_perm not in qa_group.permissions:
            qa_group.permissions.append(test_edit_perm)
            await db.commit()

    for group in results:
        await db.refresh(group)

    return results


# ============== Permission List ==============

@router.get("/permissions", response_model=List[PermissionSchema])
async def list_permissions(
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(get_current_active_user),
) -> Any:
    """获取所有可用权限列表"""
    result = await db.execute(select(PermissionModel))
    return result.scalars().all()
