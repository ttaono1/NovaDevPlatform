"""
缺陷核心领域服务（Flat 3-Layer Service：被 HTTP api/ 与对外 facade.py 共同调用）

硬约束（v2.3）：
- 严禁直接导入 Project / Version / ai_platform / 其他业务域内部模型；
- 跨模块读/默认角色/数据权限范围统一走 `app.modules.projects.facade`；
- 通知解耦通过 `app.core.event_bus` 发布纯快照领域事件（事务提交后触发）；
- 核心写方法支持 `auto_commit: bool = True`，返回 `(result, pending_events)` 以便外部事务（如 AI 草稿确认）保持单事务 ACID 原子性。
"""

from __future__ import annotations

import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Iterable, Sequence

from sqlalchemy import cast, func, or_, select, text
from sqlalchemy.dialects.postgresql import ARRAY, TEXT, array
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.event_bus import event_bus
from app.models.user import User
from app.modules.projects.facade import (
    apply_project_scope_filter,
    assert_project_access,
    get_project_default_roles,
    get_versions_map,
    get_visible_project_ids,
)
from app.modules.work_items.defects.models import (
    Defect as DefectModel,
    DefectComment as DefectCommentModel,
    DefectFieldConfig as DefectFieldConfigModel,
    DefectHistory as DefectHistoryModel,
    DefectModule as DefectModuleModel,
    DefectState as DefectStateModel,
    DefectWorkflowRule as DefectWorkflowRuleModel,
)
from app.modules.work_items.defects.schemas import (
    AttachmentInfo,
    DefectBatchFailedItem,
    DefectBatchUpdate,
    DefectBatchUpdateResult,
    DefectCreate,
    DefectRead,
    DefectUpdate,
)
from app.modules.work_items.defects.workflow import (
    WorkflowValidationError,
    apply_resolved_timestamp,
    check_resolution_required,
    get_user_group_codes,
    resolve_initial_assignee_ids,
    resolve_role_candidates,
    validate_transition,
)
from app.modules.work_items.events import (
    DefectBatchAssignedEvent,
    DefectBatchItemSnapshot,
    DefectCommentCreatedEvent,
    DefectCreatedEvent,
    DefectDeletedEvent,
    DefectStatusChangedEvent,
    DefectUpdatedEvent,
)
from app.modules.work_items.shared.east8_time import format_due_date_east8, today_start_east8
from app.modules.work_items.shared.history_diff import format_cf_val, format_user_names, format_version_label
from app.modules.work_items.shared.link_service import LinkCreateSpec, create_links_batch

EMPTY_UUID = uuid.UUID("00000000-0000-0000-0000-000000000000")


def _full_defect_options() -> tuple[Any, ...]:
    return (
        selectinload(DefectModel.assignees),
        selectinload(DefectModel.testers),
        selectinload(DefectModel.developers),
        selectinload(DefectModel.project_managers),
        selectinload(DefectModel.product_managers),
        selectinload(DefectModel.reporter),
        selectinload(DefectModel.project),
        selectinload(DefectModel.module).selectinload(DefectModuleModel.parent),
        selectinload(DefectModel.affected_version),
        selectinload(DefectModel.fix_version),
        selectinload(DefectModel.histories).selectinload(DefectHistoryModel.operator),
        selectinload(DefectModel.comments).selectinload(DefectCommentModel.user),
    )


def enrich_defect_attachments(obj: DefectModel, schema_cls: type[DefectRead] = DefectRead) -> DefectRead:
    """填充附件详情（检查物理文件是否存在）"""
    res = schema_cls.model_validate(obj)
    details = []
    for url in (obj.attachments or []):
        local_path = url.lstrip("/")
        exists = os.path.exists(local_path)
        details.append(AttachmentInfo(url=url, name=os.path.basename(url), exists=exists))
    res.attachment_details = details
    return res


def _collaborator_clause(user_id: uuid.UUID) -> Any:
    return or_(
        DefectModel.reporter_id == user_id,
        DefectModel.assignees.any(User.id == user_id),
        DefectModel.developers.any(User.id == user_id),
        DefectModel.testers.any(User.id == user_id),
    )


async def generate_next_defect_num(db: AsyncSession, tenant_id: uuid.UUID) -> str:
    """生成唯一顺延编号（DTS + YYYYMMDD + 0001），采用 MAX+1 避免并发 COUNT 冲突"""
    prefix = f"DTS{datetime.now(timezone.utc).strftime('%Y%m%d')}"
    max_num = (
        await db.execute(
            select(func.max(DefectModel.defect_num)).where(
                DefectModel.tenant_id == tenant_id,
                DefectModel.defect_num.like(f"{prefix}%"),
            )
        )
    ).scalar()
    last_seq = 0
    if max_num and max_num.startswith(prefix):
        try:
            last_seq = int(max_num[len(prefix):])
        except ValueError:
            last_seq = 0
    return f"{prefix}{last_seq + 1:04d}"


async def reload_defect_full(db: AsyncSession, defect_id: uuid.UUID) -> DefectModel | None:
    stmt = (
        select(DefectModel)
        .where(DefectModel.id == defect_id)
        .options(*_full_defect_options())
        .execution_options(populate_existing=True)
    )
    return (await db.execute(stmt)).scalars().first()


async def publish_pending_events(events: Sequence[Any]) -> None:
    for ev in events:
        await event_bus.publish(ev)


