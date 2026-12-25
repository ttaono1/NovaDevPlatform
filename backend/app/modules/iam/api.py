"""
IAM 模块路由（/api/v1/iam/*）：个人中心、树形部门、外部身份联邦与安全审计日志
"""

from __future__ import annotations

import csv
import io
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import check_permission, get_current_active_user
from app.core.database import get_async_session
from app.models.user import User as UserModel
from app.modules.iam import identities as identity_service
from app.modules.iam import service as iam_service
from app.modules.iam.models import IAMDepartment, IAMLoginAudit, IAMUserIdentity

router = APIRouter()


# ============== Schemas ==============

class ProfileRead(BaseModel):
    id: uuid.UUID
    username: str
    email: str
    full_name: str | None = None
    avatar_url: str | None = None
    mobile: str | None = None
    job_title: str | None = None
    department_id: uuid.UUID | None = None
    department_name: str | None = None
    status: str = "active"
    is_active: bool = True
    is_superuser: bool = False
    must_change_password: bool = False
    last_login: datetime | None = None
    last_login_ip: str | None = None
    groups: list[dict[str, Any]] = Field(default_factory=list)


class ProfileUpdate(BaseModel):
    full_name: str | None = Field(None, max_length=100)
    email: EmailStr | None = None
    mobile: str | None = Field(None, max_length=32)
    job_title: str | None = Field(None, max_length=100)
    avatar_url: str | None = Field(None, max_length=500)


class DepartmentRead(BaseModel):
    id: uuid.UUID
    name: str
    code: str | None = None
    parent_id: uuid.UUID | None = None
    leader_id: uuid.UUID | None = None
    sort_order: int = 0
    is_active: bool = True
    created_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)


class DepartmentCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    code: str | None = Field(None, max_length=64)
    parent_id: uuid.UUID | None = None
    leader_id: uuid.UUID | None = None
    sort_order: int = 0


class DepartmentUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=100)
    code: str | None = Field(None, max_length=64)
    parent_id: uuid.UUID | None = None
    leader_id: uuid.UUID | None = None
    sort_order: int | None = None
    is_active: bool | None = None


class IdentityRead(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    provider: str
    external_id: str
    union_id: str | None = None
    external_user_id: str | None = None
    display_name: str | None = None
    bind_method: str = "manual"
    notify_enabled: bool = True
    extra_meta: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)


class IdentityUpsert(BaseModel):
    user_id: uuid.UUID
    provider: str = Field("feishu", max_length=32)
    external_id: str = Field(..., min_length=1, max_length=128)
    union_id: str | None = Field(None, max_length=128)
    external_user_id: str | None = Field(None, max_length=128)
    display_name: str | None = Field(None, max_length=100)
    notify_enabled: bool = True


