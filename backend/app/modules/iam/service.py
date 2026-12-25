"""
IAM 核心领域服务（账号全生命周期、组织部门、安全审计与离职交接）

扁平 3 层原则：所有 `/users`、`/sys/users` 与 `/iam/*` 统一收敛到此服务，消除重复 CRUD。
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.event_bus import event_bus
from app.core.security import get_password_hash
from app.models.sys_admin import Group as GroupModel, Permission as PermissionModel
from app.models.user import User as UserModel
from app.modules.iam.events import UserOffboardedEvent
from app.modules.iam.models import IAMDepartment, IAMLoginAudit
from app.modules.iam.token_store import clear_login_failures, revoke_all_user_tokens

logger = logging.getLogger(__name__)

VALID_USER_STATUSES = {"active", "disabled", "locked", "offboarded"}
_PROTECTED_UPDATE_FIELDS = frozenset({
    "id",
    "tenant_id",
    "hashed_password",
    "is_deleted",
    "deleted_at",
    "group_ids",
    "direct_permission_ids",
})


def _assert_can_manage_target(actor: UserModel, target: UserModel, action_desc: str) -> None:
    """严防非超管对超级管理员或内置 admin 执行改密/踢下线/编辑/离职/删除操作"""
    if (bool(target.is_superuser) or target.username == "admin") and not bool(actor.is_superuser):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"仅超级管理员可{action_desc}超级管理员账号",
        )


async def _assert_department_in_tenant(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    department_id: uuid.UUID | None,
) -> None:
    """校验部门存在且归属当前租户，禁止跨租户绑定部门"""
    if department_id is None:
        return
    dept = (
        await db.execute(
            select(IAMDepartment).where(
                IAMDepartment.id == department_id,
                IAMDepartment.tenant_id == tenant_id,
            )
        )
    ).scalars().first()
    if dept is None:
        raise HTTPException(status_code=400, detail="指定部门不存在或不属于当前租户")


async def record_auth_audit(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    username: str,
    action: str,
    user_id: uuid.UUID | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
    success: bool = True,
    detail: str | None = None,
    auto_commit: bool = False,
) -> IAMLoginAudit:
    rec = IAMLoginAudit(
        tenant_id=tenant_id,
        user_id=user_id,
        username=(username or "")[:100],
        action=action[:40],
        ip_address=(ip_address or "")[:64] or None,
        user_agent=(user_agent or "")[:300] or None,
        success=success,
        detail=(detail or "")[:500] or None,
    )
    db.add(rec)
    if auto_commit:
        await db.commit()
    return rec


async def list_tenant_users(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    skip: int = 0,
    limit: int = 1000,
    status_filter: str | None = None,
    department_id: uuid.UUID | None = None,
    include_permissions: bool = False,
) -> list[UserModel]:
    stmt = select(UserModel).where(
        UserModel.tenant_id == tenant_id,
        UserModel.is_deleted == False,  # noqa: E712
    )
    if status_filter:
        stmt = stmt.where(UserModel.status == status_filter)
    if department_id is not None:
        stmt = stmt.where(UserModel.department_id == department_id)
    if include_permissions:
        stmt = stmt.options(
            selectinload(UserModel.groups).selectinload(GroupModel.permissions),
            selectinload(UserModel.direct_permissions),
        )
    else:
        stmt = stmt.options(selectinload(UserModel.groups))
    stmt = stmt.order_by(UserModel.username.asc()).offset(skip).limit(limit)
    return list((await db.execute(stmt)).scalars().all())


async def get_tenant_user(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    include_permissions: bool = True,
) -> UserModel | None:
    stmt = select(UserModel).where(
        UserModel.id == user_id,
        UserModel.tenant_id == tenant_id,
        UserModel.is_deleted == False,  # noqa: E712
    )
    if include_permissions:
        stmt = stmt.options(
            selectinload(UserModel.groups).selectinload(GroupModel.permissions),
            selectinload(UserModel.direct_permissions),
        )
    else:
        stmt = stmt.options(selectinload(UserModel.groups))
    return (await db.execute(stmt)).scalars().first()


async def create_tenant_user(
    db: AsyncSession,
    *,
    actor: UserModel,
    username: str,
    email: str,
    password: str,
    full_name: str | None = None,
    mobile: str | None = None,
    job_title: str | None = None,
    department_id: uuid.UUID | None = None,
    is_active: bool = True,
    is_superuser: bool = False,
    status_val: str | None = None,
    must_change_password: bool = False,
    group_ids: list[uuid.UUID] | None = None,
    direct_permission_ids: list[uuid.UUID] | None = None,
) -> UserModel:
    if is_superuser and not bool(actor.is_superuser):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="仅超级管理员可创建超级管理员账号")
    if (await db.execute(select(UserModel).where(UserModel.username == username))).scalars().first():
        raise HTTPException(status_code=400, detail="用户名已存在")
    if (await db.execute(select(UserModel).where(UserModel.email == email))).scalars().first():
        raise HTTPException(status_code=400, detail="邮箱已注册")
    await _assert_department_in_tenant(db, tenant_id=actor.tenant_id, department_id=department_id)

    resolved_status = status_val if status_val in VALID_USER_STATUSES else ("active" if is_active else "disabled")
    user = UserModel(
        tenant_id=actor.tenant_id,
        username=username,
        email=email,
        full_name=full_name,
        mobile=mobile,
        job_title=job_title,
        department_id=department_id,
        hashed_password=get_password_hash(password),
        is_active=(resolved_status == "active"),
        status=resolved_status,
        must_change_password=must_change_password,
        is_superuser=is_superuser,
    )

    if group_ids:
        res = await db.execute(
            select(GroupModel).where(
                GroupModel.id.in_(group_ids),
                GroupModel.tenant_id == actor.tenant_id,
            )
        )
        user.groups = list(res.scalars().all())

    if direct_permission_ids:
        res = await db.execute(select(PermissionModel).where(PermissionModel.id.in_(direct_permission_ids)))
        user.direct_permissions = list(res.scalars().all())

    db.add(user)
    await db.commit()
    reloaded = await get_tenant_user(db, tenant_id=actor.tenant_id, user_id=user.id, include_permissions=True)
    return reloaded or user


async def update_tenant_user(
    db: AsyncSession,
    *,
    actor: UserModel,
    user_id: uuid.UUID,
    update_data: dict[str, Any],
    group_ids: list[uuid.UUID] | None = None,
    direct_permission_ids: list[uuid.UUID] | None = None,
) -> UserModel:
    user = await get_tenant_user(db, tenant_id=actor.tenant_id, user_id=user_id, include_permissions=True)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")

    _assert_can_manage_target(actor, user, "编辑")

    data = dict(update_data)
    if "is_superuser" in data:
        req_super = bool(data["is_superuser"])
        if not bool(actor.is_superuser):
            if req_super or req_super != bool(user.is_superuser):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="仅超级管理员可授予或修改超级管理员身份",
                )
            data.pop("is_superuser", None)
        elif user.username == "admin" and not req_super:
            raise HTTPException(status_code=400, detail="不能取消内置超级管理员身份")

    if "department_id" in data and data["department_id"] is not None:
        await _assert_department_in_tenant(db, tenant_id=actor.tenant_id, department_id=data["department_id"])

    should_revoke = False

    if "password" in data:
        pwd = data.pop("password")
        if pwd:
            user.hashed_password = get_password_hash(pwd)
            should_revoke = True

    if "status" in data and data["status"] is not None:
        new_st = str(data["status"])
        if new_st not in VALID_USER_STATUSES:
            raise HTTPException(status_code=400, detail=f"非法账号状态: {new_st}")
        if user.username == "admin" and new_st != "active":
            raise HTTPException(status_code=400, detail="不能停用内置超级管理员账号")
        user.status = new_st
        user.is_active = new_st == "active"
        if new_st != "active":
            should_revoke = True
        else:
            await clear_login_failures(user.username)
        data.pop("status")
        data.pop("is_active", None)
    elif "is_active" in data and data["is_active"] is not None:
        active_flag = bool(data.pop("is_active"))
        if user.username == "admin" and not active_flag:
            raise HTTPException(status_code=400, detail="不能停用内置超级管理员账号")
        user.is_active = active_flag
        user.status = "active" if active_flag else ("offboarded" if user.status == "offboarded" else "disabled")
        if not active_flag:
            should_revoke = True
        else:
            await clear_login_failures(user.username)

    for field, value in data.items():
        if field not in _PROTECTED_UPDATE_FIELDS and hasattr(user, field):
            setattr(user, field, value)

    if group_ids is not None:
        res = await db.execute(
            select(GroupModel).where(
                GroupModel.id.in_(group_ids),
                GroupModel.tenant_id == actor.tenant_id,
            )
        )
        user.groups = list(res.scalars().all())

    if direct_permission_ids is not None:
        res = await db.execute(select(PermissionModel).where(PermissionModel.id.in_(direct_permission_ids)))
        user.direct_permissions = list(res.scalars().all())

    await db.commit()
    if should_revoke:
        await revoke_all_user_tokens(user.id)

    reloaded = await get_tenant_user(db, tenant_id=actor.tenant_id, user_id=user.id, include_permissions=True)
    return reloaded or user


async def reset_user_password(
    db: AsyncSession,
    *,
    actor: UserModel,
    user_id: uuid.UUID,
    new_password: str,
    must_change_password: bool = True,
    ip_address: str | None = None,
) -> UserModel:
    user = await get_tenant_user(db, tenant_id=actor.tenant_id, user_id=user_id, include_permissions=True)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    _assert_can_manage_target(actor, user, "重置密码")
    if len(new_password or "") < 6:
        raise HTTPException(status_code=400, detail="新密码长度至少为 6 位")

    user.hashed_password = get_password_hash(new_password)
    user.must_change_password = bool(must_change_password)
    if user.status == "locked":
        user.status = "active"
        user.is_active = True
    await record_auth_audit(
        db,
        tenant_id=actor.tenant_id,
        user_id=user.id,
        username=user.username,
        action="password_reset",
        ip_address=ip_address,
        success=True,
        detail=f"由管理员 {actor.username} 重置密码",
    )
    await db.commit()
    await clear_login_failures(user.username)
    await revoke_all_user_tokens(user.id)
    return user


async def force_logout_user(
    db: AsyncSession,
    *,
    actor: UserModel,
    user_id: uuid.UUID,
    ip_address: str | None = None,
) -> dict[str, Any]:
    user = await get_tenant_user(db, tenant_id=actor.tenant_id, user_id=user_id, include_permissions=False)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    _assert_can_manage_target(actor, user, "强制踢下线")
    revoked = await revoke_all_user_tokens(user.id)
    await record_auth_audit(
        db,
        tenant_id=actor.tenant_id,
        user_id=user.id,
        username=user.username,
        action="force_logout",
        ip_address=ip_address,
        success=True,
        detail=f"由管理员 {actor.username} 强制踢下线",
        auto_commit=True,
    )
    return {"status": "ok", "user_id": str(user.id), "revoked": revoked}


async def offboard_user(
    db: AsyncSession,
    *,
    actor: UserModel,
    user_id: uuid.UUID,
    handover_to_user_id: uuid.UUID | None = None,
    reason: str = "",
    ip_address: str | None = None,
) -> dict[str, Any]:
    """
    账号离职交接与资源回收闭环：
    1. 将账号置为 status='offboarded'、is_active=False、记录 offboarded_at；
    2. 写入安全审计日志并 commit；
    3. 全量吊销该用户所有 JWT 会话（多 Worker 实时失效）；
    4. 发布纯快照 UserOffboardedEvent，交由 work_items（缺陷自动转派与通知）与 ai_platform（吊销 API Key / MCP Token）解耦处理。
    """
    user = await get_tenant_user(db, tenant_id=actor.tenant_id, user_id=user_id, include_permissions=False)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    _assert_can_manage_target(actor, user, "办理离职")
    if user.username == "admin":
        raise HTTPException(status_code=400, detail="不能对内置超级管理员执行离职处理")
    if user.id == actor.id:
        raise HTTPException(status_code=400, detail="不能对自己执行离职处理")

    handover_user: UserModel | None = None
    if handover_to_user_id is not None:
        if handover_to_user_id == user.id:
            raise HTTPException(status_code=400, detail="交接人不能为离职人本人")
        handover_user = await get_tenant_user(
            db, tenant_id=actor.tenant_id, user_id=handover_to_user_id, include_permissions=False
        )
        if handover_user is None or not handover_user.is_active:
            raise HTTPException(status_code=400, detail="指定交接人不存在或未激活")

    user.status = "offboarded"
    user.is_active = False
    user.offboarded_at = datetime.now(timezone.utc)

    detail_msg = f"由管理员 {actor.username} 办理离职"
    if handover_user is not None:
        detail_msg += f"，工作交接给 {handover_user.full_name or handover_user.username}"
    if reason:
        detail_msg += f"（原因：{reason}）"

    await record_auth_audit(
        db,
        tenant_id=actor.tenant_id,
        user_id=user.id,
        username=user.username,
        action="offboard",
        ip_address=ip_address,
        success=True,
        detail=detail_msg,
    )
    await db.commit()

    # 强制吊销所有在线会话
    await revoke_all_user_tokens(user.id)

    # 事务提交后发布纯快照领域事件
    evt = UserOffboardedEvent(
        tenant_id=actor.tenant_id,
        user_id=user.id,
        username=user.username,
        full_name=user.full_name,
        actor_id=actor.id,
        actor_name=actor.full_name or actor.username,
        handover_to_user_id=handover_to_user_id,
        reason=reason,
    )
    await event_bus.publish(evt)

    return {
        "status": "ok",
        "user_id": str(user.id),
        "username": user.username,
        "handover_to_user_id": str(handover_to_user_id) if handover_to_user_id else None,
        "offboarded_at": user.offboarded_at.isoformat() if user.offboarded_at else None,
    }


async def delete_tenant_user(
    db: AsyncSession,
    *,
    actor: UserModel,
    user_id: uuid.UUID,
) -> None:
    user = await get_tenant_user(db, tenant_id=actor.tenant_id, user_id=user_id, include_permissions=False)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    _assert_can_manage_target(actor, user, "删除")
    if user.username == "admin":
        raise HTTPException(status_code=400, detail="不能删除内置管理员")
    await revoke_all_user_tokens(user.id)
    await db.delete(user)
    await db.commit()


# ============== 树形部门管理 ==============

async def list_departments(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
) -> list[IAMDepartment]:
    stmt = (
        select(IAMDepartment)
        .where(IAMDepartment.tenant_id == tenant_id)
        .order_by(IAMDepartment.sort_order.asc(), IAMDepartment.created_at.asc())
    )
    return list((await db.execute(stmt)).scalars().all())


async def create_department(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    name: str,
    code: str | None = None,
    parent_id: uuid.UUID | None = None,
    leader_id: uuid.UUID | None = None,
    sort_order: int = 0,
) -> IAMDepartment:
    if parent_id is not None:
        parent = (
            await db.execute(
                select(IAMDepartment).where(
                    IAMDepartment.id == parent_id,
                    IAMDepartment.tenant_id == tenant_id,
                )
            )
        ).scalars().first()
        if parent is None:
            raise HTTPException(status_code=400, detail="上级部门不存在")
    dept = IAMDepartment(
        tenant_id=tenant_id,
        name=name.strip(),
        code=code.strip() if code else None,
        parent_id=parent_id,
        leader_id=leader_id,
        sort_order=sort_order,
    )
    db.add(dept)
    await db.commit()
    await db.refresh(dept)
    return dept


async def update_department(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    dept_id: uuid.UUID,
    update_data: dict[str, Any],
) -> IAMDepartment:
    dept = (
        await db.execute(
            select(IAMDepartment).where(
                IAMDepartment.id == dept_id,
                IAMDepartment.tenant_id == tenant_id,
            )
        )
    ).scalars().first()
    if dept is None:
        raise HTTPException(status_code=404, detail="部门不存在")

    if "parent_id" in update_data and update_data["parent_id"] is not None:
        new_parent_id = update_data["parent_id"]
        if new_parent_id == dept.id:
            raise HTTPException(status_code=400, detail="不能将部门自身设为上级部门")
        # 环路与租户归属检测：验证上级部门存在且属于当前租户，并防止形成循环引用
        all_depts = {d.id: d.parent_id for d in await list_departments(db, tenant_id=tenant_id)}
        if new_parent_id not in all_depts:
            raise HTTPException(status_code=400, detail="上级部门不存在或不属于当前租户")
        cur = new_parent_id
        visited: set[uuid.UUID] = {dept.id}
        while cur is not None:
            if cur in visited:
                raise HTTPException(status_code=400, detail="上级部门设置会导致循环层级")
            visited.add(cur)
            cur = all_depts.get(cur)

    for k, v in update_data.items():
        if hasattr(dept, k):
            setattr(dept, k, v)
    await db.commit()
    await db.refresh(dept)
    return dept


async def delete_department(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    dept_id: uuid.UUID,
) -> bool:
    dept = (
        await db.execute(
            select(IAMDepartment).where(
                IAMDepartment.id == dept_id,
                IAMDepartment.tenant_id == tenant_id,
            )
        )
    ).scalars().first()
    if dept is None:
        return False
    await db.delete(dept)
    await db.commit()
    return True


__all__ = [
    "VALID_USER_STATUSES",
    "record_auth_audit",
    "list_tenant_users",
    "get_tenant_user",
    "create_tenant_user",
    "update_tenant_user",
    "reset_user_password",
    "force_logout_user",
    "offboard_user",
    "delete_tenant_user",
    "list_departments",
    "create_department",
    "update_department",
    "delete_department",
]