async def list_defects_service(
    db: AsyncSession,
    *,
    actor: User,
    project_id: uuid.UUID | None = None,
    status_list: list[str] | None = None,
    severity_list: list[str] | None = None,
    module_id_list: list[uuid.UUID] | None = None,
    assignee_id_list: list[uuid.UUID] | None = None,
    tester_id_list: list[uuid.UUID] | None = None,
    developer_id_list: list[uuid.UUID] | None = None,
    affected_version_id_list: list[uuid.UUID] | None = None,
    fix_version_id_list: list[uuid.UUID] | None = None,
    sprint_id: uuid.UUID | None = None,
    milestone_id: uuid.UUID | None = None,
    requirement_id: uuid.UUID | None = None,
    defect_num: str | None = None,
    keyword: str | None = None,
    scope: str = "all",
    exclude_closed: bool = False,
    overdue_only: bool = False,
    query_multi_items: Sequence[tuple[str, str]] | None = None,
    skip: int = 0,
    limit: int = 50,
) -> tuple[list[DefectModel], int]:
    stmt = select(DefectModel).where(DefectModel.tenant_id == actor.tenant_id)

    visible_pids = await get_visible_project_ids(db, actor, module="work_items", action="read")
    stmt = apply_project_scope_filter(
        stmt,
        DefectModel.project_id,
        visible_pids,
        collaborator_clause=_collaborator_clause(actor.id),
    )

    if scope == "todo":
        closed_states_stmt = select(DefectStateModel.name).where(
            DefectStateModel.tenant_id == actor.tenant_id,
            DefectStateModel.is_closed.is_(True),
        )
        stmt = stmt.where(
            DefectModel.assignees.any(User.id == actor.id),
            ~DefectModel.status.in_(closed_states_stmt),
        )
    elif scope == "created":
        stmt = stmt.where(DefectModel.reporter_id == actor.id)
    elif scope == "processed":
        history_subq = select(DefectHistoryModel.defect_id).where(DefectHistoryModel.operator_id == actor.id)
        comment_subq = select(DefectCommentModel.defect_id).where(DefectCommentModel.user_id == actor.id)
        stmt = stmt.where(DefectModel.id.in_(history_subq) | DefectModel.id.in_(comment_subq))

    if project_id:
        stmt = stmt.where(DefectModel.project_id == project_id)
    if sprint_id:
        stmt = stmt.where(DefectModel.sprint_id == sprint_id)
    if milestone_id:
        stmt = stmt.where(DefectModel.milestone_id == milestone_id)
    if requirement_id:
        stmt = stmt.where(DefectModel.requirement_id == requirement_id)

    def _apply_user_rel_filter(rel_attr: Any, ids: list[uuid.UUID] | None) -> None:
        nonlocal stmt
        if not ids:
            return
        has_empty = EMPTY_UUID in ids
        real_ids = [uid for uid in ids if uid != EMPTY_UUID]
        conds = []
        if real_ids:
            conds.append(rel_attr.any(User.id.in_(real_ids)))
        if has_empty:
            conds.append(~rel_attr.any())
        if conds:
            stmt = stmt.where(or_(*conds))

    _apply_user_rel_filter(DefectModel.assignees, assignee_id_list)
    _apply_user_rel_filter(DefectModel.testers, tester_id_list)
    _apply_user_rel_filter(DefectModel.developers, developer_id_list)

    def _apply_nullable_fk_filter(col: Any, ids: list[uuid.UUID] | None) -> None:
        nonlocal stmt
        if not ids:
            return
        has_empty = EMPTY_UUID in ids
        real_ids = [uid for uid in ids if uid != EMPTY_UUID]
        conds = []
        if real_ids:
            conds.append(col.in_(real_ids))
        if has_empty:
            conds.append(col.is_(None))
        if conds:
            stmt = stmt.where(or_(*conds))

    _apply_nullable_fk_filter(DefectModel.affected_version_id, affected_version_id_list)
    _apply_nullable_fk_filter(DefectModel.fix_version_id, fix_version_id_list)

    if status_list:
        stmt = stmt.where(DefectModel.status.in_(status_list))
    if severity_list:
        stmt = stmt.where(DefectModel.severity.in_(severity_list))
    if module_id_list:
        has_empty = EMPTY_UUID in module_id_list
        real_ids = [uid for uid in module_id_list if uid != EMPTY_UUID]
        conds = []
        if real_ids:
            m_res = await db.execute(
                select(DefectModuleModel.id).where(
                    or_(
                        DefectModuleModel.id.in_(real_ids),
                        DefectModuleModel.parent_id.in_(real_ids),
                    )
                )
            )
            rel_mids = list(m_res.scalars().all())
            if rel_mids:
                conds.append(DefectModel.module_id.in_(rel_mids))
            elif not has_empty:
                conds.append(text("1=0"))
        if has_empty:
            conds.append(DefectModel.module_id.is_(None))
        if conds:
            stmt = stmt.where(or_(*conds))

    if defect_num:
        stmt = stmt.where(DefectModel.defect_num.ilike(f"%{defect_num}%"))
    if keyword:
        stmt = stmt.where(
            or_(
                DefectModel.title.ilike(f"%{keyword}%"),
                DefectModel.description.ilike(f"%{keyword}%"),
            )
        )
    if exclude_closed or overdue_only:
        closed_names = list(
            (
                await db.execute(
                    select(DefectStateModel.name).where(
                        DefectStateModel.tenant_id == actor.tenant_id,
                        DefectStateModel.is_closed.is_(True),
                    )
                )
            )
            .scalars()
            .all()
        )
        if closed_names:
            stmt = stmt.where(~DefectModel.status.in_(closed_names))
    if overdue_only:
        today_start = today_start_east8()
        stmt = stmt.where(DefectModel.due_date.is_not(None), DefectModel.due_date < today_start)

    if query_multi_items:
        cf_cfgs = (
            await db.execute(
                select(DefectFieldConfigModel).where(
                    DefectFieldConfigModel.tenant_id == actor.tenant_id,
                    DefectFieldConfigModel.is_filterable.is_(True),
                )
            )
        ).scalars().all()
        filterable_cf_map = {cfg.field_key: cfg for cfg in cf_cfgs}

        params_map: dict[str, list[str]] = {}
        for k, v in query_multi_items:
            if not v:
                continue
            params_map.setdefault(k, []).append(v)

        for key, values in params_map.items():
            if not key.startswith("cf_"):
                continue
            value = values[0]
            if key.endswith("_start"):
                cf_key = key[3:-6]
                if cf_key in filterable_cf_map and filterable_cf_map[cf_key].field_type == "date":
                    stmt = stmt.where(DefectModel.custom_data[cf_key].astext >= value)
            elif key.endswith("_end"):
                cf_key = key[3:-4]
                if cf_key in filterable_cf_map and filterable_cf_map[cf_key].field_type == "date":
                    stmt = stmt.where(DefectModel.custom_data[cf_key].astext <= value)
            else:
                cf_key = key[3:]
                field_cfg = filterable_cf_map.get(cf_key)
                if not field_cfg:
                    continue
                if value == "__empty__":
                    stmt = stmt.where(
                        or_(
                            DefectModel.custom_data[cf_key] == None,  # noqa: E711
                            DefectModel.custom_data[cf_key].astext == "",
                            DefectModel.custom_data[cf_key].astext == "[]",
                        )
                    )
                elif field_cfg.field_type in ("input", "textarea"):
                    stmt = stmt.where(DefectModel.custom_data[cf_key].astext.ilike(f"%{value}%"))
                elif field_cfg.field_type == "multi_select":
                    search_values: list[str] = []
                    for v in values:
                        search_values.extend(v.split(",") if "," in v else [v])
                    if search_values:
                        has_empty = "__empty__" in search_values
                        real_values = [v for v in search_values if v != "__empty__"]
                        conds = []
                        if real_values:
                            conds.append(DefectModel.custom_data[cf_key].op("?|")(cast(array(real_values), ARRAY(TEXT))))
                        if has_empty:
                            conds.append(
                                or_(
                                    DefectModel.custom_data[cf_key] == None,  # noqa: E711
                                    DefectModel.custom_data[cf_key].astext == "",
                                    DefectModel.custom_data[cf_key].astext == "[]",
                                )
                            )
                        if conds:
                            stmt = stmt.where(or_(*conds))
                elif field_cfg.field_type == "select":
                    search_values = []
                    for v in values:
                        search_values.extend(v.split(",") if "," in v else [v])
                    if search_values:
                        has_empty = "__empty__" in search_values
                        real_values = [v for v in search_values if v != "__empty__"]
                        conds = []
                        if real_values:
                            if len(real_values) > 1:
                                conds.append(DefectModel.custom_data[cf_key].astext.in_(real_values))
                            else:
                                conds.append(DefectModel.custom_data[cf_key].astext == real_values[0])
                        if has_empty:
                            conds.append(
                                or_(
                                    DefectModel.custom_data[cf_key] == None,  # noqa: E711
                                    DefectModel.custom_data[cf_key].astext == "",
                                    DefectModel.custom_data[cf_key].astext == "[]",
                                )
                            )
                        if conds:
                            stmt = stmt.where(or_(*conds))
                else:
                    stmt = stmt.where(DefectModel.custom_data[cf_key].astext == value)

    total_count = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())

    paged_stmt = (
        stmt.order_by(DefectModel.created_at.desc(), DefectModel.id.asc())
        .offset(skip)
        .limit(limit)
        .options(*_full_defect_options())
    )
    items = list((await db.execute(paged_stmt)).scalars().all())
    return items, total_count


