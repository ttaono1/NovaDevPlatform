"""
知识库五层纵深权限统一裁决器（L2 空间角色 + L3 目录/单文档 ACL 覆写与祖先路径继承 + 权限模拟器）

铁律：
1. 个人空间严格私有，仅 owner 可见（管理员与超管也不在列表中窥探他人未分享个人空间）；
2. 多主体授权按最高角色 MAX(role_rank) 合并（user / department 含下级 / group）；
3. `edit_restricted`（页面编辑保护锁）：读/评权限不变，仅作者、`space_admin` 及白名单 `edit` 主体可编辑；
4. `view_and_edit_restricted`（私密子树）：检查自身及 materialized_path 全部祖先！任一祖先设为私密子树，必须命中白名单（或为 space_admin / 该节点作者），否则 100% 隐藏；
5. `shortcut`（跨空间快捷引用）：永不提权，权限 100% 按目标原文档实时裁决。
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Iterable

logger = logging.getLogger(__name__)

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.modules.iam.models import IAMDepartment
from app.modules.knowledge.models import (
    ACL_PERM_RANK,
    SPACE_ROLE_RANK,
    KbDocument,
    KbDocumentAcl,
    KbSpace,
    KbSpaceMember,
)

PERM_TO_ROLE = {"view": "viewer", "comment": "commenter", "edit": "editor"}


def role_rank(role: str | None) -> int:
    return SPACE_ROLE_RANK.get(role or "", 0)


def max_role(*roles: str | None) -> str | None:
    best: str | None = None
    for r in roles:
        if role_rank(r) > role_rank(best):
            best = r
    return best


def min_role(a: str | None, b: str | None) -> str | None:
    if not a or not b:
        return None
    return a if role_rank(a) <= role_rank(b) else b


async def dept_ancestors(db: AsyncSession, tenant_id: uuid.UUID, dept_id: uuid.UUID | None) -> list[uuid.UUID]:
    chain: list[uuid.UUID] = []
    cur = dept_id
    seen: set[uuid.UUID] = set()
    while cur and cur not in seen and len(chain) < 32:
        seen.add(cur)
        chain.append(cur)
        cur = (
            await db.execute(
                select(IAMDepartment.parent_id).where(IAMDepartment.id == cur, IAMDepartment.tenant_id == tenant_id)
            )
        ).scalar_one_or_none()
    return chain


def _user_group_ids(user: User) -> set[uuid.UUID]:
    try:
        return {g.id for g in (user.groups or [])}
    except Exception:
        return set()


def _match_subject(
    subject_type: str,
    subject_id: uuid.UUID,
    include_sub_depts: bool,
    user: User,
    ancestors: list[uuid.UUID],
    groups: set[uuid.UUID],
) -> bool:
    own_dept = ancestors[0] if ancestors else None
    if subject_type == "user":
        return subject_id == user.id
    if subject_type == "group":
        return subject_id in groups
    if subject_type == "department":
        if subject_id == own_dept:
            return True
        return bool(include_sub_depts and subject_id in ancestors)
    return False


async def _explicit_role(
    db: AsyncSession, user: User, space: KbSpace, ancestors: list[uuid.UUID]
) -> tuple[str | None, list[str]]:
    rows = list(
        (
            await db.execute(
                select(KbSpaceMember).where(
                    KbSpaceMember.space_id == space.id, KbSpaceMember.tenant_id == user.tenant_id
                )
            )
        )
        .scalars()
        .all()
    )
    groups = _user_group_ids(user)
    best: str | None = None
    reasons: list[str] = []
    for m in rows:
        if _match_subject(m.subject_type, m.subject_id, m.include_sub_depts, user, ancestors, groups):
            best = max_role(best, m.role)
            reasons.append(f"空间显式授权({m.subject_type}:{m.role})")
    return best, reasons


async def _project_role(db: AsyncSession, user: User, space: KbSpace) -> tuple[str | None, str | None, bool]:
    """返回 (空间角色, 命中说明, 项目是否归档/终止冻结)"""
    if space.project_id is None:
        return None, None, False
    try:
        from app.modules.projects import facade as projects_facade
    except Exception:
        return None, None, False
    pid = space.project_id
    info = await projects_facade.get_user_project_access_info(db, user, pid)
    if info is None:
        return None, None, False
    frozen = bool(info.is_frozen)
    pr = info.project_role
    if pr in ("superuser", "project_owner", "project_admin"):
        return "space_admin", f"项目管理员联动({pr}→space_admin)", frozen
    if pr == "member":
        return "editor", "项目成员联动(member→editor)", frozen
    if pr == "viewer":
        return "commenter", "项目观察者联动(viewer→commenter)", frozen
    # 兼容项目默认项目经理字段（旧数据未写入 project_members）
    roles = await projects_facade.get_project_default_roles(db, user.tenant_id, pid)
    if user.id in roles.project_manager_ids:
        return "space_admin", "项目默认经理联动(space_admin)", frozen
    # 非项目成员：members_only 不可见；open 按空间 default_tenant_role（默认 commenter）
    if info.visibility == "members_only":
        return None, None, frozen
    open_role = space.default_tenant_role if space.default_tenant_role in SPACE_ROLE_RANK else "commenter"
    return open_role, f"公开项目非成员默认({open_role})", frozen


async def resolve_space_role_explain(db: AsyncSession, user: User, space: KbSpace) -> tuple[str | None, list[str]]:
    if space.tenant_id != user.tenant_id or space.is_deleted:
        return None, ["不同租户或空间已删除"]
    if space.space_type == "personal":
        if space.owner_id == user.id:
            return "space_admin", ["个人空间所有者"]
        return None, ["他人个人私密空间不可见"]

    ancestors = await dept_ancestors(db, user.tenant_id, getattr(user, "department_id", None))
    role, reasons = await _explicit_role(db, user, space, ancestors)
    if space.owner_id == user.id:
        role = max_role(role, "space_admin")
        reasons.append("空间所有者(space_admin)")
    if getattr(user, "is_superuser", False):
        role = max_role(role, "space_admin")
        reasons.append("平台超级管理员(space_admin)")

    proj_frozen = False
    if space.space_type == "global":
        if space.visibility == "tenant_open" and space.default_tenant_role in SPACE_ROLE_RANK:
            role = max_role(role, space.default_tenant_role)
            reasons.append(f"全局空间全员默认({space.default_tenant_role})")
    elif space.space_type == "department":
        if space.department_id:
            if space.department_id in ancestors:
                role = max_role(role, "editor")
                reasons.append("归属部门及下级成员(editor)")
            dept = (
                await db.execute(
                    select(IAMDepartment).where(
                        IAMDepartment.id == space.department_id, IAMDepartment.tenant_id == user.tenant_id
                    )
                )
            ).scalars().first()
            if dept and dept.leader_id == user.id:
                role = max_role(role, "space_admin")
                reasons.append("部门负责人(space_admin)")
        if space.visibility == "tenant_readonly" and space.default_tenant_role in SPACE_ROLE_RANK:
            role = max_role(role, space.default_tenant_role)
            reasons.append(f"部门空间跨部门默认({space.default_tenant_role})")
    elif space.space_type == "project":
        pr, preason, proj_frozen = await _project_role(db, user, space)
        if pr:
            role = max_role(role, pr)
            if preason:
                reasons.append(preason)

    if role and (space.is_archived or proj_frozen) and role_rank(role) > role_rank("commenter"):
        role = "commenter"
        reasons.append("项目已归档/终止冻结为只读可评(commenter)" if proj_frozen else "空间已归档降级为只读可评(commenter)")
    return role, reasons


async def resolve_space_role(db: AsyncSession, user: User, space: KbSpace) -> str | None:
    role, _ = await resolve_space_role_explain(db, user, space)
    return role


def _ancestor_ids_from_path(materialized_path: str | None) -> list[uuid.UUID]:
    out: list[uuid.UUID] = []
    for part in (materialized_path or "").strip("/").split("/"):
        if not part:
            continue
        try:
            out.append(uuid.UUID(part))
        except ValueError:
            continue
    return out


async def resolve_doc_role_explain(
    db: AsyncSession,
    user: User,
    space: KbSpace,
    doc: KbDocument,
    space_role: str | None = None,
) -> tuple[str | None, list[str]]:
    """综合 L2 空间角色与 L3 祖先/单页 ACL 覆写，计算最终有效文档角色与命中说明"""
    reasons: list[str] = []
    if space_role is None:
        space_role, s_reasons = await resolve_space_role_explain(db, user, space)
        reasons.extend(s_reasons)
    else:
        reasons.append(f"空间角色({space_role})")

    # 快捷引用节点永不提权：100% 校验目标原文档权限
    if doc.doc_type == "shortcut" and doc.shortcut_target_id:
        target = (
            await db.execute(
                select(KbDocument).where(
                    KbDocument.id == doc.shortcut_target_id,
                    KbDocument.tenant_id == user.tenant_id,
                    KbDocument.is_deleted.is_(False),
                )
            )
        ).scalars().first()
        if not target:
            return None, reasons + ["快捷引用目标文档不存在或已删除"]
        t_space = (
            await db.execute(select(KbSpace).where(KbSpace.id == target.space_id, KbSpace.is_deleted.is_(False)))
        ).scalars().first()
        if not t_space:
            return None, reasons + ["快捷引用目标空间不可用"]
        t_role, t_reasons = await resolve_doc_role_explain(db, user, t_space, target)
        return t_role, ["快捷引用沿用原文档权限"] + t_reasons

    if not space_role:
        # 即使无空间权限，个人空间单篇白名单（若后续显式授予）才放行，默认拒绝
        return None, reasons

    # space_admin 始终保底可见可治理，防死锁失管
    if space_role == "space_admin":
        return "space_admin", reasons + ["空间管理员保底穿透"]

    chain_ids = _ancestor_ids_from_path(doc.materialized_path) + [doc.id]
    chain_docs = list(
        (
            await db.execute(
                select(KbDocument.id, KbDocument.acl_mode, KbDocument.author_id, KbDocument.title).where(
                    KbDocument.id.in_(chain_ids), KbDocument.tenant_id == user.tenant_id
                )
            )
        ).all()
    )
    restricted_ids = [r.id for r in chain_docs if r.acl_mode in ("edit_restricted", "view_and_edit_restricted")]
    if not restricted_ids:
        return space_role, reasons

    acl_rows = list(
        (
            await db.execute(
                select(KbDocumentAcl).where(
                    KbDocumentAcl.document_id.in_(restricted_ids), KbDocumentAcl.tenant_id == user.tenant_id
                )
            )
        )
        .scalars()
        .all()
    )
    acl_by_doc: dict[uuid.UUID, list[KbDocumentAcl]] = {}
    for row in acl_rows:
        acl_by_doc.setdefault(row.document_id, []).append(row)

    ancestors = await dept_ancestors(db, user.tenant_id, getattr(user, "department_id", None))
    groups = _user_group_ids(user)

    effective: str | None = space_role
    for node in chain_docs:
        if node.acl_mode == "inherit":
            continue
        is_author = node.author_id == user.id
        matched_perm: str | None = None
        for entry in acl_by_doc.get(node.id, []):
            if _match_subject(entry.subject_type, entry.subject_id, entry.include_sub_depts, user, ancestors, groups):
                if ACL_PERM_RANK.get(entry.perm_level, 0) > ACL_PERM_RANK.get(matched_perm or "", 0):
                    matched_perm = entry.perm_level

        if node.acl_mode == "view_and_edit_restricted":
            if is_author:
                reasons.append(f"命中私密节点「{node.title}」作者豁免")
                continue
            if not matched_perm:
                return None, reasons + [f"被私密节点「{node.title}」白名单拦截(不可见)"]
            wl_role = PERM_TO_ROLE.get(matched_perm, "viewer")
            effective = min_role(effective, wl_role)
            reasons.append(f"命中私密节点「{node.title}」白名单({matched_perm}→{effective})")
        elif node.acl_mode == "edit_restricted":
            if is_author or matched_perm == "edit":
                reasons.append(f"命中编辑保护页「{node.title}」白名单/作者")
                continue
            if role_rank(effective) >= role_rank("editor"):
                effective = "commenter"
                reasons.append(f"文档「{node.title}」已开启编辑保护锁(降为 commenter)")
    return effective, reasons


async def resolve_doc_role(
    db: AsyncSession,
    user: User,
    space: KbSpace,
    doc: KbDocument,
    space_role: str | None = None,
) -> str | None:
    role, _ = await resolve_doc_role_explain(db, user, space, doc, space_role=space_role)
    return role


async def filter_readable_doc_ids(db: AsyncSession, user: User, doc_ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
    """统一 Fail-Closed 批量过滤：同时校验租户、空间、草稿、祖先私密子树与快捷引用目标"""
    try:
        ids = list({i for i in doc_ids if i is not None})
        if not ids:
            return set()
        docs = list(
            (
                await db.execute(
                    select(KbDocument).where(
                        KbDocument.id.in_(ids),
                        KbDocument.tenant_id == user.tenant_id,
                        KbDocument.is_deleted.is_(False),
                    )
                )
            )
            .scalars()
            .all()
        )
        space_ids = {d.space_id for d in docs}
        spaces = {
            s.id: s
            for s in (
                await db.execute(select(KbSpace).where(KbSpace.id.in_(space_ids), KbSpace.is_deleted.is_(False)))
            )
            .scalars()
            .all()
        }
        space_role_cache: dict[uuid.UUID, str | None] = {}
        allowed: set[uuid.UUID] = set()
        for d in docs:
            sp = spaces.get(d.space_id)
            if not sp:
                continue
            if sp.id not in space_role_cache:
                space_role_cache[sp.id] = await resolve_space_role(db, user, sp)
            sr = space_role_cache[sp.id]
            eff = await resolve_doc_role(db, user, sp, d, space_role=sr)
            if not eff:
                continue
            if d.status == "draft" and not can_edit(eff) and d.author_id != user.id:
                continue
            allowed.add(d.id)
        return allowed
    except Exception as exc:
        logger.warning("filter_readable_doc_ids fail-closed triggered: %s", exc)
        return set()


def has_export_permission(user: User) -> bool:
    """校验 L1 平台 RBAC 导出权限码 kb:doc:export"""
    if getattr(user, "is_superuser", False):
        return True
    perms = getattr(user, "all_permissions", None) or set()
    return "kb:doc:export" in perms


def can_read(role: str | None) -> bool:
    return role_rank(role) >= role_rank("viewer")


def can_comment(role: str | None) -> bool:
    return role_rank(role) >= role_rank("commenter")


def can_edit(role: str | None) -> bool:
    return role_rank(role) >= role_rank("editor")


def can_admin(role: str | None) -> bool:
    return role_rank(role) >= role_rank("space_admin")


async def readable_space_ids(db: AsyncSession, user: User, spaces: Iterable[KbSpace]) -> dict[uuid.UUID, str]:
    out: dict[uuid.UUID, str] = {}
    for sp in spaces:
        r = await resolve_space_role(db, user, sp)
        if r:
            out[sp.id] = r
    return out
