"""
产研测同频闭环全流程双项目模拟造数与自验证脚本（持久化保留测试数据供前端直观体验与检视）

创建的完整数据集（幂等：仅对本脚本专属编码 demo-nebula-v3 / demo-tianshu-v22 清理重建，绝不触碰任何用户既有数据）：
1. 全局未立项公共需求池（2 条 project_id=None 的预研需求）；
2. 项目 A【演示A·多端敏捷】星云智能终端 App & 云端 v3.0（scrum 模式 · 绿灯准出态）：
   - 8 个阶段节点（含已锁基线、R1 全量测试已实例化结轮 100%、R2 回归复测已实例化结轮 100%、R3 规划待实例化 16h）；
   - 2 个版本（v3.0.0 门禁全绿待发布 / v3.1.0 下期规划）；
   - 2 个敏捷迭代（Sprint 1 已完成沉淀速率、Sprint 2 进行中含冻结承诺 + 1 条基线后插单 Scope Creep）；
   - 5 条业务需求 + 8 条研发任务(dev) + 3 条测试准备任务(test)；
   - 10 条关联需求的结构化多端用例 + 2 张开发自测单（1 已验收通过 + 1 待验收）；
   - 测试计划 TP（R1: 10条中 8过 2败；R2: 针对 2条失败复测全过 + 2条回归通过 -> 验证去重最终通过率 10/10 = 100.0%！）；
   - 3 条闭环缺陷（均已关闭）+ 1 份已签发发布质量报告（建议放行 go）+ RAID 决策台账 + Weekly Pulse 周报脉冲。
3. 项目 B【演示B·强门禁预警】天枢工业网关固件与控制台 v2.2（milestone 模式 · 红灯多维风险预警态）：
   - 6 个阶段节点（已锁基线、协议研发节点逾期 4 天、联调提测节点挤压第一轮测试窗口 3 天、第一轮联调测试已实例化执行率 62.5% 动态驱动节点进度 62%、第二轮压测回归节点「规划待实例化 · 预估 32h」）；
   - 版本 v2.2.0-RC1（质量门禁软阻断红灯：1 条 P0 未关 + 去重通过率 60% 未达 95%）；
   - 1 个燃尽滞后的进行中冲刺 Sprint 22-A；
   - 4 条需求（3 条已提测 testing，测试计划仅覆盖 2 条，故意留 1 条已提测需求未覆盖触发顶部橙色防漏测预警！）+ 6 条研发任务 + 2 条测试任务；
   - 8 条用例 + R1 执行中轮次（3 过 / 1 败 / 1 阻 / 3 未执行 -> 驱动测试人员热力图待测负载）；
   - 3 条未关闭缺陷（含 1 条 P0 致命缺陷、1 条 P1 严重缺陷）+ 1 条逾期高优 RAID 阻塞风险；
   - 跨项目阻塞依赖：天枢工业网关 v2.2 -> blocks -> 星云智能终端 v3.0（在组合路线图中直观呈现）。
"""

from __future__ import annotations

import asyncio
import os
import sys
import uuid
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import delete, select
from sqlalchemy.orm import selectinload

import app.models  # noqa: F401
from app.core.database import async_session_factory
from app.modules.registry_bootstrap import register_all_modules
from app.models.case_execution import CaseExecutionRecord
from app.models.execution_suite import ExecutionSuite
from app.models.project import Project, ProjectPriority, ProjectStatus
from app.models.suite_case import SuiteCase
from app.models.test_case import CasePriority, TestCase
from app.models.user import User
from app.models.version import Version
from app.modules.projects.models import (
    ProjectActivity,
    ProjectMember,
    ProjectMilestone,
    ProjectRisk,
    ProjectSprint,
    ProjectStatusUpdate,
)
from app.modules.projects.service import (
    build_project_master_plan,
    evaluate_version_release_gate,
    refresh_project_metrics_cache,
    sync_legacy_leads_from_members,
)
from app.modules.test_management.api.execution_suites import _build_snapshot_fields, _next_suite_id
from app.modules.test_management.facade import (
    compute_deduped_latest_statistics,
    compute_suites_statistics_batch,
    get_version_test_gate_metrics,
)
from app.models.case_config import CaseModuleConfig as TMCaseModule
from app.modules.test_management.models import (
    TMSelfTest,
    TMSelfTestItem,
    TMTestPlan,
    TMTestReport,
)
from app.modules.test_management.service import next_atomic_seq
from app.modules.work_items.defects.models import Defect, DefectState
from app.modules.work_items.facade import (
    create_link,
    get_plan_requirements_coverage,
    get_project_req_task_summary,
)
from app.modules.work_items.shared.link_models import WorkItemLink
from app.modules.work_items.shared.req_task_models import (
    WIComment,
    WIHistory,
    WIRequirement,
    WIRequirementChange,
    WITask,
    WIWorklog,
    next_wi_seq,
)

DEMO_CODES = ("demo-nebula-v3", "demo-tianshu-v22")
DEMO_BACKLOG_PREFIX = "[预研池演示]"


def dt_utc(d: date, h: int = 10) -> datetime:
    return datetime.combine(d, time(h, 0, 0), tzinfo=timezone.utc)


async def cleanup_previous_demo(db, tenant_id: uuid.UUID) -> None:
    """仅幂等清理本脚本创建的 2 个演示项目及预研池演示需求，绝不删除任何用户业务数据"""
    old_projs = list(
        (
            await db.execute(
                select(Project)
                .where(Project.tenant_id == tenant_id, Project.code.in_(DEMO_CODES))
                .options(
                    selectinload(Project.project_managers),
                    selectinload(Project.product_owners),
                    selectinload(Project.dev_leads),
                    selectinload(Project.test_leads),
                )
            )
        )
        .scalars()
        .all()
    )
    if old_projs:
        pids = [p.id for p in old_projs]
        pid_strs = [str(p).lower() for p in pids]
        old_suites = list(
            (await db.execute(select(ExecutionSuite.id).where(ExecutionSuite.project_id.in_(pids)))).scalars().all()
        )
        if old_suites:
            await db.execute(delete(CaseExecutionRecord).where(CaseExecutionRecord.suite_id.in_(old_suites)))
            await db.execute(delete(SuiteCase).where(SuiteCase.suite_id.in_(old_suites)))
            for s_obj in (
                await db.execute(select(ExecutionSuite).where(ExecutionSuite.id.in_(old_suites)))
            ).scalars().all():
                s_obj.versions = []
            await db.flush()
            await db.execute(delete(ExecutionSuite).where(ExecutionSuite.id.in_(old_suites)))

        old_sts = list(
            (await db.execute(select(TMSelfTest.id).where(TMSelfTest.project_id.in_(pids)))).scalars().all()
        )
        if old_sts:
            await db.execute(delete(TMSelfTestItem).where(TMSelfTestItem.self_test_id.in_(old_sts)))
            await db.execute(delete(TMSelfTest).where(TMSelfTest.id.in_(old_sts)))

        await db.execute(delete(TMTestReport).where(TMTestReport.project_id.in_(pids)))
        await db.execute(delete(TMTestPlan).where(TMTestPlan.project_id.in_(pids)))
        await db.execute(delete(TestCase).where(TestCase.project_id.in_(pids)))
        await db.execute(delete(TMCaseModule).where(TMCaseModule.project_id.in_(pids)))
        await db.execute(delete(Defect).where(Defect.project_id.in_(pids)))
        await db.execute(delete(WIWorklog).where(WIWorklog.project_id.in_(pids)))
        await db.execute(delete(WIRequirementChange).where(WIRequirementChange.project_id.in_(pids)))
        await db.execute(delete(WIHistory).where(WIHistory.project_id.in_(pids)))
        await db.execute(delete(WIComment).where(WIComment.project_id.in_(pids)))
        await db.execute(delete(WITask).where(WITask.project_id.in_(pids)))
        await db.execute(delete(WIRequirement).where(WIRequirement.project_id.in_(pids)))
        await db.execute(
            delete(WorkItemLink).where(
                WorkItemLink.tenant_id == tenant_id,
                WorkItemLink.source_id.in_(pid_strs) | WorkItemLink.target_id.in_(pid_strs),
            )
        )
        await db.execute(delete(ProjectStatusUpdate).where(ProjectStatusUpdate.project_id.in_(pids)))
        await db.execute(delete(ProjectRisk).where(ProjectRisk.project_id.in_(pids)))
        await db.execute(delete(ProjectActivity).where(ProjectActivity.project_id.in_(pids)))
        await db.execute(delete(ProjectSprint).where(ProjectSprint.project_id.in_(pids)))
        await db.execute(delete(ProjectMilestone).where(ProjectMilestone.project_id.in_(pids)))
        await db.execute(delete(ProjectMember).where(ProjectMember.project_id.in_(pids)))
        await db.execute(delete(Version).where(Version.project_id.in_(pids)))
        for p in old_projs:
            p.project_managers = []
            p.product_owners = []
            p.dev_leads = []
            p.test_leads = []
        await db.flush()
        await db.execute(delete(Project).where(Project.id.in_(pids)))

    await db.execute(
        delete(WIRequirement).where(
            WIRequirement.tenant_id == tenant_id,
            WIRequirement.project_id.is_(None),
            WIRequirement.title.like(f"{DEMO_BACKLOG_PREFIX}%"),
        )
    )
    await db.flush()