async def get_defect_by_id_or_num(
    db: AsyncSession,
    *,
    actor: User,
    defect_id_or_num: str | uuid.UUID,
) -> DefectModel | None:
    parsed_uuid: uuid.UUID | None = None
    if isinstance(defect_id_or_num, uuid.UUID):
        parsed_uuid = defect_id_or_num
    else:
        try:
            parsed_uuid = uuid.UUID(str(defect_id_or_num))
        except ValueError:
            pass

    cond = (DefectModel.id == parsed_uuid) if parsed_uuid else (DefectModel.defect_num == str(defect_id_or_num))
    obj = (await db.execute(select(DefectModel).where(cond).options(*_full_defect_options()))).scalars().first()
    if not obj or obj.tenant_id != actor.tenant_id:
        return None
    is_collab = (
        obj.reporter_id == actor.id
        or any(u.id == actor.id for u in (obj.assignees or []))
        or any(u.id == actor.id for u in (obj.developers or []))
        or any(u.id == actor.id for u in (obj.testers or []))
    )
    if not is_collab:
        await assert_project_access(db, actor, obj.project_id, module="work_items", action="read")
    return obj


async def create_defect_service(
    db: AsyncSession,
    *,
    actor: User,
    data: DefectCreate,
    history_comment: str = "创建缺陷",
    links: Iterable[LinkCreateSpec | dict[str, Any]] | None = None,
    auto_commit: bool = True,
) -> tuple[DefectModel, list[Any]]:
    """统一创建缺陷入口（支持初始关联挂载与 auto_commit=False 事务编排）"""
    await assert_project_access(db, actor, data.project_id, module="work_items", action="write")

    default_status = data.status or "新建"
    initial_state = (
        await db.execute(
            select(DefectStateModel).where(
                DefectStateModel.tenant_id == actor.tenant_id,
                DefectStateModel.name == default_status,
            )
        )
    ).scalars().first()

    assignee_ids = list(data.assignee_ids or [])
    tester_ids = list(data.tester_ids or [])
    developer_ids = list(data.developer_ids or [])
    pm_ids = list(data.project_manager_ids or [])
    po_ids = list(data.product_manager_ids or [])

    # 自动获取项目默认项目经理与产品经理（通过 projects.facade，不直接查 Project 表）
    if not pm_ids or not po_ids:
        default_roles = await get_project_default_roles(db, actor.tenant_id, data.project_id)
        if not pm_ids and default_roles.project_manager_ids:
            pm_ids = list(default_roles.project_manager_ids)
        if not po_ids and default_roles.product_manager_ids:
            po_ids = list(default_roles.product_manager_ids)

    # 仅在未显式指定责任人时按初始状态 responsible_role 自动填充（候选非空才覆盖）
    if not assignee_ids and initial_state and initial_state.responsible_role:
        candidate_ids = resolve_initial_assignee_ids(
            initial_state.responsible_role,
            creator_id=actor.id,
            tester_ids=tester_ids,
            developer_ids=developer_ids,
            project_manager_ids=pm_ids,
            product_manager_ids=po_ids,
        )
        if candidate_ids:
            assignee_ids = candidate_ids

    if not assignee_ids:
        assignee_ids = [actor.id]

    defect_num = await generate_next_defect_num(db, actor.tenant_id)
    payload_dict = data.model_dump(
        exclude={"assignee_ids", "tester_ids", "developer_ids", "project_manager_ids", "product_manager_ids"}
    )
    payload_dict["status"] = default_status

    obj = DefectModel(
        tenant_id=actor.tenant_id,
        reporter_id=actor.id,
        defect_num=defect_num,
        **payload_dict,
    )

    role_values = {
        "assignees": assignee_ids,
        "testers": tester_ids,
        "developers": developer_ids,
        "project_managers": pm_ids,
        "product_managers": po_ids,
    }
    for rel_name, ids in role_values.items():
        if ids:
            users_res = await db.execute(
                select(User).where(User.id.in_(ids), User.tenant_id == actor.tenant_id)
            )
            setattr(obj, rel_name, list(users_res.scalars().all()))

    db.add(obj)
    await db.flush()

    db.add(
        DefectHistoryModel(
            defect_id=obj.id,
            operator_id=actor.id,
            from_status=None,
            to_status=default_status,
            comment=history_comment,
        )
    )

    if links:
        await create_links_batch(
            db,
            tenant_id=actor.tenant_id,
            source_type="defect",
            source_id=obj.id,
            source_project_id=obj.project_id,
            links=links,
            created_by_id=actor.id,
            auto_commit=False,
        )

    pending_events: list[Any] = [
        DefectCreatedEvent(
            tenant_id=actor.tenant_id,
            defect_id=obj.id,
            defect_num=defect_num,
            title=obj.title,
            severity=obj.severity,
            status=obj.status,
            project_id=obj.project_id,
            actor_id=actor.id,
            actor_name=actor.full_name or actor.username,
            assignee_ids=tuple(u.id for u in (obj.assignees or [])),
        )
    ]

    if auto_commit:
        await db.commit()
        reloaded = await reload_defect_full(db, obj.id)
        await publish_pending_events(pending_events)
        return reloaded or obj, []

    await db.flush()
    return obj, pending_events


