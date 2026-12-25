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
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, delete, func, select, text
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
    _ensure_suite_not_closed(suite)
    if normalize_suite_status(suite.status) in ("waiting_build", "pending"):
        suite.status = "in_progress"
        if suite.start_at is None:
            suite.start_at = datetime.now(timezone.utc)
        suite.updated_by_id = current_user.id
        await db.commit()
    return {"message": "Execution started", "suite_id": suite_id, "status": suite.status}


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
    current_user: User = Depends(check_permission("case:suite:view")),
):
    """获取执行套件/轮次列表（SQL GROUP BY 聚合统计，零 selectin OOM）"""
    conditions = [
        ExecutionSuite.tenant_id == current_user.tenant_id,
        ExecutionSuite.is_deleted == False,  # noqa: E712
    ]

    if project_id:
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
    current_user: User = Depends(check_permission("case:suite:view")),
):
    """获取单个执行套件/轮次"""
    suite = await _get_tenant_suite_or_404(db, suite_id, current_user.tenant_id, with_meta=True)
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
        if target_status == "closed":
            suite.closed_at = datetime.now(timezone.utc)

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
    suite.is_deleted = True
    suite.deleted_at = datetime.now(timezone.utc)
    suite.updated_by_id = current_user.id
    await db.commit()


# ============== SuiteCase Management ==============


@router.get("/{suite_id}/cases", response_model=list[SuiteCaseResponse])
async def list_suite_cases(
    suite_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:suite:view")),
):
    """获取套件中的用例列表"""
    await _get_tenant_suite_or_404(db, suite_id, current_user.tenant_id)
    result = await db.execute(
        select(SuiteCase)
        .options(
            selectinload(SuiteCase.case).selectinload(TestCase.created_by),
            selectinload(SuiteCase.case).selectinload(TestCase.updated_by),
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
    """添加用例到套件（固化快照）"""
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
        return existing

    suite_case = SuiteCase(
        tenant_id=current_user.tenant_id,
        suite_id=suite_id,
        case_id=case_id,
        execution_status="not_executed",
        assignee_id=assignee_id,
        **_build_snapshot_fields(tc),
    )
    db.add(suite_case)
    await db.commit()
    await db.refresh(suite_case)
    return suite_case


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
    await db.commit()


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
    if normalize_suite_status(suite.status) == "pending":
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
        if abs((sc.updated_at - update_data.expected_updated_at).total_seconds()) > 1.0:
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
        if normalize_suite_status(suite.status) == "pending":
            suite.status = "in_progress"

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
    await _get_tenant_suite_or_404(db, suite_id, current_user.tenant_id)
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
    current_user: User = Depends(check_permission("case:suite:view")),
):
    """获取套件执行统计信息（严格分离执行进度与真实有效通过率）"""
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
