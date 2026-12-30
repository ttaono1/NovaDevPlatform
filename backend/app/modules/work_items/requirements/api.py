"""
需求池与业务需求 API（/api/v1/requirements）

完整能力：
- 自动生成 REQ-001 编号，支持 UUID 或 REQ-xxx 双格式访问；
- 支持未立项公共需求池（project_id=None）与多维筛选（类型/来源/价值/评审态/端侧/基线变更/发生过变更/逾期/我负责的）；
- 柔性状态切换（不强制状态机规则）+ 需求评审闭环（POST /{id}/review）；
- 需求变更管理（CR 前后快照 Diff + 工时/排期影响评估 + 版本号 v1->v2 + 自动通知研测与子任务责任人）；
- 按当前筛选条件实时导出美化 Excel（GET /export）；
- 一键多端或自定义清单拆分研发/测试子任务（POST /{id}/split-tasks）；
- 全链路追溯（子需求、子任务、关联 PRD 文档、测试用例覆盖、研发自测单、缺陷、work_item_links）；
- 3 级评论树（编辑/软删审计留痕）+ 完整变更审计历史（wi_histories）。
"""

from __future__ import annotations

import io
import re
import uuid
from datetime import date, datetime
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from sqlalchemy import case, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_active_user
from app.core.database import get_async_session
from app.core.module_registry import module_registry
from app.models.base import utc_now
from app.models.requirement_document import RequirementDocument
from app.models.user import User
from app.models.version import Version
from app.modules.projects.facade import (
    ScheduleContainerMeta,
    apply_project_scope_filter,
    assert_project_access,
    assert_project_collaborate_by_id,
    assert_project_comment_by_id,
    get_collaborate_project_ids,
    get_projects_map,
    get_schedule_container_meta,
    get_versions_map,
    get_visible_project_ids,
    invalidate_project_brief_cache,
    is_project_baseline_locked,
    notify_project_metrics_dirty,
)
from app.modules.work_items.defects.models import Defect, DefectState
from app.modules.work_items.shared.east8_time import east8_today
from app.modules.work_items.shared.link_service import create_link, delete_link, list_links_for_entity
from app.modules.work_items.shared.req_task_models import (
    REQ_BUSINESS_VALUES,
    REQ_CHANGE_TYPES,
    REQ_CLOSED_STATUSES,
    REQ_DONE_STATUSES,
    REQ_REVIEW_STATUSES,
    REQ_SOURCES,
    REQ_STATUSES,
    REQ_TYPES,
    TASK_DONE_STATUSES,
    WIComment,
    WIHistory,
    WIRequirement,
    WIRequirementChange,
    WITask,
    next_wi_seq,
)
from app.modules.work_items.shared.req_task_schemas import (
    REQ_CHANGE_TYPE_LABELS,
    REQ_REVIEW_LABELS,
    REQ_SOURCE_LABELS,
    REQ_STATUS_LABELS,
    REQ_TYPE_LABELS,
    REQ_VALUE_LABELS,
    RequirementBatchUpdate,
    RequirementChangeCreate,
    RequirementChangeDecideRequest,
    RequirementCreate,
    RequirementReviewRequest,
    RequirementUpdate,
    SplitTasksRequest,
    WICommentCreate,
    WICommentUpdate,
    WILinkCreate,
    build_requirement_snapshot,
    create_wi_comment_with_notify,
    notify_wi_stakeholders,
    record_wi_history,
    serialize_requirement,
    serialize_requirement_change,
    serialize_task,
    serialize_wi_comment,
    serialize_wi_history,
    serialize_wi_link,
    soft_delete_wi_comment_audited,
    update_wi_comment_audited,
)

router = APIRouter()

CLOSED_DEFECT_FALLBACK = {"已关闭", "关闭", "closed", "已拒绝", "rejected", "已取消", "cancelled"}

PLATFORM_LABEL_MAP = {
    "web": "Web 前端",
    "android": "Android 端",
    "ios": "iOS 端",
    "backend": "后端服务",
    "api": "接口联调",
    "qa": "测试验证",
}


async def _load_req(db: AsyncSession, tenant_id: uuid.UUID, req_id_or_code: str | uuid.UUID) -> WIRequirement:
    raw = str(req_id_or_code).strip()
    conds = [WIRequirement.tenant_id == tenant_id, WIRequirement.is_deleted.is_(False)]
    matched_uuid: uuid.UUID | None = None
    try:
        matched_uuid = uuid.UUID(raw)
    except ValueError:
        matched_uuid = None

    if matched_uuid is not None:
        conds.append(WIRequirement.id == matched_uuid)
    elif raw.upper().startswith("REQ-"):
        try:
            seq_val = int(raw.upper().replace("REQ-", "").strip())
            conds.append(WIRequirement.seq == seq_val)
        except ValueError:
            raise HTTPException(status_code=404, detail="需求不存在")
    else:
        raise HTTPException(status_code=404, detail="需求不存在")

    row = (
        await db.execute(
            select(WIRequirement)
            .where(*conds)
            .options(
                selectinload(WIRequirement.owner),
                selectinload(WIRequirement.dev_owner),
                selectinload(WIRequirement.qa_owner),
                selectinload(WIRequirement.reviewed_by),
            )
        )
    ).scalars().first()
    if not row:
        raise HTTPException(status_code=404, detail="需求不存在")
    return row