async def update_defect_service(
    db: AsyncSession,
    *,
    actor: User,
    defect_id: uuid.UUID,
    data: DefectUpdate,
    auto_commit: bool = True,
) -> tuple[DefectModel | None, list[Any]]:
    stmt = (
        select(DefectModel)
        .where(DefectModel.id == defect_id)
        .options(
            selectinload(DefectModel.assignees),
            selectinload(DefectModel.testers),
            selectinload(DefectModel.developers),
            selectinload(DefectModel.project_managers),
            selectinload(DefectModel.product_managers),
            selectinload(DefectModel.module),
            selectinload(DefectModel.affected_version),
            selectinload(DefectModel.fix_version),
        )
    )
    obj = (await db.execute(stmt)).scalars().first()
    if not obj or obj.tenant_id != actor.tenant_id:
        return None, []

    await assert_project_access(db, actor, obj.project_id, module="work_items", action="write")
    if data.project_id is not None and data.project_id != obj.project_id:
        await assert_project_access(db, actor, data.project_id, module="work_items", action="write")

    old_assignee_ids = set(obj.assignee_ids)
    old_title = obj.title
    old_description = obj.description
    old_severity = obj.severity
    old_module_id = obj.module_id
    old_module_name = obj.module.name if obj.module else "无"
    old_affected_version_id = obj.affected_version_id
    old_affected_version_name = format_version_label(obj.affected_version)
    old_fix_version_id = obj.fix_version_id
    old_fix_version_name = format_version_label(obj.fix_version)
    old_due_date_str = format_due_date_east8(obj.due_date)
    old_root_cause = obj.root_cause
    old_fix_suggestion = obj.fix_suggestion
    old_commit_records = obj.commit_records
    old_attachments = list(obj.attachments or [])
    old_custom_data = dict(obj.custom_data or {})

    role_map = {
        "assignee_ids": ("assignees", "责任人"),
        "tester_ids": ("testers", "测试人员"),
        "developer_ids": ("developers", "开发人员"),
        "project_manager_ids": ("project_managers", "项目经理"),
        "product_manager_ids": ("product_managers", "产品经理"),
    }
    old_role_snapshots = {
        field: (
            {u.id for u in (getattr(obj, rel_name) or [])},
            format_user_names(getattr(obj, rel_name) or []),
        )
        for field, (rel_name, _label) in role_map.items()
    }

    assignee_changed = False
    diff_parts: list[str] = []
    update_data = data.model_dump(exclude_unset=True)

    for field, value in update_data.items():
        if field in role_map:
            if value is not None:
                rel_name, role_label = role_map[field]
                if value:
                    new_users = list(
                        (
                            await db.execute(
                                select(User).where(User.tenant_id == actor.tenant_id, User.id.in_(value))
                            )
                        )
                        .scalars()
                        .all()
                    )
                else:
                    new_users = []
                setattr(obj, rel_name, new_users)
                old_ids, old_names = old_role_snapshots[field]
                new_ids = {u.id for u in new_users}
                if new_ids != old_ids:
                    diff_parts.append(f"{role_label}：{old_names} → {format_user_names(new_users)}")
                if field == "assignee_ids" and set(value) != old_assignee_ids:
                    assignee_changed = True
        else:
            setattr(obj, field, value)

    if "title" in update_data and update_data["title"] != old_title:
        diff_parts.append(f"标题：「{old_title}」→「{update_data['title']}」")
    if "severity" in update_data and update_data["severity"] != old_severity:
        diff_parts.append(f"严重程度：{old_severity or '无'} → {update_data['severity'] or '无'}")
    if "module_id" in update_data and update_data["module_id"] != old_module_id:
        new_mod_name = "无"
        if update_data["module_id"]:
            m_obj = await db.get(DefectModuleModel, update_data["module_id"])
            if m_obj:
                new_mod_name = m_obj.name
        diff_parts.append(f"所属模块：{old_module_name} → {new_mod_name}")

    # 批量经 projects.facade 解析受影响的新版本名（禁止直接 import Version 模型）
    version_ids_to_lookup: list[uuid.UUID] = []
    if "affected_version_id" in update_data and update_data["affected_version_id"] != old_affected_version_id:
        if update_data["affected_version_id"]:
            version_ids_to_lookup.append(update_data["affected_version_id"])
    if "fix_version_id" in update_data and update_data["fix_version_id"] != old_fix_version_id:
        if update_data["fix_version_id"]:
            version_ids_to_lookup.append(update_data["fix_version_id"])
    version_brief_map = (
        await get_versions_map(db, actor.tenant_id, version_ids_to_lookup) if version_ids_to_lookup else {}
    )

    if "affected_version_id" in update_data and update_data["affected_version_id"] != old_affected_version_id:
        vid = update_data["affected_version_id"]
        new_ver_name = format_version_label(version_brief_map.get(vid)) if vid else "无"
        diff_parts.append(f"影响版本：{old_affected_version_name} → {new_ver_name}")
    if "fix_version_id" in update_data and update_data["fix_version_id"] != old_fix_version_id:
        vid = update_data["fix_version_id"]
        new_ver_name = format_version_label(version_brief_map.get(vid)) if vid else "无"
        diff_parts.append(f"修复版本：{old_fix_version_name} → {new_ver_name}")
    if "due_date" in update_data:
        new_due_str = format_due_date_east8(update_data["due_date"])
        if new_due_str != old_due_date_str:
            diff_parts.append(f"截止日期：{old_due_date_str} → {new_due_str}")
    if "description" in update_data and (update_data["description"] or "") != (old_description or ""):
        diff_parts.append("更新了缺陷描述")
    if "root_cause" in update_data and (update_data["root_cause"] or "") != (old_root_cause or ""):
        diff_parts.append("更新了问题原因")
    if "fix_suggestion" in update_data and (update_data["fix_suggestion"] or "") != (old_fix_suggestion or ""):
        diff_parts.append("更新了修复方法及测试建议")
    if "commit_records" in update_data and (update_data["commit_records"] or "") != (old_commit_records or ""):
        diff_parts.append("更新了代码提交记录")
    if "attachments" in update_data and list(update_data["attachments"] or []) != old_attachments:
        diff_parts.append(f"附件数：{len(old_attachments)} → {len(update_data['attachments'] or [])}")
    if "custom_data" in update_data and update_data["custom_data"] is not None:
        new_custom_data = dict(update_data["custom_data"] or {})
        all_cf_keys = sorted(set(old_custom_data.keys()) | set(new_custom_data.keys()))
        changed_cf_keys = [
            k for k in all_cf_keys if format_cf_val(old_custom_data.get(k)) != format_cf_val(new_custom_data.get(k))
        ]
        if changed_cf_keys:
            cf_name_map = {
                c.field_key: c.field_name
                for c in (
                    await db.execute(
                        select(DefectFieldConfigModel).where(
                            DefectFieldConfigModel.tenant_id == actor.tenant_id,
                            DefectFieldConfigModel.field_key.in_(changed_cf_keys),
                        )
                    )
                )
                .scalars()
                .all()
            }
            for k in changed_cf_keys:
                diff_parts.append(
                    f"{cf_name_map.get(k, k)}：{format_cf_val(old_custom_data.get(k))} → {format_cf_val(new_custom_data.get(k))}"
                )

    if diff_parts:
        db.add(
            DefectHistoryModel(
                defect_id=obj.id,
                operator_id=actor.id,
                from_status=obj.status,
                to_status=obj.status,
                comment="修改了 " + "；".join(diff_parts),
            )
        )

    pending_events: list[Any] = []
    if assignee_changed:
        pending_events.append(
            DefectUpdatedEvent(
                tenant_id=actor.tenant_id,
                defect_id=obj.id,
                defect_num=obj.defect_num or str(obj.id)[:8],
                title=obj.title,
                severity=obj.severity,
                status=obj.status,
                project_id=obj.project_id,
                actor_id=actor.id,
                actor_name=actor.full_name or actor.username,
                assignee_changed=True,
                assignee_ids=tuple(u.id for u in (obj.assignees or [])),
            )
        )

    if auto_commit:
        await db.commit()
        reloaded = await reload_defect_full(db, obj.id)
        await publish_pending_events(pending_events)
        return reloaded or obj, []

    await db.flush()
    return obj, pending_events


