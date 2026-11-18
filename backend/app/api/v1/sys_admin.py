"""
用户与权限管理 API (RBAC)
"""

from typing import Any, List, Dict
from uuid import UUID
import pandas as pd
import io
from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File
from fastapi.responses import StreamingResponse
from sqlalchemy import select, delete, and_
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_async_session
from app.core.security import get_password_hash
from app.api.deps import get_current_superuser, get_current_active_user, check_permission
from app.models.user import User as UserModel
from app.models.sys_admin import Group as GroupModel, Permission as PermissionModel
from app.schemas.sys_admin import (
    User as UserSchema, UserCreate, UserUpdate,
    Group as GroupSchema, GroupCreate, GroupUpdate,
    Permission as PermissionSchema
)

router = APIRouter()


# ============== User Management ==============

@router.get("/users", response_model=List[UserSchema])
async def list_users(
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(check_permission("sys:user:view")),
) -> Any:
    """获取所有用户列表"""
    # print(f"DEBUG: list_users hit by {current_user.username}")
    result = await db.execute(
        select(UserModel).options(
            selectinload(UserModel.groups).selectinload(GroupModel.permissions),
            selectinload(UserModel.direct_permissions)
        ).order_by(UserModel.username.asc())
    )
    return result.scalars().all()


@router.post("/users", response_model=UserSchema)
async def create_user(
    user_in: UserCreate,
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(check_permission("sys:user:edit")),
) -> Any:
    """创建新用户"""
    # 检查用户名是否已存在
    result = await db.execute(select(UserModel).where(UserModel.username == user_in.username))
    if result.scalars().first():
        raise HTTPException(status_code=400, detail="Username already registered")

    # 检查邮箱是否已存在
    result = await db.execute(select(UserModel).where(UserModel.email == user_in.email))
    if result.scalars().first():
        raise HTTPException(status_code=400, detail="Email already registered")

    user = UserModel(
        username=user_in.username,
        email=user_in.email,
        full_name=user_in.full_name,
        hashed_password=get_password_hash(user_in.password),
        is_active=user_in.is_active,
        is_superuser=user_in.is_superuser,
    )
    
    # 关联组
    if user_in.group_ids:
        result = await db.execute(select(GroupModel).where(GroupModel.id.in_(user_in.group_ids)))
        user.groups = list(result.scalars().all())
    
    # 关联直接权限
    if user_in.direct_permission_ids:
        result = await db.execute(select(PermissionModel).where(PermissionModel.id.in_(user_in.direct_permission_ids)))
        user.direct_permissions = list(result.scalars().all())

    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


@router.put("/users/{user_id}", response_model=UserSchema)
async def update_user(
    user_id: UUID,
    user_in: UserUpdate,
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(check_permission("sys:user:edit")),
) -> Any:
    """更新用户信息"""
    result = await db.execute(
        select(UserModel).where(UserModel.id == user_id).options(
            selectinload(UserModel.groups),
            selectinload(UserModel.direct_permissions)
        )
    )
    user = result.scalars().first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    update_data = user_in.model_dump(exclude_unset=True)
    if "password" in update_data:
        user.hashed_password = get_password_hash(update_data.pop("password"))
    
    for field, value in update_data.items():
        if field not in ["group_ids", "direct_permission_ids"]:
            setattr(user, field, value)
    
    if user_in.group_ids is not None:
        result = await db.execute(select(GroupModel).where(GroupModel.id.in_(user_in.group_ids)))
        user.groups = list(result.scalars().all())
        
    if user_in.direct_permission_ids is not None:
        result = await db.execute(select(PermissionModel).where(PermissionModel.id.in_(user_in.direct_permission_ids)))
        user.direct_permissions = list(result.scalars().all())

    await db.commit()
    await db.refresh(user)
    return user


@router.delete("/users/{user_id}")
async def delete_user(
    user_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(check_permission("sys:user:delete")),
) -> Any:
    """删除用户"""
    result = await db.execute(select(UserModel).where(UserModel.id == user_id))
    user = result.scalars().first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    if user.username == "admin":
        raise HTTPException(status_code=400, detail="Cannot delete default admin")
    
    await db.delete(user)
    await db.commit()
    return {"message": "User deleted successfully"}