def _safe_excel_cell(val: Any) -> Any:
    """防 Excel 公式注入（CSV/XLSX Formula Injection）：对以 =/+/-/ @ / Tab / CR 开头的文本前加单引号"""
    if isinstance(val, str) and val and val[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + val
    return val


async def _validate_req_users_and_version(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID | None,
    user_ids: list[uuid.UUID | None] | None = None,
    version_id: uuid.UUID | None = None,
) -> dict[uuid.UUID, str]:
    """校验需求干系人归属同租户、关联版本归属同租户且与当前项目一致"""
    uid_names: dict[uuid.UUID, str] = {}
    clean_uids = list({u for u in (user_ids or []) if u is not None})
    if clean_uids:
        u_rows = (
            await db.execute(select(User).where(User.id.in_(clean_uids), User.tenant_id == tenant_id))
        ).scalars().all()
        uid_names = {u.id: (u.full_name or u.username) for u in u_rows}
        for cand in clean_uids:
            if cand not in uid_names:
                raise HTTPException(status_code=404, detail="指定负责人不存在或不属于当前租户")
    if version_id is not None:
        v_conds = [
            Version.id == version_id,
            Version.tenant_id == tenant_id,
            Version.is_deleted.is_(False),
        ]
        if project_id is not None:
            v_conds.append(Version.project_id == project_id)
        valid_v = (await db.execute(select(Version.id).where(*v_conds))).scalar_one_or_none()
        if not valid_v:
            raise HTTPException(status_code=404, detail="关联版本不存在或不属于当前项目")
    return uid_names


async def _validate_req_parent_and_doc(
    db: AsyncSession,
    *,
    current_user: User,
    tenant_id: uuid.UUID,
    parent_id: uuid.UUID | None = None,
    requirement_doc_id: uuid.UUID | None = None,
    self_req_id: uuid.UUID | None = None,
    target_project_id: uuid.UUID | None = None,
) -> None:
    """校验父需求（跨租户隔离 + 私密项目权限 + 防自环与祖先循环引用）与关联 PRD 文档合法性"""
    if parent_id is not None:
        if self_req_id is not None and parent_id == self_req_id:
            raise HTTPException(status_code=400, detail="父需求不能指向自身")
        p_obj = (
            await db.execute(
                select(WIRequirement).where(
                    WIRequirement.id == parent_id,
                    WIRequirement.tenant_id == tenant_id,
                    WIRequirement.is_deleted.is_(False),
                )
            )
        ).scalars().first()
        if not p_obj:
            raise HTTPException(status_code=404, detail="指定的父需求不存在")
        if p_obj.project_id is not None:
            try:
                await assert_project_access(db, current_user, p_obj.project_id, module="work_items", action="read")
            except PermissionError as exc:
                raise HTTPException(status_code=403, detail=str(exc))
            if target_project_id is not None and p_obj.project_id != target_project_id:
                raise HTTPException(status_code=400, detail="父需求不属于当前项目")

        cur_pid = p_obj.parent_id
        visited: set[uuid.UUID] = {p_obj.id}
        if self_req_id is not None:
            visited.add(self_req_id)
        hops = 0
        while cur_pid is not None and hops < 16:
            if cur_pid in visited:
                raise HTTPException(status_code=400, detail="不能形成父子需求循环引用")
            visited.add(cur_pid)
            cur_pid = (
                await db.execute(
                    select(WIRequirement.parent_id).where(
                        WIRequirement.id == cur_pid,
                        WIRequirement.tenant_id == tenant_id,
                        WIRequirement.is_deleted.is_(False),
                    )
                )
            ).scalar_one_or_none()
            hops += 1

        if self_req_id is not None:
            frontier = {self_req_id}
            seen_down = {self_req_id}
            for _ in range(16):
                cids = list(
                    (
                        await db.execute(
                            select(WIRequirement.id).where(
                                WIRequirement.tenant_id == tenant_id,
                                WIRequirement.is_deleted.is_(False),
                                WIRequirement.parent_id.in_(frontier),
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                nxt = set()
                for cid in cids:
                    if cid == parent_id:
                        raise HTTPException(status_code=400, detail="不能将需求挂到自身的子孙需求下")
                    if cid not in seen_down:
                        seen_down.add(cid)
                        nxt.add(cid)
                if not nxt:
                    break
                frontier = nxt

    if requirement_doc_id is not None:
        doc_row = (
            await db.execute(
                select(RequirementDocument.id, RequirementDocument.project_id).where(
                    RequirementDocument.id == requirement_doc_id,
                    RequirementDocument.tenant_id == tenant_id,
                    RequirementDocument.is_deleted.is_(False),
                )
            )
        ).first()
        if not doc_row:
            raise HTTPException(status_code=404, detail="关联的 PRD 需求文档不存在")
        if doc_row[1] is not None:
            try:
                await assert_project_access(db, current_user, doc_row[1], module="work_items", action="read")
            except PermissionError as exc:
                raise HTTPException(status_code=403, detail=str(exc))


async def _apply_req_container_inheritance(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID | None,
    version_id: uuid.UUID | None,
    sprint_id: uuid.UUID | None,
    milestone_id: uuid.UUID | None,
    planned_start: date | None,
    planned_end: date | None,
    old_project_id: uuid.UUID | None = None,
    old_sprint_id: uuid.UUID | None = None,
    old_milestone_id: uuid.UUID | None = None,
    explicit_version: bool = False,
    explicit_start: bool = False,
    explicit_end: bool = False,
) -> tuple[uuid.UUID | None, uuid.UUID | None, date | None, date | None]:
    """
    排期容器空值自动继承与换绑同界智能顺延：
    - 首次绑迭代/节点：仅当 version_id 或 planned_start/end 为空时自动回填；
    - 换绑迭代/节点：若原 planned_end 恰好等于旧容器 end_date（跟随态），自动顺延至新容器起止日，绝不覆盖人工精调子区间。
    """
    if sprint_id is None and milestone_id is None:
        return project_id, version_id, planned_start, planned_end

    new_meta = await get_schedule_container_meta(
        db,
        tenant_id=tenant_id,
        project_id=project_id,
        sprint_id=sprint_id,
        milestone_id=milestone_id,
    )
    eff_pid = project_id or new_meta.project_id
    old_meta: ScheduleContainerMeta | None = None
    if (old_sprint_id and old_sprint_id != sprint_id) or (old_milestone_id and old_milestone_id != milestone_id):
        try:
            old_meta = await get_schedule_container_meta(
                db,
                tenant_id=tenant_id,
                project_id=old_project_id,
                sprint_id=old_sprint_id,
                milestone_id=old_milestone_id,
            )
        except Exception:
            old_meta = None

    eff_vid = version_id
    if not explicit_version and new_meta.version_id is not None:
        if eff_vid is None or (old_meta and old_meta.version_id and eff_vid == old_meta.version_id):
            eff_vid = new_meta.version_id

    eff_start = planned_start
    eff_end = planned_end
    was_following_end = eff_end is None or (old_meta is not None and old_meta.end_date is not None and eff_end == old_meta.end_date)
    if not explicit_end and was_following_end and new_meta.end_date is not None:
        eff_end = new_meta.end_date
    if not explicit_start and new_meta.start_date is not None:
        if eff_start is None or (was_following_end and old_meta is not None and old_meta.start_date is not None and eff_start == old_meta.start_date):
            eff_start = new_meta.start_date

    return eff_pid, eff_vid, eff_start, eff_end


async def _cascade_sync_req_tasks(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    req: WIRequirement,
    old_project_id: uuid.UUID | None,
    old_version_id: uuid.UUID | None = None,
    old_sprint_id: uuid.UUID | None = None,
    old_milestone_id: uuid.UUID | None = None,
    old_planned_start: date | None = None,
    old_planned_end: date | None = None,
) -> None:
    """
    当需求立项 / 迁移项目或调整版本/迭代/里程碑排期时：
    1. 若迁入新项目且新项目已锁基线，自动标记 req.is_scope_change = True；
    2. 级联同步该需求名下子任务的 project_id 及排期归属（对空日期或同界跟随态子任务同步顺延，保护精调子区间）。
    """
    project_changed = req.project_id != old_project_id
    schedule_changed = (
        req.version_id != old_version_id
        or req.sprint_id != old_sprint_id
        or req.milestone_id != old_milestone_id
        or req.planned_end != old_planned_end
    )
    if project_changed and req.project_id is not None:
        if await is_project_baseline_locked(db, tenant_id=tenant_id, project_id=req.project_id):
            req.is_scope_change = True

    if not project_changed and not schedule_changed:
        return

    child_tasks = list(
        (
            await db.execute(
                select(WITask).where(
                    WITask.tenant_id == tenant_id,
                    WITask.requirement_id == req.id,
                    WITask.is_deleted.is_(False),
                )
            )
        )
        .scalars()
        .all()
    )
    for ct in child_tasks:
        if project_changed:
            ct.project_id = req.project_id
            ct.version_id = req.version_id
            ct.sprint_id = req.sprint_id
            ct.milestone_id = req.milestone_id
        else:
            if req.version_id != old_version_id and ct.version_id in (None, old_version_id):
                ct.version_id = req.version_id
            if req.sprint_id != old_sprint_id and ct.sprint_id in (None, old_sprint_id):
                ct.sprint_id = req.sprint_id
            if req.milestone_id != old_milestone_id and ct.milestone_id in (None, old_milestone_id):
                ct.milestone_id = req.milestone_id
        if req.planned_end is not None and (ct.planned_end is None or (old_planned_end is not None and ct.planned_end == old_planned_end)):
            ct.planned_end = req.planned_end
            if req.planned_start is not None and (ct.planned_start is None or (old_planned_start is not None and ct.planned_start == old_planned_start)):
                ct.planned_start = req.planned_start


def _build_req_base_stmt(
    current_user: User,
    visible_pids: set[uuid.UUID] | None,
    *,
    project_id: uuid.UUID | None = None,
    unassigned_project: bool = False,
    version_id: uuid.UUID | None = None,
    sprint_id: uuid.UUID | None = None,
    milestone_id: uuid.UUID | None = None,
    unassigned_sprint: bool = False,
    parent_id: uuid.UUID | None = None,
    root_only: bool = False,
    status_filter: str | None = None,
    priority: str | None = None,
    owner_id: uuid.UUID | None = None,
    req_type: str | None = None,
    source: str | None = None,
    business_value: str | None = None,
    review_status: str | None = None,
    platform_tag: str | None = None,
    scope_change_only: bool = False,
    changed_only: bool = False,
    overdue_only: bool = False,
    mine_only: bool = False,
    keyword: str | None = None,
) -> Any:
    stmt = select(WIRequirement).where(
        WIRequirement.tenant_id == current_user.tenant_id,
        WIRequirement.is_deleted.is_(False),
    )
    stmt = apply_project_scope_filter(
        stmt,
        WIRequirement.project_id,
        visible_pids,
        collaborator_clause=or_(
            WIRequirement.owner_id == current_user.id,
            WIRequirement.dev_owner_id == current_user.id,
            WIRequirement.qa_owner_id == current_user.id,
            WIRequirement.created_by_id == current_user.id,
        ),
    )
    if project_id:
        stmt = stmt.where(WIRequirement.project_id == project_id)
    elif unassigned_project:
        stmt = stmt.where(WIRequirement.project_id.is_(None))
    if version_id:
        stmt = stmt.where(WIRequirement.version_id == version_id)
    if sprint_id:
        stmt = stmt.where(WIRequirement.sprint_id == sprint_id)
    elif unassigned_sprint:
        stmt = stmt.where(WIRequirement.sprint_id.is_(None))
    if milestone_id:
        stmt = stmt.where(WIRequirement.milestone_id == milestone_id)
    if parent_id:
        stmt = stmt.where(WIRequirement.parent_id == parent_id)
    elif root_only:
        stmt = stmt.where(WIRequirement.parent_id.is_(None))
    if status_filter:
        statuses = [s.strip() for s in status_filter.split(",") if s.strip()]
        if statuses:
            stmt = stmt.where(WIRequirement.status.in_(statuses))
    if priority:
        prios = [p.strip() for p in priority.split(",") if p.strip()]
        if prios:
            stmt = stmt.where(WIRequirement.priority.in_(prios))
    if owner_id:
        stmt = stmt.where(
            or_(
                WIRequirement.owner_id == owner_id,
                WIRequirement.dev_owner_id == owner_id,
                WIRequirement.qa_owner_id == owner_id,
            )
        )
    if mine_only:
        stmt = stmt.where(
            or_(
                WIRequirement.owner_id == current_user.id,
                WIRequirement.dev_owner_id == current_user.id,
                WIRequirement.qa_owner_id == current_user.id,
            )
        )
    if req_type:
        stmt = stmt.where(WIRequirement.req_type == req_type)
    if source:
        stmt = stmt.where(WIRequirement.source == source)
    if business_value:
        stmt = stmt.where(WIRequirement.business_value == business_value)
    if review_status:
        stmt = stmt.where(WIRequirement.review_status == review_status)
    if platform_tag:
        stmt = stmt.where(WIRequirement.platform_tags.contains([platform_tag]))
    if scope_change_only:
        stmt = stmt.where(WIRequirement.is_scope_change.is_(True))
    if changed_only:
        stmt = stmt.where(WIRequirement.change_count > 0)
    if overdue_only:
        today_e8 = east8_today()
        stmt = stmt.where(
            WIRequirement.planned_end.is_not(None),
            WIRequirement.planned_end < today_e8,
            ~WIRequirement.status.in_(list(REQ_CLOSED_STATUSES)),
        )
    if keyword and keyword.strip():
        kw = keyword.strip()
        conds = [WIRequirement.title.ilike(f"%{kw}%")]
        if kw.upper().startswith("REQ-"):
            try:
                seq_num = int(kw.upper().replace("REQ-", "").strip())
                conds.append(WIRequirement.seq == seq_num)
            except ValueError:
                pass
        stmt = stmt.where(or_(*conds))
    return stmt


async def _enrich_requirements_batch(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    rows: list[WIRequirement],
    include_tasks: bool = True,
    current_user: User | None = None,
) -> list[dict[str, Any]]:
    req_ids = [r.id for r in rows]
    if not req_ids:
        return []
    editable_pids: set[uuid.UUID] | None = None
    if current_user is not None:
        editable_pids = await get_collaborate_project_ids(db, current_user, [r.project_id for r in rows])

    tasks_by_req: dict[uuid.UUID, list[WITask]] = {}
    defect_counts: dict[uuid.UUID, tuple[int, int]] = {}
    comment_counts: dict[uuid.UUID, int] = {}
    parent_map: dict[uuid.UUID, tuple[str, str]] = {}
    children_counts: dict[uuid.UUID, int] = {}
    pending_changes: dict[uuid.UUID, int] = {}
    test_trace: dict[uuid.UUID, dict[str, Any]] = {}

    child_tasks = list(
        (
            await db.execute(
                select(WITask)
                .where(
                    WITask.tenant_id == tenant_id,
                    WITask.is_deleted.is_(False),
                    WITask.requirement_id.in_(req_ids),
                )
                .options(selectinload(WITask.assignee), selectinload(WITask.reporter))
                .order_by(WITask.seq.asc())
            )
        )
        .scalars()
        .all()
    )
    for t in child_tasks:
        if t.requirement_id:
            tasks_by_req.setdefault(t.requirement_id, []).append(t)

    # 父需求映射与子需求计数
    parent_ids = {r.parent_id for r in rows if r.parent_id}
    if parent_ids:
        p_rows = (
            await db.execute(
                select(WIRequirement.id, WIRequirement.seq, WIRequirement.title).where(
                    WIRequirement.tenant_id == tenant_id,
                    WIRequirement.id.in_(parent_ids),
                    WIRequirement.is_deleted.is_(False),
                )
            )
        ).all()
        parent_map = {pid: (f"REQ-{int(seq or 0):03d}", title) for pid, seq, title in p_rows}

    ch_rows = (
        await db.execute(
            select(WIRequirement.parent_id, func.count(WIRequirement.id))
            .where(
                WIRequirement.tenant_id == tenant_id,
                WIRequirement.is_deleted.is_(False),
                WIRequirement.parent_id.in_(req_ids),
            )
            .group_by(WIRequirement.parent_id)
        )
    ).all()
    children_counts = {pid: int(cnt or 0) for pid, cnt in ch_rows if pid}

    pch_rows = (
        await db.execute(
            select(WIRequirementChange.requirement_id, func.count(WIRequirementChange.id))
            .where(
                WIRequirementChange.tenant_id == tenant_id,
                WIRequirementChange.requirement_id.in_(req_ids),
                WIRequirementChange.status == "pending",
            )
            .group_by(WIRequirementChange.requirement_id)
        )
    ).all()
    pending_changes = {rid: int(cnt or 0) for rid, cnt in pch_rows}

    closed_states = set(
        (
            await db.execute(
                select(DefectState.name).where(DefectState.tenant_id == tenant_id, DefectState.is_closed.is_(True))
            )
        )
        .scalars()
        .all()
    )
    def_rows = (
        await db.execute(
            select(Defect.requirement_id, Defect.status, func.count(Defect.id))
            .where(Defect.tenant_id == tenant_id, Defect.requirement_id.in_(req_ids))
            .group_by(Defect.requirement_id, Defect.status)
        )
    ).all()
    for rid, st, cnt in def_rows:
        if not rid:
            continue
        tot, opn = defect_counts.get(rid, (0, 0))
        n = int(cnt or 0)
        tot += n
        st_c = (st or "").strip()
        if st_c not in closed_states and st_c.lower() not in CLOSED_DEFECT_FALLBACK:
            opn += n
        defect_counts[rid] = (tot, opn)

    cm_rows = (
        await db.execute(
            select(WIComment.entity_id, func.count(WIComment.id))
            .where(
                WIComment.tenant_id == tenant_id,
                WIComment.entity_type == "requirement",
                WIComment.entity_id.in_(req_ids),
                WIComment.is_deleted.is_(False),
            )
            .group_by(WIComment.entity_id)
        )
    ).all()
    comment_counts = {eid: int(cnt or 0) for eid, cnt in cm_rows}

    if module_registry.is_enabled("test_management"):
        try:
            from app.modules.test_management.facade import get_requirement_testing_traceability

            test_trace = await get_requirement_testing_traceability(
                db, tenant_id=tenant_id, requirement_ids=req_ids, include_items=False
            )
        except Exception:
            test_trace = {}

    items: list[dict[str, Any]] = []
    for r in rows:
        tlist = tasks_by_req.get(r.id, [])
        active_t = [t for t in tlist if t.status != "cancelled"]
        # 3 级任务防重复计数：仅统计叶子任务工时
        parent_t_ids = {t.parent_id for t in active_t if t.parent_id}
        leaf_t = [t for t in active_t if t.id not in parent_t_ids]
        dev_t = [t for t in active_t if (t.task_type or "dev") != "test"]
        qa_t = [t for t in active_t if (t.task_type or "dev") == "test"]
        t_done = sum(1 for t in active_t if t.status in TASK_DONE_STATUSES)
        t_hrs_sum = sum(float(t.estimate_hours or 0.0) for t in leaf_t)
        d_tot, d_open = defect_counts.get(r.id, (0, 0))
        tr = test_trace.get(r.id, {})
        pcode, ptitle = parent_map.get(r.parent_id, (None, None)) if r.parent_id else (None, None)
        row_can_edit = True if (editable_pids is None or r.project_id is None) else (r.project_id in editable_pids)
        preview = (
            [serialize_task(t, requirement_code=r.req_code, requirement_title=r.title, can_edit=row_can_edit) for t in tlist]
            if include_tasks
            else []
        )
        items.append(
            serialize_requirement(
                r,
                task_total=len(active_t),
                task_done=t_done,
                dev_task_total=len(dev_t),
                dev_task_done=sum(1 for t in dev_t if t.status in TASK_DONE_STATUSES),
                qa_task_total=len(qa_t),
                qa_task_done=sum(1 for t in qa_t if t.status in TASK_DONE_STATUSES),
                tasks_hours_total=t_hrs_sum,
                defect_total=d_tot,
                open_defect_count=d_open,
                case_total=int(tr.get("case_total", 0)),
                case_passed=int(tr.get("case_passed", 0)),
                case_failed=int(tr.get("case_failed", 0)),
                parent_code=pcode,
                parent_title=ptitle,
                children_count=children_counts.get(r.id, 0),
                pending_change_count=pending_changes.get(r.id, 0),
                tasks_preview=preview,
                comment_count=comment_counts.get(r.id, 0),
                can_edit=row_can_edit,
            )
        )
    return items


@router.get("")
async def list_requirements(
    project_id: uuid.UUID | None = Query(None),
    unassigned_project: bool = Query(False, description="仅看未归属项目的全局需求池"),
    version_id: uuid.UUID | None = Query(None),
    sprint_id: uuid.UUID | None = Query(None),
    milestone_id: uuid.UUID | None = Query(None),
    unassigned_sprint: bool = Query(False, description="仅看未排期需求（Backlog）"),
    parent_id: uuid.UUID | None = Query(None),
    root_only: bool = Query(False),
    status_filter: str | None = Query(None, alias="status"),
    priority: str | None = Query(None),
    owner_id: uuid.UUID | None = Query(None),
    req_type: str | None = Query(None),
    source: str | None = Query(None),
    business_value: str | None = Query(None),
    review_status: str | None = Query(None),
    platform_tag: str | None = Query(None),
    scope_change_only: bool = Query(False),
    changed_only: bool = Query(False, description="仅看发生过正式需求变更的条目"),
    overdue_only: bool = Query(False),
    mine_only: bool = Query(False),
    keyword: str | None = Query(None),
    sort_by: str = Query("created_desc", description="created_desc / updated_desc / priority_asc / planned_end_asc"),
    include_tasks: bool = Query(True, description="是否附带子任务树形预览"),
    skip: int = Query(0, ge=0),
    limit: int = Query(150, ge=1, le=500),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    visible_pids = await get_visible_project_ids(db, current_user, module="work_items", action="read")
    stmt = _build_req_base_stmt(
        current_user,
        visible_pids,
        project_id=project_id,
        unassigned_project=unassigned_project,
        version_id=version_id,
        sprint_id=sprint_id,
        milestone_id=milestone_id,
        unassigned_sprint=unassigned_sprint,
        parent_id=parent_id,
        root_only=root_only,
        status_filter=status_filter,
        priority=priority,
        owner_id=owner_id,
        req_type=req_type,
        source=source,
        business_value=business_value,
        review_status=review_status,
        platform_tag=platform_tag,
        scope_change_only=scope_change_only,
        changed_only=changed_only,
        overdue_only=overdue_only,
        mine_only=mine_only,
        keyword=keyword,
    )

    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())

    if sort_by == "updated_desc":
        order_clauses = (WIRequirement.updated_at.desc(), WIRequirement.seq.desc())
    elif sort_by == "priority_asc":
        prio_rank = case(
            (WIRequirement.priority == "P0", 0),
            (WIRequirement.priority == "P1", 1),
            (WIRequirement.priority == "P2", 2),
            (WIRequirement.priority == "P3", 3),
            else_=9,
        )
        order_clauses = (prio_rank.asc(), WIRequirement.seq.desc())
    elif sort_by == "planned_end_asc":
        order_clauses = (WIRequirement.planned_end.asc().nullslast(), WIRequirement.seq.desc())
    else:
        order_clauses = (WIRequirement.created_at.desc(), WIRequirement.seq.desc())

    rows = list(
        (
            await db.execute(
                stmt.options(
                    selectinload(WIRequirement.owner),
                    selectinload(WIRequirement.dev_owner),
                    selectinload(WIRequirement.qa_owner),
                    selectinload(WIRequirement.reviewed_by),
                )
                .order_by(*order_clauses)
                .offset(skip)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )

    items = await _enrich_requirements_batch(
        db, tenant_id=current_user.tenant_id, rows=rows, include_tasks=include_tasks, current_user=current_user
    )

    # 快捷视角统计 facets（直接复用 scope_stmt.with_only_columns，杜绝 subquery 笛卡尔积）
    scope_stmt = _build_req_base_stmt(current_user, visible_pids, project_id=project_id if project_id else None)
    today_e8 = east8_today()
    facet_rows = (
        await db.execute(
            scope_stmt.with_only_columns(
                WIRequirement.project_id,
                WIRequirement.owner_id,
                WIRequirement.dev_owner_id,
                WIRequirement.qa_owner_id,
                WIRequirement.review_status,
                WIRequirement.status,
                WIRequirement.is_scope_change,
                WIRequirement.change_count,
                WIRequirement.planned_end,
            )
        )
    ).all()
    facets = {
        "all": len(facet_rows),
        "unassigned": 0,
        "mine": 0,
        "pending_review": 0,
        "scope_change": 0,
        "changed": 0,
        "overdue": 0,
    }
    for f_pid, f_own, f_dev, f_qa, f_rev, f_st, f_sc, f_chg, f_end in facet_rows:
        if f_pid is None:
            facets["unassigned"] += 1
        if current_user.id in (f_own, f_dev, f_qa):
            facets["mine"] += 1
        if f_st == "reviewing":
            facets["pending_review"] += 1
        if f_sc:
            facets["scope_change"] += 1
        if (f_chg or 0) > 0:
            facets["changed"] += 1
        if f_end and f_st not in REQ_CLOSED_STATUSES and f_end < today_e8:
            facets["overdue"] += 1

    return {"items": items, "total": total, "facets": facets}


@router.get("/export")
async def export_requirements_excel(
    project_id: uuid.UUID | None = Query(None),
    unassigned_project: bool = Query(False),
    version_id: uuid.UUID | None = Query(None),
    sprint_id: uuid.UUID | None = Query(None),
    unassigned_sprint: bool = Query(False),
    milestone_id: uuid.UUID | None = Query(None),
    status_filter: str | None = Query(None, alias="status"),
    priority: str | None = Query(None),
    owner_id: uuid.UUID | None = Query(None),
    req_type: str | None = Query(None),
    source: str | None = Query(None),
    business_value: str | None = Query(None),
    review_status: str | None = Query(None),
    platform_tag: str | None = Query(None),
    scope_change_only: bool = Query(False),
    changed_only: bool = Query(False),
    overdue_only: bool = Query(False),
    mine_only: bool = Query(False),
    keyword: str | None = Query(None),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> StreamingResponse:
    """按当前筛选条件实时导出需求池 Excel 报表（.xlsx）"""
    visible_pids = await get_visible_project_ids(db, current_user, module="work_items", action="read")
    stmt = _build_req_base_stmt(
        current_user,
        visible_pids,
        project_id=project_id,
        unassigned_project=unassigned_project,
        version_id=version_id,
        sprint_id=sprint_id,
        unassigned_sprint=unassigned_sprint,
        milestone_id=milestone_id,
        status_filter=status_filter,
        priority=priority,
        owner_id=owner_id,
        req_type=req_type,
        source=source,
        business_value=business_value,
        review_status=review_status,
        platform_tag=platform_tag,
        scope_change_only=scope_change_only,
        changed_only=changed_only,
        overdue_only=overdue_only,
        mine_only=mine_only,
        keyword=keyword,
    )
    rows = list(
        (
            await db.execute(
                stmt.options(
                    selectinload(WIRequirement.owner),
                    selectinload(WIRequirement.dev_owner),
                    selectinload(WIRequirement.qa_owner),
                    selectinload(WIRequirement.reviewed_by),
                )
                .order_by(WIRequirement.created_at.desc(), WIRequirement.seq.desc())
                .limit(2000)
            )
        )
        .scalars()
        .all()
    )
    items = await _enrich_requirements_batch(db, tenant_id=current_user.tenant_id, rows=rows, include_tasks=False)

    pids = [uuid.UUID(it["project_id"]) for it in items if it.get("project_id")]
    vids = [uuid.UUID(it["version_id"]) for it in items if it.get("version_id")]
    proj_map = await get_projects_map(db, current_user.tenant_id, pids) if pids else {}
    ver_map = await get_versions_map(db, current_user.tenant_id, vids) if vids else {}

    wb = Workbook()
    ws = wb.active
    ws.title = "需求清单"

    headers = [
        ("编号", 12),
        ("需求标题", 36),
        ("类型", 12),
        ("所属项目", 24),
        ("关联版本", 14),
        ("优先级", 10),
        ("状态", 12),
        ("评审结论", 12),
        ("规格版本", 10),
        ("变更次数", 10),
        ("基线后插单", 12),
        ("需求来源", 12),
        ("业务价值", 10),
        ("产品负责人", 14),
        ("研发负责人", 14),
        ("测试负责人", 14),
        ("涉及端侧", 18),
        ("预估/汇总工时(h)", 16),
        ("研发任务进度", 14),
        ("测试任务进度", 14),
        ("用例通过/总数", 14),
        ("未关缺陷", 10),
        ("验收标准(DoD)", 14),
        ("计划开始", 13),
        ("计划截止", 13),
        ("是否逾期", 10),
        ("标签", 18),
        ("创建时间", 18),
    ]
    header_fill = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True, size=10)
    for col_idx, (title, width) in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col_idx, value=title)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.column_dimensions[cell.column_letter].width = width
    ws.freeze_panes = "A2"

    for row_idx, it in enumerate(items, start=2):
        pid_u = uuid.UUID(it["project_id"]) if it.get("project_id") else None
        vid_u = uuid.UUID(it["version_id"]) if it.get("version_id") else None
        proj_name = proj_map[pid_u].name if pid_u and pid_u in proj_map else "未立项公共需求池"
        ver_name = ver_map[vid_u].display_label if vid_u and vid_u in ver_map else "-"
        eff_hrs = it["tasks_hours_total"] if (it.get("tasks_hours_total") or 0) > 0 else (it.get("estimate_hours") or 0)
        vals = [
            it["req_code"],
            it["title"],
            REQ_TYPE_LABELS.get(it["req_type"], it["req_type"]),
            proj_name,
            ver_name,
            it["priority"],
            REQ_STATUS_LABELS.get(it["status"], it["status"]),
            REQ_REVIEW_LABELS.get(it["review_status"], it["review_status"]),
            f"v{it['spec_version']}",
            it["change_count"],
            "是" if it["is_scope_change"] else "否",
            REQ_SOURCE_LABELS.get(it["source"], it["source"]),
            REQ_VALUE_LABELS.get(it["business_value"], it["business_value"]),
            (it["owner"]["full_name"] or it["owner"]["username"]) if it.get("owner") else "-",
            (it["dev_owner"]["full_name"] or it["dev_owner"]["username"]) if it.get("dev_owner") else "-",
            (it["qa_owner"]["full_name"] or it["qa_owner"]["username"]) if it.get("qa_owner") else "-",
            "、".join(PLATFORM_LABEL_MAP.get(p, p) for p in (it.get("platform_tags") or [])) or "-",
            eff_hrs,
            f"{it['dev_task_done']}/{it['dev_task_total']}",
            f"{it['qa_task_done']}/{it['qa_task_total']}",
            f"{it['case_passed']}/{it['case_total']}",
            it["open_defect_count"],
            f"{it['acceptance_done']}/{it['acceptance_total']}",
            it.get("planned_start") or "-",
            it.get("planned_end") or "-",
            "已逾期" if it.get("is_overdue") else "正常",
            "、".join(it.get("tags") or []) or "-",
            (it.get("created_at") or "")[:16].replace("T", " "),
        ]
        for col_idx, v in enumerate(vals, start=1):
            c = ws.cell(row=row_idx, column=col_idx, value=_safe_excel_cell(v))
            c.alignment = Alignment(vertical="center", wrap_text=(col_idx == 2))

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    filename = f"需求清单_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    encoded = quote(filename)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded}"},
    )


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_requirement(
    body: RequirementCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    await assert_project_collaborate_by_id(db, current_user, body.project_id)
    if body.status not in REQ_STATUSES:
        raise HTTPException(status_code=400, detail=f"非法需求状态: {body.status}")

    eff_pid, eff_vid, eff_start, eff_end = await _apply_req_container_inheritance(
        db,
        tenant_id=current_user.tenant_id,
        project_id=body.project_id,
        version_id=body.version_id,
        sprint_id=body.sprint_id,
        milestone_id=body.milestone_id,
        planned_start=body.planned_start,
        planned_end=body.planned_end,
        explicit_version=body.version_id is not None,
        explicit_start=body.planned_start is not None,
        explicit_end=body.planned_end is not None,
    )
    if eff_pid and eff_pid != body.project_id:
        await assert_project_collaborate_by_id(db, current_user, eff_pid)
    await _validate_req_parent_and_doc(
        db,
        current_user=current_user,
        tenant_id=current_user.tenant_id,
        parent_id=body.parent_id,
        requirement_doc_id=body.requirement_doc_id,
        target_project_id=eff_pid,
    )
    await _validate_req_users_and_version(
        db,
        tenant_id=current_user.tenant_id,
        project_id=eff_pid,
        user_ids=[body.owner_id, body.dev_owner_id, body.qa_owner_id],
        version_id=eff_vid,
    )

    seq = await next_wi_seq(db, "seq_wi_requirements_seq")
    baseline_locked = (
        await is_project_baseline_locked(db, tenant_id=current_user.tenant_id, project_id=eff_pid)
        if eff_pid
        else False
    )
    req = WIRequirement(
        tenant_id=current_user.tenant_id,
        seq=seq,
        project_id=eff_pid,
        version_id=eff_vid,
        sprint_id=body.sprint_id,
        milestone_id=body.milestone_id,
        parent_id=body.parent_id,
        requirement_doc_id=body.requirement_doc_id,
        title=body.title.strip(),
        description=body.description,
        req_type=body.req_type if body.req_type in REQ_TYPES else "feature",
        source=body.source if body.source in REQ_SOURCES else "product_plan",
        business_value=body.business_value if body.business_value in REQ_BUSINESS_VALUES else "medium",
        priority=body.priority,
        status=body.status,
        review_status=(
            "rejected"
            if body.status == "rejected"
            else ("approved" if body.status in ("ready", "in_progress", "testing", "accepted", "released") else "pending")
        ),
        owner_id=body.owner_id or current_user.id,
        dev_owner_id=body.dev_owner_id,
        qa_owner_id=body.qa_owner_id,
        story_points=body.estimate_hours if body.estimate_hours is not None else body.story_points,
        planned_start=eff_start,
        planned_end=eff_end,
        platform_tags=list(body.platform_tags or []),
        tags=list(body.tags or []),
        attachments=list(body.attachments or []),
        watcher_ids=list(body.watcher_ids or []),
        acceptance_criteria=list(body.acceptance_criteria or []),
        is_scope_change=baseline_locked,
        spec_version=1,
        change_count=0,
        created_by_id=current_user.id,
        updated_by_id=current_user.id,
    )
    db.add(req)
    await db.flush()
    await record_wi_history(
        db,
        tenant_id=current_user.tenant_id,
        project_id=req.project_id,
        entity_type="requirement",
        entity_id=req.id,
        operator_id=current_user.id,
        action_type="create",
        summary=f"创建需求 {req.req_code}「{req.title}」" + ("（项目已锁基线，自动标记为范围变更）" if baseline_locked else ""),
    )
    await db.commit()
    loaded = await _load_req(db, current_user.tenant_id, req.id)
    await invalidate_project_brief_cache(current_user.tenant_id, req.project_id)
    notify_project_metrics_dirty(current_user.tenant_id, req.project_id, "requirement_created")
    return serialize_requirement(loaded)


@router.post("/batch-update")
async def batch_update_requirements(
    body: RequirementBatchUpdate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    rows = list(
        (
            await db.execute(
                select(WIRequirement).where(
                    WIRequirement.tenant_id == current_user.tenant_id,
                    WIRequirement.is_deleted.is_(False),
                    WIRequirement.id.in_(body.ids),
                )
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        return {"updated": 0}
    fields_set = body.model_fields_set
    if "status" in fields_set and body.status and body.status not in REQ_STATUSES:
        raise HTTPException(status_code=400, detail=f"非法需求状态: {body.status}")
    if "review_status" in fields_set and body.review_status and body.review_status not in REQ_REVIEW_STATUSES:
        raise HTTPException(status_code=400, detail=f"非法评审状态: {body.review_status}")
    await _validate_req_users_and_version(
        db,
        tenant_id=current_user.tenant_id,
        project_id=body.project_id if ("project_id" in fields_set and body.project_id is not None) else None,
        user_ids=[
            body.owner_id if "owner_id" in fields_set else None,
            body.dev_owner_id if "dev_owner_id" in fields_set else None,
            body.qa_owner_id if "qa_owner_id" in fields_set else None,
        ],
        version_id=body.version_id if "version_id" in fields_set else None,
    )

    checked_pids: set[uuid.UUID] = set()
    if "project_id" in fields_set and body.project_id is not None:
        await assert_project_collaborate_by_id(db, current_user, body.project_id)
        checked_pids.add(body.project_id)

    for r in rows:
        old_pid = r.project_id
        old_vid = r.version_id
        old_sid = r.sprint_id
        old_mid = r.milestone_id
        old_pstart = r.planned_start
        old_pend = r.planned_end
        if old_pid and old_pid not in checked_pids:
            await assert_project_collaborate_by_id(db, current_user, old_pid)
            checked_pids.add(old_pid)
        changes: list[dict[str, Any]] = []
        if "project_id" in fields_set and r.project_id != body.project_id:
            r.project_id = body.project_id
            r.parent_id = None
            if body.project_id is None:
                r.version_id = None
                r.sprint_id = None
                r.milestone_id = None
            elif old_pid and old_pid != body.project_id:
                if "version_id" not in fields_set:
                    r.version_id = None
                if "sprint_id" not in fields_set:
                    r.sprint_id = None
                if "milestone_id" not in fields_set:
                    r.milestone_id = None
            changes.append({"field": "project_id", "label": "所属项目", "new": str(body.project_id) if body.project_id else "未立项池"})
        if "version_id" in fields_set:
            r.version_id = body.version_id
        if "sprint_id" in fields_set:
            r.sprint_id = body.sprint_id
        if "milestone_id" in fields_set:
            r.milestone_id = body.milestone_id
        if "planned_start" in fields_set:
            r.planned_start = body.planned_start
        if "planned_end" in fields_set:
            r.planned_end = body.planned_end
        if ("sprint_id" in fields_set or "milestone_id" in fields_set) and (r.sprint_id or r.milestone_id):
            eff_pid_b, eff_vid_b, eff_st_b, eff_ed_b = await _apply_req_container_inheritance(
                db,
                tenant_id=current_user.tenant_id,
                project_id=r.project_id,
                version_id=r.version_id,
                sprint_id=r.sprint_id,
                milestone_id=r.milestone_id,
                planned_start=r.planned_start,
                planned_end=r.planned_end,
                old_project_id=old_pid,
                old_sprint_id=old_sid,
                old_milestone_id=old_mid,
                explicit_version=("version_id" in fields_set and body.version_id is not None),
                explicit_start=("planned_start" in fields_set and body.planned_start is not None),
                explicit_end=("planned_end" in fields_set and body.planned_end is not None),
            )
            if eff_pid_b and eff_pid_b != r.project_id:
                if eff_pid_b not in checked_pids:
                    await assert_project_collaborate_by_id(db, current_user, eff_pid_b)
                    checked_pids.add(eff_pid_b)
                r.project_id = eff_pid_b
            r.version_id = eff_vid_b
            r.planned_start = eff_st_b
            r.planned_end = eff_ed_b
        await _cascade_sync_req_tasks(
            db,
            tenant_id=current_user.tenant_id,
            req=r,
            old_project_id=old_pid,
            old_version_id=old_vid,
            old_sprint_id=old_sid,
            old_milestone_id=old_mid,
            old_planned_start=old_pstart,
            old_planned_end=old_pend,
        )
        if "status" in fields_set and body.status and r.status != body.status:
            old_st = r.status
            r.status = body.status
            if body.status == "rejected":
                r.review_status = "rejected"
            elif body.status in ("ready", "in_progress", "testing", "accepted", "released") and (r.review_status or "pending") == "pending":
                r.review_status = "approved"
            if body.status in REQ_DONE_STATUSES and not r.actual_end:
                r.actual_end = east8_today()
            elif body.status not in REQ_DONE_STATUSES:
                r.actual_end = None
            changes.append({
                "field": "status",
                "label": "状态",
                "old": REQ_STATUS_LABELS.get(old_st, old_st),
                "new": REQ_STATUS_LABELS.get(body.status, body.status),
            })
        if "priority" in fields_set and body.priority and r.priority != body.priority:
            changes.append({"field": "priority", "label": "优先级", "old": r.priority, "new": body.priority})
            r.priority = body.priority
        if "req_type" in fields_set and body.req_type:
            r.req_type = body.req_type
        if "source" in fields_set and body.source:
            r.source = body.source
        if "business_value" in fields_set and body.business_value:
            r.business_value = body.business_value
        if "review_status" in fields_set and body.review_status:
            r.review_status = body.review_status
            r.reviewed_by_id = current_user.id
            r.reviewed_at = utc_now()
            changes.append({"field": "review_status", "label": "评审结论", "new": REQ_REVIEW_LABELS.get(body.review_status, body.review_status)})
        if "owner_id" in fields_set:
            r.owner_id = body.owner_id
        if "dev_owner_id" in fields_set:
            r.dev_owner_id = body.dev_owner_id
        if "qa_owner_id" in fields_set:
            r.qa_owner_id = body.qa_owner_id
        r.updated_by_id = current_user.id
        if changes:
            await record_wi_history(
                db,
                tenant_id=current_user.tenant_id,
                project_id=r.project_id,
                entity_type="requirement",
                entity_id=r.id,
                operator_id=current_user.id,
                action_type="status_change" if any(c["field"] == "status" for c in changes) else "field_update",
                summary="批量更新：" + "；".join(f"{c['label']} → {c.get('new', '')}" for c in changes),
                field_changes=changes,
            )

    await db.commit()
    for pid in checked_pids:
        await invalidate_project_brief_cache(current_user.tenant_id, pid)
        notify_project_metrics_dirty(current_user.tenant_id, pid, "requirement_batch_updated")
    return {"updated": len(rows)}


@router.get("/prd-docs")
async def list_requirement_prd_docs(
    project_id: uuid.UUID | None = Query(None),
    keyword: str | None = Query(None),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> list[dict[str, Any]]:
    """查询可供需求绑定的 PRD 需求文档下拉选项（兼容项目内文档与公共文档）"""
    visible_pids = await get_visible_project_ids(db, current_user, module="work_items", action="read")
    stmt = select(RequirementDocument).where(
        RequirementDocument.tenant_id == current_user.tenant_id,
        RequirementDocument.is_deleted.is_(False),
    )
    stmt = apply_project_scope_filter(stmt, RequirementDocument.project_id, visible_pids)
    if project_id:
        stmt = stmt.where(or_(RequirementDocument.project_id == project_id, RequirementDocument.project_id.is_(None)))
    if keyword and keyword.strip():
        kw = f"%{keyword.strip()}%"
        stmt = stmt.where(or_(RequirementDocument.name.ilike(kw), RequirementDocument.code.ilike(kw)))
    docs = list((await db.execute(stmt.order_by(RequirementDocument.updated_at.desc()).limit(100))).scalars().all())
    return [
        {
            "id": str(d.id),
            "title": d.name or d.filename or "需求文档",
            "code": d.code,
            "link": d.link,
            "version": d.version,
            "project_id": str(d.project_id) if d.project_id else None,
            "updated_at": d.updated_at.isoformat() if d.updated_at else None,
        }
        for d in docs
    ]


@router.get("/{req_id}")
async def get_requirement(
    req_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    req = await _load_req(db, current_user.tenant_id, req_id)
    is_collab = current_user.id in (req.owner_id, req.dev_owner_id, req.qa_owner_id, req.created_by_id)
    if not is_collab:
        try:
            await assert_project_access(db, current_user, req.project_id, module="work_items", action="read")
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc))

    # 1. 子任务（含 3 级层级信息）
    tasks = list(
        (
            await db.execute(
                select(WITask)
                .where(
                    WITask.tenant_id == current_user.tenant_id,
                    WITask.is_deleted.is_(False),
                    WITask.requirement_id == req.id,
                )
                .options(selectinload(WITask.assignee), selectinload(WITask.reporter))
                .order_by(WITask.seq.asc())
            )
        )
        .scalars()
        .all()
    )
    t_by_id = {t.id: t for t in tasks}

    def _calc_t_depth(t: WITask) -> int:
        d = 1
        cur = t.parent_id
        seen: set[uuid.UUID] = {t.id}
        while cur and cur in t_by_id and cur not in seen and d < 5:
            seen.add(cur)
            d += 1
            cur = t_by_id[cur].parent_id
        return d

    # 2. 子需求（Epic 下的 Story）& 父需求
    children_reqs = list(
        (
            await db.execute(
                select(WIRequirement)
                .where(
                    WIRequirement.tenant_id == current_user.tenant_id,
                    WIRequirement.is_deleted.is_(False),
                    WIRequirement.parent_id == req.id,
                )
                .options(selectinload(WIRequirement.owner))
                .order_by(WIRequirement.seq.asc())
            )
        )
        .scalars()
        .all()
    )
    parent_code, parent_title = None, None
    if req.parent_id:
        pr = (
            await db.execute(
                select(WIRequirement.seq, WIRequirement.title).where(
                    WIRequirement.id == req.parent_id,
                    WIRequirement.tenant_id == current_user.tenant_id,
                    WIRequirement.is_deleted.is_(False),
                )
            )
        ).first()
        if pr:
            parent_code, parent_title = f"REQ-{int(pr.seq or 0):03d}", pr.title

    # 3. 关联缺陷（列表预览前 50 条 + 全量准确计数与租户自定义关闭态口径对齐）
    defects = list(
        (
            await db.execute(
                select(Defect)
                .where(Defect.tenant_id == current_user.tenant_id, Defect.requirement_id == req.id)
                .order_by(Defect.created_at.desc())
                .limit(50)
            )
        )
        .scalars()
        .all()
    )
    closed_states = set(
        (
            await db.execute(
                select(DefectState.name).where(
                    DefectState.tenant_id == current_user.tenant_id,
                    DefectState.is_closed.is_(True),
                )
            )
        )
        .scalars()
        .all()
    )
    def_stat_rows = (
        await db.execute(
            select(Defect.status, func.count(Defect.id))
            .where(Defect.tenant_id == current_user.tenant_id, Defect.requirement_id == req.id)
            .group_by(Defect.status)
        )
    ).all()
    defect_total_cnt, open_defect_cnt = 0, 0
    for st_val, cnt_val in def_stat_rows:
        n = int(cnt_val or 0)
        defect_total_cnt += n
        st_c = (st_val or "").strip()
        if st_c not in closed_states and st_c.lower() not in CLOSED_DEFECT_FALLBACK:
            open_defect_cnt += n

    # 4. 关联测试用例与研发自测单（经 test_management.facade 跨模块合规查询）
    linked_cases: list[dict[str, Any]] = []
    linked_self_tests: list[dict[str, Any]] = []
    case_total, case_passed, case_failed = 0, 0, 0
    if module_registry.is_enabled("test_management"):
        try:
            from app.modules.test_management.facade import get_requirement_testing_traceability

            trace_map = await get_requirement_testing_traceability(
                db, tenant_id=current_user.tenant_id, requirement_ids=[req.id], include_items=True
            )
            tr = trace_map.get(req.id, {})
            case_total = int(tr.get("case_total", 0))
            case_passed = int(tr.get("case_passed", 0))
            case_failed = int(tr.get("case_failed", 0))
            linked_cases = tr.get("cases", [])
            linked_self_tests = tr.get("self_tests", [])
        except Exception:
            pass

    # 5. 关联 PRD 文档
    linked_doc = None
    if req.requirement_doc_id:
        doc_obj = (
            await db.execute(
                select(RequirementDocument).where(
                    RequirementDocument.id == req.requirement_doc_id,
                    RequirementDocument.tenant_id == current_user.tenant_id,
                    RequirementDocument.is_deleted.is_(False),
                )
            )
        ).scalars().first()
        if doc_obj:
            linked_doc = {
                "id": str(doc_obj.id),
                "title": doc_obj.name or doc_obj.filename or "需求文档",
                "code": doc_obj.code,
                "link": doc_obj.link,
                "version": doc_obj.version,
                "updated_at": doc_obj.updated_at.isoformat() if doc_obj.updated_at else None,
            }

    # 6. 需求变更记录、操作历史、通用关联、评论数
    changes_rows = list(
        (
            await db.execute(
                select(WIRequirementChange)
                .where(
                    WIRequirementChange.tenant_id == current_user.tenant_id,
                    WIRequirementChange.requirement_id == req.id,
                )
                .options(selectinload(WIRequirementChange.proposer), selectinload(WIRequirementChange.approver))
                .order_by(WIRequirementChange.change_version.desc(), WIRequirementChange.created_at.desc())
                .limit(50)
            )
        )
        .scalars()
        .all()
    )
    hist_rows = list(
        (
            await db.execute(
                select(WIHistory)
                .where(
                    WIHistory.tenant_id == current_user.tenant_id,
                    WIHistory.entity_type == "requirement",
                    WIHistory.entity_id == req.id,
                )
                .options(selectinload(WIHistory.operator))
                .order_by(WIHistory.created_at.asc())
                .limit(200)
            )
        )
        .scalars()
        .all()
    )
    visible_pids = await get_visible_project_ids(db, current_user, module="work_items", action="read")
    link_rows = await list_links_for_entity(
        db,
        tenant_id=current_user.tenant_id,
        entity_type="requirement",
        entity_id=req.id,
        visible_project_ids=visible_pids,
    )
    c_cnt = int(
        (
            await db.scalar(
                select(func.count(WIComment.id)).where(
                    WIComment.tenant_id == current_user.tenant_id,
                    WIComment.entity_type == "requirement",
                    WIComment.entity_id == req.id,
                    WIComment.is_deleted.is_(False),
                )
            )
        )
        or 0
    )

    active_t = [t for t in tasks if t.status != "cancelled"]
    parent_t_ids = {t.parent_id for t in active_t if t.parent_id}
    leaf_t = [t for t in active_t if t.id not in parent_t_ids]
    dev_t = [t for t in active_t if (t.task_type or "dev") != "test"]
    qa_t = [t for t in active_t if (t.task_type or "dev") == "test"]

    editable_pids = await get_collaborate_project_ids(db, current_user, [req.project_id])
    req_can_edit = True if req.project_id is None else (req.project_id in editable_pids)

    data = serialize_requirement(
        req,
        task_total=len(active_t),
        task_done=sum(1 for t in active_t if t.status in TASK_DONE_STATUSES),
        dev_task_total=len(dev_t),
        dev_task_done=sum(1 for t in dev_t if t.status in TASK_DONE_STATUSES),
        qa_task_total=len(qa_t),
        qa_task_done=sum(1 for t in qa_t if t.status in TASK_DONE_STATUSES),
        tasks_hours_total=sum(float(t.estimate_hours or 0.0) for t in leaf_t),
        defect_total=defect_total_cnt,
        open_defect_count=open_defect_cnt,
        case_total=case_total,
        case_passed=case_passed,
        case_failed=case_failed,
        parent_code=parent_code,
        parent_title=parent_title,
        children_count=len(children_reqs),
        pending_change_count=sum(1 for c in changes_rows if c.status == "pending"),
        tasks_preview=[
            serialize_task(
                t,
                requirement_code=req.req_code,
                requirement_title=req.title,
                parent_code=t_by_id[t.parent_id].task_code if t.parent_id and t.parent_id in t_by_id else None,
                depth=_calc_t_depth(t),
                can_edit=req_can_edit,
            )
            for t in tasks
        ],
        comment_count=c_cnt,
        can_edit=req_can_edit,
    )
    data["children"] = [
        {
            "id": str(c.id),
            "req_code": c.req_code,
            "title": c.title,
            "status": c.status,
            "priority": c.priority,
            "estimate_hours": float(c.story_points or 0),
            "owner": {"id": str(c.owner.id), "full_name": c.owner.full_name, "username": c.owner.username} if c.owner else None,
        }
        for c in children_reqs
    ]
    data["linked_defects"] = [
        {
            "id": str(d.id),
            "defect_num": d.defect_num or str(d.id)[:8],
            "title": d.title,
            "severity": d.severity,
            "status": d.status,
        }
        for d in defects
    ]
    data["linked_cases"] = linked_cases
    data["linked_self_tests"] = linked_self_tests
    data["linked_doc"] = linked_doc
    data["links"] = [serialize_wi_link(lk) for lk in link_rows]
    data["changes"] = [serialize_requirement_change(ch) for ch in changes_rows]
    data["histories"] = [serialize_wi_history(h) for h in hist_rows]
    return data


@router.put("/{req_id}")
async def update_requirement(
    req_id: str,
    body: RequirementUpdate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    req = await _load_req(db, current_user.tenant_id, req_id)
    old_project_id = req.project_id
    old_version_id = req.version_id
    old_sprint_id = req.sprint_id
    old_milestone_id = req.milestone_id
    old_planned_start = req.planned_start
    old_planned_end = req.planned_end
    await assert_project_collaborate_by_id(db, current_user, old_project_id)

    data = body.model_dump(exclude_unset=True)
    if "estimate_hours" in data:
        est_val = data.pop("estimate_hours")
        if est_val is not None:
            data["story_points"] = est_val
    if "project_id" in data and data["project_id"] != old_project_id:
        await assert_project_collaborate_by_id(db, current_user, data["project_id"])
        data.setdefault("parent_id", None)
        if data["project_id"] is None:
            data.setdefault("version_id", None)
            data.setdefault("sprint_id", None)
            data.setdefault("milestone_id", None)
        elif old_project_id is not None:
            data.setdefault("version_id", None)
            data.setdefault("sprint_id", None)
            data.setdefault("milestone_id", None)

    cand_pid = data.get("project_id", req.project_id)
    cand_sid = data.get("sprint_id", req.sprint_id)
    cand_mid = data.get("milestone_id", req.milestone_id)
    if ("sprint_id" in data or "milestone_id" in data) and (cand_sid or cand_mid):
        eff_pid_u, eff_vid_u, eff_st_u, eff_ed_u = await _apply_req_container_inheritance(
            db,
            tenant_id=current_user.tenant_id,
            project_id=cand_pid,
            version_id=data.get("version_id", req.version_id),
            sprint_id=cand_sid,
            milestone_id=cand_mid,
            planned_start=data.get("planned_start", req.planned_start),
            planned_end=data.get("planned_end", req.planned_end),
            old_project_id=old_project_id,
            old_sprint_id=old_sprint_id,
            old_milestone_id=old_milestone_id,
            explicit_version=("version_id" in data and data["version_id"] is not None),
            explicit_start=("planned_start" in data and data["planned_start"] is not None),
            explicit_end=("planned_end" in data and data["planned_end"] is not None),
        )
        if eff_pid_u and eff_pid_u != cand_pid:
            await assert_project_collaborate_by_id(db, current_user, eff_pid_u)
            data["project_id"] = eff_pid_u
        if eff_vid_u != req.version_id and "version_id" not in data:
            data["version_id"] = eff_vid_u
        if eff_st_u != req.planned_start and "planned_start" not in data:
            data["planned_start"] = eff_st_u
        if eff_ed_u != req.planned_end and "planned_end" not in data:
            data["planned_end"] = eff_ed_u
    if "status" in data and data["status"] not in REQ_STATUSES:
        raise HTTPException(status_code=400, detail=f"非法需求状态: {data['status']}")
    if "parent_id" in data or "requirement_doc_id" in data:
        await _validate_req_parent_and_doc(
            db,
            current_user=current_user,
            tenant_id=current_user.tenant_id,
            parent_id=data.get("parent_id"),
            requirement_doc_id=data.get("requirement_doc_id"),
            self_req_id=req.id,
            target_project_id=data.get("project_id", req.project_id),
        )

    uid_names = await _validate_req_users_and_version(
        db,
        tenant_id=current_user.tenant_id,
        project_id=data.get("project_id", req.project_id),
        user_ids=[data.get(k) for k in ("owner_id", "dev_owner_id", "qa_owner_id") if data.get(k) is not None],
        version_id=data.get("version_id") if "version_id" in data else None,
    )

    old_status = req.status
    old_owners = (req.owner_id, req.dev_owner_id, req.qa_owner_id)
    field_changes: list[dict[str, Any]] = []
    tracked = {
        "title": "标题",
        "status": "状态",
        "priority": "优先级",
        "req_type": "类型",
        "source": "来源",
        "business_value": "业务价值",
        "story_points": "预估工时(h)",
        "planned_start": "计划开始",
        "planned_end": "计划截止",
        "owner_id": "产品负责人",
        "dev_owner_id": "研发负责人",
        "qa_owner_id": "测试负责人",
    }

    def _fmt(k: str, val: Any) -> str:
        if val is None or val == "":
            return "未设置"
        if k == "status":
            return REQ_STATUS_LABELS.get(str(val), str(val))
        if k == "req_type":
            return REQ_TYPE_LABELS.get(str(val), str(val))
        if k == "source":
            return REQ_SOURCE_LABELS.get(str(val), str(val))
        if k == "business_value":
            return REQ_VALUE_LABELS.get(str(val), str(val))
        if k in ("owner_id", "dev_owner_id", "qa_owner_id"):
            return uid_names.get(val, str(val)[:8])
        if isinstance(val, date):
            return val.isoformat()
        return str(val)

    for k, label in tracked.items():
        if k in data:
            old_v = getattr(req, k)
            new_v = data[k].strip() if k == "title" and isinstance(data[k], str) else data[k]
            if old_v != new_v:
                field_changes.append({"field": k, "label": label, "old": _fmt(k, old_v), "new": _fmt(k, new_v)})

    if "attachments" in data and len(data["attachments"] or []) != len(req.attachments or []):
        field_changes.append({"field": "attachments", "label": "附件数", "old": str(len(req.attachments or [])), "new": str(len(data["attachments"] or []))})
    if "acceptance_criteria" in data and data["acceptance_criteria"] != req.acceptance_criteria:
        ac_new = data["acceptance_criteria"] or []
        ac_done = sum(1 for x in ac_new if isinstance(x, dict) and x.get("done"))
        field_changes.append({"field": "acceptance_criteria", "label": "验收标准", "new": f"已完成 {ac_done}/{len(ac_new)}"})
    if "description" in data and (data["description"] or "") != (req.description or ""):
        field_changes.append({"field": "description", "label": "需求描述", "new": "已更新详细说明"})

    for k, v in data.items():
        if k == "title" and v is not None:
            setattr(req, k, v.strip())
        else:
            setattr(req, k, v)
    if "status" in data:
        if data["status"] == "rejected":
            req.review_status = "rejected"
        elif data["status"] in ("ready", "in_progress", "testing", "accepted", "released") and (req.review_status or "pending") == "pending":
            req.review_status = "approved"
        elif data["status"] in ("draft", "reviewing") and "review_status" not in data and req.review_status == "approved":
            req.review_status = "pending"
        if data["status"] in REQ_DONE_STATUSES:
            req.actual_end = req.actual_end or east8_today()
        else:
            req.actual_end = None
    await _cascade_sync_req_tasks(
        db,
        tenant_id=current_user.tenant_id,
        req=req,
        old_project_id=old_project_id,
        old_version_id=old_version_id,
        old_sprint_id=old_sprint_id,
        old_milestone_id=old_milestone_id,
        old_planned_start=old_planned_start,
        old_planned_end=old_planned_end,
    )
    req.updated_by_id = current_user.id

    if field_changes:
        is_status_chg = "status" in data and data["status"] != old_status
        await record_wi_history(
            db,
            tenant_id=current_user.tenant_id,
            project_id=req.project_id,
            entity_type="requirement",
            entity_id=req.id,
            operator_id=current_user.id,
            action_type="status_change" if is_status_chg else "field_update",
            summary="；".join(
                f"{c['label']}：{c['old']} → {c['new']}" if "old" in c else f"{c['label']}：{c['new']}"
                for c in field_changes
            ),
            field_changes=field_changes,
        )

    # 通知新指派的负责人或流转到评审/提测时的干系人
    new_owners = (req.owner_id, req.dev_owner_id, req.qa_owner_id)
    newly_assigned = [uid for uid in new_owners if uid and uid not in old_owners]
    if newly_assigned:
        await notify_wi_stakeholders(
            db,
            tenant_id=current_user.tenant_id,
            actor=current_user,
            recipients=newly_assigned,
            entity_type="requirement",
            entity_id=req.id,
            entity_code=req.req_code,
            entity_title=req.title,
            event_type="work_item.requirement_assigned",
            title=f"{current_user.full_name or current_user.username} 将需求 {req.req_code} 指派给你",
            summary=f"优先级 {req.priority} · 状态 {REQ_STATUS_LABELS.get(req.status, req.status)}",
        )
    elif "status" in data and data["status"] != old_status and data["status"] in ("reviewing", "testing", "accepted"):
        await notify_wi_stakeholders(
            db,
            tenant_id=current_user.tenant_id,
            actor=current_user,
            recipients=[req.owner_id, req.dev_owner_id, req.qa_owner_id],
            entity_type="requirement",
            entity_id=req.id,
            entity_code=req.req_code,
            entity_title=req.title,
            event_type="work_item.requirement_status",
            title=f"需求 {req.req_code} 状态变更为「{REQ_STATUS_LABELS.get(req.status, req.status)}」",
            summary=f"{current_user.full_name or current_user.username} 更新了需求状态：{REQ_STATUS_LABELS.get(old_status, old_status)} → {REQ_STATUS_LABELS.get(req.status, req.status)}",
        )

    await db.commit()
    loaded = await _load_req(db, current_user.tenant_id, req.id)
    if old_project_id and old_project_id != req.project_id:
        await invalidate_project_brief_cache(current_user.tenant_id, old_project_id)
        notify_project_metrics_dirty(current_user.tenant_id, old_project_id, "requirement_moved_out")
    await invalidate_project_brief_cache(current_user.tenant_id, req.project_id)
    notify_project_metrics_dirty(current_user.tenant_id, req.project_id, "requirement_updated")
    enriched = await _enrich_requirements_batch(
        db,
        tenant_id=current_user.tenant_id,
        rows=[loaded],
        include_tasks=True,
        current_user=current_user,
    )
    return enriched[0] if enriched else serialize_requirement(loaded)


@router.delete("/{req_id}")
async def delete_requirement(
    req_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    req = await _load_req(db, current_user.tenant_id, req_id)
    await assert_project_collaborate_by_id(db, current_user, req.project_id)
    # 平滑解绑子需求（上移到 req.parent_id）与子任务（转为项目内/独立任务，消除悬空引用）
    await db.execute(
        update(WIRequirement)
        .where(
            WIRequirement.tenant_id == current_user.tenant_id,
            WIRequirement.parent_id == req.id,
            WIRequirement.is_deleted.is_(False),
        )
        .values(parent_id=req.parent_id)
    )
    await db.execute(
        update(WITask)
        .where(
            WITask.tenant_id == current_user.tenant_id,
            WITask.requirement_id == req.id,
            WITask.is_deleted.is_(False),
        )
        .values(requirement_id=None)
    )
    req.is_deleted = True
    req.deleted_at = utc_now()
    req.updated_by_id = current_user.id
    await db.commit()
    await invalidate_project_brief_cache(current_user.tenant_id, req.project_id)
    notify_project_metrics_dirty(current_user.tenant_id, req.project_id, "requirement_deleted")
    return {"status": "deleted", "id": str(req.id)}


@router.post("/{req_id}/review")
async def review_requirement(
    req_id: str,
    body: RequirementReviewRequest,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """提交需求评审结论（柔性联动状态，不强锁流程）"""
    if body.review_status not in ("approved", "changes_requested", "rejected"):
        raise HTTPException(status_code=400, detail="评审结论仅支持 approved / changes_requested / rejected")
    req = await _load_req(db, current_user.tenant_id, req_id)
    await assert_project_collaborate_by_id(db, current_user, req.project_id)

    old_rev = req.review_status
    old_st = req.status
    req.review_status = body.review_status
    req.review_note = (body.review_note or "").strip() or None
    req.reviewed_by_id = current_user.id
    req.reviewed_at = utc_now()

    if body.auto_transition:
        if body.review_status == "approved" and req.status in ("draft", "reviewing"):
            req.status = "ready"
        elif body.review_status == "rejected":
            req.status = "rejected"
        elif body.review_status == "changes_requested" and req.status == "draft":
            req.status = "reviewing"

    rev_label = REQ_REVIEW_LABELS.get(body.review_status, body.review_status)
    note_suffix = f"（意见：{req.review_note}）" if req.review_note else ""
    changes = [
        {"field": "review_status", "label": "需求评审", "old": REQ_REVIEW_LABELS.get(old_rev, old_rev), "new": rev_label}
    ]
    if req.status != old_st:
        changes.append({"field": "status", "label": "状态", "old": REQ_STATUS_LABELS.get(old_st, old_st), "new": REQ_STATUS_LABELS.get(req.status, req.status)})

    await record_wi_history(
        db,
        tenant_id=current_user.tenant_id,
        project_id=req.project_id,
        entity_type="requirement",
        entity_id=req.id,
        operator_id=current_user.id,
        action_type="review",
        summary=f"评审结论：{rev_label}{note_suffix}",
        field_changes=changes,
    )
    await notify_wi_stakeholders(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        recipients=[req.owner_id, req.dev_owner_id, req.qa_owner_id],
        entity_type="requirement",
        entity_id=req.id,
        entity_code=req.req_code,
        entity_title=req.title,
        event_type="work_item.requirement_reviewed",
        title=f"需求 {req.req_code} 评审结论：{rev_label}",
        summary=req.review_note or f"{current_user.full_name or current_user.username} 完成了需求评审",
    )
    await db.commit()
    loaded = await _load_req(db, current_user.tenant_id, req.id)
    await invalidate_project_brief_cache(current_user.tenant_id, req.project_id)
    notify_project_metrics_dirty(current_user.tenant_id, req.project_id, "requirement_reviewed")
    enriched = await _enrich_requirements_batch(
        db,
        tenant_id=current_user.tenant_id,
        rows=[loaded],
        include_tasks=True,
        current_user=current_user,
    )
    return enriched[0] if enriched else serialize_requirement(loaded)


# ==============================================================================
# 需求变更管理（CR：发起变更 / 审批生效 / 历史 Diff 对比 / 全干系人自动通知）
# ==============================================================================


async def _apply_change_to_requirement(
    db: AsyncSession,
    *,
    req: WIRequirement,
    ch: WIRequirementChange,
    actor: User,
) -> None:
    after = dict(ch.after_snapshot or {})
    if after.get("title"):
        req.title = str(after["title"]).strip()
    if "description" in after:
        req.description = after["description"]
    if after.get("priority"):
        req.priority = str(after["priority"])
    if after.get("estimate_hours") is not None:
        req.story_points = float(after["estimate_hours"])
    if "planned_start" in after:
        req.planned_start = date.fromisoformat(after["planned_start"]) if after["planned_start"] else None
    if "planned_end" in after:
        req.planned_end = date.fromisoformat(after["planned_end"]) if after["planned_end"] else None
    if "platform_tags" in after and after["platform_tags"] is not None:
        req.platform_tags = list(after["platform_tags"])
    if "acceptance_criteria" in after and after["acceptance_criteria"] is not None:
        req.acceptance_criteria = list(after["acceptance_criteria"])
    if ch.change_type == "cancel":
        req.status = "rejected"

    req.spec_version = max(int(req.spec_version or 1) + 1, int(ch.change_version or 2))
    req.change_count = int(req.change_count or 0) + 1
    req.updated_by_id = actor.id

    # 收集受影响的全部干系人：三角色负责人 + 关注人 + 所有活跃子任务责任人
    task_assignees = (
        await db.execute(
            select(WITask.assignee_id).where(
                WITask.tenant_id == actor.tenant_id,
                WITask.requirement_id == req.id,
                WITask.is_deleted.is_(False),
                WITask.status != "cancelled",
                WITask.assignee_id.is_not(None),
            )
        )
    ).scalars().all()
    watcher_uids: list[uuid.UUID] = []
    for raw_w in (req.watcher_ids or []):
        try:
            watcher_uids.append(uuid.UUID(str(raw_w)))
        except ValueError:
            pass
    recipients = [req.owner_id, req.dev_owner_id, req.qa_owner_id, *watcher_uids, *task_assignees]

    ctype_label = REQ_CHANGE_TYPE_LABELS.get(ch.change_type, ch.change_type)
    impact_bits: list[str] = []
    if ch.impact_hours is not None:
        sign = "+" if ch.impact_hours > 0 else ""
        impact_bits.append(f"工时 {sign}{ch.impact_hours}h")
    if ch.impact_days is not None:
        sign = "+" if ch.impact_days > 0 else ""
        impact_bits.append(f"排期 {sign}{ch.impact_days}天")
    impact_text = " / ".join(impact_bits) or (ch.impact_summary or "无额外工期影响")

    await record_wi_history(
        db,
        tenant_id=actor.tenant_id,
        project_id=req.project_id,
        entity_type="requirement",
        entity_id=req.id,
        operator_id=actor.id,
        action_type="req_change",
        summary=f"需求变更 {f'CR-v{ch.change_version}'}（{ctype_label}）已生效，规格升至 v{req.spec_version}：{ch.reason[:120]}",
        field_changes=[
            {"field": "spec_version", "label": "需求版本", "old": f"v{req.spec_version - 1}", "new": f"v{req.spec_version}"},
            {"field": "change_type", "label": "变更类型", "new": ctype_label},
            {"field": "impact", "label": "影响评估", "new": impact_text},
        ],
    )
    await notify_wi_stakeholders(
        db,
        tenant_id=actor.tenant_id,
        actor=actor,
        recipients=recipients,
        entity_type="requirement",
        entity_id=req.id,
        entity_code=req.req_code,
        entity_title=req.title,
        event_type="work_item.requirement_changed",
        title=f"⚠️ 需求变更生效：{req.req_code} 升至 v{req.spec_version}（{ctype_label}）",
        summary=f"变更原因：{ch.reason[:160]} | 影响：{impact_text}",
        extra_fields=[("变更类型", ctype_label), ("影响评估", impact_text)],
    )


@router.get("/{req_id}/changes")
async def list_requirement_changes(
    req_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> list[dict[str, Any]]:
    req = await _load_req(db, current_user.tenant_id, req_id)
    is_collab = current_user.id in (req.owner_id, req.dev_owner_id, req.qa_owner_id, req.created_by_id)
    if not is_collab:
        try:
            await assert_project_access(db, current_user, req.project_id, module="work_items", action="read")
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc))

    rows = list(
        (
            await db.execute(
                select(WIRequirementChange)
                .where(
                    WIRequirementChange.tenant_id == current_user.tenant_id,
                    WIRequirementChange.requirement_id == req.id,
                )
                .options(selectinload(WIRequirementChange.proposer), selectinload(WIRequirementChange.approver))
                .order_by(WIRequirementChange.change_version.desc(), WIRequirementChange.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [serialize_requirement_change(c) for c in rows]


@router.post("/{req_id}/changes", status_code=status.HTTP_201_CREATED)
async def create_requirement_change(
    req_id: str,
    body: RequirementChangeCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """发起需求变更（支持「直接生效并留痕」或「待确认审批后生效」）"""
    if body.change_type not in REQ_CHANGE_TYPES:
        raise HTTPException(status_code=400, detail=f"非法变更类型: {body.change_type}")
    req = await _load_req(db, current_user.tenant_id, req_id)
    await assert_project_collaborate_by_id(db, current_user, req.project_id)

    before_snap = build_requirement_snapshot(req)
    after_snap = dict(before_snap)
    fset = body.model_fields_set
    if "title" in fset and body.title is not None:
        after_snap["title"] = body.title.strip()
    if "description" in fset and body.description is not None:
        after_snap["description"] = body.description
    if "priority" in fset and body.priority is not None:
        after_snap["priority"] = body.priority
    if "estimate_hours" in fset and body.estimate_hours is not None:
        after_snap["estimate_hours"] = float(body.estimate_hours)
    if "planned_start" in fset:
        after_snap["planned_start"] = body.planned_start.isoformat() if body.planned_start else None
    if "planned_end" in fset:
        after_snap["planned_end"] = body.planned_end.isoformat() if body.planned_end else None
    if "platform_tags" in fset and body.platform_tags is not None:
        after_snap["platform_tags"] = list(body.platform_tags)
    if "acceptance_criteria" in fset and body.acceptance_criteria is not None:
        after_snap["acceptance_criteria"] = list(body.acceptance_criteria)

    max_ver = (
        await db.scalar(
            select(func.max(WIRequirementChange.change_version)).where(
                WIRequirementChange.tenant_id == current_user.tenant_id,
                WIRequirementChange.requirement_id == req.id,
            )
        )
    ) or int(req.spec_version or 1)
    next_ver = max(int(max_ver), int(req.spec_version or 1)) + 1

    ch = WIRequirementChange(
        tenant_id=current_user.tenant_id,
        project_id=req.project_id,
        requirement_id=req.id,
        change_version=next_ver,
        change_type=body.change_type,
        reason=body.reason.strip(),
        impact_summary=(body.impact_summary or "").strip() or None,
        impact_hours=body.impact_hours,
        impact_days=body.impact_days,
        before_snapshot=before_snap,
        after_snapshot=after_snap,
        status="approved" if body.apply_immediately else "pending",
        proposer_id=current_user.id,
        approver_id=current_user.id if body.apply_immediately else None,
        approved_at=utc_now() if body.apply_immediately else None,
        approve_note="发起时直接生效" if body.apply_immediately else None,
    )
    db.add(ch)
    await db.flush()

    if body.apply_immediately:
        await _apply_change_to_requirement(db, req=req, ch=ch, actor=current_user)
    else:
        ctype_label = REQ_CHANGE_TYPE_LABELS.get(ch.change_type, ch.change_type)
        await record_wi_history(
            db,
            tenant_id=current_user.tenant_id,
            project_id=req.project_id,
            entity_type="requirement",
            entity_id=req.id,
            operator_id=current_user.id,
            action_type="req_change",
            summary=f"发起待确认需求变更 CR-v{next_ver}（{ctype_label}）：{ch.reason[:120]}",
        )
        await notify_wi_stakeholders(
            db,
            tenant_id=current_user.tenant_id,
            actor=current_user,
            recipients=[req.owner_id, req.dev_owner_id, req.qa_owner_id],
            entity_type="requirement",
            entity_id=req.id,
            entity_code=req.req_code,
            entity_title=req.title,
            event_type="work_item.requirement_change_requested",
            title=f"待确认需求变更：{req.req_code} CR-v{next_ver}（{ctype_label}）",
            summary=ch.reason[:200],
        )

    await db.commit()
    loaded_ch = (
        await db.execute(
            select(WIRequirementChange)
            .where(WIRequirementChange.id == ch.id)
            .options(selectinload(WIRequirementChange.proposer), selectinload(WIRequirementChange.approver))
        )
    ).scalars().first()
    await invalidate_project_brief_cache(current_user.tenant_id, req.project_id)
    notify_project_metrics_dirty(current_user.tenant_id, req.project_id, "requirement_change_created")
    return serialize_requirement_change(loaded_ch or ch)


@router.post("/{req_id}/changes/{change_id}/decide")
async def decide_requirement_change(
    req_id: str,
    change_id: uuid.UUID,
    body: RequirementChangeDecideRequest,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    if body.decision not in ("approved", "rejected"):
        raise HTTPException(status_code=400, detail="审批决定仅支持 approved / rejected")
    req = await _load_req(db, current_user.tenant_id, req_id)
    await assert_project_collaborate_by_id(db, current_user, req.project_id)

    ch = (
        await db.execute(
            select(WIRequirementChange)
            .where(
                WIRequirementChange.id == change_id,
                WIRequirementChange.tenant_id == current_user.tenant_id,
                WIRequirementChange.requirement_id == req.id,
            )
            .options(selectinload(WIRequirementChange.proposer), selectinload(WIRequirementChange.approver))
        )
    ).scalars().first()
    if not ch:
        raise HTTPException(status_code=404, detail="需求变更记录不存在")
    if ch.status != "pending":
        raise HTTPException(status_code=400, detail="该变更单已处理，无法重复审批")

    ch.status = body.decision
    ch.approver_id = current_user.id
    ch.approved_at = utc_now()
    ch.approve_note = (body.approve_note or "").strip() or None

    if body.decision == "approved":
        await _apply_change_to_requirement(db, req=req, ch=ch, actor=current_user)
    else:
        await record_wi_history(
            db,
            tenant_id=current_user.tenant_id,
            project_id=req.project_id,
            entity_type="requirement",
            entity_id=req.id,
            operator_id=current_user.id,
            action_type="req_change",
            summary=f"驳回需求变更 CR-v{ch.change_version}" + (f"：{ch.approve_note}" if ch.approve_note else ""),
        )
        await notify_wi_stakeholders(
            db,
            tenant_id=current_user.tenant_id,
            actor=current_user,
            recipients=[ch.proposer_id],
            entity_type="requirement",
            entity_id=req.id,
            entity_code=req.req_code,
            entity_title=req.title,
            event_type="work_item.requirement_change_rejected",
            title=f"需求变更 CR-v{ch.change_version} 已被驳回（{req.req_code}）",
            summary=ch.approve_note or "请查看需求详情调整变更方案",
        )

    await db.commit()
    reloaded = (
        await db.execute(
            select(WIRequirementChange)
            .where(WIRequirementChange.id == ch.id)
            .options(selectinload(WIRequirementChange.proposer), selectinload(WIRequirementChange.approver))
        )
    ).scalars().first()
    await invalidate_project_brief_cache(current_user.tenant_id, req.project_id)
    notify_project_metrics_dirty(current_user.tenant_id, req.project_id, "requirement_change_decided")
    return serialize_requirement_change(reloaded or ch)


@router.post("/{req_id}/split-tasks", status_code=status.HTTP_201_CREATED)
async def split_requirement_tasks(
    req_id: str,
    body: SplitTasksRequest,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """一键按多端或自定义预览清单将需求拆分为多个研发/测试子任务（TASK-xxx）"""
    req = await _load_req(db, current_user.tenant_id, req_id)
    await assert_project_collaborate_by_id(db, current_user, req.project_id)

    specs: list[dict[str, Any]] = []
    if body.tasks:
        for item in body.tasks:
            specs.append(item.model_dump())
    else:
        platforms = body.platforms or list(req.platform_tags or []) or ["backend", "web"]
        for p in platforms:
            p_key = p.strip().lower()
            label = PLATFORM_LABEL_MAP.get(p_key, p.strip().upper())
            specs.append(
                {
                    "title": f"[{label}] {req.title}",
                    "description": f"由需求 {req.req_code} 自动拆分（端侧：{label}）",
                    "task_type": "test" if p_key == "qa" else "dev",
                    "platform_tag": p_key,
                    "assignee_id": req.qa_owner_id if p_key == "qa" else req.dev_owner_id,
                    "estimate_hours": 8.0,
                    "planned_start": req.planned_start,
                    "planned_end": req.planned_end,
                }
            )

    await _validate_req_users_and_version(
        db,
        tenant_id=current_user.tenant_id,
        project_id=req.project_id,
        user_ids=[sp.get("assignee_id") for sp in specs if sp.get("assignee_id")],
    )

    created_ids: list[uuid.UUID] = []
    for sp in specs:
        seq = await next_wi_seq(db, "seq_wi_tasks_seq")
        est_h = sp.get("estimate_hours") if sp.get("estimate_hours") is not None else 8.0
        t = WITask(
            tenant_id=current_user.tenant_id,
            seq=seq,
            project_id=req.project_id,
            requirement_id=req.id,
            version_id=req.version_id,
            sprint_id=req.sprint_id,
            milestone_id=req.milestone_id,
            title=sp["title"].strip(),
            description=sp.get("description"),
            task_type=sp.get("task_type") or "dev",
            priority=req.priority,
            status="todo",
            platform_tag=sp.get("platform_tag"),
            assignee_id=sp.get("assignee_id"),
            reporter_id=current_user.id,
            estimate_hours=est_h,
            story_points=est_h,
            planned_start=sp.get("planned_start") or req.planned_start,
            planned_end=sp.get("planned_end") or req.planned_end,
            created_by_id=current_user.id,
            updated_by_id=current_user.id,
        )
        db.add(t)
        await db.flush()
        created_ids.append(t.id)

    if req.status in ("draft", "reviewing", "ready") and created_ids:
        req.status = "in_progress"
    await record_wi_history(
        db,
        tenant_id=current_user.tenant_id,
        project_id=req.project_id,
        entity_type="requirement",
        entity_id=req.id,
        operator_id=current_user.id,
        action_type="split_tasks",
        summary=f"拆分生成 {len(created_ids)} 个研发/测试子任务",
    )
    await db.commit()

    loaded_tasks = list(
        (
            await db.execute(
                select(WITask)
                .where(WITask.id.in_(created_ids))
                .options(selectinload(WITask.assignee), selectinload(WITask.reporter))
                .order_by(WITask.seq.asc())
            )
        )
        .scalars()
        .all()
    )
    await invalidate_project_brief_cache(current_user.tenant_id, req.project_id)
    notify_project_metrics_dirty(current_user.tenant_id, req.project_id, "requirement_split_tasks")
    return {
        "requirement_id": str(req.id),
        "created_count": len(loaded_tasks),
        "tasks": [serialize_task(t, requirement_code=req.req_code, requirement_title=req.title) for t in loaded_tasks],
    }


@router.get("/{req_id}/histories")
async def list_requirement_histories(
    req_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> list[dict[str, Any]]:
    req = await _load_req(db, current_user.tenant_id, req_id)
    is_collab = current_user.id in (req.owner_id, req.dev_owner_id, req.qa_owner_id, req.created_by_id)
    if not is_collab:
        try:
            await assert_project_access(db, current_user, req.project_id, module="work_items", action="read")
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc))

    rows = list(
        (
            await db.execute(
                select(WIHistory)
                .where(
                    WIHistory.tenant_id == current_user.tenant_id,
                    WIHistory.entity_type == "requirement",
                    WIHistory.entity_id == req.id,
                )
                .options(selectinload(WIHistory.operator))
                .order_by(WIHistory.created_at.asc())
                .limit(200)
            )
        )
        .scalars()
        .all()
    )
    return [serialize_wi_history(h) for h in rows]


@router.get("/{req_id}/links")
async def list_requirement_links(
    req_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> list[dict[str, Any]]:
    req = await _load_req(db, current_user.tenant_id, req_id)
    is_collab = current_user.id in (req.owner_id, req.dev_owner_id, req.qa_owner_id, req.created_by_id)
    if not is_collab:
        try:
            await assert_project_access(db, current_user, req.project_id, module="work_items", action="read")
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc))
    visible_pids = await get_visible_project_ids(db, current_user, module="work_items", action="read")
    links = await list_links_for_entity(
        db, tenant_id=current_user.tenant_id, entity_type="requirement", entity_id=req.id, visible_project_ids=visible_pids
    )
    return [serialize_wi_link(lk) for lk in links]


@router.post("/{req_id}/links", status_code=status.HTTP_201_CREATED)
async def create_requirement_link(
    req_id: str,
    body: WILinkCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    req = await _load_req(db, current_user.tenant_id, req_id)
    await assert_project_collaborate_by_id(db, current_user, req.project_id)
    try:
        lk = await create_link(
            db,
            tenant_id=current_user.tenant_id,
            source_type="requirement",
            source_id=req.id,
            source_project_id=req.project_id,
            target_type=body.target_type,
            target_id=body.target_id,
            relation_type=body.relation_type,
            target_project_id=body.target_project_id,
            target_meta=body.target_meta,
            created_by_id=current_user.id,
            auto_commit=False,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    await record_wi_history(
        db,
        tenant_id=current_user.tenant_id,
        project_id=req.project_id,
        entity_type="requirement",
        entity_id=req.id,
        operator_id=current_user.id,
        action_type="link",
        summary=f"添加关联：{body.target_meta.get('title') or body.target_id} ({body.relation_type})",
    )
    await db.commit()
    return serialize_wi_link(lk)


@router.delete("/{req_id}/links/{link_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_requirement_link(
    req_id: str,
    link_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> None:
    req = await _load_req(db, current_user.tenant_id, req_id)
    await assert_project_collaborate_by_id(db, current_user, req.project_id)
    deleted = await delete_link(
        db,
        tenant_id=current_user.tenant_id,
        link_id=link_id,
        entity_type="requirement",
        entity_id=req.id,
        auto_commit=True,
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="关联记录不存在")


@router.get("/{req_id}/comments")
async def list_requirement_comments(
    req_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> list[dict[str, Any]]:
    req = await _load_req(db, current_user.tenant_id, req_id)
    is_collab = current_user.id in (req.owner_id, req.dev_owner_id, req.qa_owner_id, req.created_by_id)
    if not is_collab:
        try:
            await assert_project_access(db, current_user, req.project_id, module="work_items", action="read")
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc))

    rows = list(
        (
            await db.execute(
                select(WIComment)
                .where(
                    WIComment.tenant_id == current_user.tenant_id,
                    WIComment.entity_type == "requirement",
                    WIComment.entity_id == req.id,
                )
                .options(
                    selectinload(WIComment.author),
                    selectinload(WIComment.edited_by),
                    selectinload(WIComment.deleted_by),
                )
                .order_by(WIComment.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    return [serialize_wi_comment(c) for c in rows]


@router.post("/{req_id}/comments", status_code=status.HTTP_201_CREATED)
async def create_requirement_comment(
    req_id: str,
    body: WICommentCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    req = await _load_req(db, current_user.tenant_id, req_id)
    await assert_project_comment_by_id(db, current_user, req.project_id)

    comment = await create_wi_comment_with_notify(
        db,
        actor=current_user,
        project_id=req.project_id,
        entity_type="requirement",
        entity_id=req.id,
        entity_code=req.req_code,
        entity_title=req.title,
        body=body,
    )
    await db.commit()
    reloaded = (
        await db.execute(
            select(WIComment)
            .where(WIComment.id == comment.id)
            .options(selectinload(WIComment.author), selectinload(WIComment.edited_by), selectinload(WIComment.deleted_by))
        )
    ).scalars().first()
    return serialize_wi_comment(reloaded or comment)


@router.put("/{req_id}/comments/{comment_id}")
async def update_requirement_comment(
    req_id: str,
    comment_id: uuid.UUID,
    body: WICommentUpdate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    req = await _load_req(db, current_user.tenant_id, req_id)
    await assert_project_comment_by_id(db, current_user, req.project_id)
    cm = (
        await db.execute(
            select(WIComment).where(
                WIComment.id == comment_id,
                WIComment.tenant_id == current_user.tenant_id,
                WIComment.entity_type == "requirement",
                WIComment.entity_id == req.id,
            )
        )
    ).scalars().first()
    if not cm:
        raise HTTPException(status_code=404, detail="评论不存在")
    if cm.is_deleted:
        raise HTTPException(status_code=400, detail="已删除的评论不可编辑")
    if cm.author_id != current_user.id and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="仅评论作者或管理员可编辑评论")
    await update_wi_comment_audited(db, actor=current_user, comment=cm, content=body.content)
    await db.commit()
    reloaded = (
        await db.execute(
            select(WIComment)
            .where(WIComment.id == cm.id)
            .options(selectinload(WIComment.author), selectinload(WIComment.edited_by), selectinload(WIComment.deleted_by))
        )
    ).scalars().first()
    return serialize_wi_comment(reloaded or cm)


@router.delete("/{req_id}/comments/{comment_id}")
async def delete_requirement_comment(
    req_id: str,
    comment_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    req = await _load_req(db, current_user.tenant_id, req_id)
    await assert_project_comment_by_id(db, current_user, req.project_id)
    cm = (
        await db.execute(
            select(WIComment).where(
                WIComment.id == comment_id,
                WIComment.tenant_id == current_user.tenant_id,
                WIComment.entity_type == "requirement",
                WIComment.entity_id == req.id,
            )
        )
    ).scalars().first()
    if not cm:
        raise HTTPException(status_code=404, detail="评论不存在")
    if cm.author_id != current_user.id and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="仅评论作者或管理员可删除评论")
    await soft_delete_wi_comment_audited(db, actor=current_user, comment=cm)
    await db.commit()
    reloaded = (
        await db.execute(
            select(WIComment)
            .where(WIComment.id == cm.id)
            .options(selectinload(WIComment.author), selectinload(WIComment.edited_by), selectinload(WIComment.deleted_by))
        )
    ).scalars().first()
    return serialize_wi_comment(reloaded or cm)