async def transition_defect_status_service(
    db: AsyncSession,
    *,
    actor: User,
    defect_id: uuid.UUID,
    to_status: str,
    comment: str | None = None,
    notify: bool = True,
    add_comment_record: bool = False,
    require_resolution: bool = False,
    auto_commit: bool = True,
) -> tuple[DefectModel | None, list[Any]]:
    """统一缺陷状态流转（HTTP / AI 草稿确认 / 飞书卡片回写共享唯一状态机）"""
    stmt = (
        select(DefectModel)
        .where(DefectModel.id == defect_id)
        .options(
            selectinload(DefectModel.reporter),
            selectinload(DefectModel.assignees),
            selectinload(DefectModel.testers),
            selectinload(DefectModel.developers),
            selectinload(DefectModel.project_managers),
            selectinload(DefectModel.product_managers),
        )
    )
    obj = (await db.execute(stmt)).scalars().first()
    if not obj or obj.tenant_id != actor.tenant_id:
        return None, []

    await assert_project_access(db, actor, obj.project_id, module="work_items", action="write")
    if data.project_id is not None and data.project_id != obj.project_id:
        await assert_project_access(db, actor, data.project_id, module="work_items", action="write")

    old_status = obj.status
    target_state = await validate_transition(
        db,
        tenant_id=actor.tenant_id,
        actor=actor,
        from_status=old_status,
        to_status=to_status,
        defect=obj,
        require_resolution=require_resolution,
    )

    old_assignee_ids = {u.id for u in (obj.assignees or [])}
    obj.status = to_status

    candidates = resolve_role_candidates(obj, target_state.responsible_role)
    if candidates:
        obj.assignees = candidates

    new_assignee_ids = {u.id for u in (obj.assignees or [])}
    apply_resolved_timestamp(obj, target_state, to_status)

    db.add(
        DefectHistoryModel(
            defect_id=obj.id,
            operator_id=actor.id,
            from_status=old_status,
            to_status=to_status,
            comment=comment,
        )
    )
    if add_comment_record and comment and comment.strip():
        db.add(DefectCommentModel(defect_id=obj.id, user_id=actor.id, content=comment.strip()))

    _is_closed = bool(target_state.is_closed) if target_state else False
    _resolved_names = {"已完成", "已解决", "待验证", "已修复", "已关闭", "关闭", "resolved", "closed", "done", "fixed"}
    _is_resolved = bool(
        _is_closed or to_status in _resolved_names or to_status.strip().lower() in _resolved_names
    )
    pending_events: list[Any] = [
        DefectStatusChangedEvent(
            tenant_id=actor.tenant_id,
            defect_id=obj.id,
            defect_num=obj.defect_num or str(obj.id)[:8],
            title=obj.title,
            severity=obj.severity,
            old_status=old_status,
            new_status=to_status,
            project_id=obj.project_id,
            actor_id=actor.id,
            actor_name=actor.full_name or actor.username,
            assignee_ids=tuple(u.id for u in (obj.assignees or [])),
            assignee_changed=(old_assignee_ids != new_assignee_ids),
            notify=notify,
            is_resolved=_is_resolved,
            is_closed=_is_closed,
        )
    ]

    if auto_commit:
        await db.commit()
        reloaded = await reload_defect_full(db, obj.id)
        await publish_pending_events(pending_events)
        return reloaded or obj, []

    await db.flush()
    return obj, pending_events


