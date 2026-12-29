"""
NovaDev 原生发布质量报告中心 API（/api/v1/tm/reports + /api/v1/public/share/reports）

核心能力（v2.6 M3）：
- 单一质量门禁真源（config_center `tm.quality_gate.default` + 计划覆盖）；
- 四维融合快照冻结（多端轮次进度与收敛曲线 + 缺陷全链路 Facade 统计 + 开发自测一次通过率 + 自动化测试 Facade 汇总 + 两轮次 Diff）；
- AI 质量官 4 段式结构化分析（发布结论、遗留缺陷风险定级、脆弱模块洞察、下版本自动化与回归建议）；
- 不可变发布与受控外链分享（仅 published 可开外链，默认 7/30 天过期、可选访问口令 pbkdf2 哈希 + IP+Token 5 次失败锁 15 分钟、严格白名单脱敏输出）。
"""

from __future__ import annotations

import json
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.core.database import get_async_session
from app.core.event_bus import event_bus
from app.core.module_registry import module_registry
from app.core.redis import redis_client
from app.core.security import get_password_hash, verify_password
from app.models.execution_suite import ExecutionSuite
from app.models.project import Project
from app.models.suite_case import SuiteCase
from app.models.user import User
from app.models.version import Version


async def _validate_report_fks(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    project_id: UUID | None = None,
    plan_id: UUID | None = None,
    version_id: UUID | None = None,
) -> None:
    if project_id is not None:
        ok = (
            await db.execute(
                select(Project.id).where(
                    Project.id == project_id,
                    Project.tenant_id == tenant_id,
                    Project.is_deleted == False,  # noqa: E712
                )
            )
        ).scalar_one_or_none()
        if ok is None:
            raise HTTPException(status_code=404, detail="所属项目不存在或无权访问")
    if plan_id is not None:
        ok = (
            await db.execute(
                select(TMTestPlan.id).where(
                    TMTestPlan.id == plan_id,
                    TMTestPlan.tenant_id == tenant_id,
                    TMTestPlan.is_deleted == False,  # noqa: E712
                )
            )
        ).scalar_one_or_none()
        if ok is None:
            raise HTTPException(status_code=404, detail="关联测试计划不存在或无权访问")
    if version_id is not None:
        ok = (
            await db.execute(
                select(Version.id).where(Version.id == version_id, Version.tenant_id == tenant_id)
            )
        ).scalar_one_or_none()
        if ok is None:
            raise HTTPException(status_code=404, detail="关联版本不存在或无权访问")
from app.modules.projects.facade import get_projects_map
from app.modules.test_management.events import TestReportPublishedEvent
from app.modules.test_management.facade import (
    compute_suite_compare,
    compute_suites_statistics_batch,
    get_quality_gate_config,
    normalize_execution_status,
)
from app.modules.test_management.models import TMSelfTest, TMTestPlan, TMTestReport
from app.modules.test_management.service import next_atomic_seq

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Test Reports"])
public_router = APIRouter(tags=["Public Shared Reports"])

SHARE_MAX_ATTEMPTS = 5
SHARE_LOCKOUT_SECONDS = 15 * 60


def _user_perms(user: User) -> set[str]:
    perms: set[str] = set()
    for g in getattr(user, "groups", []) or []:
        for p in getattr(g, "permissions", []) or []:
            if getattr(p, "code", None):
                perms.add(p.code)
    for p in getattr(user, "direct_permissions", []) or []:
        if getattr(p, "code", None):
            perms.add(p.code)
    return perms


def _require_report_perm(user: User, perm: str, fallback: str) -> None:
    if user.is_superuser:
        return
    perms = _user_perms(user)
    if perm not in perms and fallback not in perms:
        raise HTTPException(status_code=403, detail=f"缺少权限: {perm}")


class TestReportCreateReq(BaseModel):
    title: str = Field(..., min_length=1, max_length=240)
    project_id: Optional[UUID] = None
    plan_id: Optional[UUID] = None
    suite_ids: list[str] = Field(default_factory=list)
    version_id: Optional[UUID] = None
    extra_defect_ids: list[str] = Field(default_factory=list)
    auto_ref_json: dict[str, Any] = Field(default_factory=dict)
    conclusion_md: Optional[str] = None
    risks_md: Optional[str] = None
    next_actions_md: Optional[str] = None


class TestReportUpdateReq(BaseModel):
    title: Optional[str] = Field(None, min_length=1, max_length=240)
    release_decision: Optional[str] = None
    suite_ids: Optional[list[str]] = None
    extra_defect_ids: Optional[list[str]] = None
    auto_ref_json: Optional[dict[str, Any]] = None
    conclusion_md: Optional[str] = None
    risks_md: Optional[str] = None
    next_actions_md: Optional[str] = None


class TestReportAIAnalyzeReq(BaseModel):
    model_id: Optional[str] = None
    overwrite_draft_md: bool = True


class TestReportPublishReq(BaseModel):
    release_decision: Optional[str] = None
    conclusion_md: Optional[str] = None
    risks_md: Optional[str] = None
    next_actions_md: Optional[str] = None
    notify_user_ids: list[UUID] = Field(default_factory=list)


class TestReportShareReq(BaseModel):
    expires_in: str = Field(default="7d")  # 7d | 30d | never
    passcode: Optional[str] = Field(None, max_length=64)


class PublicShareVerifyReq(BaseModel):
    passcode: str = Field(..., min_length=1, max_length=64)


def _parse_uuids(raw: list[Any] | None) -> list[UUID]:
    out: list[UUID] = []
    for x in raw or []:
        try:
            u = UUID(str(x))
            if u not in out:
                out.append(u)
        except ValueError:
            continue
    return out