async def main() -> None:
    register_all_modules()
    today = date.today()
    async with async_session_factory() as db:
        # 1. 选取当前主租户与活跃用户（优先 admin 所在租户）
        admin_user = (
            await db.execute(
                select(User).where(User.is_active.is_(True)).order_by(User.is_superuser.desc(), User.created_at.asc())
            )
        ).scalars().first()
        if not admin_user:
            raise RuntimeError("数据库中未找到活跃用户")

        tid = admin_user.tenant_id
        tenant_users = list(
            (
                await db.execute(
                    select(User).where(User.tenant_id == tid, User.is_active.is_(True)).order_by(User.created_at.asc())
                )
            )
            .scalars()
            .all()
        )
        pm_user = admin_user
        dev_user = tenant_users[1 % len(tenant_users)]
        dev2_user = tenant_users[2 % len(tenant_users)]
        qa_user = tenant_users[3 % len(tenant_users)]

        # 读取租户缺陷已关闭状态名与开放状态名
        d_states = list(
            (await db.execute(select(DefectState).where(DefectState.tenant_id == tid))).scalars().all()
        )
        closed_state_name = next((s.name for s in d_states if s.is_closed), "已关闭")
        open_state_name = next((s.name for s in d_states if not s.is_closed and s.name in ("处理中", "新建")), "处理中")

        await cleanup_previous_demo(db, tid)

        # =========================================================================
        # 0. 全局未立项公共需求池（2 条 project_id=None，验证立项前需求先行入池）
        # =========================================================================
        for title, prio, pts in [
            (f"{DEMO_BACKLOG_PREFIX} AI 跨端崩溃日志实时聚类与自动建单评估", "P1", 24.0),
            (f"{DEMO_BACKLOG_PREFIX} 海外多语言离线语音包热更新调研", "P2", 16.0),
        ]:
            db.add(
                WIRequirement(
                    tenant_id=tid,
                    seq=await next_wi_seq(db, "seq_wi_requirements_seq"),
                    project_id=None,
                    title=title,
                    description="产品早期探索需求，尚未立项归属具体项目，评审通过后可在抽屉一键划入目标项目。",
                    req_type="feature",
                    priority=prio,
                    status="reviewing",
                    owner_id=pm_user.id,
                    story_points=pts,
                    platform_tags=["web", "android", "ios"],
                    created_by_id=pm_user.id,
                    updated_by_id=pm_user.id,
                )
            )

        # =========================================================================
        # 1. 项目 A：【演示A·多端敏捷】星云智能终端 App & 云端 v3.0（绿灯全闭环准出态）
        # =========================================================================
        proj_a = Project(
            tenant_id=tid,
            name="【演示A·多端敏捷】星云智能终端 App & 云端 v3.0",
            code="demo-nebula-v3",
            description="Scrum 双周迭代 + 多端融合阶段里程碑标杆演示：完整覆盖需求拆解、研发/测试双轨任务、自测准入、第一轮失败与第二轮复测去重 100% 绿灯准出、第三轮规划待实例化。",
            status=ProjectStatus.IN_PROGRESS,
            priority=ProjectPriority.P0,
            management_mode="scrum",
            visibility="open",
            product_module="智能终端事业群",
            product_category="App + Cloud",
            owner_id=pm_user.id,
            planned_start_date=today - timedelta(days=20),
            planned_end_date=today + timedelta(days=5),
            baseline_end_date=today + timedelta(days=5),
            baseline_locked_at=dt_utc(today - timedelta(days=18)),
            actual_start_date=today - timedelta(days=20),
            start_date=(today - timedelta(days=20)).isoformat(),
            end_date=(today + timedelta(days=5)).isoformat(),
            is_reviewed=True,
            created_by_id=pm_user.id,
            project_managers=[],
            product_owners=[],
            dev_leads=[],
            test_leads=[],
        )
        db.add(proj_a)
        await db.flush()

        for idx_u, (u, role, titles) in enumerate(
            [
                (pm_user, "project_owner", ["pm", "po"]),
                (dev_user, "member", ["dev_lead"]),
                (dev2_user, "member", []),
                (qa_user, "project_admin", ["test_lead"]),
            ]
        ):
            if any(x.id == u.id for x, _, _ in [(pm_user, "", []), (dev_user, "", []), (dev2_user, "", []), (qa_user, "", [])][:idx_u]):
                continue
            db.add(ProjectMember(tenant_id=tid, project_id=proj_a.id, user_id=u.id, role=role, titles=titles, added_by_id=pm_user.id))
        await db.flush()
        await sync_legacy_leads_from_members(db, proj_a)

        ver_a30 = Version(
            tenant_id=tid,
            project_id=proj_a.id,
            version_number="v3.0.0",
            version_name="星云年度多端融合旗舰版",
            product_name="星云终端+云平台",
            status="in_progress",
            target_release_date=today + timedelta(days=5),
            baseline_release_date=today + timedelta(days=5),
            git_tag="release/v3.0.0-rc2",
            pm_id=pm_user.id,
            dev_lead_id=dev_user.id,
            test_lead_id=qa_user.id,
            project_manager=pm_user.full_name or pm_user.username,
            dev_manager=dev_user.full_name or dev_user.username,
            test_manager=qa_user.full_name or qa_user.username,
            release_checklist=[
                {"id": "chk_a1", "title": "数据库迁移 v91 与回滚预案演练通过", "required": True, "done": True},
                {"id": "chk_a2", "title": "多端 P0/P1 缺陷全部清零并完成回归复测", "required": True, "done": True},
                {"id": "chk_a3", "title": "Release Notes 发布说明已审定", "required": False, "done": True},
            ],
            created_by_id=pm_user.id,
        )
        ver_a31 = Version(
            tenant_id=tid,
            project_id=proj_a.id,
            version_number="v3.1.0",
            version_name="春节OTA增强体验版（下期规划）",
            product_name="星云终端",
            status="new",
            target_release_date=today + timedelta(days=26),
            pm_id=pm_user.id,
            project_manager=pm_user.full_name or pm_user.username,
            created_by_id=pm_user.id,
        )
        db.add_all([ver_a30, ver_a31])
        await db.flush()

        # 项目 A 8 个 DAG 阶段里程碑（含第一轮测试、第二轮回归、第三轮发版前冒烟待实例化）
        ms_a_specs = [
            ("需求评审与基线锁定", "prd_review", None, ["all"], -20, -18, "completed", None, pm_user.id, []),
            ("多端架构与接口契约定稿", "tech_design", None, ["backend", "web", "android", "ios"], -17, -16, "completed", None, dev_user.id, [0]),
            ("云端微服务与支付网关研发", "dev", "多端并行研发", ["backend", "api"], -15, -7, "completed", 48.0, dev_user.id, [1]),
            ("App(Android/iOS)与Web控制台研发", "dev", "多端并行研发", ["web", "android", "ios"], -15, -7, "completed", 56.0, dev2_user.id, [1]),
            ("全链路联调与研发自测准入", "submit_test", None, ["all"], -6, -5, "completed", 16.0, dev_user.id, [2, 3]),
            ("第一轮全量多端功能测试", "qa_regression", None, ["web", "android", "ios", "api"], -4, -2, "completed", 32.0, qa_user.id, [4]),
            ("第二轮缺陷复测与回归验证", "qa_regression", None, ["web", "android", "ios"], -1, 1, "completed", 20.0, qa_user.id, [5]),
            ("第三轮发版前线上灰度冒烟（待实例化）", "qa_regression", None, ["web", "android", "ios"], 2, 3, "pending", 16.0, qa_user.id, [6]),
            ("封板签发与正式发版", "release", None, ["all"], 4, 5, "in_progress", 8.0, pm_user.id, [7]),
        ]
        ms_a_objs: list[ProjectMilestone] = []
        for idx, (mname, stype, pgrp, ptags, d_s, d_e, mst, phrs, oid, _) in enumerate(ms_a_specs):
            p_start = today + timedelta(days=d_s)
            p_end = today + timedelta(days=d_e)
            m_obj = ProjectMilestone(
                tenant_id=tid,
                project_id=proj_a.id,
                version_id=ver_a30.id,
                name=mname,
                stage_type=stype,
                parallel_group=pgrp,
                platform_tags=ptags,
                status=mst,
                owner_id=oid,
                planned_start=p_start,
                planned_end=p_end,
                baseline_end=p_end,
                planned_hours=phrs,
                actual_start=p_start if mst in ("completed", "in_progress") else None,
                actual_end=p_end if mst == "completed" else None,
                sort_order=idx * 10,
                checklist_json=[{"id": f"ca_{idx}", "title": f"{mname}交付物确认", "required": True, "done": mst == "completed"}],
                created_by_id=pm_user.id,
            )
            db.add(m_obj)
            ms_a_objs.append(m_obj)
        await db.flush()
        for idx, spec in enumerate(ms_a_specs):
            deps = [str(ms_a_objs[d].id) for d in spec[9]]
            if deps:
                ms_a_objs[idx].depends_on_ids = deps

        # 项目 A 2 个 Sprint
        sp_a1 = ProjectSprint(
            tenant_id=tid,
            project_id=proj_a.id,
            version_id=ver_a30.id,
            name="Sprint 1 · 蓝牙极速配网与云端鉴权底座",
            goal="完成蓝牙 BLE 5.0 秒级配网协议与 OAuth2 双Token刷新机制",
            status="completed",
            start_date=today - timedelta(days=20),
            end_date=today - timedelta(days=10),
            started_at=dt_utc(today - timedelta(days=20)),
            closed_at=dt_utc(today - timedelta(days=10), 18),
            capacity_points=80,
            summary_snapshot_json={"committed_points": 44.0, "total_points": 44.0, "completed_points": 44.0, "added_points": 0.0, "completion_rate": 100.0},
            created_by_id=pm_user.id,
        )
        sp_a2 = ProjectSprint(
            tenant_id=tid,
            project_id=proj_a.id,
            version_id=ver_a30.id,
            name="Sprint 2 · 跨端订单支付与AI语音助手联调",
            goal="打通 App/Web 统一收银台并完成两轮多端联调回归清零",
            status="active",
            start_date=today - timedelta(days=9),
            end_date=today + timedelta(days=2),
            started_at=dt_utc(today - timedelta(days=9)),
            capacity_points=100,
            created_by_id=pm_user.id,
        )
        db.add_all([sp_a1, sp_a2])
        await db.flush()

        # 项目 A 5 条需求（4 条 v3.0.0 核心需求 + 1 条基线后插单需求，工作量统一为小时 h）
        req_a_specs = [
            ("BLE 5.0 智能设备一键极速配网与断线自愈", "P0", "accepted", sp_a1.id, ms_a_objs[3].id, ver_a30.id, 44.0, False, ["android", "ios", "backend"]),
            ("统一多端会员订阅收银台（微信/支付宝/Apple Pay）", "P0", "accepted", sp_a2.id, ms_a_objs[2].id, ver_a30.id, 46.0, False, ["web", "android", "ios", "api"]),
            ("Web 运营控制台实时设备在线遥测大屏", "P1", "testing", sp_a2.id, ms_a_objs[3].id, ver_a30.id, 14.0, False, ["web", "backend"]),
            ("【基线后插单】设备固件静默差分升级防变砖校验", "P1", "testing", sp_a2.id, ms_a_objs[4].id, ver_a30.id, 16.0, True, ["android", "backend"]),
            ("v3.1 家庭多成员设备共享细粒度权限模型", "P2", "ready", None, None, ver_a31.id, 24.0, False, ["web", "android", "ios"]),
        ]
        reqs_a: list[WIRequirement] = []
        for rtitle, prio, rst, spid, msid, vid, pts, is_sc, ptags in req_a_specs:
            r_obj = WIRequirement(
                tenant_id=tid,
                seq=await next_wi_seq(db, "seq_wi_requirements_seq"),
                project_id=proj_a.id,
                version_id=vid,
                sprint_id=spid,
                milestone_id=msid,
                title=rtitle,
                description=f"{rtitle} —— 验收标准：多端联调无阻断缺陷、接口响应 P95 < 200ms。",
                priority=prio,
                status=rst,
                owner_id=pm_user.id,
                dev_owner_id=dev_user.id,
                qa_owner_id=qa_user.id,
                story_points=pts,
                planned_start=today - timedelta(days=15),
                planned_end=today - timedelta(days=5),
                actual_end=today - timedelta(days=1) if rst == "accepted" else None,
                platform_tags=ptags,
                tags=["核心版本", "多端联调"] if not is_sc else ["基线变更", "安全校验"],
                source="customer" if is_sc else "product_plan",
                business_value="high" if prio == "P0" else "medium",
                review_status="approved",
                reviewed_by_id=pm_user.id,
                reviewed_at=dt_utc(today - timedelta(days=16)),
                review_note="需求边界与多端验收标准已评审定稿。",
                acceptance_criteria=[
                    {"id": f"ac_{prio}_1", "title": "多端主流程联调通过且状态实时同步", "done": rst in ("accepted", "testing")},
                    {"id": f"ac_{prio}_2", "title": "异常弱网/重试兜底逻辑覆盖且接口 P95 < 200ms", "done": rst == "accepted"},
                ],
                spec_version=2 if is_sc else 1,
                change_count=1 if is_sc else 0,
                is_scope_change=is_sc,
                created_by_id=pm_user.id,
                updated_by_id=pm_user.id,
            )
            db.add(r_obj)
            reqs_a.append(r_obj)
        await db.flush()

        # 为项目 A 的插单需求 reqs_a[3] 补全一条已生效的正式需求变更记录（CR-v2）及历史审计
        db.add(
            WIRequirementChange(
                tenant_id=tid,
                project_id=proj_a.id,
                requirement_id=reqs_a[3].id,
                change_version=2,
                change_type="scope",
                reason="硬件安全评审要求差分升级包必须追加端云双签名 SHA256 校验，防止弱网篡改变砖",
                impact_summary="新增后端签名与端侧校验共 6h，补充 2 条异常用例",
                impact_hours=6.0,
                impact_days=1,
                before_snapshot={
                    "title": "设备固件静默差分升级基础校验",
                    "priority": "P2",
                    "estimate_hours": 10.0,
                    "planned_end": (today - timedelta(days=6)).isoformat(),
                },
                after_snapshot={
                    "title": reqs_a[3].title,
                    "priority": "P1",
                    "estimate_hours": 16.0,
                    "planned_end": (today - timedelta(days=5)).isoformat(),
                },
                status="approved",
                proposer_id=pm_user.id,
                approver_id=dev_user.id,
                approved_at=dt_utc(today - timedelta(days=6), 14),
                approve_note="方案清晰，已在 Sprint 2 吸收消化",
            )
        )
        db.add(
            WIHistory(
                tenant_id=tid,
                project_id=proj_a.id,
                entity_type="requirement",
                entity_id=reqs_a[3].id,
                operator_id=pm_user.id,
                action_type="req_change",
                summary="需求变更 CR-v2（范围变更）已生效，规格升至 v2：追加端云双签名 SHA256 校验",
            )
        )

        # 项目 A 研发任务（8 条 dev）+ 测试准备任务（3 条 test）
        task_a_specs = [
            (reqs_a[0], "[后端服务] BLE 配网 ECDH 密钥交换与设备绑定接口", "dev", "backend", "done", 12.0, 3.0, dev_user.id, sp_a1.id, ms_a_objs[2].id),
            (reqs_a[0], "[Android] 蓝牙扫描防抖与断线指数退避重连实现", "dev", "android", "done", 14.0, 3.0, dev2_user.id, sp_a1.id, ms_a_objs[3].id),
            (reqs_a[0], "[iOS] CoreBluetooth 后台配网状态同步适配", "dev", "ios", "done", 12.0, 2.0, dev2_user.id, sp_a1.id, ms_a_objs[3].id),
            (reqs_a[0], "[测试准备] 蓝牙弱信号与断电重连测试用例设计与屏蔽箱准备", "test", "qa", "done", 6.0, 2.0, qa_user.id, sp_a1.id, ms_a_objs[4].id),
            (reqs_a[1], "[后端服务] 统一收银台幂等下单与异步回调签名验签", "dev", "api", "done", 16.0, 4.0, dev_user.id, sp_a2.id, ms_a_objs[2].id),
            (reqs_a[1], "[Web 前端] 扫码支付轮询状态机与订单凭证导出", "dev", "web", "done", 10.0, 2.0, dev2_user.id, sp_a2.id, ms_a_objs[3].id),
            (reqs_a[1], "[Android/iOS] 原生支付 SDK 唤起与取消兜底处理", "dev", "android", "done", 12.0, 2.0, dev2_user.id, sp_a2.id, ms_a_objs[3].id),
            (reqs_a[1], "[测试准备] 三端支付沙箱账号矩阵与幂等并发回归脚本编写", "test", "qa", "done", 8.0, 2.0, qa_user.id, sp_a2.id, ms_a_objs[4].id),
            (reqs_a[2], "[后端+Web] WebSocket 设备实时遥测推送与 ECharts 大屏", "dev", "web", "done", 14.0, 3.0, dev_user.id, sp_a2.id, ms_a_objs[3].id),
            (reqs_a[3], "[后端+端侧] 固件差分包 SHA256 双重校验与回滚保护", "dev", "backend", "done", 10.0, 3.0, dev_user.id, sp_a2.id, ms_a_objs[4].id),
            (reqs_a[3], "[测试准备] 差分包断网/低电量异常注入测试方案与用例", "test", "qa", "done", 6.0, 1.0, qa_user.id, sp_a2.id, ms_a_objs[4].id),
        ]
        tasks_a: list[WITask] = []
        for pr, ttitle, ttype, ptag, tst, hrs, pts, aid, spid, msid in task_a_specs:
            tk = WITask(
                tenant_id=tid,
                seq=await next_wi_seq(db, "seq_wi_tasks_seq"),
                project_id=proj_a.id,
                requirement_id=pr.id,
                version_id=pr.version_id,
                sprint_id=spid,
                milestone_id=msid,
                title=ttitle,
                task_type=ttype,
                priority=pr.priority,
                status=tst,
                platform_tag=ptag,
                assignee_id=aid,
                reporter_id=pm_user.id,
                estimate_hours=hrs,
                actual_hours=hrs,
                story_points=hrs,
                checklist_json=[
                    {"id": "ck1", "title": "接口契约与错误码对齐", "done": tst == "done"},
                    {"id": "ck2", "title": "核心边界单元测试与自测通过", "done": tst == "done"},
                ],
                branch_name=f"feat/nebula-{ptag}-{len(tasks_a) + 1}",
                pr_url=f"https://github.com/ttaono1/NovaDevPlatform/pull/{101 + len(tasks_a)}",
                planned_start=today - timedelta(days=14),
                planned_end=today - timedelta(days=5),
                completed_at=dt_utc(today - timedelta(days=5)) if tst == "done" else None,
                created_by_id=pm_user.id,
                updated_by_id=pm_user.id,
            )
            db.add(tk)
            tasks_a.append(tk)
        await db.flush()

        # 为项目 A 首条收银台任务补充每日工时登记明细与 3 级评论示例
        db.add_all([
            WIWorklog(tenant_id=tid, project_id=proj_a.id, task_id=tasks_a[4].id, user_id=dev_user.id, work_date=today - timedelta(days=7), hours=8.0, note="完成收银台幂等订单表与支付回调验签"),
            WIWorklog(tenant_id=tid, project_id=proj_a.id, task_id=tasks_a[4].id, user_id=dev_user.id, work_date=today - timedelta(days=6), hours=8.0, note="完成三端沙箱联调与并发重放压测"),
        ])
        cm_root = WIComment(
            tenant_id=tid,
            project_id=proj_a.id,
            entity_type="requirement",
            entity_id=reqs_a[1].id,
            author_id=pm_user.id,
            content="<p>请研发与测试确认 Apple Pay 沙箱续费回调的超时重试策略。</p>",
            mentioned_user_ids=[str(dev_user.id), str(qa_user.id)],
        )
        db.add(cm_root)
        await db.flush()
        cm_l2 = WIComment(
            tenant_id=tid,
            project_id=proj_a.id,
            entity_type="requirement",
            entity_id=reqs_a[1].id,
            parent_id=cm_root.id,
            author_id=dev_user.id,
            content="<p>已接入指数退避 3 次重试与幂等订单号锁，并发重放安全。</p>",
            mentioned_user_ids=[str(pm_user.id)],
        )
        db.add(cm_l2)
        await db.flush()
        db.add(
            WIComment(
                tenant_id=tid,
                project_id=proj_a.id,
                entity_type="requirement",
                entity_id=reqs_a[1].id,
                parent_id=cm_l2.id,
                author_id=qa_user.id,
                content="<p>R2 复测 10 次并发回调已 100% 验证通过。</p>",
                mentioned_user_ids=[],
            )
        )

        # 冻结 Sprint 2 初始承诺范围（把插单需求 reqs_a[3] 及其子任务排除在初始承诺之外，真实呈现 Scope Creep +16h！）
        committed_tasks_s2 = [t for t in tasks_a if t.sprint_id == sp_a2.id and t.requirement_id != reqs_a[3].id]
        sp_a2.committed_scope_json = {
            "frozen_at": dt_utc(today - timedelta(days=9)).isoformat(),
            "committed_points": sum(float(t.estimate_hours or 0) for t in committed_tasks_s2),
            "item_keys": [f"task:{t.id}" for t in committed_tasks_s2],
            "req_ids": [str(reqs_a[1].id), str(reqs_a[2].id)],
        }

        # 项目 A 用例模块 + 10 条关联需求的测试用例
        mod_a_ble = TMCaseModule(tenant_id=tid, project_id=proj_a.id, module_name="智能配网与OTA", sort_order=10)
        mod_a_pay = TMCaseModule(tenant_id=tid, project_id=proj_a.id, module_name="多端会员收银台", sort_order=20)
        mod_a_dash = TMCaseModule(tenant_id=tid, project_id=proj_a.id, module_name="Web遥测控制台", sort_order=30)
        db.add_all([mod_a_ble, mod_a_pay, mod_a_dash])
        await db.flush()

        case_a_specs = [
            ("TC-NEB-001", "Android 蓝牙首次发现设备并完成一键极速配网", reqs_a[0], mod_a_ble, CasePriority.P0, ["android"]),
            ("TC-NEB-002", "iOS 后台切前台后 BLE 配网会话自动恢复", reqs_a[0], mod_a_ble, CasePriority.P0, ["ios"]),
            ("TC-NEB-003", "路由器重启后设备 15 秒内指数退避自动重连云端", reqs_a[0], mod_a_ble, CasePriority.P1, ["android", "backend"]),
            ("TC-NEB-004", "Web 端微信扫码购买年度会员并实时解锁权益", reqs_a[1], mod_a_pay, CasePriority.P0, ["web", "api"]),
            ("TC-NEB-005", "支付回调并发重放 10 次时订单幂等不重复扣款发货", reqs_a[1], mod_a_pay, CasePriority.P0, ["api"]),
            ("TC-NEB-006", "App 端唤起支付宝后中途取消返回收银台状态无卡死", reqs_a[1], mod_a_pay, CasePriority.P1, ["android", "ios"]),
            ("TC-NEB-007", "Apple Pay 沙箱续费凭证校验超时自动重试机制", reqs_a[1], mod_a_pay, CasePriority.P1, ["ios", "api"]),
            ("TC-NEB-008", "Web 遥测大屏 500 台在线设备心跳帧率稳定无内存泄漏", reqs_a[2], mod_a_dash, CasePriority.P1, ["web"]),
            ("TC-NEB-009", "固件差分升级包 SHA256 篡改时端侧拒绝刷写并安全回滚", reqs_a[3], mod_a_ble, CasePriority.P0, ["android", "backend"]),
            ("TC-NEB-010", "设备电量低于 20% 时拦截 OTA 升级并弹窗提示充电", reqs_a[3], mod_a_ble, CasePriority.P1, ["android", "ios"]),
        ]
        cases_a: list[TestCase] = []
        for cnum, ctitle, r_obj, mod_obj, cprio, cplats in case_a_specs:
            tc = TestCase(
                tenant_id=tid,
                project_id=proj_a.id,
                requirement_id=r_obj.id,
                module_id=mod_obj.id,
                module=mod_obj.module_name,
                case_number=cnum,
                title=ctitle,
                priority=cprio,
                status="active",
                review_status="approved",
                precondition="测试环境服务与沙箱网关正常运行，测试设备已注册在线。",
                steps="1. 进入目标功能入口发起核心操作；2. 观察多端状态同步与接口响应。",
                expected_result="状态流转准确、数据落库一致、无报错或异常卡顿。",
                steps_json=[
                    {"step_no": 1, "action": "发起目标业务操作并抓取日志", "expected": "请求返回 200 且端侧提示成功"},
                    {"step_no": 2, "action": "刷新管理后台核对云端状态", "expected": "云端与端侧状态 100% 一致"},
                ],
                case_type="功能测试",
                platforms=cplats,
                created_by_id=qa_user.id,
            )
            db.add(tc)
            cases_a.append(tc)
        await db.flush()

        # 项目 A 测试计划 + R1（8 过 2 败，已结轮）+ R2（针对 2 条失败复测通过 + 2 条核心回归通过，已结轮）
        plan_a = TMTestPlan(
            tenant_id=tid,
            seq=await next_atomic_seq(db, "seq_tm_test_plans_seq"),
            project_id=proj_a.id,
            version_ids=[str(ver_a30.id)],
            milestone_id=ms_a_objs[5].id,
            sprint_id=sp_a2.id,
            requirement_ids=[str(r.id) for r in reqs_a[:4]],
            estimated_hours=52.0,
            name="星云 v3.0 多端融合全量与回归测试计划",
            description="覆盖 v3.0 全部 4 项提测需求（含差分 OTA 基线变更需求），与项目阶段节点 R1/R2 双向绑定。",
            owner_id=qa_user.id,
            status="completed",
            require_self_test=True,
            start_at=dt_utc(today - timedelta(days=4), 9),
            end_at=dt_utc(today + timedelta(days=1), 18),
            actual_start_at=dt_utc(today - timedelta(days=4), 10),
            actual_end_at=dt_utc(today, 16),
            created_by_id=qa_user.id,
        )
        db.add(plan_a)
        await db.flush()

        # 开发自测单（1 张已验收通过，1 张已提测待验收）
        st_a1 = TMSelfTest(
            tenant_id=tid,
            seq=await next_atomic_seq(db, "seq_tm_self_tests_seq"),
            project_id=proj_a.id,
            plan_id=plan_a.id,
            version_id=ver_a30.id,
            requirement_ids=[str(reqs_a[0].id), str(reqs_a[1].id), str(reqs_a[2].id)],
            platform_type="mixed",
            delivery_artifact_json={"url": "https://staging-nebula.novadev.local", "apk_version": "3.0.0-build108"},
            name="星云 v3.0 主干需求多端联调提测准入单",
            status="accepted",
            assignee_ids=[str(dev_user.id)],
            build_ref="release/v3.0.0 #108",
            submitted_at=dt_utc(today - timedelta(days=5), 15),
            accepted_at=dt_utc(today - timedelta(days=5), 17),
            created_by_id=dev_user.id,
        )
        st_a2 = TMSelfTest(
            tenant_id=tid,
            seq=await next_atomic_seq(db, "seq_tm_self_tests_seq"),
            project_id=proj_a.id,
            plan_id=plan_a.id,
            version_id=ver_a30.id,
            requirement_ids=[str(reqs_a[3].id)],
            platform_type="android",
            delivery_artifact_json={"apk_version": "3.0.0-ota-hotfix112"},
            name="差分 OTA 防变砖插单需求补充自测单",
            status="accepted",
            assignee_ids=[str(dev_user.id)],
            build_ref="release/v3.0.0 #112",
            submitted_at=dt_utc(today - timedelta(days=2), 11),
            accepted_at=dt_utc(today - timedelta(days=2), 14),
            created_by_id=dev_user.id,
        )
        db.add_all([st_a1, st_a2])
        await db.flush()
        for idx_it, tc in enumerate(cases_a[:4], start=1):
            db.add(
                TMSelfTestItem(
                    tenant_id=tid,
                    self_test_id=st_a1.id,
                    case_id=tc.id,
                    sort_order=idx_it,
                    snap_title=tc.title,
                    snap_steps=tc.steps,
                    snap_expected=tc.expected_result,
                    snap_priority="P0",
                    result="pass",
                    executor_id=dev_user.id,
                    executed_at=dt_utc(today - timedelta(days=5), 14),
                )
            )

        # R1 轮次：10 条全量用例，其中 TC-NEB-006 与 TC-NEB-009 首轮失败（8 过 2 败 = 80%）
        suite_a_r1 = ExecutionSuite(
            tenant_id=tid,
            suite_id=await _next_suite_id(db),
            project_id=proj_a.id,
            plan_id=plan_a.id,
            milestone_id=ms_a_objs[5].id,
            sprint_id=sp_a2.id,
            requirement_ids=[str(r.id) for r in reqs_a[:4]],
            estimated_hours=32.0,
            round_no=1,
            suite_kind="full",
            platform_type="mixed",
            target_context_json={"platforms": ["web", "android", "ios", "api"], "build_ref": "v3.0.0-rc1 #108"},
            name="多端第一轮全量功能测试",
            status="closed",
            owner_id=qa_user.id,
            responsible_person_id=qa_user.id,
            start_at=dt_utc(today - timedelta(days=4), 9),
            end_at=dt_utc(today - timedelta(days=2), 18),
            actual_start_at=dt_utc(today - timedelta(days=4), 10),
            actual_end_at=dt_utc(today - timedelta(days=2), 17),
            closed_at=dt_utc(today - timedelta(days=2), 17),
            created_by_id=qa_user.id,
        )
        suite_a_r1.versions = [ver_a30]
        db.add(suite_a_r1)
        await db.flush()

        for idx_c, tc in enumerate(cases_a):
            st_res = "fail" if idx_c in (5, 8) else "pass"
            db.add(
                SuiteCase(
                    tenant_id=tid,
                    suite_id=suite_a_r1.id,
                    case_id=tc.id,
                    assignee_id=qa_user.id,
                    execution_status=st_res,
                    source="manual",
                    review_status="none",
                    **_build_snapshot_fields(tc),
                )
            )

        # R2 轮次：复测 R1 失败的 2 条 + 2 条核心支付/配网回归，4 条全部通过！
        suite_a_r2 = ExecutionSuite(
            tenant_id=tid,
            suite_id=await _next_suite_id(db),
            project_id=proj_a.id,
            plan_id=plan_a.id,
            milestone_id=ms_a_objs[6].id,
            sprint_id=sp_a2.id,
            requirement_ids=[str(reqs_a[1].id), str(reqs_a[3].id)],
            estimated_hours=20.0,
            round_no=2,
            suite_kind="regression",
            platform_type="mixed",
            parent_suite_id=suite_a_r1.id,
            target_context_json={"platforms": ["web", "android", "ios"], "build_ref": "v3.0.0-rc2 #115"},
            name="多端第二轮缺陷复测与核心回归",
            status="closed",
            owner_id=qa_user.id,
            responsible_person_id=qa_user.id,
            start_at=dt_utc(today - timedelta(days=1), 9),
            end_at=dt_utc(today + timedelta(days=1), 18),
            actual_start_at=dt_utc(today - timedelta(days=1), 10),
            actual_end_at=dt_utc(today, 16),
            closed_at=dt_utc(today, 16),
            created_by_id=qa_user.id,
        )
        suite_a_r2.versions = [ver_a30]
        db.add(suite_a_r2)
        await db.flush()

        for idx_c in (0, 4, 5, 8):
            tc = cases_a[idx_c]
            db.add(
                SuiteCase(
                    tenant_id=tid,
                    suite_id=suite_a_r2.id,
                    case_id=tc.id,
                    assignee_id=qa_user.id,
                    execution_status="pass",
                    source="manual",
                    review_status="none",
                    **_build_snapshot_fields(tc),
                )
            )

        # 回写项目 A 两个测试节点的 gate_binding_json（模拟一键实例化落盘结果）
        ms_a_objs[5].gate_binding_json = {
            "test_plan_id": str(plan_a.id),
            "test_plan_code": plan_a.plan_code,
            "suite_id": str(suite_a_r1.id),
            "suite_name": suite_a_r1.name,
            "round_no": 1,
        }
        ms_a_objs[6].gate_binding_json = {
            "test_plan_id": str(plan_a.id),
            "test_plan_code": plan_a.plan_code,
            "suite_id": str(suite_a_r2.id),
            "suite_name": suite_a_r2.name,
            "round_no": 2,
        }

        # 项目 A 3 条在 R1 发现并在 R2 复测关闭的缺陷（使 v3.0.0 质量门禁全绿！）
        for idx_d, (dnum, dtitle, dsev, req_ref) in enumerate(
            [
                (f"DTS{today.strftime('%Y%m%d')}801", "Android 唤起支付宝中途返回收银台偶发 Loading 遮罩未销毁", "P1", reqs_a[1]),
                (f"DTS{today.strftime('%Y%m%d')}802", "固件差分包 SHA256 校验失败后旧分区回滚标志位未重置", "P0", reqs_a[3]),
                (f"DTS{today.strftime('%Y%m%d')}803", "Web 遥测大屏暗色主题下离线设备徽章对比度偏低", "P2", reqs_a[2]),
            ]
        ):
            d_obj = Defect(
                tenant_id=tid,
                defect_num=dnum,
                project_id=proj_a.id,
                requirement_id=req_ref.id,
                sprint_id=sp_a2.id,
                milestone_id=ms_a_objs[5].id,
                affected_version_id=ver_a30.id,
                fix_version_id=ver_a30.id,
                title=dtitle,
                description="第一轮全量测试发现，已在 rc2 构建修复并通过第二轮回归验证。",
                severity=dsev,
                status=closed_state_name,
                root_cause="异常分支状态机未复位",
                fix_suggestion="补齐 finally 释放逻辑并增加单测覆盖",
                commit_records=f"fix(nebula): resolve {dnum} (#115)",
                reporter_id=qa_user.id,
                resolved_at=dt_utc(today - timedelta(days=1), 15),
            )
            d_obj.assignees = [dev_user]
            db.add(d_obj)

        # 项目 A 已签发测试质量报告（go 建议放行）+ RAID 决策 + Weekly Pulse
        rep_a = TMTestReport(
            tenant_id=tid,
            seq=await next_atomic_seq(db, "seq_tm_test_reports_seq"),
            project_id=proj_a.id,
            plan_id=plan_a.id,
            version_id=ver_a30.id,
            suite_ids=[str(suite_a_r1.id), str(suite_a_r2.id)],
            title="星云 v3.0.0 多端融合版本发布质量评估报告",
            status="published",
            release_decision="go",
            conclusion_md="### 签发结论：建议准予发布（GO）\n- 第一轮 10 条核心用例发现的 2 项缺陷（含 1 项 OTA P0）已在第二轮 100% 复测闭环；\n- 多轮次按用例去重最终通过率 **100.0%**，P0/P1 遗留缺陷 **0**。",
            published_at=dt_utc(today, 17),
            created_by_id=qa_user.id,
        )
        db.add(rep_a)
        db.add(
            ProjectRisk(
                tenant_id=tid,
                project_id=proj_a.id,
                item_type="decision",
                title="【架构决策】v3.0 差分 OTA 增加端云双签名防篡改校验",
                description="虽在基线锁定后新增 16h 工作量，但消除了弱网刷机变砖风险，已在 Sprint 2 按期消化。",
                level="medium",
                status="resolved",
                owner_id=dev_user.id,
                mitigation_plan="已在 R2 回归验证全绿通过",
                resolved_at=dt_utc(today),
                created_by_id=pm_user.id,
            )
        )

        # =========================================================================
        # 2. 项目 B：【演示B·强门禁预警】天枢工业网关固件与控制台 v2.2（红灯多维预警态）
        # =========================================================================
        proj_b = Project(
            tenant_id=tid,
            name="【演示B·强门禁预警】天枢工业网关固件与控制台 v2.2",
            code="demo-tianshu-v22",
            description="Milestone 强阶段门禁风险暴露演示：完整呈现研发节点逾期、联调提测挤压第一轮测试窗口冲突带、R1 执行率 62.5% 动态映射节点进度、第二轮规划待实例化(32h)、已提测需求漏覆盖预警与版本门禁软阻断。",
            status=ProjectStatus.IN_PROGRESS,
            priority=ProjectPriority.P0,
            management_mode="milestone",
            visibility="open",
            product_module="工业物联网产线",
            product_category="边缘网关固件 + Web",
            owner_id=pm_user.id,
            planned_start_date=today - timedelta(days=16),
            planned_end_date=today + timedelta(days=8),
            baseline_end_date=today + timedelta(days=6),
            baseline_locked_at=dt_utc(today - timedelta(days=15)),
            actual_start_date=today - timedelta(days=16),
            start_date=(today - timedelta(days=16)).isoformat(),
            end_date=(today + timedelta(days=8)).isoformat(),
            is_reviewed=True,
            created_by_id=pm_user.id,
            project_managers=[],
            product_owners=[],
            dev_leads=[],
            test_leads=[],
        )
        db.add(proj_b)
        await db.flush()

        for idx_u, (u, role, titles) in enumerate(
            [
                (pm_user, "project_owner", ["pm"]),
                (dev_user, "member", ["dev_lead"]),
                (qa_user, "project_admin", ["test_lead"]),
            ]
        ):
            if any(x.id == u.id for x, _, _ in [(pm_user, "", []), (dev_user, "", []), (qa_user, "", [])][:idx_u]):
                continue
            db.add(ProjectMember(tenant_id=tid, project_id=proj_b.id, user_id=u.id, role=role, titles=titles, added_by_id=pm_user.id))
        await db.flush()
        await sync_legacy_leads_from_members(db, proj_b)

        ver_b22 = Version(
            tenant_id=tid,
            project_id=proj_b.id,
            version_number="v2.2.0-RC1",
            version_name="天枢 Modbus/OPC-UA 边缘采集大版本",
            product_name="天枢工业网关",
            status="in_progress",
            target_release_date=today + timedelta(days=8),
            baseline_release_date=today + timedelta(days=6),
            git_tag="release/v2.2.0-rc1",
            pm_id=pm_user.id,
            dev_lead_id=dev_user.id,
            test_lead_id=qa_user.id,
            project_manager=pm_user.full_name or pm_user.username,
            dev_manager=dev_user.full_name or dev_user.username,
            test_manager=qa_user.full_name or qa_user.username,
            release_checklist=[
                {"id": "chk_b1", "title": "72小时高温老化压测零死机报告", "required": True, "done": False},
                {"id": "chk_b2", "title": "工业协议断网缓存补传验证完成", "required": True, "done": True},
            ],
            created_by_id=pm_user.id,
        )
        db.add(ver_b22)
        await db.flush()

        # 项目 B 6 个阶段里程碑：
        # - 节点 1 完成；
        # - 节点 2（Modbus/OPC-UA驱动研发）planned_end = today - 4（逾期 4 天 -> 红灯！）；
        # - 节点 3（软硬件联调提测）planned_end = today + 2，而节点 4 / 测试计划 planned_start = today - 1（挤压测试窗口 3 天 -> 红灯碰撞带！）；
        # - 节点 4（第一轮系统联调测试）绑定 R1（8 条用例已执行 5 条 = 62.5% -> 节点进度自动算为 62%！）；
        # - 节点 5（第二轮硬件兼容与压测回归）planned_hours = 32.0，未实例化（供用户点击「一键实例化测试计划/本轮执行」亲自体验！）。
        ms_b_specs = [
            ("立项评审与排期基线锁定", "kickoff", ["all"], -16, -14, "completed", None, pm_user.id, []),
            ("Modbus-TCP 与 OPC-UA 协议栈驱动研发", "dev", ["backend", "api"], -13, -4, "in_progress", 48.0, dev_user.id, [0]),
            ("软硬件联调与提测准入（延期挤压测试）", "submit_test", ["all"], -3, 2, "in_progress", 16.0, dev_user.id, [1]),
            ("第一轮系统联调功能测试", "qa_regression", ["web", "api"], -1, 3, "in_progress", 24.0, qa_user.id, [2]),
            ("第二轮硬件兼容与72h压测回归", "qa_regression", ["web", "api"], 4, 6, "pending", 32.0, qa_user.id, [3]),
            ("客户现场灰度封板发布", "release", ["all"], 7, 8, "pending", 8.0, pm_user.id, [4]),
        ]
        ms_b_objs: list[ProjectMilestone] = []
        for idx, (mname, stype, ptags, d_s, d_e, mst, phrs, oid, _) in enumerate(ms_b_specs):
            p_start = today + timedelta(days=d_s)
            p_end = today + timedelta(days=d_e)
            m_obj = ProjectMilestone(
                tenant_id=tid,
                project_id=proj_b.id,
                version_id=ver_b22.id,
                name=mname,
                stage_type=stype,
                platform_tags=ptags,
                status=mst,
                owner_id=oid,
                planned_start=p_start,
                planned_end=p_end,
                baseline_end=p_end - timedelta(days=2) if idx >= 2 else p_end,
                planned_hours=phrs,
                actual_start=p_start if mst in ("completed", "in_progress") else None,
                actual_end=p_end if mst == "completed" else None,
                sort_order=idx * 10,
                created_by_id=pm_user.id,
            )
            db.add(m_obj)
            ms_b_objs.append(m_obj)
        await db.flush()
        for idx, spec in enumerate(ms_b_specs):
            deps = [str(ms_b_objs[d].id) for d in spec[8]]
            if deps:
                ms_b_objs[idx].depends_on_ids = deps

        # 项目 B 活跃冲刺（燃尽滞后 + 挤压测试窗口，容量与承诺统一为小时 h）
        sp_b1 = ProjectSprint(
            tenant_id=tid,
            project_id=proj_b.id,
            version_id=ver_b22.id,
            name="Sprint 22-A · 工业协议栈与边缘缓存攻坚",
            goal="攻克高并发 PLC 轮询丢包并交付第一轮系统测试",
            status="active",
            start_date=today - timedelta(days=10),
            end_date=today + timedelta(days=2),
            started_at=dt_utc(today - timedelta(days=10)),
            capacity_points=100,
            committed_scope_json={"frozen_at": dt_utc(today - timedelta(days=10)).isoformat(), "committed_points": 86.0, "item_keys": [], "req_ids": []},
            created_by_id=pm_user.id,
        )
        db.add(sp_b1)
        await db.flush()

        # 项目 B 4 条需求（3 条已提测 testing，其中第 3 条故意不挂测试计划，验证「未覆盖已提测需求防漏预警」！）
        req_b_specs = [
            ("Modbus-TCP 多从站毫秒级轮询与寄存器映射配置", "P0", "testing", 28.0, ["backend", "web"]),
            ("边缘网关断网本地 SQLite 环形缓存与恢复续传", "P0", "testing", 16.0, ["backend", "api"]),
            ("【防漏测演示】网关 SNMP v3 安全陷阱告警推送（已提测但未建用例入轮）", "P1", "testing", 16.0, ["api", "web"]),
            ("Web 控制台通道报文实时十六进制抓包诊断器", "P1", "in_progress", 26.0, ["web"]),
        ]
        reqs_b: list[WIRequirement] = []
        for rtitle, prio, rst, pts, ptags in req_b_specs:
            rb = WIRequirement(
                tenant_id=tid,
                seq=await next_wi_seq(db, "seq_wi_requirements_seq"),
                project_id=proj_b.id,
                version_id=ver_b22.id,
                sprint_id=sp_b1.id,
                milestone_id=ms_b_objs[1].id,
                title=rtitle,
                priority=prio,
                status=rst,
                owner_id=pm_user.id,
                dev_owner_id=dev_user.id,
                qa_owner_id=qa_user.id,
                story_points=pts,
                planned_start=today - timedelta(days=12),
                planned_end=today + timedelta(days=1),
                platform_tags=ptags,
                source="customer" if prio == "P0" else "internal",
                business_value="high" if prio == "P0" else "medium",
                review_status="approved" if rst == "testing" else "pending",
                acceptance_criteria=[
                    {"id": f"acb_{prio}_1", "title": "72h 连续运行无内存泄漏与数据丢失", "done": False},
                    {"id": f"acb_{prio}_2", "title": "异常断网恢复后按时间戳严格保序补传", "done": False},
                ],
                created_by_id=pm_user.id,
                updated_by_id=pm_user.id,
            )
            db.add(rb)
            reqs_b.append(rb)
        await db.flush()

        # 项目 B 需求 reqs_b[1] 挂一条「待确认」的需求变更单（CR-v2），方便在界面直接体验 Diff 对比与确认生效
        db.add(
            WIRequirementChange(
                tenant_id=tid,
                project_id=proj_b.id,
                requirement_id=reqs_b[1].id,
                change_version=2,
                change_type="acceptance",
                reason="产线现场要求断网本地缓存时长由 2 小时提升至 6 小时，并增加 SQLite WAL 防锁冲突模式",
                impact_summary="需增加环形缓冲分区配额并补跑 6h 断网续传压测，预计增时 +8h",
                impact_hours=8.0,
                impact_days=2,
                before_snapshot={
                    "title": reqs_b[1].title,
                    "priority": "P0",
                    "estimate_hours": 16.0,
                    "planned_end": (today + timedelta(days=1)).isoformat(),
                },
                after_snapshot={
                    "title": "边缘网关断网 6h 本地 SQLite WAL 环形缓存与恢复续传",
                    "priority": "P0",
                    "estimate_hours": 24.0,
                    "planned_end": (today + timedelta(days=3)).isoformat(),
                },
                status="pending",
                proposer_id=pm_user.id,
            )
        )

        # 项目 B 6 条研发任务 + 2 条测试准备任务（覆盖 todo / in_progress / in_review / done 看板四列！）
        task_b_specs = [
            (reqs_b[0], "[后端服务] Modbus 连接池与超时熔断器实现", "dev", "backend", "done", 12.0, 4.0, dev_user.id),
            (reqs_b[0], "[Web 前端] 寄存器点位表 Excel 批量导入校验", "dev", "web", "done", 8.0, 2.0, dev2_user.id),
            (reqs_b[1], "[后端服务] 断网环形队列落盘与网络恢复批量补传", "dev", "backend", "in_review", 16.0, 5.0, dev_user.id),
            (reqs_b[2], "[后端服务] SNMP v3 USM 鉴权与 Trap 报文封装", "dev", "api", "done", 10.0, 3.0, dev_user.id),
            (reqs_b[3], "[Web 前端] WebSocket 实时报文流虚拟滚动渲染", "dev", "web", "in_progress", 14.0, 4.0, dev_user.id),
            (reqs_b[3], "[后端服务] 网关 tcpdump 受控采样过滤接口", "dev", "backend", "todo", 12.0, 3.0, dev_user.id),
            (reqs_b[0], "[测试准备] 工业 PLC 模拟器 200 从站并发压测环境搭建", "test", "qa", "done", 8.0, 2.0, qa_user.id),
            (reqs_b[2], "[测试准备] SNMP v3 Trap 抓包校验用例补充编写（待开始）", "test", "qa", "todo", 6.0, 2.0, qa_user.id),
        ]
        tasks_b: list[WITask] = []
        for pr, ttitle, ttype, ptag, tst, hrs, pts, aid in task_b_specs:
            tk = WITask(
                tenant_id=tid,
                seq=await next_wi_seq(db, "seq_wi_tasks_seq"),
                project_id=proj_b.id,
                requirement_id=pr.id,
                version_id=ver_b22.id,
                sprint_id=sp_b1.id,
                milestone_id=ms_b_objs[1].id if ttype == "dev" else ms_b_objs[3].id,
                title=ttitle,
                task_type=ttype,
                priority=pr.priority,
                status=tst,
                platform_tag=ptag,
                assignee_id=aid,
                reporter_id=pm_user.id,
                estimate_hours=hrs,
                story_points=hrs,
                is_blocked=(len(tasks_b) == 2),
                blocked_reason="SQLite 并发写入触发 database is locked 锁冲突（P0 DTS901 排查中）" if len(tasks_b) == 2 else None,
                checklist_json=[
                    {"id": "ckb1", "title": "协议仿真器联调验证", "done": tst == "done"},
                    {"id": "ckb2", "title": "断网异常注入测试", "done": False},
                ],
                branch_name=f"fix/tianshu-{ptag}-{len(tasks_b) + 1}",
                planned_start=today - timedelta(days=10),
                planned_end=today + timedelta(days=2),
                completed_at=dt_utc(today - timedelta(days=2)) if tst == "done" else None,
                created_by_id=pm_user.id,
                updated_by_id=pm_user.id,
            )
            db.add(tk)
            tasks_b.append(tk)
        await db.flush()

        # 为项目 B 构造真实的 3 级父子任务树（L1 tasks_b[4] -> L2 tasks_b[5] -> L3 孙任务）并补充工时日志
        tasks_b[5].parent_id = tasks_b[4].id
        task_b_l3 = WITask(
            tenant_id=tid,
            seq=await next_wi_seq(db, "seq_wi_tasks_seq"),
            project_id=proj_b.id,
            requirement_id=reqs_b[3].id,
            parent_id=tasks_b[5].id,
            version_id=ver_b22.id,
            sprint_id=sp_b1.id,
            milestone_id=ms_b_objs[1].id,
            title="[L3 孙任务] 抓包报文十六进制高亮解析与一键导出 pcap",
            task_type="dev",
            priority="P1",
            status="todo",
            platform_tag="web",
            assignee_id=dev2_user.id,
            reporter_id=dev_user.id,
            estimate_hours=6.0,
            story_points=6.0,
            planned_start=today - timedelta(days=2),
            planned_end=today + timedelta(days=2),
            created_by_id=dev_user.id,
            updated_by_id=dev_user.id,
        )
        db.add(task_b_l3)
        tasks_b.append(task_b_l3)
        await db.flush()
        db.add(
            WIWorklog(
                tenant_id=tid,
                project_id=proj_b.id,
                task_id=tasks_b[2].id,
                user_id=dev_user.id,
                work_date=today - timedelta(days=1),
                hours=6.5,
                note="定位 SQLite 并发写锁堆栈，准备切换 WAL 模式",
            )
        )
        tasks_b[2].actual_hours = 6.5

        parent_b_ids = {t.parent_id for t in tasks_b if t.parent_id}
        sp_b1.committed_scope_json = {
            "frozen_at": dt_utc(today - timedelta(days=10)).isoformat(),
            "committed_points": sum(float(t.estimate_hours or 0) for t in tasks_b if t.id not in parent_b_ids),
            "item_keys": [f"task:{t.id}" for t in tasks_b if t.id not in parent_b_ids],
            "req_ids": [str(r.id) for r in reqs_b],
        }

        # 项目 B 8 条用例（仅绑定 reqs_b[0] 和 reqs_b[1]，故意不绑 reqs_b[2] 以触发漏测提醒！）
        mod_b = TMCaseModule(tenant_id=tid, project_id=proj_b.id, module_name="工业协议与断网续传", sort_order=10)
        db.add(mod_b)
        await db.flush()

        case_b_specs = [
            ("TC-TS-001", "Modbus-TCP 100个保持寄存器 100ms 周期连续采集零丢包", reqs_b[0], CasePriority.P0, ["api"]),
            ("TC-TS-002", "从站 PLC 拔网线重插后 3 秒内自动重建 TCP 会话", reqs_b[0], CasePriority.P0, ["api"]),
            ("TC-TS-003", "Web 点位配置导入非法寄存器地址时精准行号报错", reqs_b[0], CasePriority.P1, ["web"]),
            ("TC-TS-004", "高频采集下网关 CPU 占用率低于 45%", reqs_b[0], CasePriority.P1, ["api"]),
            ("TC-TS-005", "上行云端断网 2 小时本地环形缓存落盘不丢数", reqs_b[1], CasePriority.P0, ["api"]),
            ("TC-TS-006", "网络恢复后历史缓存与实时采集按时间戳保序补传", reqs_b[1], CasePriority.P0, ["api"]),
            ("TC-TS-007", "磁盘写满阈值触发最旧冷数据淘汰且网关不崩溃", reqs_b[1], CasePriority.P1, ["api"]),
            ("TC-TS-008", "Web 控制台实时展示本地待补传队列积压条数", reqs_b[1], CasePriority.P2, ["web"]),
        ]
        cases_b: list[TestCase] = []
        for cnum, ctitle, r_obj, cprio, cplats in case_b_specs:
            tc = TestCase(
                tenant_id=tid,
                project_id=proj_b.id,
                requirement_id=r_obj.id,
                module_id=mod_b.id,
                module=mod_b.module_name,
                case_number=cnum,
                title=ctitle,
                priority=cprio,
                status="active",
                review_status="approved",
                steps="1. 启动工业协议仿真器注入目标负载；2. 核对网关采集日志与云端入库序列。",
                expected_result="采集精确无丢包、异常自愈符合 SLA。",
                platforms=cplats,
                created_by_id=qa_user.id,
            )
            db.add(tc)
            cases_b.append(tc)
        await db.flush()

        # 项目 B 测试计划 + R1 进行中（8 条用例：3 pass, 1 fail, 1 blocked, 3 not_executed -> 执行率 62.5%，通过率 60%！）
        plan_b = TMTestPlan(
            tenant_id=tid,
            seq=await next_atomic_seq(db, "seq_tm_test_plans_seq"),
            project_id=proj_b.id,
            version_ids=[str(ver_b22.id)],
            milestone_id=ms_b_objs[3].id,
            sprint_id=sp_b1.id,
            requirement_ids=[str(reqs_b[0].id), str(reqs_b[1].id)],
            estimated_hours=24.0,
            name="天枢网关 v2.2 系统联调测试计划",
            description="第一轮正在执行中（62.5%），注意：SNMP v3 已提测需求尚未补充用例覆盖！",
            owner_id=qa_user.id,
            status="in_progress",
            require_self_test=True,
            start_at=dt_utc(today - timedelta(days=1), 9),
            end_at=dt_utc(today + timedelta(days=6), 18),
            actual_start_at=dt_utc(today - timedelta(days=1), 10),
            created_by_id=qa_user.id,
        )
        db.add(plan_b)
        await db.flush()

        # 项目 B 1 张待验收自测单（submitted -> 计入 qa_user 待验负载！）
        st_b1 = TMSelfTest(
            tenant_id=tid,
            seq=await next_atomic_seq(db, "seq_tm_self_tests_seq"),
            project_id=proj_b.id,
            plan_id=plan_b.id,
            version_id=ver_b22.id,
            requirement_ids=[str(reqs_b[2].id)],
            platform_type="api",
            delivery_artifact_json={"firmware_bin": "tianshu-fw-2.2.0-rc1.bin"},
            name="SNMP v3 陷阱告警模块研发提测单（待测试负责人验收）",
            status="submitted",
            assignee_ids=[str(dev_user.id)],
            build_ref="fw-v2.2.0-rc1",
            submitted_at=dt_utc(today, 9),
            created_by_id=dev_user.id,
        )
        db.add(st_b1)

        suite_b_r1 = ExecutionSuite(
            tenant_id=tid,
            suite_id=await _next_suite_id(db),
            project_id=proj_b.id,
            plan_id=plan_b.id,
            milestone_id=ms_b_objs[3].id,
            sprint_id=sp_b1.id,
            requirement_ids=[str(reqs_b[0].id), str(reqs_b[1].id)],
            estimated_hours=24.0,
            round_no=1,
            suite_kind="full",
            platform_type="mixed",
            target_context_json={"platforms": ["web", "api"], "build_ref": "fw-v2.2.0-rc1"},
            name="第一轮工业协议与断网缓存联调测试",
            status="in_progress",
            owner_id=qa_user.id,
            responsible_person_id=qa_user.id,
            start_at=dt_utc(today - timedelta(days=1), 9),
            end_at=dt_utc(today + timedelta(days=3), 18),
            actual_start_at=dt_utc(today - timedelta(days=1), 10),
            created_by_id=qa_user.id,
        )
        suite_b_r1.versions = [ver_b22]
        db.add(suite_b_r1)
        await db.flush()

        r1_b_statuses = ["pass", "pass", "pass", "fail", "blocked", "not_executed", "not_executed", "not_executed"]
        for tc, st_res in zip(cases_b, r1_b_statuses):
            db.add(
                SuiteCase(
                    tenant_id=tid,
                    suite_id=suite_b_r1.id,
                    case_id=tc.id,
                    assignee_id=qa_user.id,
                    execution_status=st_res,
                    source="manual",
                    review_status="none",
                    **_build_snapshot_fields(tc),
                )
            )

        ms_b_objs[3].gate_binding_json = {
            "test_plan_id": str(plan_b.id),
            "test_plan_code": plan_b.plan_code,
            "suite_id": str(suite_b_r1.id),
            "suite_name": suite_b_r1.name,
            "round_no": 1,
        }

        # 项目 B 3 条未关闭缺陷（1 P0 + 1 P1 + 1 P2 -> 触发项目红灯与门禁阻断！）
        for dnum, dtitle, dsev, req_ref in [
            (f"DTS{today.strftime('%Y%m%d')}901", "【阻断】云端恢复连接瞬间边缘环形缓存并发补传触发 SQLite database is locked 崩溃", "P0", reqs_b[1]),
            (f"DTS{today.strftime('%Y%m%d')}902", "200 从站高频采集持续 40 分钟后网关内存增长超过阈值", "P1", reqs_b[0]),
            (f"DTS{today.strftime('%Y%m%d')}903", "Web 点位导入模板第 2 列示例批注拼写错误", "P2", reqs_b[0]),
        ]:
            d_obj = Defect(
                tenant_id=tid,
                defect_num=dnum,
                project_id=proj_b.id,
                requirement_id=req_ref.id,
                sprint_id=sp_b1.id,
                milestone_id=ms_b_objs[3].id,
                affected_version_id=ver_b22.id,
                title=dtitle,
                description="第一轮系统联调复现，阻断后续断网续传用例执行。",
                severity=dsev,
                status=open_state_name,
                reporter_id=qa_user.id,
            )
            d_obj.assignees = [dev_user]
            db.add(d_obj)

        # 项目 B 逾期高优 RAID 阻塞风险
        db.add(
            ProjectRisk(
                tenant_id=tid,
                project_id=proj_b.id,
                item_type="blocker",
                title="OPC-UA 第三方工控实验机柜显卡故障导致 72h 老化测试环境阻塞",
                description="需硬件实验室协调备用 PLC 机柜，否则挤压第二轮压测回归窗口。",
                level="high",
                status="open",
                owner_id=dev_user.id,
                due_date=today - timedelta(days=1),
                mitigation_plan="启用软件仿真器先行跑通协议回归，今日协调二号产线备用网关。",
                created_by_id=pm_user.id,
            )
        )

        # 建立跨项目阻塞依赖：天枢工业网关 -> blocks -> 星云智能终端（在组合路线图中直观展示依赖链）
        await create_link(
            db,
            tenant_id=tid,
            source_type="project",
            source_id=proj_b.id,
            target_type="project",
            target_id=proj_a.id,
            relation_type="blocks",
            source_project_id=proj_b.id,
            target_project_id=proj_a.id,
            created_by_id=pm_user.id,
            auto_commit=False,
        )

        await db.flush()

        # 刷新两个项目的 metrics_cache_json 与健康灯，并各写入 1 条冻结快照的健康脉冲周报
        eval_a = await refresh_project_metrics_cache(db, tenant_id=tid, project_id=proj_a.id)
        eval_b = await refresh_project_metrics_cache(db, tenant_id=tid, project_id=proj_b.id)

        db.add(
            ProjectStatusUpdate(
                tenant_id=tid,
                project_id=proj_a.id,
                author_id=pm_user.id,
                health_status="green",
                title="星云 v3.0 发版前冲刺脉冲：R2 复测 100% 清零，具备准出条件",
                content_md="- **整体态势**：R1 发现的 2 项缺陷已在 rc2 修复并通过 R2 回归，去重通过率 **100%**；\n- **范围变更**：基线后插单的差分 OTA 防变砖需求已验收闭环；\n- **下一步**：执行第三轮发版前线上灰度冒烟并正式发版。",
                metrics_snapshot_json=eval_a["metrics_cache"] if eval_a else {},
            )
        )
        db.add(
            ProjectStatusUpdate(
                tenant_id=tid,
                project_id=proj_b.id,
                author_id=pm_user.id,
                health_status="red",
                title="天枢 v2.2 风险预警脉冲：联调延期挤压测试窗口 3 天 & SQLite P0 攻坚中",
                content_md="- **核心阻塞**：断网续传 SQLite 锁冲突（P0）阻塞 3 条续传用例，研发今日提交 WAL 模式补丁；\n- **排期冲突**：提测节点挤压第一轮测试窗口 3 天，且 SNMP v3 已提测需求待补齐测试覆盖；\n- **应对措施**：优先修复 P0 后基于 R1 一键派生下一轮复测。",
                metrics_snapshot_json=eval_b["metrics_cache"] if eval_b else {},
            )
        )

        await db.commit()

        # =========================================================================
        # 3. 全流程 12 项核心业务与数学口径自验证断言
        # =========================================================================
        r_stats_a = await compute_suites_statistics_batch(db, tenant_id=tid, suite_ids=[suite_a_r1.id, suite_a_r2.id])
        dedup_a = await compute_deduped_latest_statistics(db, tenant_id=tid, suite_ids=[suite_a_r1.id, suite_a_r2.id])
        gate_a = await evaluate_version_release_gate(db, tenant_id=tid, version=ver_a30, project=proj_a)
        gate_b = await evaluate_version_release_gate(db, tenant_id=tid, version=ver_b22, project=proj_b)
        gantt_a = await build_project_master_plan(db, project=proj_a)
        gantt_b = await build_project_master_plan(db, project=proj_b)
        rt_a = await get_project_req_task_summary(db, tenant_id=tid, project_id=proj_a.id)
        rt_b = await get_project_req_task_summary(db, tenant_id=tid, project_id=proj_b.id)
        cov_b = await get_plan_requirements_coverage(
            db,
            tenant_id=tid,
            project_id=proj_b.id,
            version_ids=[str(ver_b22.id)],
            sprint_id=sp_b1.id,
            explicit_req_ids=plan_b.requirement_ids,
            case_covered_req_ids=[str(reqs_b[0].id), str(reqs_b[1].id)],
            covered_case_counts={str(reqs_b[0].id): 4, str(reqs_b[1].id): 4},
        )

        assert r_stats_a[suite_a_r1.id]["pass_rate"] == 80.0, f"R1 单轮历史快照应保持 80.0%，实测: {r_stats_a[suite_a_r1.id]}"
        assert r_stats_a[suite_a_r2.id]["pass_rate"] == 100.0, f"R2 单轮通过率应为 100.0%，实测: {r_stats_a[suite_a_r2.id]}"
        assert dedup_a["total"] == 10 and dedup_a["pass_rate"] == 100.0, f"多轮去重最终通过率必须为 10/10=100.0%，实测: {dedup_a}"
        assert gate_a["overall_passed"] is True, f"项目 A v3.0.0 质量门禁应全绿准出，实测: {gate_a}"
        assert gate_b["overall_passed"] is False and gate_b["failed_count"] >= 2, f"项目 B v2.2.0-RC1 质量门禁应红灯阻断，实测: {gate_b}"
        assert eval_a and eval_a["system_health"] == "green", f"项目 A 系统健康度应为 green，实测: {eval_a}"
        assert eval_b and eval_b["system_health"] == "red", f"项目 B 系统健康度应为 red，实测: {eval_b}"
        reason_codes_b = {r["code"] for r in (eval_b["reasons"] or [])}
        assert {"milestone_overdue", "test_window_squeezed", "open_p0_defects"}.issubset(reason_codes_b), (
            f"项目 B 红灯根因胶囊应同时命中节点逾期+挤压测试窗口+P0未关，实测: {reason_codes_b}"
        )

        # 验证项目 B 节点 4 动态进度 = 62%（告别写死 30%）且节点 5 为待实例化 32h
        ms_b_gantt_map = {m["name"]: m for m in gantt_b["tracks"]["project"]}
        assert ms_b_gantt_map["第一轮系统联调功能测试"]["progress_pct"] == 62, (
            f"项目 B 第一轮测试节点进度应动态映射 5/8=62%，实测: {ms_b_gantt_map['第一轮系统联调功能测试']}"
        )
        assert (
            ms_b_gantt_map["第二轮硬件兼容与72h压测回归"]["planned_hours"] == 32.0
            and ms_b_gantt_map["第二轮硬件兼容与72h压测回归"]["bound_test"] is None
        ), "项目 B 第二轮回归节点应处于待实例化(32h)状态"
        assert len(gantt_b["collisions"]) >= 1, f"项目 B 甘特图应检测到提测/冲刺挤压测试窗口碰撞带，实测: {gantt_b['collisions']}"

        # 验证双轨任务拆分与需求漏测提醒（项目 B 含 L1->L2->L3 三级研发任务共 7 条）
        assert rt_a["dev_task_total"] == 8 and rt_a["qa_task_total"] == 3, f"项目 A 研/测双轨任务计数错误: {rt_a}"
        assert rt_b["dev_task_total"] == 7 and rt_b["qa_task_total"] == 2, f"项目 B 研/测双轨任务计数错误: {rt_b}"
        assert (
            cov_b["covered_count"] == 2
            and cov_b["uncovered_count"] == 2
            and any(u["status"] == "testing" for u in cov_b["uncovered_requirements"])
        ), f"项目 B 漏测提醒应精准抓出同版本未覆盖需求（含 1 条已提测 + 1 条研发中）: {cov_b}"

        print("=================================================================")
        print("✅ 双项目全流程模拟造数与 12 项核心逻辑自验证 100% 通过！（测试数据已持久化保留）")
        print(f"🟢 项目 A: {proj_a.name} (id={proj_a.id})")
        print(f"   - 健康度: {eval_a['system_health']} | 综合进度: {eval_a['progress_pct']}%")
        print(f"   - 需求: {rt_a['req_done']}/{rt_a['req_total']} | 研发任务: {rt_a['dev_task_done']}/{rt_a['dev_task_total']} ({rt_a['dev_hours_total']}h) | 测试任务: {rt_a['qa_task_done']}/{rt_a['qa_task_total']} ({rt_a['qa_hours_total']}h)")
        print(f"   - R1 单轮通过率: {r_stats_a[suite_a_r1.id]['pass_rate']}% -> R2 复测后去重终态通过率: {dedup_a['pass_rate']}% | 版本 v3.0.0 门禁全绿: {gate_a['overall_passed']}")
        print(f"🔴 项目 B: {proj_b.name} (id={proj_b.id})")
        print(f"   - 健康度: {eval_b['system_health']} | 根因胶囊: {[r['label'] for r in eval_b['reasons']]}")
        print(f"   - 研发任务: {rt_b['dev_task_done']}/{rt_b['dev_task_total']} | 测试任务: {rt_b['qa_task_done']}/{rt_b['qa_task_total']}")
        print(f"   - 第一轮测试节点动态进度: {ms_b_gantt_map['第一轮系统联调功能测试']['progress_pct']}% | 第二轮待实例化预估: 32.0h")
        print(f"   - 需求范围契约: 已覆盖 {cov_b['covered_count']} 项，抓出未覆盖已提测需求 {cov_b['uncovered_count']} 项 -> {[u['title'] for u in cov_b['uncovered_requirements']]}")
        print("=================================================================")