async def batch_update_defects_service(
    db: AsyncSession,
    *,
    actor: User,
    data: DefectBatchUpdate,
    auto_commit: bool = True,
) -> tuple[DefectBatchUpdateResult, list[Any]]:
    if data.assignee_ids is None and data.severity is None and data.status is None:
        raise WorkflowValidationError("请至少指定一项需要批量修改的字段（责任人 / 严重程度 / 状态）", status_code=400)

    unique_ids: list[uuid.UUID] = list(dict.fromkeys(data.defect_ids))
    visible_pids = await get_visible_project_ids(db, actor, module="work_items", action="write")

    stmt = (
        select(DefectModel)
        .where(DefectModel.tenant_id == actor.tenant_id, DefectModel.id.in_(unique_ids))
        .options(
            selectinload(DefectModel.reporter),
            selectinload(DefectModel.assignees),
            selectinload(DefectModel.testers),
            selectinload(DefectModel.developers),
            selectinload(DefectModel.project_managers),
            selectinload(DefectModel.product_managers),
        )
    )
    defect_map: dict[uuid.UUID, DefectModel] = {d.id: d for d in (await db.execute(stmt)).scalars().all()}

    explicit_assignees: list[User] | None = None
    if data.assignee_ids is not None:
        if data.assignee_ids:
            explicit_assignees = list(
                (
                    await db.execute(
                        select(User).where(User.tenant_id == actor.tenant_id, User.id.in_(data.assignee_ids))
                    )
                )
                .scalars()
                .all()
            )
        else:
            explicit_assignees = []

    target_state: DefectStateModel | None = None
    workflow_rule_map: dict[str, DefectWorkflowRuleModel] = {}
    user_group_codes: list[str] = []
    if data.status is not None:
        target_state = (
            await db.execute(
                select(DefectStateModel).where(
                    DefectStateModel.tenant_id == actor.tenant_id,
                    DefectStateModel.name == data.status,
                )
            )
        ).scalars().first()
        if target_state is None:
            raise WorkflowValidationError(f"目标状态「{data.status}」不存在", status_code=400)
        if not actor.is_superuser:
            user_group_codes = await get_user_group_codes(db, actor)
            for rule in (
                await db.execute(
                    select(DefectWorkflowRuleModel).where(
                        DefectWorkflowRuleModel.tenant_id == actor.tenant_id,
                        DefectWorkflowRuleModel.to_state == data.status,
                    )
                )
            ).scalars().all():
                workflow_rule_map[rule.from_state] = rule

    succeeded_ids: list[uuid.UUID] = []
    failed: list[DefectBatchFailedItem] = []
    batch_notify_items: list[DefectBatchItemSnapshot] = []
    batch_status_events: list[DefectStatusChangedEvent] = []
    _batch_resolved_names = {"已完成", "已解决", "待验证", "已修复", "已关闭", "关闭", "resolved", "closed", "done", "fixed"}

    for did in unique_ids:
        obj = defect_map.get(did)
        if not obj or (visible_pids is not None and obj.project_id is not None and obj.project_id not in visible_pids):
            failed.append(DefectBatchFailedItem(id=did, defect_num=None, reason="缺陷不存在或无权访问"))
            continue

        old_status = obj.status
        old_severity = obj.severity
        old_assignee_ids = {u.id for u in (obj.assignees or [])}
        old_assignee_names = format_user_names(obj.assignees)

        status_will_change = data.status is not None and data.status != old_status
        if status_will_change and data.status is not None:
            if not actor.is_superuser:
                rule = workflow_rule_map.get(old_status)
                if not rule:
                    failed.append(
                        DefectBatchFailedItem(
                            id=obj.id,
                            defect_num=obj.defect_num,
                            reason=f"不存在从「{old_status}」到「{data.status}」的流转规则",
                        )
                    )
                    continue
                allowed_codes = rule.allowed_group_codes or []
                if allowed_codes and not any(code in allowed_codes for code in user_group_codes):
                    failed.append(
                        DefectBatchFailedItem(
                            id=obj.id,
                            defect_num=obj.defect_num,
                            reason=f"无权将状态从「{old_status}」流转到「{data.status}」",
                        )
                    )
                    continue
            res_err = check_resolution_required(obj, old_status, data.status)
            if res_err:
                failed.append(DefectBatchFailedItem(id=obj.id, defect_num=obj.defect_num, reason=res_err))
                continue

        diff_parts: list[str] = []
        if data.severity is not None and data.severity != old_severity:
            obj.severity = data.severity
            diff_parts.append(f"严重程度：{old_severity or '无'} → {data.severity}")

        if status_will_change and data.status is not None:
            obj.status = data.status
            if explicit_assignees is None and target_state and target_state.responsible_role:
                candidates = resolve_role_candidates(obj, target_state.responsible_role)
                if candidates:
                    obj.assignees = candidates
            apply_resolved_timestamp(obj, target_state, data.status)

        if explicit_assignees is not None:
            new_explicit_ids = {u.id for u in explicit_assignees}
            if new_explicit_ids != old_assignee_ids:
                obj.assignees = list(explicit_assignees)
                diff_parts.append(f"责任人：{old_assignee_names} → {format_user_names(obj.assignees)}")

        new_assignee_ids = {u.id for u in (obj.assignees or [])}
        assignee_changed = new_assignee_ids != old_assignee_ids

        if not status_will_change and not diff_parts:
            succeeded_ids.append(obj.id)
            continue

        if status_will_change:
            comment_pieces = []
            if data.comment:
                comment_pieces.append(data.comment)
            if diff_parts:
                comment_pieces.append("同时修改了 " + "；".join(diff_parts))
            db.add(
                DefectHistoryModel(
                    defect_id=obj.id,
                    operator_id=actor.id,
                    from_status=old_status,
                    to_status=obj.status,
                    comment="；".join(comment_pieces) if comment_pieces else "批量状态流转",
                )
            )
        elif diff_parts:
            db.add(
                DefectHistoryModel(
                    defect_id=obj.id,
                    operator_id=actor.id,
                    from_status=obj.status,
                    to_status=obj.status,
                    comment="修改了 " + "；".join(diff_parts),
                )
            )

        succeeded_ids.append(obj.id)
        if status_will_change:
            _b_closed = bool(target_state.is_closed) if target_state else False
            _b_resolved = bool(
                _b_closed or obj.status in _batch_resolved_names or obj.status.strip().lower() in _batch_resolved_names
            )
            if _b_resolved:
                batch_status_events.append(
                    DefectStatusChangedEvent(
                        tenant_id=actor.tenant_id,
                        defect_id=obj.id,
                        defect_num=obj.defect_num or str(obj.id)[:8],
                        title=obj.title,
                        severity=obj.severity,
                        old_status=old_status,
                        new_status=obj.status,
                        project_id=obj.project_id,
                        actor_id=actor.id,
                        actor_name=actor.full_name or actor.username,
                        assignee_ids=tuple(u.id for u in (obj.assignees or [])),
                        assignee_changed=assignee_changed,
                        notify=False,
                        is_resolved=_b_resolved,
                        is_closed=_b_closed,
                    )
                )
        if data.notify and (assignee_changed or status_will_change):
            skip_notify = (
                status_will_change
                and old_status in ("新建", "打开")
                and obj.status == "处理中"
                and not assignee_changed
            )
            if not skip_notify:
                batch_notify_items.append(
                    DefectBatchItemSnapshot(
                        defect_id=obj.id,
                        defect_num=obj.defect_num or str(obj.id)[:8],
                        title=obj.title,
                        severity=obj.severity,
                        old_status=old_status,
                        new_status=obj.status,
                        project_id=obj.project_id,
                        assignee_ids=tuple(u.id for u in (obj.assignees or [])),
                        status_changed=status_will_change,
                        assignee_changed=assignee_changed,
                    )
                )

    pending_events: list[Any] = list(batch_status_events)
    if batch_notify_items:
        action_label = "批量流转并指派" if data.status is not None and data.assignee_ids is None else "批量指派"
        pending_events.append(
            DefectBatchAssignedEvent(
                tenant_id=actor.tenant_id,
                actor_id=actor.id,
                actor_name=actor.full_name or actor.username,
                action_label=action_label,
                items=tuple(batch_notify_items),
            )
        )

    result = DefectBatchUpdateResult(succeeded_ids=succeeded_ids, failed=failed)
    if auto_commit:
        await db.commit()
        await publish_pending_events(pending_events)
        return result, []

    await db.flush()
    return result, pending_events