async def _get_report_or_404(db: AsyncSession, report_id: UUID, tenant_id: UUID) -> TMTestReport:
    obj = (
        await db.execute(
            select(TMTestReport).where(
                TMTestReport.id == report_id,
                TMTestReport.tenant_id == tenant_id,
                TMTestReport.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar_one_or_none()
    if obj is None:
        raise HTTPException(status_code=404, detail="测试报告不存在")
    return obj


async def _build_report_snapshot(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    report: TMTestReport,
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]], str]:
    """
    聚合四维质量快照，返回：
    (snapshot_json, platform_decisions_json, gate_results_json, release_decision)
    """
    plan: TMTestPlan | None = None
    if report.plan_id:
        p = await db.get(TMTestPlan, report.plan_id)
        if p and p.tenant_id == tenant_id and not p.is_deleted:
            plan = p

    # 1. 解析目标执行轮次
    suite_uuids = _parse_uuids(report.suite_ids)
    suites: list[ExecutionSuite] = []
    if suite_uuids:
        suites = list(
            (
                await db.execute(
                    select(ExecutionSuite)
                    .where(
                        ExecutionSuite.tenant_id == tenant_id,
                        ExecutionSuite.id.in_(suite_uuids),
                        ExecutionSuite.is_deleted == False,  # noqa: E712
                    )
                    .order_by(ExecutionSuite.round_no.asc(), ExecutionSuite.created_at.asc())
                )
            )
            .scalars()
            .all()
        )
    elif plan is not None:
        suites = list(
            (
                await db.execute(
                    select(ExecutionSuite)
                    .where(
                        ExecutionSuite.tenant_id == tenant_id,
                        ExecutionSuite.plan_id == plan.id,
                        ExecutionSuite.is_deleted == False,  # noqa: E712
                    )
                    .order_by(ExecutionSuite.round_no.asc(), ExecutionSuite.created_at.asc())
                )
            )
            .scalars()
            .all()
        )

    actual_suite_ids = [s.id for s in suites]
    stats_map = await compute_suites_statistics_batch(db, tenant_id=tenant_id, suite_ids=actual_suite_ids)

    # 2. 按平台与轮次聚合统计 & 收敛曲线 & 模块热力图
    rounds_trend: list[dict[str, Any]] = []
    plat_acc: dict[str, dict[str, Any]] = {}
    for s in suites:
        st = stats_map.get(s.id, {})
        plat = (s.platform_type or "web").lower()
        rounds_trend.append(
            {
                "suite_id": str(s.id),
                "name": s.name,
                "round_no": int(s.round_no or 1),
                "platform_type": plat,
                "status": s.status,
                "total": st.get("total", 0),
                "passed": st.get("passed", 0),
                "ai_pending_passed": st.get("ai_pending_passed", 0),
                "failed": st.get("failed", 0),
                "blocked": st.get("blocked", 0),
                "na": st.get("na", 0),
                "not_executed": st.get("not_executed", 0),
                "execution_rate": st.get("execution_rate", 0.0),
                "pass_rate": st.get("pass_rate", 0.0),
            }
        )
        pbox = plat_acc.setdefault(
            plat,
            {
                "platform": plat,
                "rounds_count": 0,
                "total": 0,
                "passed": 0,
                "ai_pending_passed": 0,
                "failed": 0,
                "blocked": 0,
                "na": 0,
                "deprecated": 0,
                "not_executed": 0,
                "latest_target": {},
            },
        )
        pbox["rounds_count"] += 1
        for k in ("total", "passed", "ai_pending_passed", "failed", "blocked", "na", "deprecated", "not_executed"):
            pbox[k] += int(st.get(k, 0) or 0)
        if isinstance(s.target_context_json, dict) and s.target_context_json:
            # 脱敏提取可读靶标摘要（不带内网连接密文）
            ctx = s.target_context_json
            pbox["latest_target"] = {
                k: v
                for k, v in ctx.items()
                if k in ("build_ref", "app_version", "branch", "url", "package_name", "bundle_id", "device_model")
            }

    # 用例级明细聚合模块热力图 + 收集关联用例/执行项 ID
    sc_rows: list[SuiteCase] = []
    if actual_suite_ids:
        sc_rows = list(
            (
                await db.execute(
                    select(SuiteCase).where(
                        SuiteCase.tenant_id == tenant_id,
                        SuiteCase.suite_id.in_(actual_suite_ids),
                    )
                )
            )
            .scalars()
            .all()
        )

    mod_acc: dict[str, dict[str, int]] = {}
    for sc in sc_rows:
        mod = (sc.snap_module or "未分类").strip() or "未分类"
        mb = mod_acc.setdefault(mod, {"total": 0, "passed": 0, "failed": 0, "blocked": 0, "not_executed": 0})
        mb["total"] += 1
        st_norm = normalize_execution_status(sc.execution_status)
        if st_norm == "pass":
            mb["passed"] += 1
        elif st_norm == "fail":
            mb["failed"] += 1
        elif st_norm == "blocked":
            mb["blocked"] += 1
        elif st_norm == "not_executed":
            mb["not_executed"] += 1

    module_heatmap = sorted(
        [
            {
                "module": mod,
                **vals,
                "pass_rate": round((vals["passed"] / vals["total"]) * 100, 1) if vals["total"] > 0 else 0.0,
            }
            for mod, vals in mod_acc.items()
        ],
        key=lambda x: (-x["failed"], -x["blocked"], x["pass_rate"]),
    )

    # 最近一轮与上一轮精准 Diff
    latest_compare: dict[str, Any] | None = None
    if len(suites) >= 2:
        try:
            latest_compare = await compute_suite_compare(
                db,
                tenant_id=tenant_id,
                current_suite_id=suites[-1].id,
            )
        except Exception as exc:
            logger.warning("报告生成计算两轮 Diff 跳过: %s", exc)

    # 3. 关联开发自测门禁统计
    st_conds = [TMSelfTest.tenant_id == tenant_id, TMSelfTest.is_deleted == False]  # noqa: E712
    if plan is not None:
        st_conds.append(TMSelfTest.plan_id == plan.id)
    elif actual_suite_ids:
        st_conds.append(TMSelfTest.suite_id.in_(actual_suite_ids))
    else:
        st_conds.append(TMSelfTest.id.is_(None))
    self_tests = list((await db.execute(select(TMSelfTest).where(and_(*st_conds)))).scalars().all())
    st_total = len(self_tests)
    st_accepted = sum(1 for x in self_tests if x.status == "accepted")
    st_first_pass = sum(1 for x in self_tests if x.status == "accepted" and int(x.reject_count or 0) == 0)
    st_total_rejects = sum(int(x.reject_count or 0) for x in self_tests)
    self_tests_summary = {
        "total": st_total,
        "accepted": st_accepted,
        "pending_or_rejected": st_total - st_accepted,
        "first_pass_rate": round((st_first_pass / st_total) * 100, 1) if st_total > 0 else 100.0,
        "total_reject_count": st_total_rejects,
        "items": [
            {
                "id": str(x.id),
                "code": x.self_test_code,
                "name": x.name,
                "platform_type": x.platform_type,
                "status": x.status,
                "reject_count": int(x.reject_count or 0),
                "build_ref": x.build_ref,
            }
            for x in self_tests
        ],
    }

    # 4. 关联缺陷统计（严格经由 work_items.facade，零直连 Defect ORM）
    defect_stats: dict[str, Any] = {
        "total": 0,
        "open_total": 0,
        "closed_total": 0,
        "open_p0": 0,
        "open_p1": 0,
        "reopen_rate": 0.0,
        "by_severity": {},
        "by_status": {},
        "by_root_cause": {},
        "open_high_defects": [],
        "defects": [],
    }
    if module_registry.is_enabled("work_items"):
        from app.modules.work_items.facade import (
            get_defect_report_stats,
            get_linked_entity_ids_batch,
        )

        linked_defect_ids: set[UUID] = set(_parse_uuids(report.extra_defect_ids))
        sc_ids = [sc.id for sc in sc_rows]
        case_ids = list({sc.case_id for sc in sc_rows if sc.case_id})

        if sc_ids:
            sc_def_map = await get_linked_entity_ids_batch(
                db, tenant_id=tenant_id, entity_type="suite_case", entity_ids=sc_ids, other_type="defect"
            )
            for d_list in sc_def_map.values():
                for ds in d_list:
                    try:
                        linked_defect_ids.add(UUID(ds))
                    except ValueError:
                        continue
        if case_ids:
            tc_def_map = await get_linked_entity_ids_batch(
                db, tenant_id=tenant_id, entity_type="test_case", entity_ids=case_ids, other_type="defect"
            )
            for d_list in tc_def_map.values():
                for ds in d_list:
                    try:
                        linked_defect_ids.add(UUID(ds))
                    except ValueError:
                        continue

        defect_stats = await get_defect_report_stats(
            db,
            tenant_id=tenant_id,
            defect_ids=list(linked_defect_ids),
            project_id=report.project_id if not linked_defect_ids else None,
            version_id=report.version_id if not linked_defect_ids else None,
        )

    # 5. 自动化模块可选聚合（按 ENABLED_MODULES）
    automation_summary: dict[str, Any] = {}
    if module_registry.is_enabled("api_testing"):
        try:
            from app.modules.api_testing.facade import get_api_execution_summary

            automation_summary["api_testing"] = await get_api_execution_summary(db, tenant_id=tenant_id, days=14)
        except Exception:
            pass
    if module_registry.is_enabled("ui_testing"):
        try:
            from app.modules.ui_testing.facade import get_ui_execution_summary

            automation_summary["ui_testing"] = await get_ui_execution_summary(db, tenant_id=tenant_id, days=14)
        except Exception:
            pass
    if module_registry.is_enabled("specialized_testing"):
        try:
            from app.modules.specialized_testing.facade import get_recent_runs_summary

            automation_summary["specialized_testing"] = await get_recent_runs_summary(db, tenant_id=tenant_id, days=14)
        except Exception:
            pass

    # 6. 全局汇总指标 + 质量门禁逐项体检（单一真源）
    total_cases = sum(v["total"] for v in plat_acc.values())
    total_passed = sum(v["passed"] for v in plat_acc.values())
    total_ai_pending = sum(v["ai_pending_passed"] for v in plat_acc.values())
    total_failed = sum(v["failed"] for v in plat_acc.values())
    total_blocked = sum(v["blocked"] for v in plat_acc.values())
    total_na = sum(v["na"] for v in plat_acc.values())
    total_deprecated = sum(v["deprecated"] for v in plat_acc.values())
    total_not_exec = sum(v["not_executed"] for v in plat_acc.values())
    eff_total = max(total_cases - total_na - total_deprecated, 0)
    overall_exec_rate = round(((total_cases - total_not_exec) / total_cases) * 100, 1) if total_cases > 0 else 0.0
    overall_pass_rate = round((total_passed / eff_total) * 100, 1) if eff_total > 0 else 0.0

    gate_cfg = await get_quality_gate_config(
        db,
        tenant_id=tenant_id,
        project_id=report.project_id,
        plan_override=plan.quality_gate_json if plan else None,
    )

    gate_results: list[dict[str, Any]] = [
        {
            "key": "max_open_p0",
            "label": "未关闭 P0 致命缺陷上限",
            "threshold": f"<= {gate_cfg['max_open_p0']}",
            "actual": defect_stats["open_p0"],
            "passed": defect_stats["open_p0"] <= int(gate_cfg["max_open_p0"]),
            "severity": "blocker",
        },
        {
            "key": "max_open_p1",
            "label": "未关闭 P1 严重缺陷上限",
            "threshold": f"<= {gate_cfg['max_open_p1']}",
            "actual": defect_stats["open_p1"],
            "passed": defect_stats["open_p1"] <= int(gate_cfg["max_open_p1"]),
            "severity": "major",
        },
        {
            "key": "min_pass_rate",
            "label": "已确认用例通过率下限",
            "threshold": f">= {gate_cfg['min_pass_rate']}%",
            "actual": f"{overall_pass_rate}%",
            "passed": (overall_pass_rate >= float(gate_cfg["min_pass_rate"])) if total_cases > 0 else True,
            "severity": "major",
        },
        {
            "key": "min_execution_rate",
            "label": "用例执行完成率下限",
            "threshold": f">= {gate_cfg['min_execution_rate']}%",
            "actual": f"{overall_exec_rate}%",
            "passed": (overall_exec_rate >= float(gate_cfg["min_execution_rate"])) if total_cases > 0 else True,
            "severity": "warning",
        },
        {
            "key": "max_blocked_cases",
            "label": "阻塞用例数量上限",
            "threshold": f"<= {gate_cfg['max_blocked_cases']}",
            "actual": total_blocked,
            "passed": total_blocked <= int(gate_cfg["max_blocked_cases"]),
            "severity": "warning",
        },
    ]
    if gate_cfg.get("require_self_test_accepted") or (plan and plan.require_self_test):
        st_ok = st_total > 0 and st_accepted == st_total
        gate_results.append(
            {
                "key": "require_self_test_accepted",
                "label": "开发自测提测门禁全量验收",
                "threshold": "全部验收通过",
                "actual": f"{st_accepted}/{st_total}",
                "passed": st_ok,
                "severity": "major",
            }
        )

    has_blocker_fail = any((not g["passed"]) and g["severity"] == "blocker" for g in gate_results)
    has_any_fail = any(not g["passed"] for g in gate_results)
    if has_blocker_fail:
        release_decision = "no_go"
    elif has_any_fail or total_ai_pending > 0:
        release_decision = "conditional_go"
    else:
        release_decision = "go"

    # 分端放行结论
    platform_decisions: dict[str, Any] = {}
    for plat, pbox in plat_acc.items():
        peff = max(pbox["total"] - pbox["na"] - pbox["deprecated"], 0)
        p_exec = round(((pbox["total"] - pbox["not_executed"]) / pbox["total"]) * 100, 1) if pbox["total"] > 0 else 0.0
        p_pass = round((pbox["passed"] / peff) * 100, 1) if peff > 0 else 0.0
        if pbox["failed"] > 0 and p_pass < float(gate_cfg["min_pass_rate"]):
            p_dec = "no_go" if has_blocker_fail else "conditional_go"
        elif pbox["blocked"] > int(gate_cfg["max_blocked_cases"]) or pbox["ai_pending_passed"] > 0:
            p_dec = "conditional_go"
        else:
            p_dec = "go" if not has_blocker_fail else "no_go"
        platform_decisions[plat] = {
            "platform": plat,
            "decision": p_dec,
            "rounds_count": pbox["rounds_count"],
            "total": pbox["total"],
            "passed": pbox["passed"],
            "ai_pending_passed": pbox["ai_pending_passed"],
            "failed": pbox["failed"],
            "blocked": pbox["blocked"],
            "not_executed": pbox["not_executed"],
            "execution_rate": p_exec,
            "pass_rate": p_pass,
            "latest_target": pbox["latest_target"],
        }

    # 项目/版本基础元数据
    pmap = await get_projects_map(db, tenant_id, [report.project_id]) if report.project_id else {}
    proj_name = pmap[report.project_id].name if (report.project_id and report.project_id in pmap) else ""
    version_name = ""
    if report.version_id:
        ver = (
            await db.execute(
                select(Version).where(Version.id == report.version_id, Version.tenant_id == tenant_id)
            )
        ).scalar_one_or_none()
        if ver:
            version_name = ver.version_name or ver.version_number or ""

    snapshot = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "scope": {
            "project_id": str(report.project_id) if report.project_id else None,
            "project_name": proj_name,
            "plan_id": str(plan.id) if plan else None,
            "plan_code": plan.plan_code if plan else None,
            "plan_name": plan.name if plan else None,
            "version_id": str(report.version_id) if report.version_id else None,
            "version_name": version_name,
            "suite_count": len(suites),
        },
        "overview": {
            "total_cases": total_cases,
            "passed": total_passed,
            "ai_pending_passed": total_ai_pending,
            "failed": total_failed,
            "blocked": total_blocked,
            "na": total_na,
            "deprecated": total_deprecated,
            "not_executed": total_not_exec,
            "execution_rate": overall_exec_rate,
            "pass_rate": overall_pass_rate,
            "open_defects": defect_stats["open_total"],
            "open_p0": defect_stats["open_p0"],
            "open_p1": defect_stats["open_p1"],
            "total_defects": defect_stats["total"],
            "reopen_rate": defect_stats["reopen_rate"],
        },
        "quality_gate_config": gate_cfg,
        "rounds_trend": rounds_trend,
        "module_heatmap": module_heatmap[:40],
        "round_compare": latest_compare,
        "self_tests": self_tests_summary,
        "defects": defect_stats,
        "automation": automation_summary,
    }
    return snapshot, platform_decisions, gate_results, release_decision