@router.get("/users/import-template")
async def download_import_template(
    current_user: UserModel = Depends(check_permission("sys:user:edit")),
):
    """
    下载用户导入模板 (Excel)
    """
    df = pd.DataFrame(columns=["用户名*", "姓名*", "邮箱*", "初始密码", "职能团队"])
    # 添加示例数据
    example_data = [
        ["zhangsan", "张三", "zhangsan@example.com", "AI-TestOps@2026", "开发组, 测试组"],
        ["lisi", "李四", "lisi@example.com", "", "产品组"]
    ]
    df = pd.concat([df, pd.DataFrame(example_data, columns=df.columns)], ignore_index=True)
    
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df.to_excel(writer, index=False, sheet_name='用户导入模板')
    
    output.seek(0)
    
    headers = {
        'Content-Disposition': 'attachment; filename="user_import_template.xlsx"'
    }
    return StreamingResponse(output, headers=headers, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


@router.post("/users/import")
async def import_users(
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(check_permission("sys:user:edit")),
):
    """
    从 Excel 批量导入用户
    """
    if not file.filename.endswith(('.xlsx', '.xls')):
         raise HTTPException(status_code=400, detail="Only Excel files are supported")
    
    try:
        contents = await file.read()
        df = pd.read_excel(io.BytesIO(contents))
        
        # 验证必要列
        required_cols = ["用户名*", "姓名*", "邮箱*"]
        for col in required_cols:
            if col not in df.columns:
                raise HTTPException(status_code=400, detail=f"Missing required column: {col}")
        
        # 预加载所有组以供名称匹配
        result = await db.execute(select(GroupModel))
        all_groups = {g.name: g for g in result.scalars().all()}
        
        results = {"success": 0, "failure": 0, "errors": []}
        
        for index, row in df.iterrows():
            row_num = index + 2 # Excel 行号从 2 开始
            
            # 处理 Pandas 的 NaN 值
            username = str(row["用户名*"]).strip() if not pd.isna(row.get("用户名*")) else ""
            full_name = str(row["姓名*"]).strip() if not pd.isna(row.get("姓名*")) else ""
            email = str(row["邮箱*"]).strip() if not pd.isna(row.get("邮箱*")) else ""
            
            # 密码处理：如果是空则用默认
            raw_pwd = row.get("初始密码")
            if pd.isna(raw_pwd) or str(raw_pwd).strip() == "":
                password = "AI-TestOps@2026"
            else:
                password = str(raw_pwd).strip()
                
            group_names = str(row.get("职能团队", "")).strip() if not pd.isna(row.get("职能团队")) else ""
            
            if not username or not full_name or not email:
                results["failure"] += 1
                results["errors"].append(f"Row {row_num}: Username, Name, and Email are required")
                continue
            
            # 查重
            user_check = await db.execute(select(UserModel).where(
                (UserModel.username == username) | (UserModel.email == email)
            ))
            if user_check.scalars().first():
                results["failure"] += 1
                results["errors"].append(f"Row {row_num}: Username or Email already exists")
                continue
            
            # 创建用户
            new_user = UserModel(
                username=username,
                full_name=full_name,
                email=email,
                hashed_password=get_password_hash(password),
                is_active=True,
                is_superuser=False
            )
            
            # 处理组关联
            if group_names:
                # 兼容中英文逗号
                names = [n.strip() for n in group_names.replace('，', ',').split(',')]
                user_groups = []
                for g_name in names:
                    if g_name in all_groups:
                        user_groups.append(all_groups[g_name])
                new_user.groups = user_groups
            
            db.add(new_user)
            results["success"] += 1
            
        await db.commit()
        return results
        
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"Import failed: {str(e)}")


# ============== Group Management ==============

@router.get("/groups", response_model=List[GroupSchema])
async def list_groups(
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(check_permission("sys:group:view")),
) -> Any:
    """获取所有组列表"""
    result = await db.execute(select(GroupModel).options(selectinload(GroupModel.permissions)))
    return result.scalars().all()


@router.post("/groups", response_model=GroupSchema)
async def create_group(
    group_in: GroupCreate,
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(check_permission("sys:group:edit")),
) -> Any:
    """创建组"""
    group = GroupModel(
        name=group_in.name,
        group_code=group_in.group_code,
        description=group_in.description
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
    """更新组"""
    result = await db.execute(
        select(GroupModel).where(GroupModel.id == group_id).options(selectinload(GroupModel.permissions))
    )
    group = result.scalars().first()
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")
    
    update_data = group_in.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        if field != "permission_ids":
            setattr(group, field, value)
            
    if group_in.permission_ids is not None:
        print(f"DEBUG RBAC: Updating group {group.name} with perms: {group_in.permission_ids}")
        result = await db.execute(select(PermissionModel).where(PermissionModel.id.in_(group_in.permission_ids)))
        perms = list(result.scalars().all())
        print(f"DEBUG RBAC: Found {len(perms)} permissions in DB for those IDs")
        group.permissions = perms
        
    await db.commit()
    await db.refresh(group)
    print(f"DEBUG RBAC: Group {group.name} now has perms: {[p.code for p in group.permissions]}")
    return group


@router.delete("/groups/{group_id}")
async def delete_group(
    group_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(check_permission("sys:group:delete")),
) -> Any:
    """删除组"""
    result = await db.execute(select(GroupModel).where(GroupModel.id == group_id))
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
        # 检查是否已存在 (按 code 且同租户)
        stmt = select(GroupModel).where(
            and_(
                GroupModel.group_code == g_data["group_code"],
                GroupModel.tenant_id == current_user.tenant_id
            )
        )
        result = await db.execute(stmt)
        existing = result.scalars().first()
        
        if not existing:
            new_group = GroupModel(
                name=g_data["name"],
                group_code=g_data["group_code"],
                description=g_data["description"],
                tenant_id=current_user.tenant_id
            )
            db.add(new_group)
            results.append(new_group)
        else:
            results.append(existing)
            
    await db.commit()

    # QA 组默认授予「测试空间编辑」权限(接口测试整改:测试人员可编辑测试空间)。
    # 单独查一次带 permissions 预加载的 QA 组,避免异步下懒加载关系抛 MissingGreenlet。
    test_edit_perm = (
        await db.execute(
            select(PermissionModel).where(PermissionModel.code == "api:asset:test:edit")
        )
    ).scalars().first()
    if test_edit_perm is not None:
        qa_stmt = (
            select(GroupModel)
            .where(
                and_(
                    GroupModel.group_code == "QA",
                    GroupModel.tenant_id == current_user.tenant_id,
                )
            )
            .options(selectinload(GroupModel.permissions))
        )
        qa_group = (await db.execute(qa_stmt)).scalars().first()
        if qa_group is not None and test_edit_perm not in qa_group.permissions:
            qa_group.permissions.append(test_edit_perm)
            await db.commit()

    # 刷新所有对象以确保字段已加载用于响应序列化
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
