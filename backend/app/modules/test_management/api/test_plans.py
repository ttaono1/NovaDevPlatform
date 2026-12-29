"""
测试计划管理 API（/api/v1/tm/plans）

核心能力（v2.6 M2）：
- 测试计划 CRUD（TP-001 原子自增编号、project_id 可空支持跨项目计划、默认勾选同时创建第 1 轮）；
- 计划详情聚合：三端并行轮次列表 + 实时统计、关联开发自测单、关联发布质量报告、质量门禁实时体检；
- 一键新增轮次（支持选 case_ids 或动态/静态回归集 case_set_id）、将既有独立套件归入计划。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import check_permission, get_current_active_user
from app.core.database import get_async_session
from app.models.execution_suite import ExecutionSuite
from app.models.project import Project
from app.models.suite_case import SuiteCase
from app.models.test_case import TestCase
from app.models.user import User
from app.models.version import Version


async def _ensure_project_in_tenant(db: AsyncSession, tenant_id: UUID, project_id: UUID | None) -> None:
    if project_id is None:
        return
    exists = (
        await db.execute(
            select(Project.id).where(
                Project.id == project_id,
                Project.tenant_id == tenant_id,
                Project.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar_one_or_none()
    if exists is None:
        raise HTTPException(status_code=404, detail="所属项目不存在或无权访问")


async def _ensure_user_in_tenant(db: AsyncSession, tenant_id: UUID, user_id: UUID | None, label: str = "用户") -> None:
    if user_id is None:
        return
    exists = (
        await db.execute(select(User.id).where(User.id == user_id, User.tenant_id == tenant_id))
    ).scalar_one_or_none()
    if exists is None:
        raise HTTPException(status_code=400, detail=f"所选{label}不属于当前租户")
from app.modules.projects.facade import get_projects_map
from app.modules.test_management.api.execution_suites import _build_snapshot_fields, _next_suite_id
from app.modules.test_management.facade import (
    compute_deduped_latest_statistics,
    compute_suites_statistics_batch,
    get_quality_gate_config,
    normalize_suite_status,
)
from app.modules.test_management.models import TMCaseSet, TMSelfTest, TMTestPlan, TMTestReport
from app.modules.test_management.service import next_atomic_seq, resolve_case_set_preview

router = APIRouter(tags=["Test Plans"])


def _has_plan_perm(user: User, perm: str, fallback: str) -> None:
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
    if perm not in perms and fallback not in perms:
        raise HTTPException(status_code=403, detail=f"缺少权限: {perm}")


_PLATFORM_LABELS: dict[str, str] = {
    "web": "Web",
    "android": "Android",
    "ios": "iOS",
    "api": "API",
    "mixed": "多端",
}

_SUITE_KIND_LABELS: dict[str, str] = {
    "smoke": "冒烟测试",
    "full": "全量功能",
    "regression": "回归验证",
    "standalone": "独立执行",
}


def _format_platforms_label(platform_type: str, covered_platforms: list[str] | None = None) -> str:
    if covered_platforms and len(covered_platforms) > 1:
        return "+".join(_PLATFORM_LABELS.get(p.lower(), p.upper()) for p in covered_platforms)
    return _PLATFORM_LABELS.get((platform_type or "web").lower(), platform_type or "Web")


def _default_round_name(
    platform_type: str,
    round_no: int,
    suite_kind: str,
    covered_platforms: list[str] | None = None,
) -> str:
    p_lbl = _format_platforms_label(platform_type, covered_platforms)
    k_lbl = _SUITE_KIND_LABELS.get((suite_kind or "full").lower(), "功能测试")
    return f"{p_lbl} 第 {round_no} 轮 · {k_lbl}"


async def _next_plan_platform_round_no(
    db: AsyncSession, tenant_id: UUID, plan_id: UUID, platform_type: str
) -> int:
    """同一测试计划下按端别（Web/Android/iOS/API）各自独立递增轮次号（R1 -> R2 -> R3），避免跨端串号"""
    plat = (platform_type or "web").strip().lower()
    max_r = (
        await db.scalar(
            select(func.max(ExecutionSuite.round_no)).where(
                ExecutionSuite.tenant_id == tenant_id,
                ExecutionSuite.plan_id == plan_id,
                ExecutionSuite.platform_type == plat,
                ExecutionSuite.is_deleted == False,  # noqa: E712
            )
        )
    ) or 0
    return int(max_r) + 1


class TestPlanCreateReq(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    description: Optional[str] = None
    project_id: Optional[UUID] = None
    version_ids: list[str] = Field(default_factory=list)
    milestone_id: Optional[UUID] = None
    sprint_id: Optional[UUID] = None
    requirement_ids: list[str] = Field(default_factory=list)
    estimated_hours: Optional[float] = Field(None, ge=0)
    auto_include_req_cases: bool = True
    owner_id: Optional[UUID] = None
    status: str = Field(default="planned")
    lightweight: bool = False
    require_self_test: bool = False
    quality_gate_json: Optional[dict[str, Any]] = None
    start_at: Optional[datetime] = None
    end_at: Optional[datetime] = None
    actual_start_at: Optional[datetime] = None
    actual_end_at: Optional[datetime] = None
    entry_criteria: Optional[str] = None
    exit_criteria: Optional[str] = None
    # 建计划连建第 1 轮（默认将所选多端合并为 1 个综合测试轮次；也支持勾选按端拆分为独立并行轮次）
    create_initial_round: bool = True
    initial_round_name: Optional[str] = None
    initial_round_platform: str = Field(default="web")
    initial_round_platforms: list[str] = Field(default_factory=list)
    initial_round_split_by_platform: bool = False
    initial_round_kind: str = Field(default="full")
    initial_case_ids: list[UUID] = Field(default_factory=list)
    initial_case_set_id: Optional[UUID] = None
    initial_target_context: Optional[dict[str, Any]] = None


class TestPlanUpdateReq(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=200)
    description: Optional[str] = None
    project_id: Optional[UUID] = None
    version_ids: Optional[list[str]] = None
    milestone_id: Optional[UUID] = None
    sprint_id: Optional[UUID] = None
    requirement_ids: Optional[list[str]] = None
    estimated_hours: Optional[float] = Field(None, ge=0)
    owner_id: Optional[UUID] = None
    status: Optional[str] = None
    require_self_test: Optional[bool] = None
    quality_gate_json: Optional[dict[str, Any]] = None
    start_at: Optional[datetime] = None
    end_at: Optional[datetime] = None
    actual_start_at: Optional[datetime] = None
    actual_end_at: Optional[datetime] = None
    entry_criteria: Optional[str] = None
    exit_criteria: Optional[str] = None


class PlanRoundCreateReq(BaseModel):
    name: Optional[str] = Field(None, max_length=200)
    description: Optional[str] = None
    suite_kind: str = Field(default="full")
    platform_type: str = Field(default="web")
    platforms: list[str] = Field(default_factory=list)
    status: str = Field(default="pending")
    milestone_id: Optional[UUID] = None
    sprint_id: Optional[UUID] = None
    requirement_ids: list[str] = Field(default_factory=list)
    estimated_hours: Optional[float] = Field(None, ge=0)
    auto_include_req_cases: bool = True
    owner_id: Optional[UUID] = None
    responsible_person_id: Optional[UUID] = None
    target_context_json: Optional[dict[str, Any]] = None
    case_ids: list[UUID] = Field(default_factory=list)
    case_set_id: Optional[UUID] = None
    assignee_id: Optional[UUID] = None
    start_at: Optional[datetime] = None
    end_at: Optional[datetime] = None
    actual_start_at: Optional[datetime] = None
    actual_end_at: Optional[datetime] = None


class AttachSuiteReq(BaseModel):
    suite_id: UUID


async def _serialize_plan_list_item(
    plan: TMTestPlan,
    rounds: list[ExecutionSuite],
    stats_map: dict[UUID, dict[str, Any]],
    proj_name: str,
    owner_map: dict[UUID, dict[str, Any]],
    *,
    dedup_stats: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    if dedup_stats is not None:
        plan_stats = {
            "total": int(dedup_stats.get("total", 0) or 0),
            "passed": int(dedup_stats.get("passed", 0) or 0),
            "failed": int(dedup_stats.get("failed", 0) or 0),
            "blocked": int(dedup_stats.get("blocked", 0) or 0),
            "not_executed": int(dedup_stats.get("not_executed", 0) or 0),
            "execution_rate": float(dedup_stats.get("execution_rate", 0.0) or 0.0),
            "pass_rate": float(dedup_stats.get("pass_rate", 0.0) or 0.0),
        }
    else:
        total = sum(stats_map.get(r.id, {}).get("total", 0) for r in rounds)
        passed = sum(stats_map.get(r.id, {}).get("passed", 0) for r in rounds)
        failed = sum(stats_map.get(r.id, {}).get("failed", 0) for r in rounds)
        blocked = sum(stats_map.get(r.id, {}).get("blocked", 0) for r in rounds)
        na = sum(stats_map.get(r.id, {}).get("na", 0) for r in rounds)
        deprecated = sum(stats_map.get(r.id, {}).get("deprecated", 0) for r in rounds)
        not_exec = sum(stats_map.get(r.id, {}).get("not_executed", 0) for r in rounds)
        eff = max(total - na - deprecated, 0)
        plan_stats = {
            "total": total,
            "passed": passed,
            "failed": failed,
            "blocked": blocked,
            "not_executed": not_exec,
            "execution_rate": round(((total - not_exec) / total) * 100, 1) if total > 0 else 0.0,
            "pass_rate": round((passed / eff) * 100, 1) if eff > 0 else 0.0,
        }
    plat_set: set[str] = set()
    for r in rounds:
        pt = (r.platform_type or "web").lower()
        ctx = r.target_context_json if isinstance(r.target_context_json, dict) else {}
        cov = ctx.get("platforms")
        if pt == "mixed" and isinstance(cov, list) and cov:
            for cp in cov:
                plat_set.add(str(cp).lower())
        else:
            plat_set.add(pt)
    platforms = sorted(plat_set)
    # 实际开始/结束时间：优先取计划自身字段，若为空则从下属轮次自动推导展示
    derived_actual_start = plan.actual_start_at
    if derived_actual_start is None:
        r_starts = [r.actual_start_at for r in rounds if r.actual_start_at is not None]
        if r_starts:
            derived_actual_start = min(r_starts)
    derived_actual_end = plan.actual_end_at
    if derived_actual_end is None and rounds and all(normalize_suite_status(r.status) == "closed" for r in rounds):
        r_ends = [r.actual_end_at or r.closed_at for r in rounds if (r.actual_end_at or r.closed_at) is not None]
        if r_ends:
            derived_actual_end = max(r_ends)
    return {
        "id": str(plan.id),
        "plan_code": plan.plan_code,
        "seq": plan.seq,
        "name": plan.name,
        "description": plan.description,
        "project_id": str(plan.project_id) if plan.project_id else None,
        "project_name": proj_name,
        "version_ids": plan.version_ids or [],
        "milestone_id": str(plan.milestone_id) if getattr(plan, "milestone_id", None) else None,
        "sprint_id": str(plan.sprint_id) if getattr(plan, "sprint_id", None) else None,
        "requirement_ids": list(getattr(plan, "requirement_ids", None) or []),
        "estimated_hours": float(plan.estimated_hours) if getattr(plan, "estimated_hours", None) is not None else None,
        "owner_id": str(plan.owner_id) if plan.owner_id else None,
        "owner": owner_map.get(plan.owner_id) if plan.owner_id else None,
        "status": plan.status,
        "lightweight": plan.lightweight,
        "require_self_test": plan.require_self_test,
        "quality_gate_json": plan.quality_gate_json,
        "start_at": plan.start_at.isoformat() if plan.start_at else None,
        "end_at": plan.end_at.isoformat() if plan.end_at else None,
        "actual_start_at": derived_actual_start.isoformat() if derived_actual_start else None,
        "actual_end_at": derived_actual_end.isoformat() if derived_actual_end else None,
        "entry_criteria": plan.entry_criteria,
        "exit_criteria": plan.exit_criteria,
        "created_at": plan.created_at.isoformat() if plan.created_at else None,
        "updated_at": plan.updated_at.isoformat() if plan.updated_at else None,
        "round_count": len(rounds),
        "platforms": platforms,
        "statistics": plan_stats,
    }


async def _add_cases_to_round(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    suite_id: UUID,
    case_ids: list[UUID],
    case_set_id: UUID | None,
    platform_type: str,
    assignee_id: UUID | None = None,
    requirement_ids: list[str] | None = None,
    auto_include_req_cases: bool = True,
) -> int:
    final_ids: list[UUID] = list(case_ids)
    if auto_include_req_cases and requirement_ids:
        req_uuids: list[UUID] = []
        for rs in requirement_ids:
            try:
                req_uuids.append(UUID(str(rs)))
            except ValueError:
                continue
        if req_uuids:
            req_cids = (
                await db.execute(
                    select(TestCase.id).where(
                        TestCase.tenant_id == tenant_id,
                        TestCase.is_deleted == False,  # noqa: E712
                        TestCase.status != "deprecated",
                        TestCase.requirement_id.in_(req_uuids),
                    )
                )
            ).scalars().all()
            final_ids.extend(req_cids)
    if case_set_id:
        cs = (
            await db.execute(
                select(TMCaseSet).where(
                    TMCaseSet.id == case_set_id,
                    TMCaseSet.tenant_id == tenant_id,
                    TMCaseSet.is_deleted == False,  # noqa: E712
                )
            )
        ).scalar_one_or_none()
        if cs:
            preview = await resolve_case_set_preview(
                db, tenant_id=tenant_id, case_set=cs, target_platform=platform_type
            )
            for s in preview.get("case_ids") or []:
                try:
                    final_ids.append(UUID(s))
                except ValueError:
                    continue
    if not final_ids:
        return 0
    cases = list(
        (
            await db.execute(
                select(TestCase).where(
                    TestCase.id.in_(final_ids),
                    TestCase.tenant_id == tenant_id,
                    TestCase.is_deleted == False,  # noqa: E712
                )
            )
        )
        .scalars()
        .all()
    )
    cmap = {c.id: c for c in cases}
    seen: set[UUID] = set()
    added = 0
    for cid in final_ids:
        if cid in seen or cid not in cmap:
            continue
        seen.add(cid)
        tc = cmap[cid]
        db.add(
            SuiteCase(
                tenant_id=tenant_id,
                suite_id=suite_id,
                case_id=tc.id,
                assignee_id=assignee_id,
                execution_status="not_executed",
                **_build_snapshot_fields(tc),
            )
        )
        added += 1
    return added


@router.get("")
async def list_test_plans(
    project_id: Optional[UUID] = Query(None),
    status: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """获取测试计划列表（含多端轮次聚合统计）"""
    from app.modules.projects.facade import assert_project_access, get_visible_project_ids

    if project_id is not None:
        try:
            _has_plan_perm(current_user, "case:plan:view", "case:suite:view")
        except HTTPException:
            try:
                await assert_project_access(db, current_user, project_id, module="test_management", action="read")
            except PermissionError as exc:
                raise HTTPException(status_code=403, detail=str(exc))
    else:
        _has_plan_perm(current_user, "case:plan:view", "case:suite:view")

    tid = current_user.tenant_id
    visible_pids = await get_visible_project_ids(db, current_user, module="test_management", action="read")
    conds = [TMTestPlan.tenant_id == tid, TMTestPlan.is_deleted == False]  # noqa: E712
    if visible_pids is not None:
        conds.append((TMTestPlan.project_id.is_(None)) | (TMTestPlan.project_id.in_(visible_pids)) if visible_pids else TMTestPlan.project_id.is_(None))
    if project_id:
        if visible_pids is not None and project_id not in visible_pids:
            return {"items": [], "total": 0}
        conds.append(TMTestPlan.project_id == project_id)
    if status:
        conds.append(TMTestPlan.status == status)
    if search:
        kw = f"%{search.strip()}%"
        conds.append((TMTestPlan.name.ilike(kw)) | (TMTestPlan.description.ilike(kw)))

    total = int((await db.scalar(select(func.count(TMTestPlan.id)).where(and_(*conds)))) or 0)
    plans = list(
        (
            await db.execute(
                select(TMTestPlan)
                .where(and_(*conds))
                .order_by(TMTestPlan.created_at.desc())
                .offset(skip)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    plan_ids = [p.id for p in plans]
    rounds: list[ExecutionSuite] = []
    if plan_ids:
        rounds = list(
            (
                await db.execute(
                    select(ExecutionSuite).where(
                        ExecutionSuite.tenant_id == tid,
                        ExecutionSuite.plan_id.in_(plan_ids),
                        ExecutionSuite.is_deleted == False,  # noqa: E712
                    )
                )
            )
            .scalars()
            .all()
        )
    rounds_by_plan: dict[UUID, list[ExecutionSuite]] = {}
    for r in rounds:
        if r.plan_id:
            rounds_by_plan.setdefault(r.plan_id, []).append(r)

    stats_map = await compute_suites_statistics_batch(db, tenant_id=tid, suite_ids=[r.id for r in rounds])
    pids = list({p.project_id for p in plans if p.project_id})
    pmap = await get_projects_map(db, tid, pids) if pids else {}
    owner_ids = list({p.owner_id for p in plans if p.owner_id})
    owner_map: dict[UUID, dict[str, Any]] = {}
    if owner_ids:
        urows = (
            await db.execute(select(User).where(User.id.in_(owner_ids), User.tenant_id == tid))
        ).scalars().all()
        owner_map = {
            u.id: {"id": str(u.id), "username": u.username, "full_name": u.full_name} for u in urows
        }

    items = []
    for p in plans:
        pname = pmap[p.project_id].name if (p.project_id and p.project_id in pmap) else ""
        p_rounds = rounds_by_plan.get(p.id, [])
        p_dedup = (
            await compute_deduped_latest_statistics(db, tenant_id=tid, suite_ids=[r.id for r in p_rounds])
            if len(p_rounds) > 1
            else None
        )
        items.append(
            await _serialize_plan_list_item(p, p_rounds, stats_map, pname, owner_map, dedup_stats=p_dedup)
        )
    return {"total": total, "items": items}


@router.post("", status_code=201)
async def create_test_plan(
    req: TestPlanCreateReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """创建测试计划（默认连建第 1 轮执行，4 步压 1 步）"""
    _has_plan_perm(current_user, "case:plan:edit", "case:suite:edit")
    tid = current_user.tenant_id
    await _ensure_project_in_tenant(db, tid, req.project_id)
    await _ensure_user_in_tenant(db, tid, req.owner_id, "负责人")
    seq = await next_atomic_seq(
        db,
        "seq_tm_test_plans_seq",
        fallback_query=select(func.coalesce(func.max(TMTestPlan.seq), 0)).where(TMTestPlan.tenant_id == tid),
    )
    plan = TMTestPlan(
        tenant_id=tid,
        seq=seq,
        name=req.name.strip(),
        description=req.description,
        project_id=req.project_id,
        version_ids=req.version_ids or [],
        milestone_id=req.milestone_id,
        sprint_id=req.sprint_id,
        requirement_ids=[str(x) for x in (req.requirement_ids or [])],
        estimated_hours=req.estimated_hours,
        owner_id=req.owner_id or current_user.id,
        status=req.status or "planned",
        lightweight=req.lightweight,
        require_self_test=req.require_self_test,
        quality_gate_json=req.quality_gate_json,
        start_at=req.start_at,
        end_at=req.end_at,
        entry_criteria=req.entry_criteria,
        exit_criteria=req.exit_criteria,
        created_by_id=current_user.id,
    )
    db.add(plan)
    await db.flush()

    initial_suite_id: str | None = None
    initial_suite_ids: list[str] = []
    if req.create_initial_round:
        raw_plats = [p.strip().lower() for p in (req.initial_round_platforms or []) if str(p or "").strip()]
        target_platforms = list(dict.fromkeys(raw_plats)) or [(req.initial_round_platform or "web").strip().lower()]
        version_objs: list[Version] = []
        if req.version_ids:
            v_uuids = []
            for vid in req.version_ids:
                try:
                    v_uuids.append(UUID(vid))
                except ValueError:
                    continue
            if v_uuids:
                version_objs = list(
                    (await db.execute(select(Version).where(Version.id.in_(v_uuids), Version.tenant_id == tid)))
                    .scalars()
                    .all()
                )
        # 组织方式：多端且未要求拆分 -> 合并为 1 个 mixed 综合轮次（真实项目 App+Web+服务端一起测的常态）
        if len(target_platforms) > 1 and not req.initial_round_split_by_platform:
            round_specs: list[tuple[str, list[str]]] = [("mixed", target_platforms)]
        else:
            round_specs = [(p, [p]) for p in target_platforms]

        for plat, covered in round_specs:
            sid_num = await _next_suite_id(db)
            r_no = await _next_plan_platform_round_no(db, tid, plan.id, plat)
            custom_name = (req.initial_round_name or "").strip()
            if custom_name and len(round_specs) == 1:
                round_name = custom_name
            elif custom_name:
                p_lbl = _format_platforms_label(plat, covered)
                round_name = f"{custom_name} ({p_lbl})"
            else:
                round_name = _default_round_name(plat, r_no, req.initial_round_kind or "full", covered)
            ctx_val = dict(req.initial_target_context or {})
            if len(covered) > 1:
                ctx_val["platforms"] = covered
            suite = ExecutionSuite(
                tenant_id=tid,
                suite_id=sid_num,
                name=round_name[:200],
                project_id=plan.project_id,
                plan_id=plan.id,
                milestone_id=plan.milestone_id,
                sprint_id=plan.sprint_id,
                requirement_ids=list(plan.requirement_ids or []),
                estimated_hours=plan.estimated_hours,
                round_no=r_no,
                suite_kind=req.initial_round_kind or "full",
                platform_type=plat,
                target_context_json=ctx_val or None,
                status="pending",
                owner_id=plan.owner_id,
                responsible_person_id=plan.owner_id,
                start_at=plan.start_at,
                end_at=plan.end_at,
                created_by_id=current_user.id,
            )
            if version_objs:
                suite.versions = list(version_objs)
            db.add(suite)
            await db.flush()
            await _add_cases_to_round(
                db,
                tenant_id=tid,
                suite_id=suite.id,
                case_ids=req.initial_case_ids,
                case_set_id=req.initial_case_set_id,
                platform_type=plat,
                requirement_ids=list(plan.requirement_ids or []),
                auto_include_req_cases=req.auto_include_req_cases,
            )
            initial_suite_ids.append(str(suite.id))
        initial_suite_id = initial_suite_ids[0] if initial_suite_ids else None
        if initial_suite_ids and plan.status == "planned":
            plan.status = "in_progress"

    await db.commit()
    await db.refresh(plan)
    return {
        "id": str(plan.id),
        "plan_code": plan.plan_code,
        "name": plan.name,
        "status": plan.status,
        "initial_suite_id": initial_suite_id,
        "initial_suite_ids": initial_suite_ids,
    }


@router.get("/{plan_id}")
async def get_test_plan_detail(
    plan_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """获取测试计划详情（三端轮次 + 关联自测 + 关联报告 + 实时门禁体检）"""
    tid = current_user.tenant_id
    plan = (
        await db.execute(
            select(TMTestPlan).where(
                TMTestPlan.id == plan_id,
                TMTestPlan.tenant_id == tid,
                TMTestPlan.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar_one_or_none()
    if plan is None:
        raise HTTPException(status_code=404, detail="测试计划不存在")
    from app.modules.projects.facade import assert_project_access

    try:
        await assert_project_access(db, current_user, plan.project_id, module="test_management", action="read")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    if plan.project_id is None:
        _has_plan_perm(current_user, "case:plan:view", "case:suite:view")

    rounds = list(
        (
            await db.execute(
                select(ExecutionSuite)
                .where(
                    ExecutionSuite.tenant_id == tid,
                    ExecutionSuite.plan_id == plan.id,
                    ExecutionSuite.is_deleted == False,  # noqa: E712
                )
                .order_by(
                    ExecutionSuite.platform_type.asc(),
                    ExecutionSuite.round_no.asc(),
                    ExecutionSuite.created_at.asc(),
                )
            )
        )
        .scalars()
        .all()
    )
    stats_map = await compute_suites_statistics_batch(db, tenant_id=tid, suite_ids=[r.id for r in rounds])
    pmap = await get_projects_map(db, tid, [plan.project_id]) if plan.project_id else {}
    proj_name = pmap[plan.project_id].name if (plan.project_id and plan.project_id in pmap) else ""

    plan_versions: list[dict[str, Any]] = []
    if plan.version_ids:
        v_uuids = []
        for vid in plan.version_ids:
            try:
                v_uuids.append(UUID(str(vid)))
            except ValueError:
                continue
        if v_uuids:
            vrows = (
                await db.execute(select(Version).where(Version.id.in_(v_uuids), Version.tenant_id == tid))
            ).scalars().all()
            plan_versions = [
                {
                    "id": str(v.id),
                    "version_number": v.version_number,
                    "version_name": v.version_name,
                }
                for v in vrows
            ]

    owner_ids = list(
        {
            uid
            for uid in [
                plan.owner_id,
                *[r.owner_id for r in rounds],
                *[r.responsible_person_id for r in rounds],
            ]
            if uid
        }
    )
    owner_map: dict[UUID, dict[str, Any]] = {}
    if owner_ids:
        urows = (
            await db.execute(select(User).where(User.id.in_(owner_ids), User.tenant_id == tid))
        ).scalars().all()
        owner_map = {
            u.id: {"id": str(u.id), "username": u.username, "full_name": u.full_name} for u in urows
        }

    self_tests = list(
        (
            await db.execute(
                select(TMSelfTest)
                .where(
                    TMSelfTest.tenant_id == tid,
                    TMSelfTest.plan_id == plan.id,
                    TMSelfTest.is_deleted == False,  # noqa: E712
                )
                .order_by(TMSelfTest.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    reports = list(
        (
            await db.execute(
                select(TMTestReport)
                .where(
                    TMTestReport.tenant_id == tid,
                    TMTestReport.plan_id == plan.id,
                    TMTestReport.is_deleted == False,  # noqa: E712
                )
                .order_by(TMTestReport.created_at.desc())
            )
        )
        .scalars()
        .all()
    )

    gate_cfg = await get_quality_gate_config(
        db, tenant_id=tid, project_id=plan.project_id, plan_override=plan.quality_gate_json
    )
    dedup_stats = await compute_deduped_latest_statistics(
        db, tenant_id=tid, suite_ids=[r.id for r in rounds]
    )
    base_item = await _serialize_plan_list_item(
        plan, rounds, stats_map, proj_name, owner_map, dedup_stats=dedup_stats
    )
    all_rounds_closed = bool(rounds) and all(normalize_suite_status(r.status) == "closed" for r in rounds)

    scope_summary: dict[str, Any] = {
        "bound_requirements": [],
        "uncovered_requirements": [],
        "covered_count": 0,
        "uncovered_count": 0,
    }
    from app.core.module_registry import module_registry

    if module_registry.is_enabled("work_items") and (
        plan.project_id or plan.version_ids or getattr(plan, "requirement_ids", None)
    ):
        try:
            from app.modules.work_items.facade import get_plan_requirements_coverage

            merged_req_ids = list(
                dict.fromkeys(
                    [
                        *(getattr(plan, "requirement_ids", None) or []),
                        *[
                            rid
                            for r in rounds
                            for rid in (getattr(r, "requirement_ids", None) or [])
                        ],
                        # 注意：自测单声明的需求不计入「已覆盖」，必须有显式计划/轮次范围或已入轮用例才算覆盖，避免仅提自测单就掩盖漏测
                    ]
                )
            )
            round_ids = [r.id for r in rounds]
            covered_counts: dict[str, int] = {}
            if round_ids:
                cov_rows = (
                    await db.execute(
                        select(TestCase.requirement_id, func.count(func.distinct(TestCase.id)))
                        .join(SuiteCase, SuiteCase.case_id == TestCase.id)
                        .where(
                            SuiteCase.tenant_id == tid,
                            SuiteCase.suite_id.in_(round_ids),
                            TestCase.requirement_id.is_not(None),
                        )
                        .group_by(TestCase.requirement_id)
                    )
                ).all()
                covered_counts = {str(rid): int(cnt or 0) for rid, cnt in cov_rows if rid}

            scope_summary = await get_plan_requirements_coverage(
                db,
                tenant_id=tid,
                project_id=plan.project_id,
                version_ids=[str(v) for v in (plan.version_ids or [])],
                sprint_id=getattr(plan, "sprint_id", None),
                explicit_req_ids=merged_req_ids,
                case_covered_req_ids=list(covered_counts.keys()),
                covered_case_counts=covered_counts,
            )
        except Exception:
            pass

    return {
        **base_item,
        "versions": plan_versions,
        "all_rounds_closed": all_rounds_closed,
        "effective_quality_gate": gate_cfg,
        "scope_summary": scope_summary,
        "rounds": [
            {
                "id": str(r.id),
                "suite_id": r.suite_id,
                "name": r.name,
                "round_no": r.round_no,
                "suite_kind": r.suite_kind,
                "platform_type": r.platform_type or "web",
                "status": normalize_suite_status(r.status),
                "milestone_id": str(r.milestone_id) if getattr(r, "milestone_id", None) else None,
                "sprint_id": str(r.sprint_id) if getattr(r, "sprint_id", None) else None,
                "requirement_ids": list(getattr(r, "requirement_ids", None) or []),
                "estimated_hours": float(r.estimated_hours) if getattr(r, "estimated_hours", None) is not None else None,
                "parent_suite_id": str(r.parent_suite_id) if r.parent_suite_id else None,
                "target_context_json": r.target_context_json,
                "ai_session_id": str(r.ai_session_id) if r.ai_session_id else None,
                "owner": owner_map.get(r.owner_id) if r.owner_id else None,
                "responsible_person_id": str(r.responsible_person_id) if r.responsible_person_id else (str(r.owner_id) if r.owner_id else None),
                "responsible_person": owner_map.get(r.responsible_person_id) if r.responsible_person_id else (owner_map.get(r.owner_id) if r.owner_id else None),
                "start_at": r.start_at.isoformat() if r.start_at else None,
                "end_at": r.end_at.isoformat() if r.end_at else None,
                "actual_start_at": r.actual_start_at.isoformat() if r.actual_start_at else None,
                "actual_end_at": (r.actual_end_at or r.closed_at).isoformat() if (r.actual_end_at or r.closed_at) else None,
                "statistics": stats_map.get(r.id, {}),
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "closed_at": r.closed_at.isoformat() if r.closed_at else None,
            }
            for r in rounds
        ],
        "self_tests": [
            {
                "id": str(st.id),
                "self_test_code": st.self_test_code,
                "name": st.name,
                "platform_type": st.platform_type,
                "status": st.status,
                "build_ref": st.build_ref,
                "reject_count": st.reject_count,
                "submitted_at": st.submitted_at.isoformat() if st.submitted_at else None,
            }
            for st in self_tests
        ],
        "reports": [
            {
                "id": str(rp.id),
                "report_code": rp.report_code,
                "title": rp.title,
                "status": rp.status,
                "release_decision": rp.release_decision,
                "published_at": rp.published_at.isoformat() if rp.published_at else None,
            }
            for rp in reports
        ],
    }


@router.put("/{plan_id}")
async def update_test_plan(
    plan_id: UUID,
    req: TestPlanUpdateReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    _has_plan_perm(current_user, "case:plan:edit", "case:suite:edit")
    plan = (
        await db.execute(
            select(TMTestPlan).where(
                TMTestPlan.id == plan_id,
                TMTestPlan.tenant_id == current_user.tenant_id,
                TMTestPlan.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar_one_or_none()
    if plan is None:
        raise HTTPException(status_code=404, detail="测试计划不存在")
    from app.modules.projects.facade import assert_project_access

    try:
        await assert_project_access(db, current_user, plan.project_id, module="test_management", action="read")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    await _ensure_project_in_tenant(db, current_user.tenant_id, req.project_id)
    await _ensure_user_in_tenant(db, current_user.tenant_id, req.owner_id, "负责人")
    upd = req.model_dump(exclude_unset=True)
    now = datetime.now(timezone.utc)
    if "status" in upd:
        st_new = upd["status"]
        if st_new == "in_progress" and plan.actual_start_at is None and "actual_start_at" not in upd:
            plan.actual_start_at = now
        if st_new in ("completed", "archived") and plan.actual_end_at is None and "actual_end_at" not in upd:
            plan.actual_end_at = now
    for k, v in upd.items():
        setattr(plan, k, v)

    # 计划关联版本变更时，同步回写下属未结轮轮次的 suite.versions，防止版本门禁与轮次列表脱节
    if "version_ids" in upd:
        from sqlalchemy.orm import selectinload

        v_uuids: list[UUID] = []
        for vid in (plan.version_ids or []):
            try:
                v_uuids.append(UUID(str(vid)))
            except ValueError:
                continue
        ver_objs: list[Version] = []
        if v_uuids:
            ver_objs = list(
                (
                    await db.execute(
                        select(Version).where(Version.id.in_(v_uuids), Version.tenant_id == current_user.tenant_id)
                    )
                )
                .scalars()
                .all()
            )
        plan_suites = list(
            (
                await db.execute(
                    select(ExecutionSuite)
                    .options(selectinload(ExecutionSuite.versions))
                    .where(
                        ExecutionSuite.tenant_id == current_user.tenant_id,
                        ExecutionSuite.plan_id == plan.id,
                        ExecutionSuite.is_deleted == False,  # noqa: E712
                    )
                )
            )
            .scalars()
            .all()
        )
        for ps in plan_suites:
            if normalize_suite_status(ps.status) != "closed":
                ps.versions = list(ver_objs)

    await db.commit()
    await db.refresh(plan)
    return {"id": str(plan.id), "plan_code": plan.plan_code, "name": plan.name, "status": plan.status}


@router.delete("/{plan_id}", status_code=204)
async def delete_test_plan(
    plan_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    _has_plan_perm(current_user, "case:plan:delete", "case:suite:delete")
    plan = (
        await db.execute(
            select(TMTestPlan).where(
                TMTestPlan.id == plan_id,
                TMTestPlan.tenant_id == current_user.tenant_id,
                TMTestPlan.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar_one_or_none()
    if plan is None:
        raise HTTPException(status_code=404, detail="测试计划不存在")
    from app.modules.projects.facade import assert_project_access

    try:
        await assert_project_access(db, current_user, plan.project_id, module="test_management", action="read")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    plan.is_deleted = True
    plan.deleted_at = datetime.now(timezone.utc)
    await db.commit()


@router.post("/{plan_id}/rounds", status_code=201)
async def create_plan_round(
    plan_id: UUID,
    req: PlanRoundCreateReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """在指定测试计划下新增一轮测试（支持 Web/Android/iOS/API 多端并行 + 1 秒导入回归集）"""
    _has_plan_perm(current_user, "case:plan:edit", "case:suite:edit")
    tid = current_user.tenant_id
    plan = (
        await db.execute(
            select(TMTestPlan).where(
                TMTestPlan.id == plan_id,
                TMTestPlan.tenant_id == tid,
                TMTestPlan.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar_one_or_none()
    if plan is None:
        raise HTTPException(status_code=404, detail="测试计划不存在")
    from app.modules.projects.facade import assert_project_access

    try:
        await assert_project_access(db, current_user, plan.project_id, module="test_management", action="read")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    await _ensure_user_in_tenant(db, tid, req.owner_id, "轮次负责人")
    await _ensure_user_in_tenant(db, tid, req.responsible_person_id, "测试责任人")
    await _ensure_user_in_tenant(db, tid, req.assignee_id, "默认执行人")

    raw_plats = list(dict.fromkeys([p.strip().lower() for p in (req.platforms or []) if str(p or "").strip()]))
    if len(raw_plats) > 1:
        plat = "mixed"
        covered = raw_plats
    elif len(raw_plats) == 1:
        plat = raw_plats[0]
        covered = raw_plats
    else:
        plat = (req.platform_type or "web").strip().lower()
        covered = [plat]

    ctx_val = dict(req.target_context_json or {})
    if len(covered) > 1:
        ctx_val["platforms"] = covered

    next_r = await _next_plan_platform_round_no(db, tid, plan.id, plat)
    sid_num = await _next_suite_id(db)
    round_name = (req.name or "").strip() or _default_round_name(plat, next_r, req.suite_kind or "full", covered)
    round_reqs = [str(x) for x in (req.requirement_ids or plan.requirement_ids or [])]
    suite = ExecutionSuite(
        tenant_id=tid,
        suite_id=sid_num,
        name=round_name[:200],
        description=req.description,
        project_id=plan.project_id,
        plan_id=plan.id,
        milestone_id=req.milestone_id or plan.milestone_id,
        sprint_id=req.sprint_id or plan.sprint_id,
        requirement_ids=round_reqs,
        estimated_hours=req.estimated_hours if req.estimated_hours is not None else plan.estimated_hours,
        round_no=next_r,
        suite_kind=req.suite_kind or "full",
        platform_type=plat,
        status=normalize_suite_status(req.status),
        owner_id=req.owner_id or plan.owner_id or current_user.id,
        responsible_person_id=req.responsible_person_id or req.owner_id or plan.owner_id or current_user.id,
        target_context_json=ctx_val or None,
        start_at=req.start_at or plan.start_at,
        end_at=req.end_at or plan.end_at,
        actual_start_at=req.actual_start_at,
        actual_end_at=req.actual_end_at,
        created_by_id=current_user.id,
    )
    if plan.version_ids:
        v_uuids = []
        for vid in plan.version_ids:
            try:
                v_uuids.append(UUID(vid))
            except ValueError:
                continue
        if v_uuids:
            suite.versions = list(
                (await db.execute(select(Version).where(Version.id.in_(v_uuids), Version.tenant_id == tid)))
                .scalars()
                .all()
            )
    db.add(suite)
    await db.flush()
    added = await _add_cases_to_round(
        db,
        tenant_id=tid,
        suite_id=suite.id,
        case_ids=req.case_ids,
        case_set_id=req.case_set_id,
        platform_type=suite.platform_type,
        assignee_id=req.assignee_id,
        requirement_ids=round_reqs,
        auto_include_req_cases=req.auto_include_req_cases,
    )
    if plan.status == "planned":
        plan.status = "in_progress"
        if plan.actual_start_at is None:
            plan.actual_start_at = datetime.now(timezone.utc)
    await db.commit()
    return {
        "id": str(suite.id),
        "suite_id": suite.suite_id,
        "name": suite.name,
        "round_no": suite.round_no,
        "platform_type": suite.platform_type,
        "case_count": added,
    }


@router.post("/{plan_id}/attach-suite")
async def attach_standalone_suite_to_plan(
    plan_id: UUID,
    req: AttachSuiteReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """将已有独立执行套件归入测试计划"""
    _has_plan_perm(current_user, "case:plan:edit", "case:suite:edit")
    tid = current_user.tenant_id
    plan = (
        await db.execute(
            select(TMTestPlan).where(
                TMTestPlan.id == plan_id,
                TMTestPlan.tenant_id == tid,
                TMTestPlan.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar_one_or_none()
    if plan is None:
        raise HTTPException(status_code=404, detail="测试计划不存在")
    from app.modules.projects.facade import assert_project_access

    try:
        await assert_project_access(db, current_user, plan.project_id, module="test_management", action="read")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    from sqlalchemy.orm import selectinload

    suite = (
        await db.execute(
            select(ExecutionSuite)
            .options(selectinload(ExecutionSuite.versions))
            .where(
                ExecutionSuite.id == req.suite_id,
                ExecutionSuite.tenant_id == tid,
                ExecutionSuite.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar_one_or_none()
    if suite is None:
        raise HTTPException(status_code=404, detail="执行套件不存在")
    if suite.plan_id is not None and suite.plan_id != plan.id:
        raise HTTPException(status_code=409, detail="该执行套件已归属其他测试计划，不可重复归入")
    if normalize_suite_status(suite.status) == "closed":
        raise HTTPException(status_code=400, detail="已结轮锁定的套件不可归入测试计划")

    suite.plan_id = plan.id
    if suite.project_id is None and plan.project_id is not None:
        suite.project_id = plan.project_id
    if plan.version_ids:
        v_uuids: list[UUID] = []
        for vid in plan.version_ids:
            try:
                v_uuids.append(UUID(str(vid)))
            except ValueError:
                continue
        if v_uuids:
            p_vers = list(
                (await db.execute(select(Version).where(Version.id.in_(v_uuids), Version.tenant_id == tid)))
                .scalars()
                .all()
            )
            existing_vids = {v.id for v in (suite.versions or [])}
            for pv in p_vers:
                if pv.id not in existing_vids:
                    suite.versions.append(pv)
    suite.round_no = await _next_plan_platform_round_no(db, tid, plan.id, suite.platform_type or "web")
    if suite.suite_kind == "standalone":
        suite.suite_kind = "full"
    await db.commit()
    return {"plan_id": str(plan.id), "suite_id": str(suite.id), "round_no": suite.round_no}


class PlanIncludeRequirementReq(BaseModel):
    requirement_id: UUID
    sync_cases_to_open_rounds: bool = True


@router.post("/{plan_id}/include-requirement")
async def include_requirement_in_plan(
    plan_id: UUID,
    req: PlanIncludeRequirementReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """防漏测一键补救：将未覆盖需求纳入本测试计划范围，并自动把该需求下已编写的有效用例追加入当前未结轮轮次"""
    tid = current_user.tenant_id
    plan = (
        await db.execute(
            select(TMTestPlan).where(
                TMTestPlan.id == plan_id,
                TMTestPlan.tenant_id == tid,
                TMTestPlan.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar_one_or_none()
    if plan is None:
        raise HTTPException(status_code=404, detail="测试计划不存在")

    if plan.project_id is not None:
        try:
            _has_plan_perm(current_user, "case:plan:edit", "case:suite:edit")
        except HTTPException:
            from app.modules.projects.facade import assert_project_access

            try:
                await assert_project_access(db, current_user, plan.project_id, module="test_management", action="write")
            except PermissionError as exc:
                raise HTTPException(status_code=403, detail=str(exc))
    else:
        _has_plan_perm(current_user, "case:plan:edit", "case:suite:edit")

    req_str = str(req.requirement_id)
    cur_reqs = [str(x) for x in (plan.requirement_ids or []) if x]
    if req_str not in cur_reqs:
        plan.requirement_ids = [*cur_reqs, req_str]

    added_cases = 0
    synced_rounds = 0
    if req.sync_cases_to_open_rounds:
        tcs = list(
            (
                await db.execute(
                    select(TestCase).where(
                        TestCase.tenant_id == tid,
                        TestCase.is_deleted == False,  # noqa: E712
                        TestCase.status != "deprecated",
                        TestCase.requirement_id == req.requirement_id,
                    )
                )
            )
            .scalars()
            .all()
        )
        open_rounds = list(
            (
                await db.execute(
                    select(ExecutionSuite)
                    .where(
                        ExecutionSuite.tenant_id == tid,
                        ExecutionSuite.plan_id == plan.id,
                        ExecutionSuite.is_deleted == False,  # noqa: E712
                    )
                    .order_by(ExecutionSuite.round_no.desc(), ExecutionSuite.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        active_rounds = [r for r in open_rounds if normalize_suite_status(r.status) != "closed"]
        if active_rounds:
            target_round = active_rounds[0]
            r_reqs = [str(x) for x in (target_round.requirement_ids or []) if x]
            if req_str not in r_reqs:
                target_round.requirement_ids = [*r_reqs, req_str]
            if tcs:
                existing_cids = set(
                    (
                        await db.execute(
                            select(SuiteCase.case_id).where(
                                SuiteCase.tenant_id == tid,
                                SuiteCase.suite_id == target_round.id,
                                SuiteCase.case_id.is_not(None),
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                for tc in tcs:
                    if tc.id in existing_cids:
                        continue
                    db.add(
                        SuiteCase(
                            tenant_id=tid,
                            suite_id=target_round.id,
                            case_id=tc.id,
                            assignee_id=target_round.responsible_person_id or target_round.owner_id,
                            execution_status="not_executed",
                            source="manual",
                            review_status="none",
                            **_build_snapshot_fields(tc),
                        )
                    )
                    added_cases += 1
                synced_rounds = 1

    await db.commit()
    return {
        "plan_id": str(plan.id),
        "requirement_id": req_str,
        "added_cases": added_cases,
        "synced_rounds": synced_rounds,
    }
