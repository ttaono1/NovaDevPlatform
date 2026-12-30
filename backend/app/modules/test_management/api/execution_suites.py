"""
执行套件与测试轮次管理 API（归位至 test_management，对应 execution_suites / suite_cases / case_execution_records）

Phase 0 + Phase 1A 核心止血与平滑演进：
- 归位 `test_management`，严格租户隔离 + 软删过滤 + RBAC 权限校验；
- 使用 SQL GROUP BY 批量计算真实有效通过率（与执行率分离），根治 lazy='selectin' 列表 OOM；
- 使用 PG Sequence 原子生成 suite_id，消灭并发撞号；
- 入轮自动固化冻结快照（snap_*），修复 POST /{suite_id}/execute 不再抹除历史状态；
- 统一状态机（waiting_build / pending / in_progress / closed）与 closed 锁定保护（仅负责人/超管可 Reopen）。
"""

from __future__ import annotations

from datetime import datetime, timezone
import os
from typing import Any, Optional
import uuid
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy import and_, delete, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import check_permission, get_current_active_user
from app.core.database import get_async_session
from app.models.case_execution import CaseExecutionRecord
from app.models.execution_suite import ExecutionSuite
from app.models.suite_case import SuiteCase
from app.models.test_case import TestCase
from app.models.user import User
from app.models.version import Version
from app.modules.test_management.facade import (
    compute_suites_statistics_batch,
    normalize_execution_status,
    normalize_suite_status,
)
from app.schemas.execution_suite import (
    BatchSuiteCaseAdd,
    BatchSuiteCaseUpdate,
    CaseExecutionRecordCreate,
    CaseExecutionRecordResponse,
    ExecutionSuiteCreate,
    ExecutionSuiteListResponse,
    ExecutionSuiteResponse,
    ExecutionSuiteUpdate,
    SuiteCaseResponse,
    SuiteCaseUpdate,
)

router = APIRouter(tags=["execution-suites"])


async def _next_suite_id(db: AsyncSession) -> int:
    """使用 PG Sequence 原子生成 suite_id；若测试环境无 sequence 则安全回退 MAX+1"""
    try:
        async with db.begin_nested():
            val = (await db.execute(text("SELECT nextval('seq_execution_suites_suite_id')"))).scalar()
            if val is not None:
                return int(val)
    except Exception:
        pass
    max_id = (await db.execute(select(func.max(ExecutionSuite.suite_id)))).scalar() or 10000
    return int(max_id) + 1


def _build_snapshot_fields(tc: TestCase) -> dict:
    return {
        "snap_case_number": tc.case_number,
        "snap_title": tc.title,
        "snap_module": tc.module,
        "snap_priority": str(tc.priority.value if hasattr(tc.priority, "value") else tc.priority),
        "snap_precondition": tc.precondition,
        "snap_steps": tc.steps,
        "snap_steps_json": tc.steps_json,
        "snap_expected": tc.expected_result,
    }


async def _get_tenant_suite_or_404(
    db: AsyncSession,
    suite_id: UUID,
    tenant_id: UUID,
    *,
    with_meta: bool = False,
) -> ExecutionSuite:
    stmt = select(ExecutionSuite).where(
        ExecutionSuite.id == suite_id,
        ExecutionSuite.tenant_id == tenant_id,
        ExecutionSuite.is_deleted == False,  # noqa: E712
    )
    if with_meta:
        stmt = stmt.options(
            selectinload(ExecutionSuite.versions),
            selectinload(ExecutionSuite.project),
            selectinload(ExecutionSuite.created_by),
            selectinload(ExecutionSuite.updated_by),
        )
    suite = (await db.execute(stmt)).scalar_one_or_none()
    if suite is None:
        raise HTTPException(status_code=404, detail="测试套件/轮次不存在")
    return suite


def _ensure_suite_not_closed(suite: ExecutionSuite) -> None:
    if normalize_suite_status(suite.status) == "closed":
        raise HTTPException(status_code=400, detail="该测试轮次已结轮锁定，请先由负责人重新打开（Reopen）后再操作")


# ============== ExecutionSuite CRUD ==============


@router.post("", response_model=ExecutionSuiteResponse, status_code=201)
async def create_execution_suite(
    suite_data: ExecutionSuiteCreate,
    current_user: User = Depends(check_permission("case:suite:edit")),
    db: AsyncSession = Depends(get_async_session),
):
    """创建执行套件或测试轮次"""
    if suite_data.project_id is not None:
        from app.modules.projects.facade import assert_project_collaborate_by_id

        await assert_project_collaborate_by_id(db, current_user, suite_data.project_id)
    versions: list[Version] = []
    if suite_data.version_ids:
        vl_result = await db.execute(
            select(Version).where(
                Version.id.in_(suite_data.version_ids),
                Version.tenant_id == current_user.tenant_id,
            )
        )
        versions = list(vl_result.scalars().all())

    new_suite_id = await _next_suite_id(db)
    norm_status = normalize_suite_status(suite_data.status)

    suite = ExecutionSuite(
        tenant_id=current_user.tenant_id,
        suite_id=new_suite_id,
        name=suite_data.name,
        description=suite_data.description,
        project_id=suite_data.project_id,
        owner_id=suite_data.owner_id or current_user.id,
        responsible_person_id=suite_data.responsible_person_id or current_user.id,
        status=norm_status,
        plan_id=suite_data.plan_id,
        milestone_id=suite_data.milestone_id,
        sprint_id=suite_data.sprint_id,
        requirement_ids=[str(x) for x in (suite_data.requirement_ids or [])],
        estimated_hours=suite_data.estimated_hours,
        round_no=suite_data.round_no,
        suite_kind=suite_data.suite_kind,
        platform_type=suite_data.platform_type,
        target_context_json=suite_data.target_context_json,
        parent_suite_id=suite_data.parent_suite_id,
        start_at=suite_data.start_at,
        end_at=suite_data.end_at,
        created_by_id=current_user.id,
    )
    suite.versions = versions
    db.add(suite)
    await db.flush()

    if suite_data.case_ids:
        cases = list(
            (
                await db.execute(
                    select(TestCase).where(
                        TestCase.id.in_(suite_data.case_ids),
                        TestCase.tenant_id == current_user.tenant_id,
                        TestCase.is_deleted == False,  # noqa: E712
                    )
                )
            )
            .scalars()
            .all()
        )
        case_map = {c.id: c for c in cases}
        seen_ids: set[UUID] = set()
        for cid in suite_data.case_ids:
            if cid in seen_ids or cid not in case_map:
                continue
            seen_ids.add(cid)
            tc = case_map[cid]
            db.add(
                SuiteCase(
                    tenant_id=current_user.tenant_id,
                    suite_id=suite.id,
                    case_id=tc.id,
                    execution_status="not_executed",
                    **_build_snapshot_fields(tc),
                )
            )

    await db.commit()
    reloaded = await _get_tenant_suite_or_404(db, suite.id, current_user.tenant_id, with_meta=True)
    stats_map = await compute_suites_statistics_batch(db, tenant_id=current_user.tenant_id, suite_ids=[reloaded.id])
    reloaded._statistics_override = stats_map.get(reloaded.id)
    return reloaded


@router.post("/{suite_id}/execute", status_code=202)
async def execute_suite(
    suite_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:suite:run")),
):
    """开始执行套件/轮次（安全切换为 in_progress，绝不清空已有执行结果历史！）"""
    suite = await _get_tenant_suite_or_404(db, suite_id, current_user.tenant_id)
    if suite.project_id is not None:
        from app.modules.projects.facade import assert_project_collaborate_by_id

        await assert_project_collaborate_by_id(db, current_user, suite.project_id)
    _ensure_suite_not_closed(suite)
    if normalize_suite_status(suite.status) in ("waiting_build", "pending"):
        now = datetime.now(timezone.utc)
        suite.status = "in_progress"
        if suite.actual_start_at is None:
            suite.actual_start_at = now
        if suite.start_at is None:
            suite.start_at = now
        suite.updated_by_id = current_user.id
        from app.core.module_registry import module_registry

        if module_registry.is_enabled("work_items") and getattr(suite, "requirement_ids", None):
            try:
                from app.modules.work_items.facade import advance_requirements_lifecycle

                await advance_requirements_lifecycle(
                    db,
                    tenant_id=current_user.tenant_id,
                    project_id=suite.project_id,
                    requirement_ids=list(suite.requirement_ids or []),
                    target_stage="testing",
                )
            except Exception:
                pass
        await db.commit()
    return {"message": "Execution started", "suite_id": suite_id, "status": suite.status}


def _require_suite_any_perm(user: User, *codes: str) -> None:
    if user.is_superuser:
        return
    perms: set[str] = set()
    for g in getattr(user, "groups", []) or []:
        for p in getattr(g, "permissions", []) or []:
            if getattr(p, "code", None):
                perms.add(p.code)
    for p in getattr(user, "direct_permissions", []) or []:
        if getattr(p, "code", None):
            perms.add(p.code)
    if not any(c in perms for c in codes):
        raise HTTPException(status_code=403, detail=f"缺少权限: {codes[0] if codes else 'case:suite:view'}")


_EVIDENCE_ALLOWED_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".txt", ".log", ".json", ".har", ".mp4", ".webm", ".pdf"}
_EVIDENCE_MAX_BYTES = 20 * 1024 * 1024


@router.post("/upload-evidence")
async def upload_test_evidence_file(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_active_user),
):
    """测试管理独立证据附件上传（不耦合 work_items / defect:list:edit 权限，供执行工作台与开发自测共用）"""
    raw_name = (file.filename or "evidence.png").strip()
    ext = os.path.splitext(raw_name)[1].lower()
    if ext not in _EVIDENCE_ALLOWED_EXTS:
        raise HTTPException(status_code=400, detail=f"不支持的证据文件类型: {ext or '未知'}")
    content = await file.read()
    if len(content) == 0:
        raise HTTPException(status_code=400, detail="上传文件为空")
    if len(content) > _EVIDENCE_MAX_BYTES:
        raise HTTPException(status_code=413, detail="单个证据文件不能超过 20MB")

    month_dir = datetime.now(timezone.utc).strftime("%Y%m")
    rel_dir = os.path.join("media", "test-evidence", month_dir)
    os.makedirs(rel_dir, exist_ok=True)
    safe_name = f"{uuid.uuid4().hex}{ext}"
    full_path = os.path.join(rel_dir, safe_name)
    with open(full_path, "wb") as fp:
        fp.write(content)
    return {
        "filename": raw_name,
        "url": f"/media/test-evidence/{month_dir}/{safe_name}",
        "size": len(content),
    }