def _serialize_report(
    r: TMTestReport,
    *,
    creator_map: dict[UUID, dict[str, Any]] | None = None,
    include_snapshot: bool = True,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    share_active = bool(
        r.share_token
        and r.status == "published"
        and (r.share_expires_at is None or r.share_expires_at > now)
    )
    out: dict[str, Any] = {
        "id": str(r.id),
        "report_code": r.report_code,
        "seq": r.seq,
        "title": r.title,
        "project_id": str(r.project_id) if r.project_id else None,
        "plan_id": str(r.plan_id) if r.plan_id else None,
        "suite_ids": r.suite_ids or [],
        "version_id": str(r.version_id) if r.version_id else None,
        "status": r.status,
        "release_decision": r.release_decision,
        "platform_decisions_json": r.platform_decisions_json or {},
        "gate_results_json": r.gate_results_json or [],
        "extra_defect_ids": r.extra_defect_ids or [],
        "auto_ref_json": r.auto_ref_json or {},
        "conclusion_md": r.conclusion_md or "",
        "risks_md": r.risks_md or "",
        "next_actions_md": r.next_actions_md or "",
        "share": {
            "enabled": share_active,
            "token": r.share_token if share_active else None,
            "share_url": f"/share/report/{r.share_token}" if share_active else None,
            "expires_at": r.share_expires_at.isoformat() if r.share_expires_at else None,
            "has_passcode": bool(r.share_passcode_hash),
        },
        "published_at": r.published_at.isoformat() if r.published_at else None,
        "created_by_id": str(r.created_by_id) if r.created_by_id else None,
        "creator": (creator_map or {}).get(r.created_by_id) if r.created_by_id else None,
        "created_at": r.created_at.isoformat() if r.created_at else None,
        "updated_at": r.updated_at.isoformat() if r.updated_at else None,
    }
    if include_snapshot:
        out["snapshot_json"] = r.snapshot_json or {}
    else:
        snap = r.snapshot_json or {}
        out["overview"] = snap.get("overview") or {}
        out["scope"] = snap.get("scope") or {}
    return out


def sanitize_report_for_public(r: TMTestReport) -> dict[str, Any]:
    """受控外链严格白名单脱敏视图（严禁输出邮箱/手机/用户名/内网连接地址/提交代码明细）"""
    snap = r.snapshot_json or {}
    defects_raw = (snap.get("defects") or {})
    sanitized_defects = [
        {
            "defect_num": d.get("defect_num", ""),
            "title": d.get("title", ""),
            "severity": d.get("severity", ""),
            "status": d.get("status", ""),
            "is_closed": bool(d.get("is_closed")),
            "reopen_count": int(d.get("reopen_count") or 0),
        }
        for d in (defects_raw.get("defects") or [])
    ]
    sanitized_high = [
        {
            "defect_num": d.get("defect_num", ""),
            "title": d.get("title", ""),
            "severity": d.get("severity", ""),
            "status": d.get("status", ""),
        }
        for d in (defects_raw.get("open_high_defects") or [])
    ]
    sanitized_platforms: dict[str, Any] = {}
    for k, v in (r.platform_decisions_json or {}).items():
        if isinstance(v, dict):
            sanitized_platforms[k] = {
                "platform": v.get("platform", k),
                "decision": v.get("decision", "conditional_go"),
                "rounds_count": v.get("rounds_count", 0),
                "total": v.get("total", 0),
                "passed": v.get("passed", 0),
                "failed": v.get("failed", 0),
                "blocked": v.get("blocked", 0),
                "execution_rate": v.get("execution_rate", 0.0),
                "pass_rate": v.get("pass_rate", 0.0),
            }

    return {
        "requires_passcode": False,
        "report_code": r.report_code,
        "title": r.title,
        "status": r.status,
        "release_decision": r.release_decision,
        "published_at": r.published_at.isoformat() if r.published_at else None,
        "platform_decisions_json": sanitized_platforms,
        "gate_results_json": r.gate_results_json or [],
        "conclusion_md": r.conclusion_md or "",
        "risks_md": r.risks_md or "",
        "next_actions_md": r.next_actions_md or "",
        "snapshot_json": {
            "generated_at": snap.get("generated_at"),
            "scope": {
                "project_name": (snap.get("scope") or {}).get("project_name", ""),
                "plan_code": (snap.get("scope") or {}).get("plan_code"),
                "plan_name": (snap.get("scope") or {}).get("plan_name"),
                "version_name": (snap.get("scope") or {}).get("version_name", ""),
                "suite_count": (snap.get("scope") or {}).get("suite_count", 0),
            },
            "overview": snap.get("overview") or {},
            "rounds_trend": snap.get("rounds_trend") or [],
            "module_heatmap": snap.get("module_heatmap") or [],
            "self_tests": {
                "total": (snap.get("self_tests") or {}).get("total", 0),
                "accepted": (snap.get("self_tests") or {}).get("accepted", 0),
                "first_pass_rate": (snap.get("self_tests") or {}).get("first_pass_rate", 100.0),
                "total_reject_count": (snap.get("self_tests") or {}).get("total_reject_count", 0),
            },
            "defects": {
                "total": defects_raw.get("total", 0),
                "open_total": defects_raw.get("open_total", 0),
                "closed_total": defects_raw.get("closed_total", 0),
                "open_p0": defects_raw.get("open_p0", 0),
                "open_p1": defects_raw.get("open_p1", 0),
                "reopen_rate": defects_raw.get("reopen_rate", 0.0),
                "by_severity": defects_raw.get("by_severity") or {},
                "by_status": defects_raw.get("by_status") or {},
                "open_high_defects": sanitized_high,
                "defects": sanitized_defects,
            },
        },
    }


@router.get("")
async def list_test_reports(
    project_id: Optional[UUID] = Query(None),
    plan_id: Optional[UUID] = Query(None),
    status: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """获取发布质量报告列表"""
    from app.modules.projects.facade import assert_project_access, get_visible_project_ids

    if project_id is not None:
        try:
            _require_report_perm(current_user, "case:report:view", "case:suite:view")
        except HTTPException:
            try:
                await assert_project_access(db, current_user, project_id, module="test_management", action="read")
            except PermissionError as exc:
                raise HTTPException(status_code=403, detail=str(exc))
    else:
        _require_report_perm(current_user, "case:report:view", "case:suite:view")

    tid = current_user.tenant_id
    visible_pids = await get_visible_project_ids(db, current_user, module="test_management", action="read")
    conds = [TMTestReport.tenant_id == tid, TMTestReport.is_deleted == False]  # noqa: E712
    if visible_pids is not None:
        conds.append(
            (TMTestReport.project_id.is_(None)) | (TMTestReport.project_id.in_(visible_pids))
            if visible_pids
            else TMTestReport.project_id.is_(None)
        )
    if project_id:
        if visible_pids is not None and project_id not in visible_pids:
            return {"items": [], "total": 0}
        conds.append(TMTestReport.project_id == project_id)
    if plan_id:
        conds.append(TMTestReport.plan_id == plan_id)
    if status:
        conds.append(TMTestReport.status == status)
    if search:
        kw = f"%{search.strip()}%"
        conds.append(TMTestReport.title.ilike(kw))

    total = int((await db.scalar(select(func.count(TMTestReport.id)).where(and_(*conds)))) or 0)
    rows = list(
        (
            await db.execute(
                select(TMTestReport)
                .where(and_(*conds))
                .order_by(TMTestReport.created_at.desc())
                .offset(skip)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    uids = list({r.created_by_id for r in rows if r.created_by_id})
    cmap: dict[UUID, dict[str, Any]] = {}
    if uids:
        urows = (await db.execute(select(User).where(User.id.in_(uids), User.tenant_id == tid))).scalars().all()
        cmap = {u.id: {"id": str(u.id), "username": u.username, "full_name": u.full_name or u.username} for u in urows}

    return {
        "total": total,
        "items": [_serialize_report(r, creator_map=cmap, include_snapshot=False) for r in rows],
    }


@router.post("", status_code=201)
async def create_test_report(
    req: TestReportCreateReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """生成发布质量报告草稿（TR-001）并立即聚合四维质量快照与门禁体检"""
    _require_report_perm(current_user, "case:report:edit", "case:suite:edit")
    tid = current_user.tenant_id
    await _validate_report_fks(
        db,
        tenant_id=tid,
        project_id=req.project_id,
        plan_id=req.plan_id,
        version_id=req.version_id,
    )

    project_id = req.project_id
    if project_id is None and req.plan_id:
        plan = await db.get(TMTestPlan, req.plan_id)
        if plan and plan.tenant_id == tid:
            project_id = plan.project_id

    seq = await next_atomic_seq(
        db,
        "seq_tm_test_reports_seq",
        fallback_query=select(func.coalesce(func.max(TMTestReport.seq), 0)).where(TMTestReport.tenant_id == tid),
    )

    rep = TMTestReport(
        tenant_id=tid,
        seq=seq,
        project_id=project_id,
        plan_id=req.plan_id,
        suite_ids=[str(u) for u in _parse_uuids(req.suite_ids)],
        version_id=req.version_id,
        title=req.title.strip(),
        status="draft",
        extra_defect_ids=[str(u) for u in _parse_uuids(req.extra_defect_ids)],
        auto_ref_json=req.auto_ref_json or {},
        conclusion_md=req.conclusion_md,
        risks_md=req.risks_md,
        next_actions_md=req.next_actions_md,
        created_by_id=current_user.id,
    )
    snap, plat_dec, gates, decision = await _build_report_snapshot(db, tenant_id=tid, report=rep)
    rep.snapshot_json = snap
    rep.platform_decisions_json = plat_dec
    rep.gate_results_json = gates
    rep.release_decision = decision

    db.add(rep)
    await db.commit()
    await db.refresh(rep)
    return _serialize_report(
        rep,
        creator_map={current_user.id: {"id": str(current_user.id), "username": current_user.username, "full_name": current_user.full_name or current_user.username}},
        include_snapshot=True,
    )


@router.get("/{report_id}")
async def get_test_report_detail(
    report_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """获取测试报告详情（完整三视角快照）"""
    rep = await _get_report_or_404(db, report_id, current_user.tenant_id)
    from app.modules.projects.facade import assert_project_access

    try:
        await assert_project_access(db, current_user, rep.project_id, module="test_management", action="read")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    if rep.project_id is None:
        _require_report_perm(current_user, "case:report:view", "case:suite:view")
    cmap: dict[UUID, dict[str, Any]] = {}
    if rep.created_by_id:
        u = await db.get(User, rep.created_by_id)
        if u:
            cmap[u.id] = {"id": str(u.id), "username": u.username, "full_name": u.full_name or u.username}
    return _serialize_report(rep, creator_map=cmap, include_snapshot=True)


@router.put("/{report_id}")
async def update_test_report(
    report_id: UUID,
    req: TestReportUpdateReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """编辑草稿态报告文字结论/放行决定/范围（已发布报告冻结不可篡改）"""
    _require_report_perm(current_user, "case:report:edit", "case:suite:edit")
    rep = await _get_report_or_404(db, report_id, current_user.tenant_id)
    if rep.status == "published":
        raise HTTPException(status_code=400, detail="已发布的测试报告已冻结快照，禁止篡改历史结论")

    need_refresh = False
    if req.title is not None:
        rep.title = req.title.strip()
    if req.release_decision in ("go", "conditional_go", "no_go"):
        rep.release_decision = req.release_decision
    if req.suite_ids is not None:
        rep.suite_ids = [str(u) for u in _parse_uuids(req.suite_ids)]
        need_refresh = True
    if req.extra_defect_ids is not None:
        rep.extra_defect_ids = [str(u) for u in _parse_uuids(req.extra_defect_ids)]
        need_refresh = True
    if req.auto_ref_json is not None:
        rep.auto_ref_json = req.auto_ref_json
    if req.conclusion_md is not None:
        rep.conclusion_md = req.conclusion_md
    if req.risks_md is not None:
        rep.risks_md = req.risks_md
    if req.next_actions_md is not None:
        rep.next_actions_md = req.next_actions_md

    if need_refresh:
        snap, plat_dec, gates, _dec = await _build_report_snapshot(db, tenant_id=current_user.tenant_id, report=rep)
        rep.snapshot_json = snap
        rep.platform_decisions_json = plat_dec
        rep.gate_results_json = gates

    await db.commit()
    return await get_test_report_detail(report_id, db, current_user)


@router.post("/{report_id}/refresh")
async def refresh_test_report_snapshot(
    report_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """草稿态重刷最新四维质量数据与门禁体检"""
    _require_report_perm(current_user, "case:report:edit", "case:suite:edit")
    rep = await _get_report_or_404(db, report_id, current_user.tenant_id)
    if rep.status == "published":
        raise HTTPException(status_code=400, detail="已发布的测试报告快照不可重刷")
    snap, plat_dec, gates, decision = await _build_report_snapshot(db, tenant_id=current_user.tenant_id, report=rep)
    rep.snapshot_json = snap
    rep.platform_decisions_json = plat_dec
    rep.gate_results_json = gates
    rep.release_decision = decision
    await db.commit()
    return await get_test_report_detail(report_id, db, current_user)


@router.post("/{report_id}/ai-analyze")
async def ai_analyze_test_report(
    report_id: UUID,
    req: TestReportAIAnalyzeReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """AI 质量官 4 段式分析：发布建议、遗留缺陷风险定级、脆弱模块洞察、下版本改进建议"""
    _require_report_perm(current_user, "case:report:edit", "case:suite:edit")
    rep = await _get_report_or_404(db, report_id, current_user.tenant_id)

    snap = rep.snapshot_json or {}
    facts = {
        "title": rep.title,
        "release_decision": rep.release_decision,
        "overview": snap.get("overview") or {},
        "platform_decisions": rep.platform_decisions_json or {},
        "gate_results": rep.gate_results_json or [],
        "module_heatmap_top8": (snap.get("module_heatmap") or [])[:8],
        "self_tests": snap.get("self_tests") or {},
        "open_high_defects": ((snap.get("defects") or {}).get("open_high_defects") or [])[:15],
        "defect_by_severity": (snap.get("defects") or {}).get("by_severity") or {},
        "round_compare_summary": ((snap.get("round_compare") or {}).get("summary") or {}),
    }

    prompt = (
        "你是一名资深软件发布质量官。以下是某版本测试报告的结构化真实统计快照（JSON），严禁编造不存在的数据：\n\n"
        f"{json.dumps(facts, ensure_ascii=False, indent=2)}\n\n"
        "请输出严格 JSON 对象，包含 4 个简体中文 Markdown 字符串字段：\n"
        '{\n'
        '  "conclusion_md": "1. 发布放行结论与整体质量态势评估（含各端通过率与门禁表现）",\n'
        '  "risks_md": "2. 遗留高危缺陷风险定级 + 脆弱模块深度洞察",\n'
        '  "next_actions_md": "3. 上线前必做收口项 + 下版本自动化与回归加固建议",\n'
        '  "executive_one_liner": "一句话放行摘要（<=60字）"\n'
        "}\n"
        "仅输出纯 JSON，不要附加任何其他文字。"
    )

    result_obj: dict[str, str] = {}
    used_model = ""
    try:
        from app.modules.test_management.api.test_report_ai import _resolve_default_model_id
        from app.services.ai.generator import TestCaseGenerator
        from app.services.ai.report_generator import _strip_markdown_fence

        model_id = req.model_id or await _resolve_default_model_id(db, current_user.tenant_id)
        gen = TestCaseGenerator()
        llm, mcfg = await gen._get_llm(model_id)
        used_model = (mcfg or {}).get("name") or (mcfg or {}).get("model") or ""
        resp = await llm.generate(
            messages=[{"role": "user", "content": prompt}],
            temperature=0.25,
            max_tokens=2600,
        )
        raw = _strip_markdown_fence(resp.content).strip()
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            result_obj = {
                "conclusion_md": str(parsed.get("conclusion_md") or "").strip(),
                "risks_md": str(parsed.get("risks_md") or "").strip(),
                "next_actions_md": str(parsed.get("next_actions_md") or "").strip(),
                "executive_one_liner": str(parsed.get("executive_one_liner") or "").strip(),
            }
    except Exception as exc:
        logger.warning("AI 质量官分析回退确定性模板: %s", exc)

    if not result_obj.get("conclusion_md"):
        ov = snap.get("overview") or {}
        dec_cn = {"go": "建议放行", "conditional_go": "建议有条件放行", "no_go": "建议暂缓发布"}.get(
            rep.release_decision, "建议有条件放行"
        )
        failed_gates = [g["label"] for g in (rep.gate_results_json or []) if not g.get("passed")]
        fragile = [m["module"] for m in (snap.get("module_heatmap") or [])[:3] if m.get("failed", 0) > 0]
        result_obj = {
            "conclusion_md": (
                f"### 发布建议：{dec_cn}\n"
                f"- 本次累计覆盖用例 **{ov.get('total_cases', 0)}** 条，执行完成率 **{ov.get('execution_rate', 0)}%**，"
                f"已确认通过率 **{ov.get('pass_rate', 0)}%**（失败 {ov.get('failed', 0)} / 阻塞 {ov.get('blocked', 0)}）。\n"
                f"- 缺陷维度：共关联 **{ov.get('total_defects', 0)}** 个缺陷，当前未关闭 **{ov.get('open_defects', 0)}** 个"
                f"（其中 P0: {ov.get('open_p0', 0)}，P1: {ov.get('open_p1', 0)}，重开率 {ov.get('reopen_rate', 0)}%）。"
            ),
            "risks_md": (
                "### 质量门禁与脆弱模块风险\n"
                + (f"- 未通过质量门禁项：{'、'.join(failed_gates)}。\n" if failed_gates else "- 所有配置的质量门禁检查均已通过。\n")
                + (f"- 失败最集中的脆弱模块：{'、'.join(fragile)}，上线前建议重点复核。\n" if fragile else "- 各业务模块未出现显著失败聚集。\n")
                + (
                    f"- 尚有 **{ov.get('ai_pending_passed', 0)}** 条 AI 执行通过项待测试人工复核确认。"
                    if ov.get("ai_pending_passed", 0) > 0
                    else ""
                )
            ).strip(),
            "next_actions_md": (
                "### 上线收口与下版本加固建议\n"
                "1. 优先清零遗留 P0/P1 高危缺陷并完成关联用例定向回归复测；\n"
                "2. 将本次高优缺陷一键沉淀为回归用例并纳入核心动态回归集；\n"
                "3. 针对高频回归模块补充自动化冒烟覆盖，缩短后续版本回归耗时。"
            ),
            "executive_one_liner": f"{dec_cn}：通过率 {ov.get('pass_rate', 0)}%，未关闭 P0/P1 共 {ov.get('open_p0', 0)}/{ov.get('open_p1', 0)} 个。",
        }

    if req.overwrite_draft_md and rep.status == "draft":
        rep.conclusion_md = result_obj["conclusion_md"]
        rep.risks_md = result_obj["risks_md"]
        rep.next_actions_md = result_obj["next_actions_md"]
        await db.commit()

    return {
        **result_obj,
        "model_name": used_model,
    }


@router.post("/{report_id}/publish")
async def publish_test_report(
    report_id: UUID,
    req: TestReportPublishReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """正式发布测试报告（冻结快照、不可再篡改、可选一键推送群/成员）"""
    _require_report_perm(current_user, "case:report:publish", "case:suite:edit")
    rep = await _get_report_or_404(db, report_id, current_user.tenant_id)
    if rep.status == "published":
        raise HTTPException(status_code=400, detail="报告已发布，无需重复发布")

    # 发布前最后自动刷新一次实时快照并冻结
    snap, plat_dec, gates, auto_dec = await _build_report_snapshot(db, tenant_id=current_user.tenant_id, report=rep)
    rep.snapshot_json = snap
    rep.platform_decisions_json = plat_dec
    rep.gate_results_json = gates
    rep.release_decision = (
        req.release_decision
        if req.release_decision in ("go", "conditional_go", "no_go")
        else (rep.release_decision or auto_dec)
    )
    if req.conclusion_md is not None:
        rep.conclusion_md = req.conclusion_md
    if req.risks_md is not None:
        rep.risks_md = req.risks_md
    if req.next_actions_md is not None:
        rep.next_actions_md = req.next_actions_md

    rep.status = "published"
    rep.published_at = datetime.now(timezone.utc)
    await db.commit()

    if req.notify_user_ids:
        try:
            from app.modules.notification_center.facade import notification_center
            from app.modules.notification_center.types import NotificationMessage

            valid_notify_ids = list(
                (
                    await db.execute(
                        select(User.id).where(
                            User.id.in_(req.notify_user_ids),
                            User.tenant_id == current_user.tenant_id,
                        )
                    )
                )
                .scalars()
                .all()
            )
            if valid_notify_ids:
                dec_cn = {"go": "✅ 建议放行", "conditional_go": "⚠️ 有条件放行", "no_go": "🛑 不建议放行"}.get(
                    rep.release_decision, rep.release_decision
                )
                ov = snap.get("overview") or {}
                await notification_center.send(
                    db,
                    NotificationMessage(
                        tenant_id=current_user.tenant_id,
                        source="test_management",
                        event_type="test_report_published",
                        title=f"📊 发布质量报告已出炉：[{rep.report_code}] {rep.title}",
                        summary=(
                            f"放行结论：{dec_cn} | 通过率 {ov.get('pass_rate', 0)}% | "
                            f"未关闭 P0/P1: {ov.get('open_p0', 0)}/{ov.get('open_p1', 0)}"
                        ),
                        recipients=tuple(valid_notify_ids),
                        actor_id=current_user.id,
                        channels=("in_app", "feishu_dm"),
                        link_type="custom",
                        action_url=f"/testing/reports/{rep.id}",
                    ),
                )
                await db.commit()
        except Exception as exc:
            logger.warning("推送报告发布通知失败: %s", exc)

    try:
        await event_bus.publish(
            TestReportPublishedEvent(
                tenant_id=current_user.tenant_id,
                report_id=rep.id,
                report_code=rep.report_code,
                title=rep.title,
                release_decision=rep.release_decision,
                actor_id=current_user.id,
                actor_name=current_user.full_name or current_user.username,
            )
        )
    except Exception:
        pass

    return await get_test_report_detail(report_id, db, current_user)


@router.post("/{report_id}/share")
async def create_report_share_link(
    report_id: UUID,
    req: TestReportShareReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """开启/重置受控脱敏外链（仅 published 报告允许）"""
    _require_report_perm(current_user, "case:report:publish", "case:suite:edit")
    rep = await _get_report_or_404(db, report_id, current_user.tenant_id)
    if rep.status != "published":
        raise HTTPException(status_code=400, detail="仅已发布的测试报告可生成外部分享链接")

    now = datetime.now(timezone.utc)
    if req.expires_in == "30d":
        expires_at = now + timedelta(days=30)
    elif req.expires_in == "never":
        expires_at = None
    else:
        expires_at = now + timedelta(days=7)

    rep.share_token = secrets.token_urlsafe(32)
    rep.share_expires_at = expires_at
    rep.share_passcode_hash = get_password_hash(req.passcode.strip()) if (req.passcode and req.passcode.strip()) else None
    await db.commit()
    return {
        "enabled": True,
        "token": rep.share_token,
        "share_url": f"/share/report/{rep.share_token}",
        "expires_at": rep.share_expires_at.isoformat() if rep.share_expires_at else None,
        "has_passcode": bool(rep.share_passcode_hash),
    }


@router.delete("/{report_id}/share")
async def revoke_report_share_link(
    report_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """立即吊销外部分享链接"""
    _require_report_perm(current_user, "case:report:publish", "case:suite:edit")
    rep = await _get_report_or_404(db, report_id, current_user.tenant_id)
    rep.share_token = None
    rep.share_expires_at = None
    rep.share_passcode_hash = None
    await db.commit()
    return {"revoked": True}


@router.delete("/{report_id}")
async def delete_test_report(
    report_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """软删除测试报告"""
    _require_report_perm(current_user, "case:report:edit", "case:suite:edit")
    rep = await _get_report_or_404(db, report_id, current_user.tenant_id)
    rep.share_token = None
    rep.soft_delete()
    await db.commit()
    return {"deleted": True}


# ===================== 受控外链免登录只读端点 =====================


async def _load_valid_shared_report(db: AsyncSession, token: str) -> TMTestReport:
    rep = (
        await db.execute(
            select(TMTestReport).where(
                TMTestReport.share_token == token,
                TMTestReport.status == "published",
                TMTestReport.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar_one_or_none()
    if rep is None:
        raise HTTPException(status_code=404, detail="分享链接不存在或已被吊销")
    if rep.share_expires_at and rep.share_expires_at < datetime.now(timezone.utc):
        raise HTTPException(status_code=410, detail="该分享链接已过期")
    return rep


def _client_ip(request: Request) -> str:
    # 仅信任直连内网/容器反代（Docker 网段或本机）传入的 X-Real-IP / X-Forwarded-For，防公网伪造头绕过限流
    peer = request.client.host if request.client else "unknown"
    if peer in ("127.0.0.1", "::1") or peer.startswith(("172.", "10.", "192.168.")):
        real_ip = request.headers.get("x-real-ip")
        if real_ip:
            return real_ip.strip()
        fwd = request.headers.get("x-forwarded-for")
        if fwd:
            return fwd.split(",")[-1].strip()
    return peer


SHARE_TOKEN_MAX_ATTEMPTS = 15


@public_router.get("/{token}")
async def get_public_shared_report(
    token: str,
    db: AsyncSession = Depends(get_async_session),
):
    """免登录只读访问受控脱敏报告（若设有口令仅返回元信息并要求校验口令）"""
    rep = await _load_valid_shared_report(db, token)
    if rep.share_passcode_hash:
        return {
            "requires_passcode": True,
            "report_code": rep.report_code,
            "title": rep.title,
            "published_at": rep.published_at.isoformat() if rep.published_at else None,
        }
    return sanitize_report_for_public(rep)


@public_router.post("/{token}/verify")
async def verify_public_shared_report(
    token: str,
    req: PublicShareVerifyReq,
    request: Request,
    db: AsyncSession = Depends(get_async_session),
):
    """校验分享口令（Redis IP+Token 5 次失败 + Token 全局 15 次失败锁定 15 分钟，Redis 故障闭锁）"""
    rep = await _load_valid_shared_report(db, token)
    if not rep.share_passcode_hash:
        return sanitize_report_for_public(rep)

    if not redis_client:
        raise HTTPException(status_code=503, detail="限流服务暂不可用，请稍后重试")

    rl_ip_key = f"tm:share_rl:{token}:{_client_ip(request)}"
    rl_tok_key = f"tm:share_rl_tok:{token}"
    try:
        ip_attempts = int((await redis_client.get(rl_ip_key)) or 0)
        tok_attempts = int((await redis_client.get(rl_tok_key)) or 0)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="限流服务暂不可用，请稍后重试") from exc

    if ip_attempts >= SHARE_MAX_ATTEMPTS or tok_attempts >= SHARE_TOKEN_MAX_ATTEMPTS:
        raise HTTPException(status_code=429, detail="访问口令连续输错次数过多，请 15 分钟后再试")

    if not verify_password(req.passcode.strip(), rep.share_passcode_hash):
        try:
            c1 = await redis_client.incr(rl_ip_key)
            if int(c1) == 1:
                await redis_client.expire(rl_ip_key, SHARE_LOCKOUT_SECONDS)
            c2 = await redis_client.incr(rl_tok_key)
            if int(c2) == 1:
                await redis_client.expire(rl_tok_key, SHARE_LOCKOUT_SECONDS)
        except Exception:
            pass
        remain = max(SHARE_MAX_ATTEMPTS - (ip_attempts + 1), 0)
        raise HTTPException(status_code=403, detail=f"访问口令错误（剩余尝试次数：{remain}）")

    try:
        await redis_client.delete(rl_ip_key)
    except Exception:
        pass
    return sanitize_report_for_public(rep)