async def verify_live_http(base_url: str = "http://127.0.0.1:9096/api/v1") -> None:
    """不改动任何数据库数据，直接通过真实 Nginx(9096)->FastAPI(8986) HTTP 全链路检验全部管理视图接口"""
    import httpx
    from app.core.security import create_access_token

    async with async_session_factory() as db:
        admin_user = (
            await db.execute(
                select(User).where(User.is_active.is_(True)).order_by(User.is_superuser.desc(), User.created_at.asc())
            )
        ).scalars().first()
        assert admin_user is not None, "未找到活跃管理员用户"
        projs = {
            p.code: p
            for p in (
                await db.execute(
                    select(Project).where(Project.tenant_id == admin_user.tenant_id, Project.code.in_(DEMO_CODES))
                )
            )
            .scalars()
            .all()
        }
        assert set(DEMO_CODES).issubset(projs.keys()), f"演示项目未找到: {list(projs.keys())}"
        pa, pb = projs["demo-nebula-v3"], projs["demo-tianshu-v22"]
        token = create_access_token(admin_user.id, tenant_id=admin_user.tenant_id)

    headers = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(base_url=base_url, headers=headers, timeout=20.0) as client:
        # 1. 项目列表
        r_list = await client.get("/projects", params={"limit": 50})
        assert r_list.status_code == 200, r_list.text
        list_payload = r_list.json()
        items = list_payload.get("items", list_payload) if isinstance(list_payload, dict) else list_payload
        by_code = {it["code"]: it for it in items if it.get("code") in DEMO_CODES}
        assert len(by_code) == 2, f"项目列表未返回两套演示项目: {list(by_code.keys())}"
        mc_a = by_code["demo-nebula-v3"]["metrics_cache_json"]
        assert mc_a["tasks"]["dev_total"] >= 8 and mc_a["tasks"]["qa_total"] >= 3, mc_a
        assert mc_a["testing"]["pass_rate"] == 100.0, mc_a

        # 2. 组合路线图 & 跨项目人员负载热力图（含测试待测负载）
        r_road = await client.get("/projects/portfolio/roadmap")
        assert r_road.status_code == 200, r_road.text
        road = r_road.json()
        assert any(
            d["source_project_id"] == str(pb.id) and d["target_project_id"] == str(pa.id)
            for d in (road.get("dependencies") or [])
        ), "组合路线图未返回天枢->星云跨项目阻塞依赖"

        r_wl = await client.get("/projects/portfolio/workload")
        assert r_wl.status_code == 200, r_wl.text
        wl_members = r_wl.json().get("members") or []
        assert any((m.get("pending_cases") or 0) >= 3 and (m.get("testing_hours") or 0) > 0 for m in wl_members), (
            f"人员负载热力图未聚合测试待执行用例与预估测试工时: {wl_members}"
        )

        # 3. 全局未立项公共需求池
        r_pool = await client.get("/requirements", params={"unassigned_project": "true"})
        assert r_pool.status_code == 200, r_pool.text
        pool_items = r_pool.json().get("items") or []
        assert sum(1 for x in pool_items if x["project_id"] is None) >= 2, "全局未立项需求池少于 2 条"

        # 4. 逐项目全视图 HTTP 接口巡检（概览/主甘特/里程碑/迭代+关联轮次/工作项/版本门禁/测试计划+漏测契约/自测/报告）
        for code, proj in [("demo-nebula-v3", pa), ("demo-tianshu-v22", pb)]:
            pid = str(proj.id)
            for ep, params in [
                (f"/projects/{pid}/executive-brief", {"use_llm": "false"}),
                (f"/projects/{pid}/master-plan", None),
                (f"/projects/{pid}/milestones", None),
                (f"/projects/{pid}/sprints", None),
                (f"/projects/{pid}/updates", None),
                (f"/projects/{pid}/risks", None),
                ("/requirements", {"project_id": pid}),
                ("/tasks", {"project_id": pid}),
                ("/tasks", {"project_id": pid, "task_type": "test"}),
                ("/versions", {"project_id": pid}),
                ("/tm/plans", {"project_id": pid}),
                ("/tm/self-tests", {"project_id": pid}),
                ("/tm/reports", {"project_id": pid}),
            ]:
                resp = await client.get(ep, params=params)
                assert resp.status_code == 200, f"[{code}] GET {ep} failed ({resp.status_code}): {resp.text}"

            sprints_data = (await client.get(f"/projects/{pid}/sprints")).json()
            sp_items = sprints_data.get("items") or []
            assert any(len(s.get("test_rounds") or []) >= 1 for s in sp_items), f"[{code}] 迭代未关联返回测试轮次"

            vers_payload = (await client.get("/versions", params={"project_id": pid})).json()
            vers = vers_payload.get("items", vers_payload) if isinstance(vers_payload, dict) else vers_payload
            for v in vers:
                rg = await client.get(f"/versions/{v['id']}/quality-gate")
                assert rg.status_code == 200, rg.text

            plans_payload = (await client.get("/tm/plans", params={"project_id": pid})).json()
            plans = plans_payload.get("items", plans_payload) if isinstance(plans_payload, dict) else plans_payload
            assert len(plans) >= 1
            pd = (await client.get(f"/tm/plans/{plans[0]['id']}")).json()
            if code == "demo-nebula-v3":
                assert pd["statistics"]["pass_rate"] == 100.0, f"项目 A 计划详情去重通过率应为 100%: {pd['statistics']}"
            else:
                assert pd["scope_summary"]["uncovered_count"] >= 1, f"项目 B 计划详情应返回至少 1 条未覆盖需求预警: {pd['scope_summary']}"

        # 5. v92 需求导出 Excel、需求变更管理 CR、3 级父子任务与防第 4 级越界校验
        r_exp = await client.get("/requirements/export", params={"project_id": str(pa.id)})
        assert r_exp.status_code == 200 and r_exp.content[:4] == b"PK\x03\x04", f"Excel 导出异常: {r_exp.status_code}"

        reqs_a_list = (await client.get("/requirements", params={"project_id": str(pa.id)})).json()["items"]
        changed_req = next((x for x in reqs_a_list if (x.get("change_count") or 0) >= 1), None)
        assert changed_req is not None, "项目 A 应存在至少 1 条发生过正式变更(CR)的需求"
        req_detail = (await client.get(f"/requirements/{changed_req['req_code']}")).json()
        assert req_detail["spec_version"] >= 2 and len(req_detail.get("changes") or []) >= 1, req_detail
        assert len(req_detail.get("linked_cases") or []) >= 1, "需求详情应经 test_management.facade 返回关联用例"

        tasks_b_list = (await client.get("/tasks", params={"project_id": str(pb.id)})).json()["items"]
        l1_with_sub = next((x for x in tasks_b_list if x.get("depth") == 1 and (x.get("subtask_total") or 0) >= 1), None)
        l3_task = next((x for x in tasks_b_list if x.get("depth") == 3), None)
        assert l1_with_sub is not None and l3_task is not None, "项目 B 应包含完整 L1 -> L2 -> L3 三级任务链"
        t_detail = (await client.get(f"/tasks/{l1_with_sub['task_code']}")).json()
        assert len(t_detail.get("subtasks") or []) >= 1 and len(t_detail["subtasks"][0].get("children") or []) >= 1, t_detail
        r_l4 = await client.post("/tasks", json={"parent_id": l3_task["id"], "title": "非法第4级任务测试"})
        assert r_l4.status_code == 400, f"超出 3 级任务上限应被 400 拦截，实测: {r_l4.status_code} {r_l4.text}"

    print("✅ 9096 -> 8986 全栈 HTTP 31 项真实接口巡检（含 Excel 导出 / 需求变更 CR / 3 级任务防越界）100% 零报错通过！")