@router.get("", response_model=ExecutionSuiteListResponse)
async def list_execution_suites(
    project_id: Optional[UUID] = Query(None, description="项目ID筛选"),
    plan_id: Optional[UUID] = Query(None, description="测试计划ID筛选"),
    standalone_only: bool = Query(False, description="仅看未归入测试计划的独立套件"),
    platform_type: Optional[str] = Query(None, description="测试端类型筛选"),
    version_id: Optional[str] = Query(None, description="版本ID筛选 (null表示无版本)"),
    status: Optional[str] = Query(None, description="状态筛选"),
    owner_id: Optional[UUID] = Query(None, description="负责人ID筛选"),
    responsible_person_id: Optional[UUID] = Query(None, description="责任人ID筛选"),
    search: Optional[str] = Query(None, description="搜索名称或描述"),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """获取执行套件/轮次列表（SQL GROUP BY 聚合统计，零 selectin OOM）"""
    from app.modules.projects.facade import assert_project_access, get_visible_project_ids

    if project_id is not None:
        try:
            _require_suite_any_perm(current_user, "case:suite:view", "case:plan:view")
        except HTTPException:
            try:
                await assert_project_access(db, current_user, project_id, module="test_management", action="read")
            except PermissionError as exc:
                raise HTTPException(status_code=403, detail=str(exc))
    else:
        _require_suite_any_perm(current_user, "case:suite:view", "case:plan:view")

    visible_pids = await get_visible_project_ids(db, current_user, module="test_management", action="read")
    conditions = [
        ExecutionSuite.tenant_id == current_user.tenant_id,
        ExecutionSuite.is_deleted == False,  # noqa: E712
    ]
    if visible_pids is not None:
        conditions.append(
            (ExecutionSuite.project_id.is_(None)) | (ExecutionSuite.project_id.in_(visible_pids))
            if visible_pids
            else ExecutionSuite.project_id.is_(None)
        )

    if project_id:
        if visible_pids is not None and project_id not in visible_pids:
            return ExecutionSuiteListResponse(items=[], total=0)
        conditions.append(ExecutionSuite.project_id == project_id)
    if plan_id:
        conditions.append(ExecutionSuite.plan_id == plan_id)
    elif standalone_only:
        conditions.append(ExecutionSuite.plan_id.is_(None))
    if platform_type:
        conditions.append(ExecutionSuite.platform_type == platform_type)
    if version_id:
        if version_id == "null":
            conditions.append(~ExecutionSuite.versions.any())
        else:
            try:
                v_uuid = UUID(version_id)
                conditions.append(ExecutionSuite.versions.any(Version.id == v_uuid))
            except ValueError:
                pass
    if status:
        norm = normalize_suite_status(status)
        if norm == "pending":
            conditions.append(ExecutionSuite.status.in_(("pending", "planned")))
        elif norm == "closed":
            conditions.append(ExecutionSuite.status.in_(("closed", "completed")))
        else:
            conditions.append(ExecutionSuite.status == norm)
    if owner_id:
        conditions.append(ExecutionSuite.owner_id == owner_id)
    if responsible_person_id:
        conditions.append(ExecutionSuite.responsible_person_id == responsible_person_id)
    if search:
        search_kw = f"%{search}%"
        conditions.append(
            (ExecutionSuite.name.ilike(search_kw)) | (ExecutionSuite.description.ilike(search_kw))
        )

    total = int((await db.execute(select(func.count(ExecutionSuite.id)).where(and_(*conditions)))).scalar() or 0)

    items = list(
        (
            await db.execute(
                select(ExecutionSuite)
                .options(
                    selectinload(ExecutionSuite.versions),
                    selectinload(ExecutionSuite.project),
                    selectinload(ExecutionSuite.created_by),
                    selectinload(ExecutionSuite.updated_by),
                )
                .where(and_(*conditions))
                .offset(skip)
                .limit(limit)
                .order_by(ExecutionSuite.created_at.desc())
            )
        )
        .scalars()
        .all()
    )

    stats_map = await compute_suites_statistics_batch(
        db,
        tenant_id=current_user.tenant_id,
        suite_ids=[s.id for s in items],
    )
    for s in items:
        s.status = normalize_suite_status(s.status)
        s._statistics_override = stats_map.get(s.id)

    return ExecutionSuiteListResponse(total=total, items=items)


@router.get("/{suite_id}", response_model=ExecutionSuiteResponse)
async def get_execution_suite(
    suite_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """获取单个执行套件/轮次"""
    suite = await _get_tenant_suite_or_404(db, suite_id, current_user.tenant_id, with_meta=True)
    from app.modules.projects.facade import assert_project_access

    try:
        await assert_project_access(db, current_user, suite.project_id, module="test_management", action="read")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    if suite.project_id is None:
        _require_suite_any_perm(current_user, "case:suite:view", "case:plan:view", "case:suite:run")
    stats_map = await compute_suites_statistics_batch(db, tenant_id=current_user.tenant_id, suite_ids=[suite.id])
    suite.status = normalize_suite_status(suite.status)
    suite._statistics_override = stats_map.get(suite.id)
    return suite


@router.put("/{suite_id}", response_model=ExecutionSuiteResponse)
async def update_execution_suite(
    suite_id: UUID,
    suite_data: ExecutionSuiteUpdate,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:suite:edit")),
):
    """更新执行套件/轮次（支持 Reopen 校验）"""
    suite = await _get_tenant_suite_or_404(db, suite_id, current_user.tenant_id, with_meta=True)
    if suite.project_id is not None:
        from app.modules.projects.facade import assert_project_collaborate_by_id

        await assert_project_collaborate_by_id(db, current_user, suite.project_id)
    if suite_data.project_id is not None and suite_data.project_id != suite.project_id:
        from app.modules.projects.facade import assert_project_collaborate_by_id

        await assert_project_collaborate_by_id(db, current_user, suite_data.project_id)
    was_closed = normalize_suite_status(suite.status) == "closed"
    target_status = normalize_suite_status(suite_data.status) if suite_data.status is not None else None

    if was_closed:
        # 已结轮只允许负责人或超管显式重新打开（Reopen）
        is_reopening = target_status in ("in_progress", "pending")
        is_owner = current_user.is_superuser or current_user.id in (
            suite.owner_id,
            suite.responsible_person_id,
            suite.created_by_id,
        )
        if not (is_reopening and is_owner):
            raise HTTPException(status_code=403, detail="已结轮的测试轮次已锁定，仅负责人或管理员可重新打开")
        suite.closed_at = None
        suite.actual_end_at = None

    if suite_data.version_ids is not None:
        vl_result = await db.execute(
            select(Version).where(
                Version.id.in_(suite_data.version_ids),
                Version.tenant_id == current_user.tenant_id,
            )
        )
        suite.versions = list(vl_result.scalars().all())

    update_data = suite_data.model_dump(exclude_unset=True)
    update_data.pop("version_ids", None)
    if "status" in update_data and target_status is not None:
        update_data["status"] = target_status
        now = datetime.now(timezone.utc)
        if target_status == "in_progress" and suite.actual_start_at is None and "actual_start_at" not in update_data:
            suite.actual_start_at = now
        if target_status == "in_progress" and getattr(suite, "requirement_ids", None):
            from app.core.module_registry import module_registry

            if module_registry.is_enabled("work_items"):
                try:
                    from app.modules.work_items.facade import advance_requirements_lifecycle

                    await advance_requirements_lifecycle(
                        db,
                        tenant_id=current_user.tenant_id,
                        project_id=suite.project_id,
                        requirement_ids=list(suite.requirement_ids or []),
                        target_stage="testing",
                    )
                except Exception:
                    pass
        if target_status == "closed":
            suite.closed_at = now
            if suite.actual_end_at is None and "actual_end_at" not in update_data:
                suite.actual_end_at = now
            if suite.actual_start_at is None and "actual_start_at" not in update_data:
                suite.actual_start_at = now

    for key, value in update_data.items():
        setattr(suite, key, value)
    suite.updated_by_id = current_user.id
    await db.commit()

    reloaded = await _get_tenant_suite_or_404(db, suite_id, current_user.tenant_id, with_meta=True)
    stats_map = await compute_suites_statistics_batch(db, tenant_id=current_user.tenant_id, suite_ids=[reloaded.id])
    reloaded.status = normalize_suite_status(reloaded.status)
    reloaded._statistics_override = stats_map.get(reloaded.id)
    return reloaded


@router.delete("/{suite_id}", status_code=204)
async def delete_execution_suite(
    suite_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:suite:delete")),
):
    """删除执行套件（软删除）"""
    suite = await _get_tenant_suite_or_404(db, suite_id, current_user.tenant_id)
    if suite.project_id is not None:
        from app.modules.projects.facade import assert_project_collaborate_by_id

        await assert_project_collaborate_by_id(db, current_user, suite.project_id)
    suite.is_deleted = True
    suite.deleted_at = datetime.now(timezone.utc)
    suite.updated_by_id = current_user.id
    await db.commit()


# ============== SuiteCase Management ==============


@router.get("/{suite_id}/cases", response_model=list[SuiteCaseResponse])
async def list_suite_cases(
    suite_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """获取套件中的用例列表"""
    suite = await _get_tenant_suite_or_404(db, suite_id, current_user.tenant_id)
    from app.modules.projects.facade import assert_project_access

    try:
        await assert_project_access(db, current_user, suite.project_id, module="test_management", action="read")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    if suite.project_id is None:
        _require_suite_any_perm(current_user, "case:suite:view", "case:plan:view", "case:suite:run")
    result = await db.execute(
        select(SuiteCase)
        .options(
            selectinload(SuiteCase.case).selectinload(TestCase.created_by),
            selectinload(SuiteCase.case).selectinload(TestCase.updated_by),
            selectinload(SuiteCase.case).selectinload(TestCase.reviewed_by),
        )
        .where(
            SuiteCase.suite_id == suite_id,
            SuiteCase.tenant_id == current_user.tenant_id,
        )
        .order_by(SuiteCase.created_at)
    )
    items = list(result.scalars().all())
    for sc in items:
        sc.execution_status = normalize_execution_status(sc.execution_status)
    return items


@router.post("/{suite_id}/cases", response_model=SuiteCaseResponse, status_code=201)
async def add_case_to_suite(
    suite_id: UUID,
    case_id: UUID = Query(..., description="用例ID"),
    assignee_id: Optional[UUID] = Query(None, description="责任人ID"),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:suite:edit")),
):
    """添加用例到套件（固化快照 + selectinload 防 MissingGreenlet + 唯一索引并发幂等）"""
    suite = await _get_tenant_suite_or_404(db, suite_id, current_user.tenant_id)
    _ensure_suite_not_closed(suite)

    tc = (
        await db.execute(
            select(TestCase).where(
                TestCase.id == case_id,
                TestCase.tenant_id == current_user.tenant_id,
                TestCase.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar_one_or_none()
    if tc is None:
        raise HTTPException(status_code=404, detail="测试用例不存在")

    async def _load_sc_full(sc_id: UUID) -> SuiteCase:
        obj = (
            await db.execute(
                select(SuiteCase)
                .options(
                    selectinload(SuiteCase.case).selectinload(TestCase.created_by),
                    selectinload(SuiteCase.case).selectinload(TestCase.updated_by),
                    selectinload(SuiteCase.case).selectinload(TestCase.reviewed_by),
                )
                .where(SuiteCase.id == sc_id)
            )
        ).scalars().first()
        assert obj is not None
        obj.execution_status = normalize_execution_status(obj.execution_status)
        return obj

    existing = (
        await db.execute(
            select(SuiteCase).where(
                SuiteCase.suite_id == suite_id,
                SuiteCase.case_id == case_id,
                SuiteCase.tenant_id == current_user.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if existing:
        return await _load_sc_full(existing.id)

    suite_case = SuiteCase(
        tenant_id=current_user.tenant_id,
        suite_id=suite_id,
        case_id=case_id,
        execution_status="not_executed",
        assignee_id=assignee_id,
        **_build_snapshot_fields(tc),
    )
    db.add(suite_case)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        existing2 = (
            await db.execute(
                select(SuiteCase).where(
                    SuiteCase.suite_id == suite_id,
                    SuiteCase.case_id == case_id,
                    SuiteCase.tenant_id == current_user.tenant_id,
                )
            )
        ).scalar_one_or_none()
        if existing2 is not None:
            return await _load_sc_full(existing2.id)
        raise HTTPException(status_code=409, detail="该用例已在当前轮次中")
    return await _load_sc_full(suite_case.id)


@router.delete("/{suite_id}/cases/{case_id}", status_code=204)
async def remove_case_from_suite(
    suite_id: UUID,
    case_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:suite:edit")),
):
    """从套件中移除用例（硬删 suite_cases 释放唯一索引，审计保留在 case_execution_records）"""
    suite = await _get_tenant_suite_or_404(db, suite_id, current_user.tenant_id)
    _ensure_suite_not_closed(suite)
    await db.execute(
        delete(SuiteCase).where(
            and_(
                SuiteCase.suite_id == suite_id,
                SuiteCase.tenant_id == current_user.tenant_id,
                (SuiteCase.case_id == case_id) | (SuiteCase.id == case_id),
            )
        )
    )
    await db.commit()


@router.post("/{suite_id}/cases/batch", status_code=204)
async def batch_add_cases_to_suite(
    suite_id: UUID,
    data: BatchSuiteCaseAdd,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:suite:edit")),
):
    """批量添加用例到套件（自动去重 + 入轮快照冻结）"""
    suite = await _get_tenant_suite_or_404(db, suite_id, current_user.tenant_id)
    _ensure_suite_not_closed(suite)

    existing_ids = set(
        (
            await db.execute(
                select(SuiteCase.case_id).where(
                    SuiteCase.suite_id == suite_id,
                    SuiteCase.tenant_id == current_user.tenant_id,
                    SuiteCase.case_id.is_not(None),
                )
            )
        )
        .scalars()
        .all()
    )
    cases = list(
        (
            await db.execute(
                select(TestCase).where(
                    TestCase.id.in_(data.case_ids),
                    TestCase.tenant_id == current_user.tenant_id,
                    TestCase.is_deleted == False,  # noqa: E712
                )
            )
        )
        .scalars()
        .all()
    )
    case_map = {c.id: c for c in cases}

    for cid in data.case_ids:
        if cid in existing_ids or cid not in case_map:
            continue
        existing_ids.add(cid)
        tc = case_map[cid]
        db.add(
            SuiteCase(
                tenant_id=current_user.tenant_id,
                suite_id=suite_id,
                case_id=cid,
                assignee_id=data.assignee_id,
                execution_status="not_executed",
                **_build_snapshot_fields(tc),
            )
        )
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail="部分用例已被并发加入当前轮次，请刷新重试")


@router.put("/{suite_id}/cases/batch", status_code=204)
async def batch_update_suite_cases(
    suite_id: UUID,
    update_data: BatchSuiteCaseUpdate,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:suite:run")),
):
    """批量更新套件用例状态或责任人（同步记审计流水）"""
    suite = await _get_tenant_suite_or_404(db, suite_id, current_user.tenant_id)
    _ensure_suite_not_closed(suite)

    suite_cases = list(
        (
            await db.execute(
                select(SuiteCase).where(
                    and_(
                        SuiteCase.id.in_(update_data.suite_case_ids),
                        SuiteCase.suite_id == suite_id,
                        SuiteCase.tenant_id == current_user.tenant_id,
                    )
                )
            )
        )
        .scalars()
        .all()
    )
    now = datetime.now(timezone.utc)
    for sc in suite_cases:
        if update_data.execution_status:
            prev = normalize_execution_status(sc.execution_status)
            new_st = normalize_execution_status(update_data.execution_status)
            sc.execution_status = new_st
            sc.executor_id = current_user.id
            sc.source = "manual"
            sc.review_status = "none"
            sc.needs_retest = False
            sc.executed_at = now
            if prev != new_st:
                db.add(
                    CaseExecutionRecord(
                        tenant_id=current_user.tenant_id,
                        suite_id=suite_id,
                        suite_case_id=sc.id,
                        case_id=sc.case_id,
                        snap_case_number=sc.snap_case_number,
                        snap_title=sc.snap_title,
                        from_status=prev,
                        to_status=new_st,
                        result=new_st,
                        executor_id=current_user.id,
                        executed_at=now,
                    )
                )
        if update_data.assignee_id:
            sc.assignee_id = update_data.assignee_id
    if normalize_suite_status(suite.status) in ("waiting_build", "pending"):
        suite.status = "in_progress"
    await db.commit()


@router.put("/{suite_id}/cases/{suite_case_id}", status_code=200, response_model=SuiteCaseResponse)
async def update_suite_case(
    suite_id: UUID,
    suite_case_id: UUID,
    update_data: SuiteCaseUpdate,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:suite:run")),
):
    """更新套件中的单个用例状态或信息（带未指派自动认领、乐观锁校验与执行流水审计）"""
    suite = await _get_tenant_suite_or_404(db, suite_id, current_user.tenant_id)
    _ensure_suite_not_closed(suite)

    sc = (
        await db.execute(
            select(SuiteCase)
            .options(selectinload(SuiteCase.case))
            .where(
                and_(
                    SuiteCase.id == suite_case_id,
                    SuiteCase.suite_id == suite_id,
                    SuiteCase.tenant_id == current_user.tenant_id,
                )
            )
        )
    ).scalar_one_or_none()
    if not sc:
        raise HTTPException(status_code=404, detail="Suite case not found")

    if update_data.expected_updated_at is not None and sc.updated_at is not None:
        exp_dt = update_data.expected_updated_at
        if exp_dt.tzinfo is None:
            exp_dt = exp_dt.replace(tzinfo=timezone.utc)
        cur_dt = sc.updated_at if sc.updated_at.tzinfo is not None else sc.updated_at.replace(tzinfo=timezone.utc)
        if abs((cur_dt - exp_dt).total_seconds()) > 1.0:
            raise HTTPException(status_code=409, detail="该用例刚刚被其他同事更新，请刷新后重试")

    now = datetime.now(timezone.utc)
    if update_data.execution_status is not None:
        prev = normalize_execution_status(sc.execution_status)
        new_st = normalize_execution_status(update_data.execution_status)
        sc.execution_status = new_st
        sc.executor_id = current_user.id
        sc.source = "manual"
        sc.review_status = "none"
        sc.needs_retest = False
        sc.executed_at = now
        if sc.assignee_id is None:
            sc.assignee_id = current_user.id
        if prev != new_st:
            db.add(
                CaseExecutionRecord(
                    tenant_id=current_user.tenant_id,
                    suite_id=suite_id,
                    suite_case_id=sc.id,
                    case_id=sc.case_id,
                    snap_case_number=sc.snap_case_number or (sc.case.case_number if sc.case else None),
                    snap_title=sc.snap_title or (sc.case.title if sc.case else None),
                    from_status=prev,
                    to_status=new_st,
                    result=new_st,
                    step_results_json=update_data.step_results_json,
                    comments=update_data.remarks,
                    attachments=update_data.attachments or sc.attachments or [],
                    executor_id=current_user.id,
                    executed_at=now,
                )
            )
        if normalize_suite_status(suite.status) in ("waiting_build", "pending"):
            suite.status = "in_progress"
            if suite.actual_start_at is None:
                suite.actual_start_at = datetime.now(timezone.utc)

    if update_data.assignee_id is not None:
        sc.assignee_id = update_data.assignee_id
    if update_data.bug_url is not None:
        sc.bug_url = update_data.bug_url
    if update_data.remarks is not None:
        sc.remarks = update_data.remarks
    if update_data.step_results_json is not None:
        sc.step_results_json = update_data.step_results_json
    if update_data.attachments is not None:
        sc.attachments = update_data.attachments

    await db.commit()

    stmt = (
        select(SuiteCase)
        .options(
            selectinload(SuiteCase.case).selectinload(TestCase.created_by),
            selectinload(SuiteCase.case).selectinload(TestCase.updated_by),
            selectinload(SuiteCase.case).selectinload(TestCase.reviewed_by),
        )
        .where(SuiteCase.id == suite_case_id)
    )
    reloaded = (await db.execute(stmt)).scalars().first()
    if reloaded:
        reloaded.execution_status = normalize_execution_status(reloaded.execution_status)
    return reloaded


# ============== Execution Records ==============


@router.post("/{suite_id}/records", response_model=CaseExecutionRecordResponse, status_code=201)
async def create_execution_record(
    suite_id: UUID,
    record_data: CaseExecutionRecordCreate,
    current_user: User = Depends(check_permission("case:suite:run")),
    db: AsyncSession = Depends(get_async_session),
):
    """创建执行记录"""
    suite = await _get_tenant_suite_or_404(db, suite_id, current_user.tenant_id)
    _ensure_suite_not_closed(suite)
    norm_res = normalize_execution_status(record_data.result)
    record = CaseExecutionRecord(
        tenant_id=current_user.tenant_id,
        suite_id=suite_id,
        case_id=record_data.case_id,
        to_status=norm_res,
        result=norm_res,
        executor_id=current_user.id,
        executed_at=datetime.now(timezone.utc),
        duration_ms=record_data.duration_ms,
        comments=record_data.comments,
        attachments=record_data.attachments or [],
    )
    db.add(record)
    await db.commit()

    stmt = (
        select(CaseExecutionRecord)
        .options(
            selectinload(CaseExecutionRecord.case),
            selectinload(CaseExecutionRecord.executor),
        )
        .where(CaseExecutionRecord.id == record.id)
    )
    return (await db.execute(stmt)).scalars().first()


@router.get("/{suite_id}/records", response_model=list[CaseExecutionRecordResponse])
async def list_execution_records(
    suite_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:execution:view")),
):
    """获取执行记录列表"""
    await _get_tenant_suite_or_404(db, suite_id, current_user.tenant_id)
    result = await db.execute(
        select(CaseExecutionRecord)
        .options(
            selectinload(CaseExecutionRecord.case),
            selectinload(CaseExecutionRecord.executor),
        )
        .where(
            CaseExecutionRecord.suite_id == suite_id,
            CaseExecutionRecord.tenant_id == current_user.tenant_id,
        )
        .order_by(CaseExecutionRecord.executed_at.desc())
    )
    return list(result.scalars().all())


@router.get("/{suite_id}/statistics", response_model=dict)
async def get_suite_statistics(
    suite_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """获取套件执行统计信息（严格分离执行进度与真实有效通过率）"""
    _require_suite_any_perm(current_user, "case:suite:view", "case:plan:view", "case:suite:run")
    await _get_tenant_suite_or_404(db, suite_id, current_user.tenant_id)
    stats_map = await compute_suites_statistics_batch(
        db,
        tenant_id=current_user.tenant_id,
        suite_ids=[suite_id],
    )
    st = stats_map.get(
        suite_id,
        {
            "total": 0,
            "passed": 0,
            "ai_pending_passed": 0,
            "failed": 0,
            "blocked": 0,
            "skipped": 0,
            "na": 0,
            "deprecated": 0,
            "not_executed": 0,
            "next_version": 0,
            "execution_rate": 0.0,
            "pass_rate": 0.0,
            "ai_pending_pass_rate": 0.0,
        },
    )
    return {
        **st,
        "executed_count": st["total"] - st["not_executed"],
        "distribution": {
            "not_executed": st["not_executed"],
            "pass": st["passed"],
            "executed": st["passed"],
            "fail": st["failed"],
            "failed": st["failed"],
            "blocked": st["blocked"],
            "na": st["na"],
            "next_version": st["na"],
            "deprecated": st["deprecated"],
        },
    }


# ============== M2 增强：复测轮次、负载智能分派、结轮体检、两轮 Diff、AI 复核分桶、直派与强停 ==============

from pydantic import BaseModel, Field  # noqa: E402
from app.core.module_registry import module_registry  # noqa: E402
from app.modules.test_management.facade import (  # noqa: E402
    acquire_device_lock,
    classify_ai_review_bucket,
    compute_ai_review_buckets,
    compute_suite_compare,
    get_stale_ai_callback_count,
    release_device_lock,
)
from app.modules.test_management.models import TMCaseSet, TMTestDevice  # noqa: E402
from app.modules.test_management.service import resolve_case_set_preview  # noqa: E402


class RetestRoundCreateReq(BaseModel):
    name: Optional[str] = None
    include_statuses: list[str] = Field(default_factory=lambda: ["fail", "blocked"])
    include_retest: bool = True
    include_unrunnable: bool = True
    inherit_assignees: bool = True
    build_ref: Optional[str] = None
    target_url: Optional[str] = None
    case_ids: Optional[list[UUID]] = None


class SmartAssignReq(BaseModel):
    mode: str = Field(default="even", pattern="^(even|by_module)$")
    user_ids: list[UUID] = Field(default_factory=list)
    module_assignees: dict[str, UUID] = Field(default_factory=dict)
    only_unassigned: bool = False
    only_unexecuted: bool = True


class CloseSuiteReq(BaseModel):
    writeback_deprecated: bool = True
    force: bool = False
    reason: Optional[str] = None


class AIReviewActionReq(BaseModel):
    suite_case_ids: list[UUID]
    action: str = Field(..., pattern="^(confirm|reject|waive)$")
    reason: Optional[str] = None


class SuiteAIDispatchReq(BaseModel):
    scope: str = Field(default="unexecuted", pattern="^(unexecuted|p0|selected|failed)$")
    suite_case_ids: list[UUID] = Field(default_factory=list)
    device_id: Optional[UUID] = None
    session_id: Optional[UUID] = None
    auto_create_session: bool = True
    server_id: Optional[UUID] = None
    target_url: Optional[str] = None
    test_account: Optional[str] = None
    extra_prompt: str = ""


class AddCaseSetReq(BaseModel):
    case_set_id: UUID
    assignee_id: Optional[UUID] = None


@router.post("/{suite_id}/cases/from-set")
async def add_cases_from_set(
    suite_id: UUID,
    req: AddCaseSetReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:suite:edit")),
):
    """1 秒从动态/静态回归用例集批量导入用例至本轮（自动跳过已存在、废弃与不适用端）"""
    suite = await _get_tenant_suite_or_404(db, suite_id, current_user.tenant_id)
    _ensure_suite_not_closed(suite)
    cs = (
        await db.execute(
            select(TMCaseSet).where(
                TMCaseSet.id == req.case_set_id,
                TMCaseSet.tenant_id == current_user.tenant_id,
                TMCaseSet.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar_one_or_none()
    if cs is None:
        raise HTTPException(status_code=404, detail="回归用例集不存在")
    preview = await resolve_case_set_preview(
        db,
        tenant_id=current_user.tenant_id,
        case_set=cs,
        target_platform=suite.platform_type or "web",
    )
    existing_ids = set(
        (
            await db.execute(
                select(SuiteCase.case_id).where(
                    SuiteCase.suite_id == suite_id,
                    SuiteCase.tenant_id == current_user.tenant_id,
                    SuiteCase.case_id.is_not(None),
                )
            )
        )
        .scalars()
        .all()
    )
    cand_uuids = [UUID(x) for x in preview["case_ids"] if UUID(x) not in existing_ids]
    added = 0
    if cand_uuids:
        cases = list(
            (
                await db.execute(
                    select(TestCase).where(
                        TestCase.id.in_(cand_uuids),
                        TestCase.tenant_id == current_user.tenant_id,
                        TestCase.is_deleted == False,  # noqa: E712
                    )
                )
            )
            .scalars()
            .all()
        )
        for tc in cases:
            db.add(
                SuiteCase(
                    tenant_id=current_user.tenant_id,
                    suite_id=suite.id,
                    case_id=tc.id,
                    assignee_id=req.assignee_id,
                    execution_status="not_executed",
                    **_build_snapshot_fields(tc),
                )
            )
            added += 1
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            raise HTTPException(status_code=409, detail="回归集部分用例已被并发导入，请刷新重试")
    return {
        "added_count": added,
        "skipped_count": preview["skipped_count"] + (len(preview["case_ids"]) - len(cand_uuids)),
    }


@router.post("/{suite_id}/retest-round", status_code=201)
async def create_retest_round(
    suite_id: UUID,
    req: RetestRoundCreateReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:suite:edit")),
):
    """基于上一轮的失败/阻塞/指定用例安全派生第 N+1 复测轮（永不抹除上轮历史，自动填 prev_result）"""
    parent = await _get_tenant_suite_or_404(db, suite_id, current_user.tenant_id, with_meta=True)
    tid = current_user.tenant_id

    parent_cases = list(
        (
            await db.execute(
                select(SuiteCase)
                .where(SuiteCase.suite_id == parent.id, SuiteCase.tenant_id == tid)
                .order_by(SuiteCase.created_at)
            )
        )
        .scalars()
        .all()
    )
    want_set = {normalize_execution_status(s) for s in (req.include_statuses or ["fail", "blocked"])}
    selected: list[SuiteCase] = []
    if req.case_ids:
        cid_set = set(req.case_ids)
        selected = [sc for sc in parent_cases if sc.case_id in cid_set or sc.id in cid_set]
    else:
        for sc in parent_cases:
            st = normalize_execution_status(sc.execution_status)
            if (
                st in want_set
                or (req.include_retest and bool(sc.needs_retest))
                or (req.include_unrunnable and sc.ai_exec_status == "unrunnable" and st == "not_executed")
            ):
                selected.append(sc)

    if not selected:
        raise HTTPException(status_code=400, detail="没有符合条件的待复测用例，请调整筛选范围")

    plat = (parent.platform_type or "web").strip().lower()
    next_round_no = int(parent.round_no or 1) + 1
    if parent.plan_id:
        max_r = (
            await db.scalar(
                select(func.max(ExecutionSuite.round_no)).where(
                    ExecutionSuite.tenant_id == tid,
                    ExecutionSuite.plan_id == parent.plan_id,
                    ExecutionSuite.platform_type == plat,
                    ExecutionSuite.is_deleted == False,  # noqa: E712
                )
            )
        ) or 1
        next_round_no = int(max_r) + 1

    # 继承被测环境信息，但清理上轮临时真机锁与结轮备注
    inherited_ctx = dict(parent.target_context_json or {})
    inherited_ctx.pop("locked_device", None)
    inherited_ctx.pop("close_reason", None)
    if req.build_ref and req.build_ref.strip():
        inherited_ctx["build_ref"] = req.build_ref.strip()
    if req.target_url and req.target_url.strip():
        inherited_ctx["url"] = req.target_url.strip()

    plat_map = {"web": "Web", "android": "Android", "ios": "iOS", "api": "API", "mixed": "多端"}
    cov_plats = inherited_ctx.get("platforms")
    if plat == "mixed" and isinstance(cov_plats, list) and len(cov_plats) > 1:
        plat_lbl = "+".join(plat_map.get(str(p).lower(), str(p).upper()) for p in cov_plats)
    else:
        plat_lbl = plat_map.get(plat, plat.upper())
    new_sid = await _next_suite_id(db)
    new_name = (req.name or "").strip() or f"{plat_lbl} 第 {next_round_no} 轮 · 回归复测"

    new_suite = ExecutionSuite(
        tenant_id=tid,
        suite_id=new_sid,
        name=new_name[:200],
        description=f"基于「{parent.name}」派生的回归复测轮次",
        project_id=parent.project_id,
        plan_id=parent.plan_id,
        round_no=next_round_no,
        suite_kind="regression",
        platform_type=plat,
        target_context_json=inherited_ctx or None,
        parent_suite_id=parent.id,
        status="pending",
        owner_id=parent.owner_id or current_user.id,
        responsible_person_id=parent.responsible_person_id or current_user.id,
        created_by_id=current_user.id,
    )
    new_suite.versions = list(parent.versions or [])
    db.add(new_suite)
    await db.flush()

    for sc in selected:
        db.add(
            SuiteCase(
                tenant_id=tid,
                suite_id=new_suite.id,
                case_id=sc.case_id,
                assignee_id=sc.assignee_id if req.inherit_assignees else None,
                execution_status="not_executed",
                prev_result=normalize_execution_status(sc.execution_status),
                env_label=sc.env_label,
                snap_case_number=sc.snap_case_number,
                snap_title=sc.snap_title,
                snap_module=sc.snap_module,
                snap_priority=sc.snap_priority,
                snap_precondition=sc.snap_precondition,
                snap_steps=sc.snap_steps,
                snap_steps_json=sc.snap_steps_json,
                snap_expected=sc.snap_expected,
            )
        )
    await db.commit()
    return {
        "id": str(new_suite.id),
        "suite_id": new_suite.suite_id,
        "name": new_suite.name,
        "round_no": new_suite.round_no,
        "case_count": len(selected),
    }


@router.get("/{suite_id}/workload")
async def get_suite_workload(
    suite_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """获取轮次内各测试员负载分布（已完成 / 总数 / 未执行）"""
    _require_suite_any_perm(current_user, "case:suite:view", "case:plan:view", "case:suite:run")
    await _get_tenant_suite_or_404(db, suite_id, current_user.tenant_id)
    rows = (
        await db.execute(
            select(SuiteCase.assignee_id, SuiteCase.execution_status, func.count(SuiteCase.id))
            .where(SuiteCase.suite_id == suite_id, SuiteCase.tenant_id == current_user.tenant_id)
            .group_by(SuiteCase.assignee_id, SuiteCase.execution_status)
        )
    ).all()

    agg: dict[Optional[UUID], dict[str, int]] = {}
    for uid, raw_st, cnt in rows:
        b = agg.setdefault(uid, {"total": 0, "done": 0, "not_executed": 0, "failed": 0})
        n = int(cnt or 0)
        b["total"] += n
        st = normalize_execution_status(raw_st)
        if st == "not_executed":
            b["not_executed"] += n
        else:
            b["done"] += n
            if st == "fail":
                b["failed"] += n

    uids = [u for u in agg.keys() if u is not None]
    umap: dict[UUID, dict[str, Any]] = {}
    if uids:
        urows = (
            await db.execute(select(User).where(User.id.in_(uids), User.tenant_id == current_user.tenant_id))
        ).scalars().all()
        umap = {u.id: {"id": str(u.id), "username": u.username, "full_name": u.full_name} for u in urows}

    items = []
    unassigned = agg.get(None, {"total": 0, "done": 0, "not_executed": 0, "failed": 0})
    for uid, b in agg.items():
        if uid is None:
            continue
        uinfo = umap.get(uid, {"id": str(uid), "username": "unknown", "full_name": "未知成员"})
        items.append({"user": uinfo, **b})
    items.sort(key=lambda x: x["total"], reverse=True)
    return {"items": items, "unassigned": unassigned}


@router.post("/{suite_id}/smart-assign")
async def smart_assign_suite_cases(
    suite_id: UUID,
    req: SmartAssignReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:suite:edit")),
):
    """测试员一键智能分派（按未测数量均分 / 按模块指派）"""
    suite = await _get_tenant_suite_or_404(db, suite_id, current_user.tenant_id)
    _ensure_suite_not_closed(suite)

    stmt = select(SuiteCase).where(SuiteCase.suite_id == suite_id, SuiteCase.tenant_id == current_user.tenant_id)
    if req.only_unassigned:
        stmt = stmt.where(SuiteCase.assignee_id.is_(None))
    if req.only_unexecuted:
        stmt = stmt.where(SuiteCase.execution_status == "not_executed")
    cases = list((await db.execute(stmt.order_by(SuiteCase.created_at))).scalars().all())

    updated = 0
    if req.mode == "even":
        if not req.user_ids:
            raise HTTPException(status_code=400, detail="请至少选择 1 位测试成员")
        for idx, sc in enumerate(cases):
            sc.assignee_id = req.user_ids[idx % len(req.user_ids)]
            updated += 1
    else:
        if req.module_assignees:
            for sc in cases:
                mod = (sc.snap_module or "未分类").strip()
                if mod in req.module_assignees:
                    sc.assignee_id = req.module_assignees[mod]
                    updated += 1
        elif req.user_ids:
            # 按模块聚合后贪心均衡分配给选中成员（同模块尽量归同一测试员）
            by_mod: dict[str, list[SuiteCase]] = {}
            for sc in cases:
                mod = (sc.snap_module or "未分类").strip() or "未分类"
                by_mod.setdefault(mod, []).append(sc)
            loads = {uid: 0 for uid in req.user_ids}
            for _mod, mod_cases in sorted(by_mod.items(), key=lambda kv: -len(kv[1])):
                target_uid = min(req.user_ids, key=lambda u: loads[u])
                for sc in mod_cases:
                    sc.assignee_id = target_uid
                    updated += 1
                loads[target_uid] += len(mod_cases)
        else:
            raise HTTPException(status_code=400, detail="请至少选择 1 位测试成员")

    await db.commit()
    return {"updated_count": updated}


@router.get("/{suite_id}/close-check")
async def check_suite_before_close(
    suite_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """结轮前轻体检（v2.6：未关联缺陷的失败项 / AI 不可执行待人工接管 / 待复核 AI 结果 / 建议废弃项）"""
    _require_suite_any_perm(current_user, "case:suite:view", "case:plan:view", "case:suite:run")
    await _get_tenant_suite_or_404(db, suite_id, current_user.tenant_id)
    cases = list(
        (
            await db.execute(
                select(SuiteCase).where(SuiteCase.suite_id == suite_id, SuiteCase.tenant_id == current_user.tenant_id)
            )
        )
        .scalars()
        .all()
    )
    linked_sc_ids: set[str] = set()
    if module_registry.is_enabled("work_items") and cases:
        from app.modules.work_items.facade import get_linked_entity_ids_batch

        sc_def_map = await get_linked_entity_ids_batch(
            db,
            tenant_id=current_user.tenant_id,
            entity_type="suite_case",
            entity_ids=[c.id for c in cases],
            other_type="defect",
        )
        linked_sc_ids = set(sc_def_map.keys())

    failed_no_defect = 0
    unrunnable_pending = 0
    ai_pending_review = 0
    not_executed = 0
    deprecated_cases: list[dict[str, Any]] = []
    for sc in cases:
        st = normalize_execution_status(sc.execution_status)
        if st == "not_executed":
            not_executed += 1
            if sc.ai_exec_status == "unrunnable":
                unrunnable_pending += 1
        elif st == "fail":
            if not sc.bug_url and str(sc.id).lower() not in linked_sc_ids:
                failed_no_defect += 1
        elif st == "deprecated":
            deprecated_cases.append(
                {
                    "suite_case_id": str(sc.id),
                    "case_id": str(sc.case_id) if sc.case_id else None,
                    "case_number": sc.snap_case_number or "",
                    "title": sc.snap_title or "",
                }
            )
        if sc.source == "ai" and sc.review_status == "pending":
            ai_pending_review += 1

    return {
        "can_close_cleanly": (failed_no_defect == 0 and unrunnable_pending == 0 and ai_pending_review == 0),
        "failed_without_defect": failed_no_defect,
        "unrunnable_pending": unrunnable_pending,
        "ai_pending_review": ai_pending_review,
        "not_executed": not_executed,
        "deprecated_cases": deprecated_cases,
    }


@router.post("/{suite_id}/close")
async def close_execution_suite(
    suite_id: UUID,
    req: CloseSuiteReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:suite:edit")),
):
    """结轮并锁定不可篡改（可选将建议废弃用例反向写回用例库 status='deprecated'）"""
    suite = await _get_tenant_suite_or_404(db, suite_id, current_user.tenant_id)
    _ensure_suite_not_closed(suite)

    deprecated_written = 0
    if req.writeback_deprecated:
        dep_rows = list(
            (
                await db.execute(
                    select(SuiteCase).where(
                        SuiteCase.suite_id == suite_id,
                        SuiteCase.tenant_id == current_user.tenant_id,
                        SuiteCase.execution_status == "deprecated",
                        SuiteCase.case_id.is_not(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        cids = [sc.case_id for sc in dep_rows if sc.case_id]
        if cids:
            tc_rows = list(
                (
                    await db.execute(
                        select(TestCase).where(
                            TestCase.id.in_(cids),
                            TestCase.tenant_id == current_user.tenant_id,
                        )
                    )
                )
                .scalars()
                .all()
            )
            for tc in tc_rows:
                tc.status = "deprecated"
                deprecated_written += 1

    now_close = datetime.now(timezone.utc)
    suite.status = "closed"
    suite.closed_at = now_close
    if suite.actual_end_at is None:
        suite.actual_end_at = now_close
    if suite.actual_start_at is None:
        suite.actual_start_at = now_close
    if req.reason and req.reason.strip():
        ctx = dict(suite.target_context_json or {})
        ctx["close_reason"] = req.reason.strip()[:1000]
        suite.target_context_json = ctx
    suite.updated_by_id = current_user.id
    await db.commit()
    return {
        "suite_id": str(suite.id),
        "status": "closed",
        "deprecated_written_back": deprecated_written,
    }


@router.get("/{suite_id}/compare")
async def compare_suite_with_base(
    suite_id: UUID,
    base_suite_id: Optional[UUID] = Query(None, description="对比基准轮次 ID（省略则默认同计划同端上一轮）"),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """两轮次精准 Diff 对比（regression 置顶标红 / fixed / new / removed / changed / snapshot_changed / incomparable）"""
    _require_suite_any_perm(current_user, "case:suite:view", "case:plan:view", "case:suite:run")
    return await compute_suite_compare(
        db,
        tenant_id=current_user.tenant_id,
        current_suite_id=suite_id,
        base_suite_id=base_suite_id,
    )


@router.get("/{suite_id}/ai-review-buckets")
async def get_suite_ai_review_buckets(
    suite_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """获取 AI 执行待复核 4 级风险分桶（conflict > failed > evidence_missing > normal）+ unrunnable 人工接管队列"""
    _require_suite_any_perm(current_user, "case:suite:view", "case:plan:view", "case:suite:run")
    suite = await _get_tenant_suite_or_404(db, suite_id, current_user.tenant_id)
    cases = list(
        (
            await db.execute(
                select(SuiteCase)
                .where(SuiteCase.suite_id == suite_id, SuiteCase.tenant_id == current_user.tenant_id)
                .order_by(SuiteCase.created_at)
            )
        )
        .scalars()
        .all()
    )
    res = compute_ai_review_buckets(cases)
    ai_progress = {"queued": 0, "running": 0, "done": 0, "unrunnable": 0, "error": 0}
    for sc in cases:
        st_ai = (sc.ai_exec_status or "none").lower()
        if st_ai in ai_progress:
            ai_progress[st_ai] += 1
    ai_progress["total_dispatched"] = sum(ai_progress.values())
    res["ai_progress"] = ai_progress
    res["stale_ignored_count"] = await get_stale_ai_callback_count(suite.id)
    res["ai_dispatch_generation"] = int(suite.ai_dispatch_generation or 0)
    res["ai_session_id"] = str(suite.ai_session_id) if suite.ai_session_id else None
    return res


@router.post("/{suite_id}/ai-review")
async def review_suite_ai_results(
    suite_id: UUID,
    req: AIReviewActionReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:suite:run")),
):
    """人工复核签收 / 驳回重跑 / 豁免通过 AI 执行结果（evidence_missing 禁止混入批量 confirm）"""
    suite = await _get_tenant_suite_or_404(db, suite_id, current_user.tenant_id)
    _ensure_suite_not_closed(suite)
    rows = list(
        (
            await db.execute(
                select(SuiteCase).where(
                    SuiteCase.suite_id == suite_id,
                    SuiteCase.tenant_id == current_user.tenant_id,
                    SuiteCase.id.in_(req.suite_case_ids),
                )
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        raise HTTPException(status_code=404, detail="未找到待复核用例")

    if req.action == "waive" and not (req.reason or "").strip():
        raise HTTPException(status_code=400, detail="豁免无证据通过项必须填写简短原因")

    updated = 0
    skipped_evidence_missing = 0
    now = datetime.now(timezone.utc)
    for sc in rows:
        if (sc.source or "manual") != "ai" or (sc.review_status or "none") != "pending":
            continue
        bucket = classify_ai_review_bucket(sc)
        if req.action == "confirm":
            if bucket == "evidence_missing" and len(rows) > 1:
                skipped_evidence_missing += 1
                continue
            sc.review_status = "confirmed"
            updated += 1
        elif req.action == "waive":
            sc.review_status = "confirmed"
            sc.remarks = f"{sc.remarks or ''}\n[人工豁免通过] {req.reason}".strip()
            updated += 1
        elif req.action == "reject":
            prev_st = normalize_execution_status(sc.execution_status)
            sc.review_status = "rejected"
            sc.execution_status = "not_executed"
            sc.ai_exec_status = "none"
            if req.reason:
                sc.remarks = f"{sc.remarks or ''}\n[复核打回] {req.reason}".strip()
            db.add(
                CaseExecutionRecord(
                    tenant_id=current_user.tenant_id,
                    suite_id=suite_id,
                    suite_case_id=sc.id,
                    case_id=sc.case_id,
                    snap_case_number=sc.snap_case_number,
                    snap_title=sc.snap_title,
                    from_status=prev_st,
                    to_status="not_executed",
                    result="not_executed",
                    comments=f"[AI 结果复核打回] {req.reason or ''}",
                    executor_id=current_user.id,
                    executed_at=now,
                )
            )
            updated += 1

    await db.commit()
    return {
        "updated_count": updated,
        "skipped_evidence_missing": skipped_evidence_missing,
    }


@router.get("/{suite_id}/ai-dispatch-precheck")
async def precheck_suite_ai_dispatch(
    suite_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """派发 Claude 前置环境预检：返回在线执行机、用户 Linux 账号映射状态、当前策略权限上限及轮次靶标上下文"""
    _require_suite_any_perm(current_user, "case:suite:run", "case:suite:view", "case:plan:view")
    suite = await _get_tenant_suite_or_404(db, suite_id, current_user.tenant_id)
    if not module_registry.is_enabled("ai_platform"):
        return {
            "ready": False,
            "blocking_reason": "当前未启用 AI 执行中台模块",
            "servers": [],
            "target_context": suite.target_context_json or {},
            "mcp_carrier_mode": "main",
            "effective_permission_mode": "manual",
        }

    from app.modules.ai_platform.claude.api import _clamp_permission_mode
    from app.modules.ai_platform.claude.runtime import _get_platform_mcp_carrier_mode
    from app.modules.ai_platform.governance.policy_engine import load_user_policy
    from app.modules.ai_platform.host.hub import host_agent_hub
    from app.modules.ai_platform.models.claude import AIClaudeSession
    from app.modules.ai_platform.models.gateway import AIUserProfile
    from app.modules.ai_platform.models.host import AIServer, AIUserHostMapping

    servers = list(
        (
            await db.execute(
                select(AIServer)
                .where(AIServer.tenant_id == current_user.tenant_id, AIServer.enabled == True)  # noqa: E712
                .order_by(AIServer.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    mappings = list(
        (
            await db.execute(
                select(AIUserHostMapping).where(
                    AIUserHostMapping.tenant_id == current_user.tenant_id,
                    AIUserHostMapping.user_id == current_user.id,
                    AIUserHostMapping.status == "active",
                )
            )
        )
        .scalars()
        .all()
    )
    map_by_srv = {m.server_id: m for m in mappings}

    server_items: list[dict[str, Any]] = []
    ready_servers: list[dict[str, Any]] = []
    for srv in servers:
        online = await host_agent_hub.is_online_async(srv.id)
        um = map_by_srv.get(srv.id)
        item = {
            "id": str(srv.id),
            "name": srv.name,
            "host": srv.host,
            "online": online,
            "has_user_mapping": um is not None,
            "linux_username": um.linux_username if um else None,
            "work_dir": (um.default_work_dir or um.home_dir) if um else None,
            "ready": bool(online and um is not None),
        }
        server_items.append(item)
        if item["ready"]:
            ready_servers.append(item)

    prof = (
        await db.execute(
            select(AIUserProfile).where(
                AIUserProfile.tenant_id == current_user.tenant_id,
                AIUserProfile.user_id == current_user.id,
            )
        )
    ).scalars().first()
    user_pol = await load_user_policy(db, current_user.tenant_id, current_user.id)
    perm_max = prof.permission_mode_max if prof else "auto"
    if user_pol and user_pol.permission_mode_max:
        perm_max = _clamp_permission_mode(perm_max, user_pol.permission_mode_max)
    eff_perm = _clamp_permission_mode("auto", perm_max)
    carrier_mode = await _get_platform_mcp_carrier_mode(db, current_user.tenant_id, suite.project_id)

    existing_sess_status = None
    if suite.ai_session_id:
        s_obj = (
            await db.execute(
                select(AIClaudeSession).where(
                    AIClaudeSession.id == suite.ai_session_id,
                    AIClaudeSession.tenant_id == current_user.tenant_id,
                )
            )
        ).scalars().first()
        if s_obj and s_obj.status != "archived":
            existing_sess_status = s_obj.status

    blocking_reason = None
    if not servers:
        blocking_reason = "平台尚未配置任何已启用的 AI 执行宿主机（请在「AI 宿主与用户」中添加）"
    elif not mappings:
        blocking_reason = "当前账号尚未开通执行机 Linux 隔离环境映射（请联系管理员在「AI 宿主与用户」开通）"
    elif not ready_servers:
        blocking_reason = "当前已开通账号映射的执行宿主机均处于离线状态，请检查 Host Agent 运行状态"

    return {
        "ready": blocking_reason is None,
        "blocking_reason": blocking_reason,
        "recommended_server_id": ready_servers[0]["id"] if ready_servers else (server_items[0]["id"] if server_items else None),
        "servers": server_items,
        "target_context": suite.target_context_json or {},
        "mcp_carrier_mode": carrier_mode,
        "effective_permission_mode": eff_perm,
        "existing_session_id": str(suite.ai_session_id) if suite.ai_session_id and existing_sess_status else None,
        "existing_session_status": existing_sess_status,
    }


@router.post("/{suite_id}/ai-dispatch")
async def dispatch_suite_to_claude(
    suite_id: UUID,
    req: SuiteAIDispatchReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:suite:run")),
):
    """单轮次一键直派 Claude 会话执行（递增代次 + 预检宿主机映射与统一物理真机锁 + 自动建专属会话）"""
    if not module_registry.is_enabled("ai_platform"):
        raise HTTPException(status_code=400, detail="当前未启用 AI 执行中台模块")
    suite = await _get_tenant_suite_or_404(db, suite_id, current_user.tenant_id)
    _ensure_suite_not_closed(suite)

    cases = list(
        (
            await db.execute(
                select(SuiteCase)
                .where(SuiteCase.suite_id == suite_id, SuiteCase.tenant_id == current_user.tenant_id)
                .order_by(SuiteCase.created_at)
            )
        )
        .scalars()
        .all()
    )
    target_cases: list[SuiteCase] = []
    if req.scope == "selected" and req.suite_case_ids:
        id_set = set(req.suite_case_ids)
        target_cases = [c for c in cases if c.id in id_set]
    elif req.scope == "p0":
        target_cases = [
            c for c in cases
            if normalize_execution_status(c.execution_status) == "not_executed"
            and str(c.snap_priority or "").upper() == "P0"
        ]
    elif req.scope == "failed":
        target_cases = [c for c in cases if normalize_execution_status(c.execution_status) in ("fail", "blocked")]
    else:
        target_cases = [c for c in cases if normalize_execution_status(c.execution_status) == "not_executed"]

    if not target_cases:
        raise HTTPException(status_code=400, detail="没有符合范围的待执行用例")

    # 校验并锁定实体设备（若指定了 device_id）
    dev: TMTestDevice | None = None
    if req.device_id:
        dev = (
            await db.execute(
                select(TMTestDevice).where(
                    TMTestDevice.id == req.device_id,
                    TMTestDevice.tenant_id == current_user.tenant_id,
                    TMTestDevice.is_deleted == False,  # noqa: E712
                )
            )
        ).scalar_one_or_none()
        if dev is None:
            raise HTTPException(status_code=404, detail="所选测试设备不存在")
        if (
            dev.scope == "personal"
            and not current_user.is_superuser
            and current_user.id not in (dev.custodian_id, dev.created_by_id)
        ):
            raise HTTPException(status_code=403, detail="无权派发他人的个人专属设备")
        ok_lock, existing_holder = await acquire_device_lock(
            current_user.tenant_id,
            dev.platform,
            dev.device_uid,
            holder_info={
                "source": "test_management",
                "suite_id": str(suite.id),
                "suite_name": suite.name,
                "holder": f"Claude 轮次「{suite.name}」({current_user.full_name or current_user.username})",
                "locked_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        if not ok_lock:
            raise HTTPException(
                status_code=409,
                detail=f"设备「{dev.alias}」正被占用：{(existing_holder or {}).get('holder', '其他任务')}",
            )

    try:
        from app.modules.ai_platform.claude.api import _clamp_permission_mode
        from app.modules.ai_platform.claude.batch_service import create_claude_batch_task_core
        from app.modules.ai_platform.claude.runtime import (
            _get_platform_mcp_carrier_mode,
            resolve_session_access,
        )
        from app.modules.ai_platform.governance.policy_engine import load_user_policy
        from app.modules.ai_platform.host.hub import host_agent_hub
        from app.modules.ai_platform.models.claude import AIClaudeSession
        from app.modules.ai_platform.models.gateway import AIUserProfile
        from app.modules.ai_platform.models.host import AIServer, AIUserHostMapping

        # 若显式指定了不同执行机，优先在该执行机新建专属会话
        session_id = req.session_id or suite.ai_session_id
        if session_id is not None:
            try:
                sess_existing, role = await resolve_session_access(db, current_user, session_id)
                if role not in ("owner", "operate") or sess_existing.status == "archived":
                    session_id = None
                elif req.server_id and sess_existing.server_id != req.server_id:
                    session_id = None
                elif not await host_agent_hub.is_online_async(sess_existing.server_id):
                    session_id = None
            except Exception:
                session_id = None

        if session_id is None:
            if not req.auto_create_session:
                raise HTTPException(status_code=400, detail="未指定可用 Claude 会话，请勾选自动创建会话或手动选择会话")
            preferred_srv_id = req.server_id or (dev.host_server_id if dev else None)
            mappings = list(
                (
                    await db.execute(
                        select(AIUserHostMapping).where(
                            AIUserHostMapping.tenant_id == current_user.tenant_id,
                            AIUserHostMapping.user_id == current_user.id,
                            AIUserHostMapping.status == "active",
                        )
                    )
                )
                .scalars()
                .all()
            )
            if not mappings:
                raise HTTPException(
                    status_code=400,
                    detail="当前用户尚未在任何执行机开通隔离账号映射（AIUserHostMapping），请联系管理员开通",
                )
            chosen_map = next((m for m in mappings if preferred_srv_id and m.server_id == preferred_srv_id), None)
            if chosen_map is None:
                # 优先挑选在线且已启用的映射宿主机
                for m in mappings:
                    if await host_agent_hub.is_online_async(m.server_id):
                        chosen_map = m
                        break
                if chosen_map is None:
                    chosen_map = mappings[0]
            srv = (
                await db.execute(
                    select(AIServer).where(
                        AIServer.id == chosen_map.server_id,
                        AIServer.tenant_id == current_user.tenant_id,
                        AIServer.enabled == True,  # noqa: E712
                    )
                )
            ).scalar_one_or_none()
            if srv is None:
                raise HTTPException(status_code=400, detail="目标执行机不可用或已停用")
            if not await host_agent_hub.is_online_async(srv.id):
                raise HTTPException(status_code=503, detail=f"执行机「{srv.name}」当前离线，请检查 Host Agent 状态")

            prof = (
                await db.execute(
                    select(AIUserProfile).where(
                        AIUserProfile.tenant_id == current_user.tenant_id,
                        AIUserProfile.user_id == current_user.id,
                    )
                )
            ).scalars().first()
            user_pol = await load_user_policy(db, current_user.tenant_id, current_user.id)
            perm_max = prof.permission_mode_max if prof else "auto"
            if user_pol and user_pol.permission_mode_max:
                perm_max = _clamp_permission_mode(perm_max, user_pol.permission_mode_max)
            eff_perm = _clamp_permission_mode("auto", perm_max)

            sess_uuid = uuid.uuid4()
            new_sess = AIClaudeSession(
                id=sess_uuid,
                tenant_id=current_user.tenant_id,
                owner_id=current_user.id,
                server_id=srv.id,
                project_id=suite.project_id,
                linux_user=chosen_map.linux_username,
                work_dir=chosen_map.default_work_dir or chosen_map.home_dir,
                title=f"[测试执行] {suite.name}"[:200],
                config_session_id=str(sess_uuid),
                current_cli_session_id=str(uuid.uuid4()),
                permission_mode=eff_perm,
            )
            db.add(new_sess)
            await db.flush()
            session_id = new_sess.id

        suite.ai_dispatch_generation = int(suite.ai_dispatch_generation or 0) + 1
        suite.ai_session_id = session_id
        ctx = dict(suite.target_context_json or {})
        if req.target_url and req.target_url.strip():
            ctx["url"] = req.target_url.strip()
        if req.test_account and req.test_account.strip():
            ctx["test_account"] = req.test_account.strip()
        if dev:
            ctx["locked_device"] = {
                "id": str(dev.id),
                "alias": dev.alias,
                "platform": dev.platform,
                "device_uid": dev.device_uid,
                "connection_uri": dev.connection_uri,
            }
        if ctx:
            suite.target_context_json = ctx

        # 精确标记本次派发范围：先重置本轮非目标项的旧 queued，确保 only_queued=True 精准命中本次勾选范围
        target_id_set = {sc.id for sc in target_cases}
        for sc in cases:
            if sc.id in target_id_set:
                sc.ai_exec_status = "queued"
                sc.ai_session_id = session_id
            elif sc.ai_exec_status == "queued":
                sc.ai_exec_status = "none"

        carrier_mode = await _get_platform_mcp_carrier_mode(db, current_user.tenant_id, suite.project_id)
        tool_prefix_tip = (
            "当前会话采用内联子 Agent `novadev` 承载平台 MCP 工具，调用平台工具时请委派给 `novadev` 子 Agent。"
            if carrier_mode == "agent"
            else "请直接调用平台 `mcp__novadev__*` 工具完成用例拉取、证据上传与结论回写。"
        )
        dispatched_brief_lines = [
            f"  - `{sc.snap_case_number or '-'}` | suite_case_id=`{sc.id}` | [{sc.snap_priority or 'P2'}] {sc.snap_title or ''}"
            for sc in target_cases[:30]
        ]
        if len(target_cases) > 30:
            dispatched_brief_lines.append(f"  - （其余 {len(target_cases) - 30} 条请通过 `mcp__novadev__get_suite_cases_for_ai` 获取）")

        extra_lines = [
            f"【执行范围】本次共派发 **{len(target_cases)}** 条用例，当前派发代次 `dispatch_generation={suite.ai_dispatch_generation}`。",
            tool_prefix_tip,
            f"1. **拉取待测用例**：先调用 `mcp__novadev__get_suite_cases_for_ai(suite_id='{suite.id}', only_queued=True)` 读取本批完整步骤与被测环境上下文。",
            f"2. **真实执行与取证**：按端别（`{suite.platform_type or 'web'}`）使用本机工具（Playwright/curl/ADB/tidevice 等）实际执行每条用例。截取关键截图或抓取日志后，调用 `mcp__novadev__upload_test_evidence(suite_case_id='<用例项UUID>', filename='case.png', content_base64='<图片base64>')` 或 `content_text='<报错日志>'` 上传归档证据（返回 `/media/test-evidence/...` 地址）。",
            f"3. **逐条持久化结论**：每执行完一条立即调用 `mcp__novadev__record_ai_test_result(suite_id='{suite.id}', suite_case_id='<用例项UUID>', result='pass'|'fail'|'blocked', notes='实际结果摘要', dispatch_generation={suite.ai_dispatch_generation})`（严禁漏传 `dispatch_generation`）。",
            f"4. **不可执行显式转人工**：若缺少被测地址、需要人工肉眼视觉核验或缺少物理外设，请务必调用 `mcp__novadev__record_ai_test_result(suite_id='{suite.id}', suite_case_id='<用例项UUID>', result='unrunnable', ai_skip_reason='具体阻塞原因', dispatch_generation={suite.ai_dispatch_generation})`，严禁捏造或口头标通过。",
            "【本次派发用例清单】\n" + "\n".join(dispatched_brief_lines),
        ]
        if ctx.get("url"):
            extra_lines.append(f"【被测地址/包路径】{ctx['url']}")
        if ctx.get("build_ref"):
            extra_lines.append(f"【构建版本/分支】{ctx['build_ref']}")
        if ctx.get("test_account"):
            extra_lines.append(f"【测试账号/环境凭据】{ctx['test_account']}")
        if dev:
            extra_lines.append(
                f"【已锁定真机】{dev.alias} (platform={dev.platform}, device_uid={dev.device_uid}, connection_uri={dev.connection_uri or 'USB直连'})。"
            )
        if req.extra_prompt.strip():
            extra_lines.append(f"【补充执行要求】\n{req.extra_prompt.strip()}")

        batch = await create_claude_batch_task_core(
            db=db,
            creator=current_user,
            session_id=session_id,
            entity_type="suite",
            entity_ids=[str(suite.id)],
            strategy="merged",
            extra_prompt="\n".join(extra_lines),
        )
        suite.ai_batch_task_id = batch.id
        if normalize_suite_status(suite.status) in ("waiting_build", "pending"):
            suite.status = "in_progress"
            if suite.actual_start_at is None:
                suite.actual_start_at = datetime.now(timezone.utc)
        await db.commit()
    except HTTPException:
        await db.rollback()
        if dev:
            await release_device_lock(
                current_user.tenant_id, dev.platform, dev.device_uid, expected_suite_id=str(suite.id)
            )
        raise
    except Exception as exc:
        await db.rollback()
        if dev:
            await release_device_lock(
                current_user.tenant_id, dev.platform, dev.device_uid, expected_suite_id=str(suite.id)
            )
        raise HTTPException(status_code=500, detail=f"派发 Claude 会话失败：{exc}") from exc

    return {
        "suite_id": str(suite.id),
        "ai_session_id": str(session_id),
        "ai_batch_task_id": str(suite.ai_batch_task_id),
        "ai_dispatch_generation": suite.ai_dispatch_generation,
        "dispatched_case_count": len(target_cases),
    }


@router.post("/{suite_id}/ai-stop")
async def force_stop_suite_ai_dispatch(
    suite_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:suite:run")),
):
    """测试管理专有强停接口：行锁原子递增代次 + 中断 Claude Run 与 BatchTask + 归属校验释放真机锁 + 清理锁标记"""
    suite = (
        await db.execute(
            select(ExecutionSuite)
            .where(
                ExecutionSuite.id == suite_id,
                ExecutionSuite.tenant_id == current_user.tenant_id,
                ExecutionSuite.is_deleted == False,  # noqa: E712
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if suite is None:
        raise HTTPException(status_code=404, detail="执行套件不存在")
    suite.ai_dispatch_generation = int(suite.ai_dispatch_generation or 0) + 1

    interrupted = False
    if module_registry.is_enabled("ai_platform"):
        if suite.ai_session_id:
            try:
                from app.modules.ai_platform.claude.runtime import (
                    interrupt_claude_session_runtime,
                    resolve_session_access,
                )

                sess_obj, role = await resolve_session_access(db, current_user, suite.ai_session_id)
                if role in ("owner", "operate"):
                    await interrupt_claude_session_runtime(db, sess=sess_obj, actor=current_user)
                    interrupted = True
            except Exception:
                pass
        if suite.ai_batch_task_id:
            try:
                from app.modules.ai_platform.models.claude import AIClaudeBatchTask

                bt = (
                    await db.execute(
                        select(AIClaudeBatchTask).where(
                            AIClaudeBatchTask.id == suite.ai_batch_task_id,
                            AIClaudeBatchTask.tenant_id == current_user.tenant_id,
                        )
                    )
                ).scalar_one_or_none()
                if bt and bt.status in ("queued", "running"):
                    bt.status = "cancelled"
                    bt.active_run_id = None
            except Exception:
                pass

    unlocked_device = False
    ctx = dict(suite.target_context_json or {})
    locked_dev = ctx.get("locked_device")
    if isinstance(locked_dev, dict) and locked_dev.get("device_uid"):
        unlocked_device = await release_device_lock(
            current_user.tenant_id,
            str(locked_dev.get("platform") or "android"),
            str(locked_dev.get("device_uid")),
            expected_suite_id=str(suite.id),
        )
        ctx.pop("locked_device", None)
        suite.target_context_json = ctx

    running_rows = list(
        (
            await db.execute(
                select(SuiteCase).where(
                    SuiteCase.suite_id == suite_id,
                    SuiteCase.tenant_id == current_user.tenant_id,
                    SuiteCase.ai_exec_status.in_(("queued", "running")),
                )
            )
        )
        .scalars()
        .all()
    )
    for sc in running_rows:
        sc.ai_exec_status = "error"
        sc.ai_skip_reason = "已被测试人员强制停止，待断点续跑或人工接管"

    await db.commit()
    return {
        "suite_id": str(suite.id),
        "ai_dispatch_generation": suite.ai_dispatch_generation,
        "interrupted": interrupted,
        "unlocked_device": unlocked_device,
        "stopped_cases": len(running_rows),
    }


@router.post("/{suite_id}/cases/{suite_case_id}/sync-snapshot")
async def sync_suite_case_snapshot(
    suite_id: UUID,
    suite_case_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:suite:edit")),
):
    """手动将轮次用例快照同步至最新用例库版本"""
    suite = await _get_tenant_suite_or_404(db, suite_id, current_user.tenant_id)
    _ensure_suite_not_closed(suite)
    sc = (
        await db.execute(
            select(SuiteCase).where(
                SuiteCase.id == suite_case_id,
                SuiteCase.suite_id == suite_id,
                SuiteCase.tenant_id == current_user.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if sc is None or sc.case_id is None:
        raise HTTPException(status_code=404, detail="关联原始用例不存在")
    tc = (
        await db.execute(
            select(TestCase).where(
                TestCase.id == sc.case_id,
                TestCase.tenant_id == current_user.tenant_id,
                TestCase.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar_one_or_none()
    if tc is None:
        raise HTTPException(status_code=404, detail="原始用例已删除，无法同步")
    for k, v in _build_snapshot_fields(tc).items():
        setattr(sc, k, v)
    await db.commit()
    return {"synced": True, "suite_case_id": str(sc.id)}


@router.get("/{suite_id}/cases/{suite_case_id}/links")
async def list_suite_case_links(
    suite_id: UUID,
    suite_case_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """获取单条执行项关联的缺陷与自动化场景（含缺陷当前解决态，供复测通过 Toast 一键关缺陷使用）"""
    _require_suite_any_perm(current_user, "case:suite:view", "case:plan:view", "case:suite:run")
    await _get_tenant_suite_or_404(db, suite_id, current_user.tenant_id)
    sc = (
        await db.execute(
            select(SuiteCase).where(
                SuiteCase.id == suite_case_id,
                SuiteCase.suite_id == suite_id,
                SuiteCase.tenant_id == current_user.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if sc is None:
        raise HTTPException(status_code=404, detail="执行项不存在")
    if not module_registry.is_enabled("work_items"):
        return {"defects": [], "automations": []}

    from app.modules.work_items.facade import get_defect_resolution_map, list_by_links

    links = await list_by_links(db, current_user, entity_type="suite_case", entity_id=sc.id)
    case_links = (
        await list_by_links(db, current_user, entity_type="test_case", entity_id=sc.case_id)
        if sc.case_id
        else []
    )
    defect_ids: list[UUID] = []
    automations: list[dict[str, Any]] = []
    for lk in [*links, *case_links]:
        if lk.source_type == "defect" or lk.target_type == "defect":
            raw_d = lk.source_id if lk.source_type == "defect" else lk.target_id
            try:
                u = UUID(raw_d)
                if u not in defect_ids:
                    defect_ids.append(u)
            except ValueError:
                pass
        elif lk.relation_type == "automated_by":
            other_type = lk.target_type if lk.source_type in ("test_case", "suite_case") else lk.source_type
            other_id = lk.target_id if lk.source_type in ("test_case", "suite_case") else lk.source_id
            automations.append(
                {"type": other_type, "id": other_id, "meta": lk.target_meta or {}}
            )
    dmap = await get_defect_resolution_map(db, tenant_id=current_user.tenant_id, defect_ids=defect_ids)
    return {
        "defects": [dmap[d] for d in defect_ids if d in dmap],
        "automations": automations,
    }