class LoginAuditRead(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID | None = None
    username: str
    action: str
    ip_address: str | None = None
    user_agent: str | None = None
    success: bool
    detail: str | None = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class LoginAuditListResponse(BaseModel):
    items: list[LoginAuditRead]
    total: int


# ============== 个人中心 ==============

@router.get("/profile", response_model=ProfileRead)
async def get_my_profile(
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(get_current_active_user),
) -> ProfileRead:
    dept_name: str | None = None
    if current_user.department_id:
        dept = await db.get(IAMDepartment, current_user.department_id)
        if dept and dept.tenant_id == current_user.tenant_id:
            dept_name = dept.name
    return ProfileRead(
        id=current_user.id,
        username=current_user.username,
        email=current_user.email,
        full_name=current_user.full_name,
        avatar_url=current_user.avatar_url,
        mobile=current_user.mobile,
        job_title=current_user.job_title,
        department_id=current_user.department_id,
        department_name=dept_name,
        status=current_user.status or ("active" if current_user.is_active else "disabled"),
        is_active=current_user.is_active,
        is_superuser=current_user.is_superuser,
        must_change_password=bool(getattr(current_user, "must_change_password", False)),
        last_login=current_user.last_login,
        last_login_ip=getattr(current_user, "last_login_ip", None),
        groups=[{"id": str(g.id), "name": g.name, "group_code": g.group_code} for g in (current_user.groups or [])],
    )


@router.put("/profile", response_model=ProfileRead)
async def update_my_profile(
    payload: ProfileUpdate,
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(get_current_active_user),
) -> ProfileRead:
    data = payload.model_dump(exclude_unset=True)
    if "email" in data and data["email"] and data["email"] != current_user.email:
        dup = (
            await db.execute(
                select(UserModel).where(
                    UserModel.email == data["email"],
                    UserModel.id != current_user.id,
                )
            )
        ).scalars().first()
        if dup is not None:
            raise HTTPException(status_code=400, detail="该邮箱已被其他账号使用")

    for k, v in data.items():
        if hasattr(current_user, k):
            setattr(current_user, k, v)
    db.add(current_user)
    await db.commit()
    await db.refresh(current_user)
    return await get_my_profile(db=db, current_user=current_user)


@router.get("/profile/audits", response_model=LoginAuditListResponse)
async def list_my_login_audits(
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(get_current_active_user),
) -> LoginAuditListResponse:
    where = [
        IAMLoginAudit.tenant_id == current_user.tenant_id,
        IAMLoginAudit.user_id == current_user.id,
    ]
    total = (await db.execute(select(func.count()).select_from(IAMLoginAudit).where(*where))).scalar_one()
    rows = (
        await db.execute(
            select(IAMLoginAudit)
            .where(*where)
            .order_by(IAMLoginAudit.created_at.desc())
            .offset(skip)
            .limit(limit)
        )
    ).scalars().all()
    return LoginAuditListResponse(items=[LoginAuditRead.model_validate(r) for r in rows], total=total)


# ============== 树形部门 ==============

@router.get("/departments", response_model=list[DepartmentRead])
async def list_departments_api(
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(get_current_active_user),
) -> list[DepartmentRead]:
    rows = await iam_service.list_departments(db, tenant_id=current_user.tenant_id)
    return [DepartmentRead.model_validate(r) for r in rows]


@router.post("/departments", response_model=DepartmentRead, status_code=201)
async def create_department_api(
    payload: DepartmentCreate,
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(check_permission("sys:user:edit")),
) -> DepartmentRead:
    dept = await iam_service.create_department(
        db,
        tenant_id=current_user.tenant_id,
        name=payload.name,
        code=payload.code,
        parent_id=payload.parent_id,
        leader_id=payload.leader_id,
        sort_order=payload.sort_order,
    )
    return DepartmentRead.model_validate(dept)


@router.put("/departments/{dept_id}", response_model=DepartmentRead)
async def update_department_api(
    dept_id: uuid.UUID,
    payload: DepartmentUpdate,
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(check_permission("sys:user:edit")),
) -> DepartmentRead:
    dept = await iam_service.update_department(
        db,
        tenant_id=current_user.tenant_id,
        dept_id=dept_id,
        update_data=payload.model_dump(exclude_unset=True),
    )
    return DepartmentRead.model_validate(dept)


@router.delete("/departments/{dept_id}")
async def delete_department_api(
    dept_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(check_permission("sys:user:delete")),
) -> dict[str, str]:
    ok = await iam_service.delete_department(db, tenant_id=current_user.tenant_id, dept_id=dept_id)
    if not ok:
        raise HTTPException(status_code=404, detail="部门不存在")
    return {"status": "ok"}


# ============== 外部身份联邦 ==============

@router.get("/identities/me", response_model=list[IdentityRead])
async def list_my_identities(
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(get_current_active_user),
) -> list[IdentityRead]:
    rows = await identity_service.list_user_identities(
        db,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
    )
    return [IdentityRead.model_validate(r) for r in rows]


@router.get("/identities", response_model=list[IdentityRead])
async def list_tenant_identities(
    user_id: uuid.UUID | None = Query(None),
    provider: str | None = Query(None),
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(check_permission("sys:user:view")),
) -> list[IdentityRead]:
    rows = await identity_service.list_user_identities(
        db,
        tenant_id=current_user.tenant_id,
        user_id=user_id,
        provider=provider,
    )
    return [IdentityRead.model_validate(r) for r in rows]


@router.post("/identities", response_model=IdentityRead)
async def upsert_identity_api(
    payload: IdentityUpsert,
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(check_permission("sys:user:edit")),
) -> IdentityRead:
    try:
        rec = await identity_service.upsert_user_identity(
            db,
            tenant_id=current_user.tenant_id,
            user_id=payload.user_id,
            provider=payload.provider,
            external_id=payload.external_id,
            union_id=payload.union_id,
            external_user_id=payload.external_user_id,
            display_name=payload.display_name,
            notify_enabled=payload.notify_enabled,
        )
        return IdentityRead.model_validate(rec)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/identities/{identity_id}")
async def delete_identity_api(
    identity_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(check_permission("sys:user:edit")),
) -> dict[str, str]:
    ok = await identity_service.delete_user_identity(
        db,
        tenant_id=current_user.tenant_id,
        identity_id=identity_id,
    )
    if not ok:
        raise HTTPException(status_code=404, detail="外部身份绑定不存在")
    return {"status": "ok"}


# ============== 管理员登录与安全审计 ==============

@router.get("/audits", response_model=LoginAuditListResponse)
async def list_tenant_login_audits(
    username: str | None = Query(None),
    action: str | None = Query(None),
    success: bool | None = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(30, ge=1, le=200),
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(check_permission("sys:user:view")),
) -> LoginAuditListResponse:
    where = [IAMLoginAudit.tenant_id == current_user.tenant_id]
    if username:
        where.append(IAMLoginAudit.username.ilike(f"%{username.strip()}%"))
    if action:
        where.append(IAMLoginAudit.action == action.strip())
    if success is not None:
        where.append(IAMLoginAudit.success == success)
    total = (await db.execute(select(func.count()).select_from(IAMLoginAudit).where(*where))).scalar_one()
    rows = (
        await db.execute(
            select(IAMLoginAudit)
            .where(*where)
            .order_by(IAMLoginAudit.created_at.desc())
            .offset(skip)
            .limit(limit)
        )
    ).scalars().all()
    return LoginAuditListResponse(items=[LoginAuditRead.model_validate(r) for r in rows], total=total)


# ============== 账号批量导出（CSV，租户隔离） ==============


@router.get("/users/export")
async def export_tenant_users_csv(
    db: AsyncSession = Depends(get_async_session),
    current_user: UserModel = Depends(check_permission("sys:user:view")),
) -> StreamingResponse:
    """导出当前租户全部成员清单（UTF-8 BOM CSV，可直接用 Excel 打开）"""
    dept_rows = (
        await db.execute(select(IAMDepartment).where(IAMDepartment.tenant_id == current_user.tenant_id))
    ).scalars().all()
    dept_map = {d.id: d.name for d in dept_rows}

    users = (
        await db.execute(
            select(UserModel)
            .where(UserModel.tenant_id == current_user.tenant_id, UserModel.is_deleted == False)  # noqa: E712
            .options(selectinload(UserModel.groups))
            .order_by(UserModel.created_at.desc())
        )
    ).scalars().all()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        ["用户名", "姓名", "邮箱", "手机号", "所属部门", "岗位职衔", "职能团队", "账号状态", "超级管理员", "最近登录", "创建时间"]
    )
    for u in users:
        groups_str = ", ".join(g.name for g in (u.groups or []))
        writer.writerow(
            [
                u.username,
                u.full_name or "",
                u.email,
                u.mobile or "",
                dept_map.get(u.department_id, "") if u.department_id else "",
                u.job_title or "",
                groups_str,
                u.status or ("active" if u.is_active else "disabled"),
                "是" if u.is_superuser else "否",
                u.last_login.isoformat() if u.last_login else "",
                u.created_at.isoformat() if u.created_at else "",
            ]
        )

    csv_bytes = ("\ufeff" + buf.getvalue()).encode("utf-8")
    return StreamingResponse(
        io.BytesIO(csv_bytes),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="novadev_users.csv"'},
    )