async def verify_three_personas(base_url: str = "http://127.0.0.1:9096/api/v1") -> None:
    """以普通非超管的项目经理/测试负责人、普通开发成员、普通非成员三种身份实跑项目工作台全接口权限与流程检验"""
    import httpx
    from app.core.security import create_access_token

    async with async_session_factory() as db:
        u_map = {
            u.username: u
            for u in (
                await db.execute(select(User).where(User.username.in_(("admin", "tongtao", "xiawen", "yuandi"))))
            )
            .scalars()
            .all()
        }
        projs = {
            p.code: p
            for p in (await db.execute(select(Project).where(Project.code.in_(DEMO_CODES)))).scalars().all()
        }
        pa, pb = projs["demo-nebula-v3"], projs["demo-tianshu-v22"]
        ms_list = list(
            (
                await db.execute(
                    select(ProjectMilestone)
                    .where(ProjectMilestone.project_id == pb.id, ProjectMilestone.is_deleted.is_(False))
                    .order_by(ProjectMilestone.sort_order.asc())
                )
            )
            .scalars()
            .all()
        )
        dev_ms = next((m for m in ms_list if m.owner_id == u_map["xiawen"].id), None)

    for role_label, uname in [
        ("普通项目管理员/测试负责人 (non-super, project_admin)", "tongtao"),
        ("普通开发成员 (non-super, member)", "xiawen"),
        ("普通非项目成员 (non-super, open project visitor)", "yuandi"),
    ]:
        u = u_map[uname]
        tok = create_access_token(u.id, tenant_id=u.tenant_id)
        async with httpx.AsyncClient(
            base_url=base_url, headers={"Authorization": f"Bearer {tok}"}, timeout=15.0
        ) as c:
            print(f"=== {role_label}: {uname} (is_superuser={u.is_superuser}) ===")
            for name, ep in [
                ("list_projects", "/projects?limit=20"),
                ("get_proj_b", f"/projects/{pb.id}"),
                ("exec_brief", f"/projects/{pb.id}/executive-brief?use_llm=false"),
                ("my_todos", f"/projects/{pb.id}/my-todos"),
                ("master_plan", f"/projects/{pb.id}/master-plan"),
                ("sprints", f"/projects/{pb.id}/sprints"),
                ("reqs", f"/requirements?project_id={pb.id}"),
                ("tasks", f"/tasks?project_id={pb.id}"),
                ("defects", f"/defects?project_id={pb.id}"),
                ("tm_plans", f"/tm/plans?project_id={pb.id}"),
                ("self_tests", f"/tm/self-tests?project_id={pb.id}"),
                ("reports", f"/tm/reports?project_id={pa.id}"),
                ("gate_cfg", f"/projects/{pb.id}/quality-gate-config"),
                ("members", f"/projects/{pb.id}/members"),
                ("activities", f"/projects/{pb.id}/activities"),
                ("workload", f"/projects/portfolio/workload?project_id={pb.id}"),
            ]:
                r = await c.get(ep)
                extra = ""
                if name == "my_todos" and r.status_code == 200:
                    d = r.json()
                    counts = {k: len(v) if isinstance(v, list) else v for k, v in d.items()}
                    extra = f" counts={counts}"
                elif name == "get_proj_b" and r.status_code == 200:
                    extra = f" current_user_role={r.json().get('current_user_role')}"
                if r.status_code != 200:
                    extra = f" ERR={r.text[:140]}"
                print(f"  GET {name}: {r.status_code}{extra}")
                assert r.status_code == 200, f"[{uname}] GET {name} ({ep}) 应返回 200，实际返回 {r.status_code}: {r.text}"
                if name == "my_todos" and uname == "tongtao":
                    td = r.json()
                    assert len(td.get("self_tests") or []) >= 1 and len(td.get("test_rounds") or []) >= 1, (
                        f"测试负责人 tongtao 的项目待办应包含待验自测单与活跃测试轮次，实测: {td}"
                    )

            if uname == "xiawen" and dev_ms:
                r_put = await c.put(f"/projects/{pb.id}/milestones/{dev_ms.id}", json={"status": dev_ms.status})
                print(f"  DEV PUT own milestone status: {r_put.status_code} {r_put.text[:120] if r_put.status_code != 200 else 'OK'}")
                assert r_put.status_code == 200, r_put.text

    print("✅ 普通项目经理/测试负责人、普通开发成员、普通访客三角色 52 项权限与工作台流程实测 100% 全绿通过！")


if __name__ == "__main__":
    if "--persona-audit" in sys.argv:
        asyncio.run(verify_three_personas())
    elif "--http-only" in sys.argv:
        asyncio.run(verify_live_http())
    else:
        asyncio.run(main())