async def delete_defect_service(
    db: AsyncSession,
    *,
    actor: User,
    defect_id: uuid.UUID,
    auto_commit: bool = True,
) -> tuple[bool, list[Any]]:
    obj = await db.get(DefectModel, defect_id)
    if not obj or obj.tenant_id != actor.tenant_id:
        return False, []
    await assert_project_access(db, actor, obj.project_id, module="work_items", action="write")
    if not (actor.is_superuser or obj.reporter_id == actor.id):
        raise WorkflowValidationError("没有删除权限，仅限创建人或管理员操作", status_code=403)

    ev = DefectDeletedEvent(
        tenant_id=actor.tenant_id,
        defect_id=obj.id,
        defect_num=obj.defect_num,
        actor_id=actor.id,
    )
    await db.delete(obj)

    if auto_commit:
        await db.commit()
        await publish_pending_events([ev])
        return True, []

    await db.flush()
    return True, [ev]


async def _extract_mentioned_user_ids(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    content: str,
    *,
    exclude_user_id: uuid.UUID | None = None,
) -> tuple[list[uuid.UUID], str]:
    raw_ids = re.findall(r'data-(?:user-)?id=[\'"]([0-9a-fA-F\-]{36})[\'"]', content or "")
    mentioned: list[uuid.UUID] = []
    for raw in raw_ids:
        uid = uuid.UUID(raw)
        if uid not in mentioned:
            mentioned.append(uid)

    plain_text = re.sub(r"<[^>]+>", " ", content or "")
    potential_names: list[str] = []
    for match in re.finditer(r"@([^\s<]+)", plain_text):
        cleaned = re.split(r"[,.!?:;，。！？：；\s]", match.group(1))[0].strip()
        if cleaned:
            potential_names.append(cleaned)

    if potential_names:
        users = (
            await db.execute(
                select(User).where(
                    User.tenant_id == tenant_id,
                    or_(User.username.in_(potential_names), User.full_name.in_(potential_names)),
                )
            )
        ).scalars().all()
        for u in users:
            if u.id not in mentioned:
                mentioned.append(u.id)

    if exclude_user_id:
        mentioned = [uid for uid in mentioned if uid != exclude_user_id]

    snippet = re.sub(r"\s+", " ", plain_text).strip()
    if len(snippet) > 120:
        snippet = snippet[:117] + "..."
    return mentioned, snippet


