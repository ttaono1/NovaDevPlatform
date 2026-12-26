"""
测试概览 —— 角色自适应 QA/DEV/PM 行动指挥台 API（v2.6）

按 3 层拆分独立轻量接口防慢查询：
- GET /tm/overview/action-queue    Layer 1：我的行动队列（待复测 + 待执行 + AI unrunnable 人工接管 + 开发自测 + 待评审 + DEV 缺陷）
- GET /tm/overview/delivery-radar  Layer 2：活跃版本质量交付雷达（进行中计划/独立套件 + 多端态势 + 高危缺陷 + 自动化摘要）
- GET /tm/overview/insights        Layer 3：质量覆盖与测试资产健康（0 用例裸奔需求 + 自动化转化率 + 用例健康 + 近期发布报告）
"""

from __future__ import annotations

from typing import Any, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import check_permission, get_current_active_user, get_user_role
from app.core.database import get_async_session
from app.core.module_registry import module_registry
from app.models.execution_suite import ExecutionSuite
from app.models.requirement_document import RequirementDocument
from app.models.suite_case import SuiteCase
from app.models.test_case import TestCase
from app.models.user import User
from app.models.version import Version
from app.modules.projects.facade import get_projects_map
from app.modules.test_management.facade import (
    compute_suites_statistics_batch,
    normalize_suite_status,
)
from app.modules.test_management.models import TMSelfTest, TMTestPlan, TMTestReport

router = APIRouter(tags=["Test Management Overview"])


def _infer_persona(user: User) -> str:
    """自动识别用户首屏主视角：qa / dev / pm"""
    if user.is_superuser:
        return "qa"
    try:
        codes = {str(getattr(g, "group_code", "") or "").upper() for g in (user.groups or [])}
        names = {str(getattr(g, "name", "") or "").upper() for g in (user.groups or [])}
        if "QA" in codes or any("测试" in n for n in names):
            return "qa"
        if "DEV" in codes or any("开发" in n or "研发" in n for n in names):
            return "dev"
        if "PM" in codes or "BA" in codes or any("产品" in n or "项目" in n for n in names):
            return "pm"
    except Exception:
        pass
    r = get_user_role(user)
    if r == "dev":
        return "dev"
    return "qa"


@router.get("/action-queue")
async def get_overview_action_queue(
    project_id: Optional[UUID] = Query(None),
    version_id: Optional[UUID] = Query(None),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """Layer 1：我的行动队列（含 v2.6 AI 不可执行 unrunnable 强制转人工接管计数）"""
    tid = current_user.tenant_id
    persona = _infer_persona(current_user)

    # 活跃未结轮套件范围
    suite_conds = [
        ExecutionSuite.tenant_id == tid,
        ExecutionSuite.is_deleted == False,  # noqa: E712
        ~ExecutionSuite.status.in_(("closed", "completed")),
    ]
    if project_id:
        suite_conds.append(ExecutionSuite.project_id == project_id)
    if version_id:
        suite_conds.append(ExecutionSuite.versions.any(Version.id == version_id))

    active_suites = list((await db.execute(select(ExecutionSuite).where(and_(*suite_conds)))).scalars().all())
    active_suite_map = {s.id: s for s in active_suites}
    active_suite_ids = list(active_suite_map.keys())

    # 1. 待复测（缺陷已修 needs_retest=True） + AI 不可执行需人工接管（ai_exec_status='unrunnable'）
    retest_count = 0
    retest_items: list[dict[str, Any]] = []
    unrunnable_count = 0
    pending_exec_count = 0
    pending_exec_items: list[dict[str, Any]] = []

    if active_suite_ids:
        retest_q = select(SuiteCase).where(
            SuiteCase.tenant_id == tid,
            SuiteCase.suite_id.in_(active_suite_ids),
            or_(
                SuiteCase.needs_retest == True,  # noqa: E712
                and_(SuiteCase.ai_exec_status == "unrunnable", SuiteCase.execution_status == "not_executed"),
            ),
        )
        retest_rows = list((await db.execute(retest_q.order_by(SuiteCase.updated_at.desc()).limit(50))).scalars().all())
        for sc in retest_rows:
            is_unrunnable = sc.ai_exec_status == "unrunnable" and sc.execution_status == "not_executed"
            if is_unrunnable:
                unrunnable_count += 1
            if sc.needs_retest:
                retest_count += 1
            if len(retest_items) < 5:
                su = active_suite_map.get(sc.suite_id)
                retest_items.append(
                    {
                        "suite_case_id": str(sc.id),
                        "suite_id": str(sc.suite_id),
                        "suite_name": su.name if su else "-",
                        "case_number": sc.snap_case_number or "",
                        "title": sc.snap_title or "未命名用例",
                        "kind": "unrunnable" if is_unrunnable else "defect_fixed",
                        "reason": sc.ai_skip_reason if is_unrunnable else "关联缺陷已修复，待回归验证",
                    }
                )

        # 2. 待我执行的用例
        my_exec_cond = and_(
            SuiteCase.tenant_id == tid,
            SuiteCase.suite_id.in_(active_suite_ids),
            SuiteCase.execution_status == "not_executed",
            or_(SuiteCase.assignee_id == current_user.id, SuiteCase.assignee_id.is_(None)),
        )
        pending_exec_count = int((await db.scalar(select(func.count(SuiteCase.id)).where(my_exec_cond))) or 0)
        my_exec_rows = list(
            (await db.execute(select(SuiteCase).where(my_exec_cond).order_by(SuiteCase.created_at.asc()).limit(5)))
            .scalars()
            .all()
        )
        for sc in my_exec_rows:
            su = active_suite_map.get(sc.suite_id)
            pending_exec_items.append(
                {
                    "suite_case_id": str(sc.id),
                    "suite_id": str(sc.suite_id),
                    "suite_name": su.name if su else "-",
                    "platform_type": getattr(su, "platform_type", "web") if su else "web",
                    "case_number": sc.snap_case_number or "",
                    "title": sc.snap_title or "未命名用例",
                    "priority": sc.snap_priority or "P2",
                }
            )

    # 3. 开发自测待办（DEV 看待自测/被打回；QA 看已提测待验收）
    st_conds = [TMSelfTest.tenant_id == tid, TMSelfTest.is_deleted == False]  # noqa: E712
    if project_id:
        st_conds.append(TMSelfTest.project_id == project_id)
    if version_id:
        st_conds.append(TMSelfTest.version_id == version_id)
    st_rows = list(
        (
            await db.execute(
                select(TMSelfTest)
                .where(
                    and_(*st_conds),
                    TMSelfTest.status.in_(("pending", "in_progress", "rejected", "submitted")),
                )
                .order_by(TMSelfTest.updated_at.desc())
                .limit(20)
            )
        )
        .scalars()
        .all()
    )
    uid_str = str(current_user.id)
    self_test_items: list[dict[str, Any]] = []
    for st in st_rows:
        is_mine = uid_str in [str(x) for x in (st.assignee_ids or [])]
        if persona == "dev" and not is_mine:
            continue
        if persona == "qa" and st.status != "submitted" and not is_mine:
            continue
        self_test_items.append(
            {
                "id": str(st.id),
                "code": st.self_test_code,
                "name": st.name,
                "status": st.status,
                "platform_type": st.platform_type,
                "reject_count": st.reject_count,
            }
        )

    # 4. 待评审用例
    rev_conds = [
        TestCase.tenant_id == tid,
        TestCase.is_deleted == False,  # noqa: E712
        TestCase.status != "deprecated",
        TestCase.review_status == "pending",
    ]
    if project_id:
        rev_conds.append(TestCase.project_id == project_id)
    pending_review_count = int((await db.scalar(select(func.count(TestCase.id)).where(and_(*rev_conds)))) or 0)
    rev_preview_rows = list(
        (
            await db.execute(
                select(TestCase)
                .where(and_(*rev_conds))
                .order_by(TestCase.updated_at.desc())
                .limit(5)
            )
        )
        .scalars()
        .all()
    )
    pending_review_items = [
        {
            "id": str(c.id),
            "case_number": c.case_number,
            "title": c.title,
            "module": c.module or "未分类",
            "priority": str(c.priority.value if hasattr(c.priority, "value") else c.priority),
        }
        for c in rev_preview_rows
    ]

    # 5. DEV 视角附加：指派给我的未关闭缺陷（经 work_items.facade）
    my_defects: list[dict[str, Any]] = []
    if module_registry.is_enabled("work_items"):
        from app.modules.work_items.facade import list_open_defects_for_user

        my_defects = await list_open_defects_for_user(
            db, tenant_id=tid, user_id=current_user.id, project_id=project_id, limit=6
        )

    return {
        "persona": persona,
        "retest_and_manual": {
            "total": retest_count + unrunnable_count,
            "defect_fixed_count": retest_count,
            "ai_unrunnable_count": unrunnable_count,
            "items": retest_items,
        },
        "pending_execution": {
            "total": pending_exec_count,
            "items": pending_exec_items,
        },
        "self_tests": {
            "total": len(self_test_items),
            "items": self_test_items[:5],
        },
        "pending_review": {
            "total": pending_review_count,
            "items": pending_review_items,
        },
        "my_defects": {
            "total": len(my_defects),
            "items": my_defects,
        },
    }


@router.get("/delivery-radar")
async def get_overview_delivery_radar(
    project_id: Optional[UUID] = Query(None),
    version_id: Optional[UUID] = Query(None),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """Layer 2：活跃版本质量交付雷达（测试计划 + 独立活跃套件 + 高危缺陷 + 自动化健康）"""
    tid = current_user.tenant_id

    # 查询活跃计划
    plan_conds = [
        TMTestPlan.tenant_id == tid,
        TMTestPlan.is_deleted == False,  # noqa: E712
        TMTestPlan.status.in_(("planned", "in_progress")),
    ]
    if project_id:
        plan_conds.append(TMTestPlan.project_id == project_id)
    plans = list(
        (await db.execute(select(TMTestPlan).where(and_(*plan_conds)).order_by(TMTestPlan.updated_at.desc()).limit(10)))
        .scalars()
        .all()
    )

    # 查询关联轮次及独立活跃套件
    suite_conds = [
        ExecutionSuite.tenant_id == tid,
        ExecutionSuite.is_deleted == False,  # noqa: E712
        ~ExecutionSuite.status.in_(("closed", "completed")),
    ]
    if project_id:
        suite_conds.append(ExecutionSuite.project_id == project_id)
    if version_id:
        suite_conds.append(ExecutionSuite.versions.any(Version.id == version_id))

    suites = list(
        (
            await db.execute(
                select(ExecutionSuite).where(and_(*suite_conds)).order_by(ExecutionSuite.updated_at.desc()).limit(30)
            )
        )
        .scalars()
        .all()
    )
    stats_map = await compute_suites_statistics_batch(db, tenant_id=tid, suite_ids=[s.id for s in suites])

    proj_ids = list({p.project_id for p in plans if p.project_id} | {s.project_id for s in suites if s.project_id})
    pmap = await get_projects_map(db, tid, proj_ids) if proj_ids else {}

    defect_map: dict[UUID, dict[str, int]] = {}
    if proj_ids and module_registry.is_enabled("work_items"):
        from app.modules.work_items.facade import get_open_high_severity_counts_by_project

        defect_map = await get_open_high_severity_counts_by_project(db, tenant_id=tid, project_ids=proj_ids)

    auto_summary: dict[str, Any] = {}
    if module_registry.is_enabled("api_testing"):
        try:
            from app.modules.api_testing.facade import get_api_execution_summary

            auto_summary["api_testing"] = await get_api_execution_summary(db, tenant_id=tid, days=7)
        except Exception:
            pass
    if module_registry.is_enabled("ui_testing"):
        try:
            from app.modules.ui_testing.facade import get_ui_execution_summary

            auto_summary["ui_testing"] = await get_ui_execution_summary(db, tenant_id=tid, days=7)
        except Exception:
            pass

    suites_by_plan: dict[UUID, list[ExecutionSuite]] = {}
    standalone_suites: list[ExecutionSuite] = []
    for s in suites:
        if s.plan_id:
            suites_by_plan.setdefault(s.plan_id, []).append(s)
        else:
            standalone_suites.append(s)

    cards: list[dict[str, Any]] = []
    for pl in plans:
        p_suites = suites_by_plan.get(pl.id, [])
        total = sum(stats_map.get(s.id, {}).get("total", 0) for s in p_suites)
        passed = sum(stats_map.get(s.id, {}).get("passed", 0) for s in p_suites)
        failed = sum(stats_map.get(s.id, {}).get("failed", 0) for s in p_suites)
        blocked = sum(stats_map.get(s.id, {}).get("blocked", 0) for s in p_suites)
        not_exec = sum(stats_map.get(s.id, {}).get("not_executed", 0) for s in p_suites)
        na = sum(stats_map.get(s.id, {}).get("na", 0) for s in p_suites)
        dep = sum(stats_map.get(s.id, {}).get("deprecated", 0) for s in p_suites)
        eff = max(total - na - dep, 0)
        d_info = defect_map.get(pl.project_id, {"p0": 0, "p1": 0, "open": 0}) if pl.project_id else {"p0": 0, "p1": 0, "open": 0}
        pass_rate = round((passed / eff) * 100, 1) if eff > 0 else 0.0
        exec_rate = round(((total - not_exec) / total) * 100, 1) if total > 0 else 0.0
        health = "red" if (d_info["p0"] > 0 or blocked > 0) else ("yellow" if (d_info["p1"] > 0 or failed > 0) else "green")
        cards.append(
            {
                "kind": "plan",
                "id": str(pl.id),
                "code": pl.plan_code,
                "name": pl.name,
                "project_name": pmap[pl.project_id].name if pl.project_id and pl.project_id in pmap else "跨项目/公共",
                "status": pl.status,
                "health": health,
                "end_at": pl.end_at.isoformat() if pl.end_at else None,
                "round_count": len(p_suites),
                "platforms": [
                    {
                        "suite_id": str(s.id),
                        "name": s.name,
                        "platform_type": s.platform_type,
                        "status": normalize_suite_status(s.status),
                        "pass_rate": stats_map.get(s.id, {}).get("pass_rate", 0.0),
                        "execution_rate": stats_map.get(s.id, {}).get("execution_rate", 0.0),
                    }
                    for s in p_suites[:6]
                ],
                "total": total,
                "passed": passed,
                "failed": failed,
                "blocked": blocked,
                "execution_rate": exec_rate,
                "pass_rate": pass_rate,
                "defects": d_info,
            }
        )

    for s in standalone_suites[:8]:
        st = stats_map.get(s.id, {"total": 0, "passed": 0, "failed": 0, "blocked": 0, "execution_rate": 0.0, "pass_rate": 0.0})
        d_info = defect_map.get(s.project_id, {"p0": 0, "p1": 0, "open": 0}) if s.project_id else {"p0": 0, "p1": 0, "open": 0}
        health = "red" if (st["blocked"] > 0 or d_info["p0"] > 0) else ("yellow" if st["failed"] > 0 else "green")
        cards.append(
            {
                "kind": "suite",
                "id": str(s.id),
                "code": f"套件 #{s.suite_id}" if s.suite_id else "独立套件",
                "name": s.name,
                "project_name": pmap[s.project_id].name if s.project_id and s.project_id in pmap else "公共套件",
                "status": normalize_suite_status(s.status),
                "platform_type": s.platform_type,
                "health": health,
                "end_at": s.end_at.isoformat() if s.end_at else None,
                "total": st["total"],
                "passed": st["passed"],
                "failed": st["failed"],
                "blocked": st["blocked"],
                "execution_rate": st["execution_rate"],
                "pass_rate": st["pass_rate"],
                "defects": d_info,
            }
        )

    return {"cards": cards, "automation_summary": auto_summary}


@router.get("/insights")
async def get_overview_insights(
    project_id: Optional[UUID] = Query(None),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """Layer 3：质量覆盖与测试资产健康（懒加载）"""
    tid = current_user.tenant_id

    # 1. 0 用例裸奔需求文档
    doc_conds = [
        RequirementDocument.tenant_id == tid,
        RequirementDocument.is_deleted == False,  # noqa: E712
        RequirementDocument.is_folder == False,  # noqa: E712
    ]
    if project_id:
        doc_conds.append(RequirementDocument.project_id == project_id)
    docs = list(
        (
            await db.execute(
                select(RequirementDocument)
                .where(and_(*doc_conds))
                .order_by(RequirementDocument.updated_at.desc())
                .limit(30)
            )
        )
        .scalars()
        .all()
    )
    doc_ids = [d.id for d in docs]
    doc_case_counts: dict[UUID, int] = {}
    if doc_ids:
        rows = (
            await db.execute(
                select(TestCase.document_id, func.count(TestCase.id))
                .where(
                    TestCase.tenant_id == tid,
                    TestCase.is_deleted == False,  # noqa: E712
                    TestCase.document_id.in_(doc_ids),
                )
                .group_by(TestCase.document_id)
            )
        ).all()
        doc_case_counts = {did: int(cnt or 0) for did, cnt in rows if did}

    uncovered_docs = [
        {
            "id": str(d.id),
            "code": d.code,
            "name": d.name,
            "project_id": str(d.project_id) if d.project_id else None,
        }
        for d in docs
        if doc_case_counts.get(d.id, 0) == 0
    ]

    # 2. 用例库资产健康
    tc_conds = [TestCase.tenant_id == tid, TestCase.is_deleted == False]  # noqa: E712
    if project_id:
        tc_conds.append(TestCase.project_id == project_id)
    total_cases = int((await db.scalar(select(func.count(TestCase.id)).where(and_(*tc_conds)))) or 0)
    pending_review = int(
        (await db.scalar(select(func.count(TestCase.id)).where(and_(*tc_conds, TestCase.review_status == "pending"))))
        or 0
    )
    deprecated_cases = int(
        (await db.scalar(select(func.count(TestCase.id)).where(and_(*tc_conds, TestCase.status == "deprecated"))))
        or 0
    )
    from_defect_cases = int(
        (await db.scalar(select(func.count(TestCase.id)).where(and_(*tc_conds, TestCase.source_defect_id.is_not(None)))))
        or 0
    )
    p01_total = int(
        (
            await db.scalar(
                select(func.count(TestCase.id)).where(
                    and_(*tc_conds, TestCase.status != "deprecated", TestCase.priority.in_(("P0", "P1")))
                )
            )
        )
        or 0
    )

    # 3. 自动化转化率（经由 work_items.facade 统计 relation_type='automated_by'）
    automated_count = 0
    if module_registry.is_enabled("work_items"):
        try:
            from app.modules.work_items.facade import count_linked_sources

            scoped_case_ids = None
            if project_id:
                scoped_case_ids = list(
                    (
                        await db.execute(
                            select(TestCase.id).where(and_(*tc_conds, TestCase.status != "deprecated"))
                        )
                    )
                    .scalars()
                    .all()
                )
            automated_count = await count_linked_sources(
                db,
                tenant_id=tid,
                source_type="test_case",
                relation_type="automated_by",
                source_ids=scoped_case_ids,
            )
        except Exception:
            pass

    # 4. 近期已发布质量报告
    rpt_conds = [
        TMTestReport.tenant_id == tid,
        TMTestReport.is_deleted == False,  # noqa: E712
        TMTestReport.status == "published",
    ]
    if project_id:
        rpt_conds.append(TMTestReport.project_id == project_id)
    recent_reports = list(
        (
            await db.execute(
                select(TMTestReport).where(and_(*rpt_conds)).order_by(TMTestReport.published_at.desc()).limit(5)
            )
        )
        .scalars()
        .all()
    )

    return {
        "uncovered_requirements": {
            "total": len(uncovered_docs),
            "items": uncovered_docs[:8],
        },
        "case_health": {
            "total": total_cases,
            "pending_review": pending_review,
            "deprecated": deprecated_cases,
            "from_defect": from_defect_cases,
            "p0_p1_total": p01_total,
            "automated_linked": automated_count,
            "automation_rate": round((automated_count / max(p01_total, 1)) * 100, 1) if p01_total > 0 else 0.0,
        },
        "recent_reports": [
            {
                "id": str(r.id),
                "code": r.report_code,
                "title": r.title,
                "release_decision": r.release_decision,
                "published_at": r.published_at.isoformat() if r.published_at else None,
            }
            for r in recent_reports
        ],
    }