async def create_comment_service(
    db: AsyncSession,
    *,
    actor: User,
    defect_id: uuid.UUID,
    content: str,
    parent_id: uuid.UUID | None = None,
    auto_commit: bool = True,
) -> tuple[DefectCommentModel | None, list[Any]]:
    defect = await db.get(DefectModel, defect_id)
    if not defect or defect.tenant_id != actor.tenant_id:
        return None, []
    await assert_project_access(db, actor, defect.project_id, module="work_items", action="write")

    resolved_parent_id: uuid.UUID | None = None
    replied_user_id: uuid.UUID | None = None
    if parent_id:
        parent_comment = await db.get(DefectCommentModel, parent_id)
        if not parent_comment or parent_comment.defect_id != defect_id:
            raise WorkflowValidationError("被回复的评论不存在", status_code=400)
        if parent_comment.parent_id is None:
            resolved_parent_id = parent_comment.id
        else:
            grandparent = await db.get(DefectCommentModel, parent_comment.parent_id)
            if grandparent and grandparent.parent_id is None:
                resolved_parent_id = parent_comment.id
            else:
                resolved_parent_id = parent_comment.parent_id
        replied_user_id = parent_comment.user_id

    comment = DefectCommentModel(
        defect_id=defect_id,
        user_id=actor.id,
        parent_id=resolved_parent_id,
        content=content,
    )
    db.add(comment)
    await db.flush()

    exclude_uid = replied_user_id if (replied_user_id and replied_user_id != actor.id) else None
    mentioned_uids, snippet = await _extract_mentioned_user_ids(
        db, actor.tenant_id, content, exclude_user_id=exclude_uid
    )
    pending_events: list[Any] = []
    if exclude_uid or mentioned_uids:
        pending_events.append(
            DefectCommentCreatedEvent(
                tenant_id=actor.tenant_id,
                defect_id=defect.id,
                defect_num=defect.defect_num or str(defect_id),
                defect_title=defect.title,
                actor_id=actor.id,
                actor_name=actor.full_name or actor.username,
                replied_user_id=exclude_uid,
                mentioned_user_ids=tuple(mentioned_uids),
                comment_snippet=snippet,
                is_edit=False,
            )
        )

    if auto_commit:
        await db.commit()
        await db.refresh(comment)
        await publish_pending_events(pending_events)
        return comment, []

    return comment, pending_events


async def update_comment_service(
    db: AsyncSession,
    *,
    actor: User,
    defect_id: uuid.UUID,
    comment_id: uuid.UUID,
    content: str,
    auto_commit: bool = True,
) -> tuple[DefectCommentModel | None, list[Any]]:
    defect = await db.get(DefectModel, defect_id)
    if not defect or defect.tenant_id != actor.tenant_id:
        return None, []
    await assert_project_access(db, actor, defect.project_id, module="work_items", action="write")
    comment = await db.get(DefectCommentModel, comment_id)
    if not comment:
        raise WorkflowValidationError("交流备注不存在", status_code=404)
    if comment.defect_id != defect_id:
        raise WorkflowValidationError("交流备注与缺陷不匹配", status_code=400)
    if comment.is_deleted:
        raise WorkflowValidationError("已删除的评论不可编辑", status_code=400)
    if not (actor.is_superuser or comment.user_id == actor.id):
        raise WorkflowValidationError("只能编辑自己提交的评论", status_code=403)

    is_changed = comment.content != content
    pending_events: list[Any] = []
    if is_changed:
        now_utc = datetime.now(timezone.utc)
        comment.content = content
        comment.updated_at = now_utc
        comment.edited_at = now_utc
        comment.edited_by_id = actor.id
        db.add(
            DefectHistoryModel(
                defect_id=defect.id,
                operator_id=actor.id,
                from_status=defect.status,
                to_status=defect.status,
                comment="修改了一条评论",
            )
        )
        mentioned_uids, snippet = await _extract_mentioned_user_ids(db, actor.tenant_id, content)
        if mentioned_uids:
            pending_events.append(
                DefectCommentCreatedEvent(
                    tenant_id=actor.tenant_id,
                    defect_id=defect.id,
                    defect_num=defect.defect_num or str(defect_id),
                    defect_title=defect.title,
                    actor_id=actor.id,
                    actor_name=actor.full_name or actor.username,
                    mentioned_user_ids=tuple(mentioned_uids),
                    comment_snippet=snippet,
                    is_edit=True,
                )
            )

    if auto_commit:
        await db.commit()
        await publish_pending_events(pending_events)

    reloaded = (
        await db.execute(
            select(DefectCommentModel)
            .where(DefectCommentModel.id == comment_id)
            .options(
                selectinload(DefectCommentModel.user),
                selectinload(DefectCommentModel.edited_by),
                selectinload(DefectCommentModel.deleted_by),
            )
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    return reloaded, [] if auto_commit else pending_events


async def delete_comment_service(
    db: AsyncSession,
    *,
    actor: User,
    defect_id: uuid.UUID,
    comment_id: uuid.UUID,
    auto_commit: bool = True,
) -> DefectCommentModel | None:
    defect = await db.get(DefectModel, defect_id)
    if not defect or defect.tenant_id != actor.tenant_id:
        return None
    await assert_project_access(db, actor, defect.project_id, module="work_items", action="write")
    comment = await db.get(DefectCommentModel, comment_id)
    if not comment:
        raise WorkflowValidationError("交流备注不存在", status_code=404)
    if comment.defect_id != defect_id:
        raise WorkflowValidationError("交流备注与缺陷不匹配", status_code=400)
    if not (actor.is_superuser or comment.user_id == actor.id):
        raise WorkflowValidationError("仅允许本人或管理员删除此评论", status_code=403)

    if not comment.is_deleted:
        now_utc = datetime.now(timezone.utc)
        comment.is_deleted = True
        comment.content = ""
        comment.deleted_at = now_utc
        comment.deleted_by_id = actor.id
        comment.updated_at = now_utc
        db.add(
            DefectHistoryModel(
                defect_id=defect.id,
                operator_id=actor.id,
                from_status=defect.status,
                to_status=defect.status,
                comment="删除了一条评论",
            )
        )
        if auto_commit:
            await db.commit()
        else:
            await db.flush()

    return (
        await db.execute(
            select(DefectCommentModel)
            .where(DefectCommentModel.id == comment_id)
            .options(
                selectinload(DefectCommentModel.user),
                selectinload(DefectCommentModel.edited_by),
                selectinload(DefectCommentModel.deleted_by),
            )
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
