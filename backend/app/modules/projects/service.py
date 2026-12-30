"""
现代项目管理域核心业务编排服务（projects/service.py）

核心职责（严守跨模块边界红线，他域数据一律经 Facade 拉取）：
1. 4 套开箱项目模板幂等初始化与套用；
2. 成员权限与存量 4 张领队表双向同步（保底至少 1 名 project_owner）；
3. DAG 节点环检测、节点/项目平滑进度汇总、透明可解释健康度引擎（分阶段跳过未就绪规则、自然日口径）；
4. 项目列表聚合快照缓存刷新（metrics_cache_json，消除列表 N+1）；
5. 三轨树形甘特图装配（项目里程碑轨 + 实时测试计划/轮次/自测单轨 + 碰撞挤压检测 + Phase B 开发轨插槽）；
6. 首屏 5 秒 AI 作战简报（确定性事实 + 可选轻量 LLM + 超时/无模型优雅降级 + Redis 缓存）；
7. 统一发布质量门禁（tm.quality_gate.default 单一真源 + 确定性可选接口/UI 自动化绑定 + 软阻断与特批快照）；
8. AI Release Notes 与健康脉冲草稿起草；
9. Append-Only 9 类高价值变更审计记录。
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.module_registry import module_registry
from app.models.base import utc_now
from app.models.project import Project
from app.models.user import User
from app.models.version import Version
from app.modules.projects.models import (
    PROJECT_ROLE_RANK,
    VALID_PROJECT_ROLES,
    VALID_PROJECT_TITLES,
    ProjectActivity,
    ProjectMember,
    ProjectMilestone,
    ProjectRisk,
    ProjectSprint,
    ProjectStatusUpdate,
    ProjectTemplate,
)

logger = logging.getLogger(__name__)

# ===================== 4 套内置系统项目模板 =====================

SYSTEM_PROJECT_TEMPLATES: list[dict[str, Any]] = [
    {
        "name": "多端融合大版本模板（推荐默认）",
        "description": "融合飞书节点流与双周迭代：需求评审 → 多端并行研发 → 联调提测 → 多端混合回归 → 封板发布",
        "management_mode": "scrum",
        "default_milestones_json": [
            {
                "name": "需求定稿与评审",
                "stage_type": "prd_review",
                "platform_tags": ["all"],
                "offset_start": 0,
                "duration_days": 3,
                "depends_on_idx": [],
                "checklist": [
                    {"title": "PRD 需求文档已定稿并上传", "required": True},
                    {"title": "研发/测试已完成需求评审签字", "required": True},
                ],
            },
            {
                "name": "技术方案与接口契约定稿",
                "stage_type": "tech_design",
                "platform_tags": ["backend", "web", "android"],
                "offset_start": 3,
                "duration_days": 2,
                "depends_on_idx": [0],
                "checklist": [
                    {"title": "核心架构与数据库设计已评审", "required": True},
                    {"title": "前后端接口契约文档已同步", "required": True},
                ],
            },
            {
                "name": "服务端核心研发",
                "stage_type": "dev",
                "parallel_group": "多端并行研发",
                "platform_tags": ["backend", "api"],
                "offset_start": 5,
                "duration_days": 10,
                "depends_on_idx": [1],
                "checklist": [{"title": "服务端核心接口开发与单测完成", "required": True}],
            },
            {
                "name": "Web / 移动端并行研发",
                "stage_type": "dev",
                "parallel_group": "多端并行研发",
                "platform_tags": ["web", "android", "ios"],
                "offset_start": 5,
                "duration_days": 10,
                "depends_on_idx": [1],
                "checklist": [{"title": "前端/App 端核心页面与交互完成", "required": True}],
            },
            {
                "name": "联调与研发自测提测",
                "stage_type": "submit_test",
                "platform_tags": ["all"],
                "offset_start": 15,
                "duration_days": 3,
                "depends_on_idx": [2, 3],
                "checklist": [
                    {"title": "前后端全链路联调通过", "required": True},
                    {"title": "开发自测准入单已验收通过", "required": True},
                ],
            },
            {
                "name": "多端测试回归与缺陷清零",
                "stage_type": "qa_regression",
                "platform_tags": ["all"],
                "offset_start": 18,
                "duration_days": 7,
                "planned_hours": 40.0,
                "depends_on_idx": [4],
                "checklist": [
                    {"title": "多端测试计划全量与回归轮次执行完毕", "required": True},
                    {"title": "P0/P1 阻断与严重缺陷全部清零", "required": True},
                ],
            },
            {
                "name": "封板验收与正式发布",
                "stage_type": "release",
                "platform_tags": ["all"],
                "offset_start": 25,
                "duration_days": 2,
                "depends_on_idx": [5],
                "checklist": [
                    {"title": "测试质量报告已签发（建议发布）", "required": True},
                    {"title": "灰度/回滚预案及 Release Notes 就绪", "required": True},
                ],
            },
        ],
        "default_checklist_json": [
            {"id": "chk_prd", "title": "需求变更与已知遗留项已同步干系人", "required": True, "done": False},
            {"id": "chk_mig", "title": "数据库迁移与回滚方案已演练验证", "required": True, "done": False},
            {"id": "chk_notes", "title": "Release Notes 发布说明已审核定稿", "required": False, "done": False},
        ],
        "default_gate_config_json": {
            "max_open_p0": 0,
            "max_open_p1": 0,
            "min_pass_rate": 95.0,
            "min_execution_rate": 100.0,
            "max_blocked_cases": 0,
            "max_ai_pending_review": 0,
            "require_self_test_accepted": False,
            "require_report_go": False,
            "require_checklist_done": True,
        },
        "default_automation_json": {
            "milestone_overdue_daily_alert": True,
            "p0_auto_blocker": True,
            "submit_test_notify_qa": True,
            "report_go_release_ready": True,
            "sprint_burndown_alert": True,
            "milestone_auto_actual_dates": True,
            "weekly_pulse_reminder": False,
        },
    },
    {
        "name": "标准敏捷双周迭代模板（Scrum）",
        "description": "面向持续演进的 SaaS / 平台产品，聚焦需求池、双周冲刺与高频发版",
        "management_mode": "scrum",
        "default_milestones_json": [
            {"name": "迭代需求澄清与排期", "stage_type": "prd_review", "platform_tags": ["all"], "offset_start": 0, "duration_days": 2, "depends_on_idx": [], "checklist": [{"title": "Sprint Backlog 已确认", "required": True}]},
            {"name": "迭代研发与自测提测", "stage_type": "submit_test", "platform_tags": ["all"], "offset_start": 2, "duration_days": 8, "depends_on_idx": [0], "checklist": [{"title": "核心功能提测就绪", "required": True}]},
            {"name": "测试验收与迭代发版", "stage_type": "release", "platform_tags": ["all"], "offset_start": 10, "duration_days": 4, "depends_on_idx": [1], "checklist": [{"title": "回归通过并完成发版", "required": True}]},
        ],
        "default_checklist_json": [{"id": "chk_smoke", "title": "线上冒烟验证完成", "required": True, "done": False}],
        "default_gate_config_json": {"max_open_p0": 0, "max_open_p1": 0, "min_pass_rate": 95.0, "require_checklist_done": True},
        "default_automation_json": {
            "milestone_overdue_daily_alert": True,
            "p0_auto_blocker": True,
            "sprint_burndown_alert": True,
            "milestone_auto_actual_dates": True,
        },
    },
    {
        "name": "端侧 / 硬件阶段门禁模板（Milestone）",
        "description": "强阶段交付物卡点与基线锁定期，适合硬件配套、固件及大型客户端版本",
        "management_mode": "milestone",
        "default_milestones_json": [
            {"name": "立项与基线锁定", "stage_type": "kickoff", "platform_tags": ["all"], "offset_start": 0, "duration_days": 3, "depends_on_idx": [], "checklist": [{"title": "立项书与排期基线已签署", "required": True}]},
            {"name": "软硬件联调提测", "stage_type": "submit_test", "platform_tags": ["android", "ios", "backend"], "offset_start": 3, "duration_days": 14, "depends_on_idx": [0], "checklist": [{"title": "真机联调自测通过", "required": True}]},
            {"name": "专项与全量回归封板", "stage_type": "freeze", "platform_tags": ["all"], "offset_start": 17, "duration_days": 10, "depends_on_idx": [1], "checklist": [{"title": "兼容性/性能专项达标", "required": True}]},
            {"name": "正式发版与灰度验收", "stage_type": "release", "platform_tags": ["all"], "offset_start": 27, "duration_days": 3, "depends_on_idx": [2], "checklist": [{"title": "灰度监控零异常", "required": True}]},
        ],
        "default_checklist_json": [{"id": "chk_signoff", "title": "多部门发版签字确认", "required": True, "done": False}],
        "default_gate_config_json": {"max_open_p0": 0, "max_open_p1": 0, "min_pass_rate": 98.0, "require_self_test_accepted": True, "require_report_go": True},
        "default_automation_json": {
            "milestone_overdue_daily_alert": True,
            "report_go_release_ready": True,
            "submit_test_notify_qa": True,
            "milestone_auto_actual_dates": True,
        },
    },
    {
        "name": "轻量看板与持续运维模板（Kanban）",
        "description": "免去固定迭代仪式，适合线上缺陷应急、技术债治理与运维支持团队",
        "management_mode": "kanban",
        "default_milestones_json": [
            {"name": "月度稳定性与缺陷清零目标", "stage_type": "qa_regression", "platform_tags": ["all"], "offset_start": 0, "duration_days": 30, "depends_on_idx": [], "checklist": [{"title": "线上 P0/P1 缺陷清零", "required": True}]},
        ],
        "default_checklist_json": [],
        "default_gate_config_json": {"max_open_p0": 0, "max_open_p1": 2, "min_pass_rate": 90.0},
        "default_automation_json": {"p0_auto_blocker": True},
    },
]


async def ensure_system_templates(db: AsyncSession, tenant_id: uuid.UUID) -> list[ProjectTemplate]:
    """幂等初始化当前租户的 4 套系统内置模板"""
    existing = list(
        (
            await db.execute(
                select(ProjectTemplate)
                .where(
                    ProjectTemplate.tenant_id == tenant_id,
                    ProjectTemplate.is_deleted.is_(False),
                )
                .order_by(ProjectTemplate.is_system.desc(), ProjectTemplate.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    existing_sys_names = {t.name for t in existing if t.is_system}
    created_any = False
    for tpl in SYSTEM_PROJECT_TEMPLATES:
        if tpl["name"] in existing_sys_names:
            continue
        obj = ProjectTemplate(
            tenant_id=tenant_id,
            name=tpl["name"],
            description=tpl["description"],
            management_mode=tpl["management_mode"],
            is_system=True,
            default_milestones_json=tpl["default_milestones_json"],
            default_gate_config_json=tpl["default_gate_config_json"],
            default_checklist_json=tpl["default_checklist_json"],
            default_automation_json=tpl["default_automation_json"],
        )
        db.add(obj)
        existing.append(obj)
        created_any = True
    if created_any:
        await db.flush()
    return existing


async def apply_template_to_project(
    db: AsyncSession,
    *,
    project: Project,
    template: ProjectTemplate,
    actor_id: uuid.UUID | None,
    init_default_containers: bool = False,
) -> list[ProjectMilestone]:
    """根据模板为新项目生成阶段里程碑清单（可选同步初始化默认首发版本 v1.0.0 与智能排期 Sprint 1）"""
    base_date = project.planned_start_date or date.today()
    defs = template.default_milestones_json or []
    created: list[ProjectMilestone] = []
    for idx, item in enumerate(defs):
        off = int(item.get("offset_start", idx * 5) or 0)
        dur = max(1, int(item.get("duration_days", 3) or 3))
        p_start = base_date + timedelta(days=off)
        p_end = p_start + timedelta(days=dur - 1)
        chk_list = []
        for c_idx, c in enumerate(item.get("checklist") or []):
            chk_list.append(
                {
                    "id": c.get("id") or f"chk_{idx}_{c_idx}_{uuid.uuid4().hex[:6]}",
                    "title": c.get("title") or "交付检查项",
                    "required": bool(c.get("required", True)),
                    "done": False,
                    "link_url": c.get("link_url"),
                    "checked_by": None,
                    "checked_at": None,
                }
            )
        ms = ProjectMilestone(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=item.get("name") or f"阶段 {idx + 1}",
            description=item.get("description"),
            stage_type=item.get("stage_type") or "custom",
            parallel_group=item.get("parallel_group"),
            platform_tags=list(item.get("platform_tags") or ["all"]),
            depends_on_ids=[],
            status="pending",
            owner_id=actor_id,
            planned_start=p_start,
            planned_end=p_end,
            planned_hours=item.get("planned_hours"),
            sort_order=idx * 10,
            checklist_json=chk_list,
            deliverables_json=[],
            created_by_id=actor_id,
        )
        db.add(ms)
        created.append(ms)
    await db.flush()
    # 回填前置依赖 UUID
    for idx, item in enumerate(defs):
        dep_indices = item.get("depends_on_idx") or []
        dep_ids = [str(created[i].id) for i in dep_indices if isinstance(i, int) and 0 <= i < len(created) and i != idx]
        if dep_ids:
            created[idx].depends_on_ids = dep_ids
    if not project.planned_start_date and created:
        project.planned_start_date = min(m.planned_start for m in created if m.planned_start)
        project.start_date = project.planned_start_date.isoformat()
    if not project.planned_end_date and created:
        project.planned_end_date = max(m.planned_end for m in created if m.planned_end)
        project.end_date = project.planned_end_date.isoformat()
    if template.default_automation_json and not project.automation_config_json:
        project.automation_config_json = dict(template.default_automation_json)

    # 按需同步初始化默认首发版本 v1.0.0 与首期迭代 Sprint 1（防重、防跨测试窗口假碰撞）
    if init_default_containers:
        existing_vers = list(
            (
                await db.execute(
                    select(Version).where(
                        Version.tenant_id == project.tenant_id,
                        Version.project_id == project.id,
                        Version.is_deleted.is_(False),
                    )
                )
            )
            .scalars()
            .all()
        )
        target_ver: Version | None = existing_vers[0] if existing_vers else None
        max_end = max((m.planned_end for m in created if m.planned_end), default=(project.planned_end_date or (base_date + timedelta(days=14))))
        if target_ver is None:
            ver_chk = [
                {
                    "id": c.get("id") or f"vchk_{ci}_{uuid.uuid4().hex[:6]}",
                    "title": c.get("title") or "发布检查项",
                    "required": bool(c.get("required", True)),
                    "done": False,
                }
                for ci, c in enumerate(template.default_checklist_json or [])
                if isinstance(c, dict)
            ]
            target_ver = Version(
                id=uuid.uuid4(),
                tenant_id=project.tenant_id,
                project_id=project.id,
                version_number="v1.0.0",
                version_name="初始首发版本",
                product_name=project.product_module,
                status="in_progress",
                target_release_date=max_end,
                release_checklist=ver_chk,
                pm_id=actor_id,
                created_by_id=actor_id,
            )
            db.add(target_ver)
            await db.flush()
            for ms in created:
                if ms.version_id is None:
                    ms.version_id = target_ver.id

        eff_mode = (project.management_mode or template.management_mode or "scrum").lower()
        if eff_mode != "kanban":
            existing_sp = (
                await db.execute(
                    select(ProjectSprint.id).where(
                        ProjectSprint.tenant_id == project.tenant_id,
                        ProjectSprint.project_id == project.id,
                        ProjectSprint.is_deleted.is_(False),
                    )
                )
            ).first()
            if not existing_sp:
                dev_ms = [m for m in created if m.stage_type in ("dev", "submit_test") and m.planned_start and m.planned_end]
                if dev_ms:
                    sp_start = min(m.planned_start for m in dev_ms if m.planned_start)
                    sp_end = max(m.planned_end for m in dev_ms if m.planned_end)
                else:
                    qa_starts = [m.planned_start for m in created if m.stage_type in ("qa_regression", "freeze", "release") and m.planned_start]
                    cap_end = min(qa_starts) if qa_starts else max_end
                    sp_start = base_date
                    sp_end = max(sp_start, min(base_date + timedelta(days=13), cap_end))
                sp = ProjectSprint(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    version_id=target_ver.id if target_ver else None,
                    name="Sprint 1",
                    goal="首期核心研发冲刺",
                    status="active",
                    start_date=sp_start,
                    end_date=sp_end,
                    started_at=utc_now(),
                    capacity_points=120,
                    created_by_id=actor_id,
                )
                db.add(sp)

    await db.flush()
    return created


# ===================== 成员与旧 4 张领队表双向同步 =====================

async def sync_legacy_leads_from_members(db: AsyncSession, project: Project) -> None:
    """将 project_members 的 titles（pm/po/dev_lead/test_lead）同步回存量 4 张多对多领队表，确保旧接口 100% 兼容"""
    members = list(
        (
            await db.execute(
                select(ProjectMember)
                .where(ProjectMember.project_id == project.id, ProjectMember.tenant_id == project.tenant_id)
                .options(selectinload(ProjectMember.user))
            )
        )
        .scalars()
        .all()
    )
    pm_users: list[User] = []
    po_users: list[User] = []
    dev_users: list[User] = []
    test_users: list[User] = []
    for m in members:
        if not m.user:
            continue
        titles = set(m.titles or [])
        if "pm" in titles:
            pm_users.append(m.user)
        if "po" in titles:
            po_users.append(m.user)
        if "dev_lead" in titles:
            dev_users.append(m.user)
        if "test_lead" in titles:
            test_users.append(m.user)

    project.project_managers = pm_users
    project.product_owners = po_users
    project.dev_leads = dev_users
    project.test_leads = test_users


async def sync_members_from_legacy_lead_ids(
    db: AsyncSession,
    project: Project,
    *,
    owner_id: uuid.UUID | None,
    pm_ids: list[uuid.UUID] | None = None,
    po_ids: list[uuid.UUID] | None = None,
    dev_ids: list[uuid.UUID] | None = None,
    test_ids: list[uuid.UUID] | None = None,
    actor_id: uuid.UUID | None = None,
) -> list[uuid.UUID]:
    """当旧接口通过 project_manager_ids 等更新领队时，双向同步写入 project_members，返回受影响用户 ID"""
    existing_rows = list(
        (
            await db.execute(
                select(ProjectMember).where(
                    ProjectMember.project_id == project.id,
                    ProjectMember.tenant_id == project.tenant_id,
                )
            )
        )
        .scalars()
        .all()
    )
    by_uid: dict[uuid.UUID, ProjectMember] = {m.user_id: m for m in existing_rows}
    affected: set[uuid.UUID] = set()

    # 严格限制所有待同步领队 ID 归属当前租户（防跨租户 PII 泄露）
    all_raw_ids: set[uuid.UUID] = set()
    if owner_id:
        all_raw_ids.add(owner_id)
    for lst in (pm_ids, po_ids, dev_ids, test_ids):
        if lst:
            all_raw_ids.update(lst)
    valid_tenant_uids: set[uuid.UUID] = set()
    if all_raw_ids:
        valid_tenant_uids = set(
            (
                await db.execute(
                    select(User.id).where(User.id.in_(all_raw_ids), User.tenant_id == project.tenant_id)
                )
            )
            .scalars()
            .all()
        )

    def _ensure_member(uid: uuid.UUID, default_role: str) -> ProjectMember | None:
        if uid not in valid_tenant_uids:
            return None
        m = by_uid.get(uid)
        if m is None:
            m = ProjectMember(
                tenant_id=project.tenant_id,
                project_id=project.id,
                user_id=uid,
                role=default_role,
                titles=[],
                added_by_id=actor_id,
            )
            db.add(m)
            by_uid[uid] = m
            affected.add(uid)
        elif PROJECT_ROLE_RANK.get(default_role, 0) > PROJECT_ROLE_RANK.get(m.role, 0):
            m.role = default_role
            affected.add(uid)
        return m

    if owner_id:
        _ensure_member(owner_id, "project_owner")

    title_inputs = [
        ("pm", pm_ids, "project_admin"),
        ("po", po_ids, "member"),
        ("dev_lead", dev_ids, "member"),
        ("test_lead", test_ids, "member"),
    ]
    for title_key, id_list, min_role in title_inputs:
        if id_list is None:
            continue
        target_set = {uid for uid in id_list if uid in valid_tenant_uids}
        # 移除旧成员上不再具备的职能标签
        for uid, m in by_uid.items():
            cur_titles = list(m.titles or [])
            if title_key in cur_titles and uid not in target_set:
                m.titles = [t for t in cur_titles if t != title_key]
                affected.add(uid)
        # 赋予新成员职能标签
        for uid in target_set:
            m = _ensure_member(uid, min_role)
            if m is None:
                continue
            cur_titles = list(m.titles or [])
            if title_key not in cur_titles:
                m.titles = sorted(set(cur_titles + [title_key]))
                affected.add(uid)

    await db.flush()
    return list(affected)


# ===================== DAG 环检测 & 进度平滑计算 =====================

def validate_milestone_dag(milestones: list[ProjectMilestone]) -> None:
    """DFS 检测里程碑前置依赖是否存在环，存在则抛 400"""
    adj: dict[str, list[str]] = {str(m.id): [str(x) for x in (m.depends_on_ids or [])] for m in milestones}
    state: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=visited

    def dfs(node: str) -> None:
        state[node] = 1
        for dep in adj.get(node, []):
            if dep not in adj:
                continue
            st = state.get(dep, 0)
            if st == 1:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="节点前置依赖存在循环环路，请检查依赖关系",
                )
            if st == 0:
                dfs(dep)
        state[node] = 2

    for nid in adj:
        if state.get(nid, 0) == 0:
            dfs(nid)


def compute_milestone_progress(
    ms: ProjectMilestone,
    *,
    bound_test_info: dict[str, Any] | None = None,
    wi_info: dict[str, Any] | None = None,
) -> int:
    """
    平滑计算单个里程碑进度 0-100（v2.5 动态联动演进）：
    1. 节点显式已完成 或 绑定的测试轮次已全部结轮 -> 100%；
    2. 绑定了已实例化的测试轮次/计划（且含用例） -> 实时映射真实用例执行率；
    3. 挂载了关联工作项（WITask / WIRequirement） -> 实时映射工作项完成率；
    4. 配置了交付物 Checklist -> 按勾选比例计算；
    5. 兜底：in_progress / delayed 返回 30%，pending 返回 0%。
    """
    if ms.status == "completed":
        return 100
    if bound_test_info:
        if bound_test_info.get("all_closed"):
            return 100
        if int(bound_test_info.get("total_cases", 0) or 0) > 0:
            pct = round(float(bound_test_info.get("execution_rate", 0) or 0))
            return min(99, max(0, int(pct)))
    if wi_info and (int(wi_info.get("task_total", 0) or 0) + int(wi_info.get("req_total", 0) or 0)) > 0:
        pct = round(float(wi_info.get("progress_pct", 0) or 0))
        return min(99, max(0, int(pct)))
    checklist = ms.checklist_json or []
    if checklist:
        done_cnt = sum(1 for item in checklist if isinstance(item, dict) and item.get("done"))
        pct = round((done_cnt / len(checklist)) * 100)
        return min(99, max(0, int(pct))) if ms.status != "completed" else 100
    if ms.status in ("in_progress", "delayed"):
        return 30
    return 0


async def load_milestones_linked_progress(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    milestones: list[ProjectMilestone],
) -> tuple[dict[uuid.UUID, dict[str, Any]], dict[uuid.UUID, dict[str, Any]]]:
    """批量拉取里程碑绑定的测试轮次执行进度与关联需求/任务完成进度（2 次聚合查询，零 N+1）"""
    if not milestones:
        return {}, {}
    mids = [m.id for m in milestones]
    gate_bindings = {
        m.id: m.gate_binding_json
        for m in milestones
        if isinstance(m.gate_binding_json, dict) and m.gate_binding_json
    }
    bound_test_map: dict[uuid.UUID, dict[str, Any]] = {}
    wi_progress_map: dict[uuid.UUID, dict[str, Any]] = {}
    if module_registry.is_enabled("test_management"):
        try:
            from app.modules.test_management.facade import get_milestone_bound_testing_progress_batch

            bound_test_map = await get_milestone_bound_testing_progress_batch(
                db,
                tenant_id=tenant_id,
                milestone_ids=mids,
                gate_bindings=gate_bindings,
            )
        except Exception:
            bound_test_map = {}
    if module_registry.is_enabled("work_items"):
        try:
            from app.modules.work_items.facade import get_milestone_work_items_progress_batch

            wi_progress_map = await get_milestone_work_items_progress_batch(
                db,
                tenant_id=tenant_id,
                project_id=project_id,
                milestone_ids=mids,
            )
        except Exception:
            wi_progress_map = {}
    return bound_test_map, wi_progress_map


def compute_milestone_stay_days(ms: ProjectMilestone, today: date | None = None) -> int:
    """计算节点在当前状态的自然日停留天数"""
    now = utc_now()
    ref = ms.status_changed_at or ms.updated_at or ms.created_at
    if not ref:
        return 0
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)
    delta = (now - ref).days
    return max(0, int(delta))


def compute_milestone_delay_days(ms: ProjectMilestone, today: date | None = None) -> int:
    """按自然日计算节点当前逾期天数（已完成且按期返回 0；未完成且过 planned_end 返回正天数）"""
    ref_day = today or date.today()
    if ms.status == "completed":
        if ms.planned_end and ms.actual_end and ms.actual_end > ms.planned_end:
            return (ms.actual_end - ms.planned_end).days
        return 0
    if ms.planned_end and ref_day > ms.planned_end:
        return (ref_day - ms.planned_end).days
    return 0


# ===================== 透明可解释健康度引擎 & 快照刷新 =====================

async def evaluate_project_health_and_metrics(
    db: AsyncSession,
    *,
    project: Project,
) -> dict[str, Any]:
    """
    计算项目客观健康灯（分阶段按模块启用状态动态跳过未就绪规则）、原因胶囊与多段进度快照。
    返回可直接写入 projects.metrics_cache_json 与 health_* 的完整结果。
    """
    today = date.today()
    tenant_id = project.tenant_id

    # 1. 拉取项目里程碑
    milestones = list(
        (
            await db.execute(
                select(ProjectMilestone)
                .where(
                    ProjectMilestone.tenant_id == tenant_id,
                    ProjectMilestone.project_id == project.id,
                    ProjectMilestone.is_deleted.is_(False),
                )
                .order_by(ProjectMilestone.sort_order.asc(), ProjectMilestone.planned_start.asc().nullslast())
            )
        )
        .scalars()
        .all()
    )

    bound_test_map, wi_progress_map = await load_milestones_linked_progress(
        db, tenant_id=tenant_id, project_id=project.id, milestones=milestones
    )

    ms_total = len(milestones)
    ms_completed = 0
    ms_in_progress = 0
    ms_delayed = 0
    ms_pending = 0
    ms_progress_sum = 0
    overdue_critical: list[dict[str, Any]] = []
    near_due_warn: list[dict[str, Any]] = []
    submit_test_end: date | None = None
    planned_qa_start: date | None = None
    next_milestone: dict[str, Any] | None = None

    for m in milestones:
        bt = bound_test_map.get(m.id)
        wi = wi_progress_map.get(m.id)
        prog = compute_milestone_progress(m, bound_test_info=bt, wi_info=wi)
        ms_progress_sum += prog
        delay = compute_milestone_delay_days(m, today)
        is_eff_done = m.status == "completed" or bool(bt and bt.get("all_closed"))
        if is_eff_done:
            ms_completed += 1
        elif delay > 0 or m.status == "delayed":
            ms_delayed += 1
            if delay > 2:
                overdue_critical.append({"id": str(m.id), "name": m.name, "delay_days": delay})
        elif m.status == "in_progress" or bool(bt and bt.get("instantiated")):
            ms_in_progress += 1
            if m.planned_end and 0 <= (m.planned_end - today).days <= 2 and prog < 70:
                near_due_warn.append({"id": str(m.id), "name": m.name, "days_left": (m.planned_end - today).days})
        else:
            ms_pending += 1
            if m.planned_end and 0 <= (m.planned_end - today).days <= 2:
                near_due_warn.append({"id": str(m.id), "name": m.name, "days_left": (m.planned_end - today).days})

        if m.stage_type == "submit_test" and not is_eff_done and m.planned_end:
            submit_test_end = max(submit_test_end, m.planned_end) if submit_test_end else m.planned_end
        if m.stage_type == "qa_regression" and not is_eff_done and m.planned_start:
            planned_qa_start = min(planned_qa_start, m.planned_start) if planned_qa_start else m.planned_start

        if not is_eff_done and next_milestone is None:
            next_milestone = {
                "id": str(m.id),
                "name": m.name,
                "planned_end": m.planned_end.isoformat() if m.planned_end else None,
                "days_left": (m.planned_end - today).days if m.planned_end else None,
                "status": m.status,
            }

    # 2. 拉取项目版本
    versions = list(
        (
            await db.execute(
                select(Version).where(
                    Version.tenant_id == tenant_id,
                    Version.project_id == project.id,
                    Version.is_deleted.is_(False),
                )
            )
        )
        .scalars()
        .all()
    )
    version_ids = [v.id for v in versions]

    # 3. 经 work_items.facade 聚合缺陷（Phase B1 起叠加需求/任务）
    defect_stats = {"open": 0, "p0": 0, "p1": 0, "total": 0, "closed": 0}
    req_stats = {"total": 0, "done": 0, "in_progress": 0, "scope_change": 0}
    task_stats = {"total": 0, "done": 0, "overdue": 0}
    if module_registry.is_enabled("work_items"):
        from app.modules.work_items.facade import (
            get_open_high_severity_counts_by_project,
            get_project_summary,
        )

        hi_map = await get_open_high_severity_counts_by_project(
            db, tenant_id=tenant_id, project_ids=[project.id]
        )
        hi = hi_map.get(project.id, {})
        sum_map = await get_project_summary(db, tenant_id=tenant_id, project_ids=[project.id])
        sm = sum_map.get(project.id, {})
        defect_stats = {
            "total": int(sm.get("total", 0) or 0),
            "closed": int(sm.get("closed", 0) or 0),
            "open": int(hi.get("open", sm.get("open", 0)) or 0),
            "p0": int(hi.get("p0", 0) or 0),
            "p1": int(hi.get("p1", 0) or 0),
        }
        # Phase B1：经 work_items.facade 消费需求与研发任务汇总
        try:
            from app.modules.work_items import facade as wi_facade

            if hasattr(wi_facade, "get_project_req_task_summary"):
                rt = await wi_facade.get_project_req_task_summary(db, tenant_id=tenant_id, project_id=project.id)
                req_stats = {
                    "total": int(rt.get("req_total", 0) or 0),
                    "done": int(rt.get("req_done", 0) or 0),
                    "in_progress": int(rt.get("req_open", 0) or 0),
                    "in_testing": int(rt.get("req_in_testing", 0) or 0),
                    "scope_change": int(rt.get("req_scope_change_count", 0) or 0),
                }
                task_stats = {
                    "total": int(rt.get("task_total", 0) or 0),
                    "done": int(rt.get("task_done", 0) or 0),
                    "open": int(rt.get("task_open", 0) or 0),
                    "dev_total": int(rt.get("dev_task_total", 0) or 0),
                    "dev_done": int(rt.get("dev_task_done", 0) or 0),
                    "dev_hours_total": float(rt.get("dev_hours_total", 0.0) or 0.0),
                    "dev_hours_done": float(rt.get("dev_hours_done", 0.0) or 0.0),
                    "qa_total": int(rt.get("qa_task_total", 0) or 0),
                    "qa_done": int(rt.get("qa_task_done", 0) or 0),
                    "qa_hours_total": float(rt.get("qa_hours_total", 0.0) or 0.0),
                    "qa_hours_done": float(rt.get("qa_hours_done", 0.0) or 0.0),
                }
        except Exception:
            pass

    # 3.5 拉取项目活跃迭代与 RAID 风险台账（Phase B2）
    active_sprints = list(
        (
            await db.execute(
                select(ProjectSprint).where(
                    ProjectSprint.tenant_id == tenant_id,
                    ProjectSprint.project_id == project.id,
                    ProjectSprint.is_deleted.is_(False),
                    ProjectSprint.status == "active",
                )
            )
        )
        .scalars()
        .all()
    )
    active_sprint_summary: dict[str, Any] | None = None
    sprint_lagging = False
    if active_sprints:
        sp = active_sprints[0]
        sp_stats: dict[str, Any] = {}
        if module_registry.is_enabled("work_items"):
            from app.modules.work_items.facade import get_sprint_work_items_stats

            sp_stats = await get_sprint_work_items_stats(
                db,
                tenant_id=tenant_id,
                project_id=project.id,
                sprint_id=sp.id,
                committed_scope=sp.committed_scope_json or None,
            )
        tot_pts = float(sp_stats.get("total_points", 0) or 0)
        done_pts = float(sp_stats.get("completed_points", 0) or 0)
        rem_pts = float(sp_stats.get("remaining_points", max(0.0, tot_pts - done_pts)) or 0)
        comm_pts = float(sp_stats.get("committed_points", tot_pts) or 0)
        comp_pct = round((done_pts / tot_pts) * 100, 1) if tot_pts > 0 else 0.0
        elapsed_pct = 0.0
        if sp.start_date and sp.end_date and sp.end_date > sp.start_date:
            tot_d = (sp.end_date - sp.start_date).days
            elap_d = max(0, min(tot_d, (today - sp.start_date).days))
            elapsed_pct = round((elap_d / tot_d) * 100, 1)
            ideal_rem = max(0.0, comm_pts * (1.0 - elap_d / tot_d))
            if comm_pts > 0 and elap_d > 0 and (rem_pts - ideal_rem) / comm_pts > 0.20:
                sprint_lagging = True
        active_sprint_summary = {
            "id": str(sp.id),
            "name": sp.name,
            "start_date": sp.start_date.isoformat() if sp.start_date else None,
            "end_date": sp.end_date.isoformat() if sp.end_date else None,
            "total_points": tot_pts,
            "completed_points": done_pts,
            "added_points": float(sp_stats.get("added_points", 0) or 0),
            "completion_pct": comp_pct,
            "elapsed_pct": elapsed_pct,
        }

    open_risks = list(
        (
            await db.execute(
                select(ProjectRisk).where(
                    ProjectRisk.tenant_id == tenant_id,
                    ProjectRisk.project_id == project.id,
                    ProjectRisk.is_deleted.is_(False),
                    ProjectRisk.status.in_(("open", "mitigating")),
                )
            )
        )
        .scalars()
        .all()
    )
    high_risks = [r for r in open_risks if r.level == "high"]
    overdue_high_risks = [r for r in high_risks if r.due_date and today > r.due_date]
    risk_stats = {
        "open_total": len(open_risks),
        "open_high": len(high_risks),
        "overdue_high": len(overdue_high_risks),
    }

    # 3.6 只读消费代码仓库异步活跃快照（经 ai_platform.facade 严守模块边界，严禁同步执行 git）
    code_activity = {"repo_count": 0, "commits_7d": 0, "last_commit_at": None, "stalled_5d": False}
    if module_registry.is_enabled("ai_platform"):
        try:
            from app.modules.ai_platform.facade import list_project_code_repos_activity

            repos = await list_project_code_repos_activity(db, tenant_id=tenant_id, project_id=project.id)
            if repos:
                commits_7d = 0
                latest_commit_iso: str | None = None
                for rp in repos:
                    snap = rp.get("activity_snapshot") or {}
                    if snap:
                        commits_7d += int(snap.get("commits_7d", 0) or 0)
                        lc = snap.get("last_commit_at")
                        if lc and (latest_commit_iso is None or str(lc) > latest_commit_iso):
                            latest_commit_iso = str(lc)
                proj_st = project.status.value if hasattr(project.status, "value") else str(project.status)
                stalled = False
                if proj_st == "in_progress" and commits_7d == 0 and latest_commit_iso:
                    try:
                        lc_day = date.fromisoformat(latest_commit_iso[:10])
                        if (today - lc_day).days >= 5:
                            stalled = True
                    except ValueError:
                        pass
                code_activity = {
                    "repo_count": len(repos),
                    "commits_7d": commits_7d,
                    "last_commit_at": latest_commit_iso,
                    "stalled_5d": stalled,
                }
        except Exception:
            pass

    # 4. 经 test_management.facade 聚合测试计划与窗口挤压检测
    test_stats = {"plan_count": 0, "execution_rate": 0.0, "pass_rate": 0.0, "total_cases": 0}
    squeeze_days = 0
    squeeze_detail: dict[str, Any] | None = None
    if module_registry.is_enabled("test_management"):
        from app.modules.test_management.facade import get_project_master_plan_testing_track

        t_track = await get_project_master_plan_testing_track(
            db, tenant_id=tenant_id, project_id=project.id, version_ids=version_ids
        )
        test_stats = {
            "plan_count": t_track["plan_count"],
            "execution_rate": t_track["execution_rate"],
            "pass_rate": t_track["pass_rate"],
            "total_cases": t_track["total_cases"],
        }
        # 窗口挤压检测：统一对齐甘特碰撞口径（未完成提测节点 / 活跃开发迭代结束日 vs 未结项测试计划或规划测试节点开始日）
        dev_end_dates: list[date] = []
        if submit_test_end:
            dev_end_dates.append(submit_test_end)
        for sp_act in active_sprints:
            if sp_act.end_date:
                dev_end_dates.append(sp_act.end_date)

        test_start_dates: list[date] = []
        if planned_qa_start:
            test_start_dates.append(planned_qa_start)
        for p in t_track["plans"]:
            if p.get("planned_start") and str(p.get("status") or "").lower() not in ("completed", "closed", "archived"):
                try:
                    test_start_dates.append(date.fromisoformat(p["planned_start"]))
                except ValueError:
                    pass
        if dev_end_dates and test_start_dates:
            latest_dev_end = max(dev_end_dates)
            earliest_test = min(test_start_dates)
            if latest_dev_end > earliest_test:
                squeeze_days = (latest_dev_end - earliest_test).days
                squeeze_detail = {
                    "submit_test_end": latest_dev_end.isoformat(),
                    "test_plan_start": earliest_test.isoformat(),
                    "squeeze_days": squeeze_days,
                }

    # 5. 分阶段动态评估健康度（透明可解释，数据源未就绪自动跳过）
    reasons: list[dict[str, Any]] = []
    rule_checks: list[dict[str, Any]] = []
    system_health = "green"

    # 规则 1：里程碑逾期 > 2 自然日 -> 红灯
    if overdue_critical:
        system_health = "red"
        worst = max(overdue_critical, key=lambda x: x["delay_days"])
        reasons.append(
            {
                "level": "red",
                "code": "milestone_overdue",
                "label": f"{len(overdue_critical)} 个节点逾期（最长 {worst['delay_days']} 天）",
                "target_tab": "plan",
                "target_id": worst["id"],
            }
        )
    rule_checks.append({"rule": "milestone_overdue", "enabled": True, "hit": bool(overdue_critical)})

    # 规则 2：挤压测试窗口 > 2 自然日 -> 红灯（Phase A 用提测里程碑 vs 测试计划开始）
    if squeeze_days > 2:
        system_health = "red"
        reasons.append(
            {
                "level": "red",
                "code": "test_window_squeezed",
                "label": f"提测挤压测试窗口 {squeeze_days} 天",
                "target_tab": "plan",
                "target_id": None,
            }
        )
    rule_checks.append(
        {"rule": "test_window_squeezed", "enabled": module_registry.is_enabled("test_management"), "hit": squeeze_days > 2}
    )

    # 规则 3：未关闭 P0 缺陷 -> 红灯
    if defect_stats["p0"] > 0:
        system_health = "red"
        reasons.append(
            {
                "level": "red",
                "code": "open_p0_defects",
                "label": f"{defect_stats['p0']} 个 P0 缺陷未关",
                "target_tab": "work_items",
                "target_id": None,
            }
        )
    rule_checks.append({"rule": "open_p0_defects", "enabled": module_registry.is_enabled("work_items"), "hit": defect_stats["p0"] > 0})

    # 规则 4：临近到期 <= 2 天且进度 < 70% -> 黄灯
    if near_due_warn:
        if system_health == "green":
            system_health = "yellow"
        reasons.append(
            {
                "level": "yellow",
                "code": "milestone_near_due",
                "label": f"{len(near_due_warn)} 个节点 2 天内到期",
                "target_tab": "plan",
                "target_id": near_due_warn[0]["id"],
            }
        )
    rule_checks.append({"rule": "milestone_near_due", "enabled": True, "hit": bool(near_due_warn)})

    # 规则 5：未关闭 P1 缺陷超过项目门禁 max_open_p1 上限 -> 黄灯
    max_open_p1 = 0
    if module_registry.is_enabled("test_management"):
        try:
            from app.modules.test_management.facade import get_quality_gate_config

            qg_cfg = await get_quality_gate_config(db, tenant_id=tenant_id, project_id=project.id)
            max_open_p1 = int(qg_cfg.get("max_open_p1", 0) or 0)
        except Exception:
            max_open_p1 = 0
    if defect_stats["p1"] > max_open_p1:
        if system_health == "green":
            system_health = "yellow"
        reasons.append(
            {
                "level": "yellow",
                "code": "open_p1_defects",
                "label": f"{defect_stats['p1']} 个 P1 缺陷未关（上限 {max_open_p1}）",
                "target_tab": "work_items",
                "target_id": None,
            }
        )
    rule_checks.append({"rule": "open_p1_defects", "enabled": module_registry.is_enabled("work_items"), "hit": defect_stats["p1"] > max_open_p1})

    # 规则 6：高优 RAID 风险/阻塞逾期 -> 红灯；存在高优未解决风险 -> 黄灯
    if overdue_high_risks:
        system_health = "red"
        reasons.append(
            {
                "level": "red",
                "code": "high_risk_overdue",
                "label": f"{len(overdue_high_risks)} 个高优风险/阻塞已逾期",
                "target_tab": "docs",
                "target_id": str(overdue_high_risks[0].id),
            }
        )
    elif high_risks:
        if system_health == "green":
            system_health = "yellow"
        reasons.append(
            {
                "level": "yellow",
                "code": "high_risk_open",
                "label": f"{len(high_risks)} 个高优风险/阻塞待解决",
                "target_tab": "docs",
                "target_id": str(high_risks[0].id),
            }
        )
    rule_checks.append({"rule": "high_risk_overdue", "enabled": True, "hit": bool(overdue_high_risks)})

    # 规则 7：进行中迭代燃尽严重滞后（时间过 60% 但完成不足 30%） -> 黄灯
    if sprint_lagging and active_sprint_summary:
        if system_health == "green":
            system_health = "yellow"
        reasons.append(
            {
                "level": "yellow",
                "code": "sprint_burndown_lag",
                "label": f"迭代「{active_sprint_summary['name']}」燃尽滞后（{active_sprint_summary['completion_pct']}%）",
                "target_tab": "plan",
                "target_id": active_sprint_summary["id"],
            }
        )
    rule_checks.append({"rule": "sprint_burndown_lag", "enabled": bool(active_sprint_summary), "hit": sprint_lagging})

    # 规则 8：进行中项目关联代码仓连续 5 日无提交（异步快照只读） -> 黄灯
    if code_activity.get("stalled_5d"):
        if system_health == "green":
            system_health = "yellow"
        reasons.append(
            {
                "level": "yellow",
                "code": "code_repo_stalled_5d",
                "label": "关联代码仓近 5 天无提交活跃",
                "target_tab": "docs",
                "target_id": None,
            }
        )
    rule_checks.append(
        {
            "rule": "code_repo_stalled_5d",
            "enabled": bool(code_activity.get("repo_count", 0) > 0),
            "hit": bool(code_activity.get("stalled_5d")),
        }
    )

    # 6. 项目整体进度计算（平滑推进）
    if project.progress_mode == "manual":
        progress_pct = int(project.progress_pct or 0)
    elif project.progress_mode == "auto_work_items" and (req_stats["total"] + task_stats["total"]) > 0:
        tot_w = req_stats["total"] + task_stats["total"]
        done_w = req_stats["done"] + task_stats["done"]
        progress_pct = round((done_w / tot_w) * 100)
    elif ms_total > 0:
        progress_pct = round(ms_progress_sum / ms_total)
    else:
        progress_pct = 0

    metrics_cache = {
        "progress_pct": progress_pct,
        "has_plan": ms_total > 0 or test_stats["plan_count"] > 0,
        "system_health": system_health,
        "milestones": {
            "total": ms_total,
            "completed": ms_completed,
            "in_progress": ms_in_progress,
            "delayed": ms_delayed,
            "pending": ms_pending,
        },
        "defects": defect_stats,
        "requirements": req_stats,
        "tasks": task_stats,
        "risks": risk_stats,
        "active_sprint": active_sprint_summary,
        "code_activity": code_activity,
        "testing": test_stats,
        "versions_count": len(versions),
        "next_milestone": next_milestone,
        "squeeze": squeeze_detail,
        "rule_checks": rule_checks,
    }

    return {
        "system_health": system_health,
        "effective_health": project.health_status if project.health_override_mode == "manual" else system_health,
        "reasons": reasons,
        "progress_pct": progress_pct,
        "metrics_cache": metrics_cache,
    }


async def refresh_project_metrics_cache(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
) -> dict[str, Any] | None:
    """重算并落盘 projects.metrics_cache_json、progress_pct、health_*（防项目列表 N+1）"""
    proj = (
        await db.execute(
            select(Project).where(
                Project.id == project_id,
                Project.tenant_id == tenant_id,
                Project.is_deleted.is_(False),
            )
        )
    ).scalars().first()
    if not proj:
        return None
    # 先失效旧简报缓存，避免重算期间并发请求读到陈旧快照
    try:
        from app.core.redis import redis_client

        if redis_client:
            await redis_client.delete(f"proj:brief:{tenant_id}:{project_id}")
    except Exception:
        pass
    res = await evaluate_project_health_and_metrics(db, project=proj)
    proj.metrics_cache_json = res["metrics_cache"]
    proj.metrics_refreshed_at = utc_now()
    proj.health_reasons_json = res["reasons"]
    if proj.progress_mode != "manual":
        proj.progress_pct = res["progress_pct"]
    if proj.health_override_mode != "manual":
        proj.health_status = res["system_health"]
    await db.flush()
    # 主动清除概览简报 Redis 缓存，确保任意工作项/节点流转后切回概览页数据 0 延迟一致
    try:
        from app.core.redis import redis_client

        if redis_client:
            await redis_client.delete(f"proj:brief:{tenant_id}:{project_id}")
    except Exception:
        pass
    return res


# ===================== 三轨树形甘特图装配 =====================

async def build_project_master_plan(
    db: AsyncSession,
    *,
    project: Project,
) -> dict[str, Any]:
    """
    装配「综合计划三轨树形甘特图」数据：
    - Track 1 (project): 项目计划 · 关键里程碑 DAG（支持管理员拖拽调期与防误触）
    - Track 2 (dev):     开发计划 · 迭代/需求/任务（Phase B 启用，Phase A 预留结构插槽）
    - Track 3 (testing): 测试计划 · 实时联动 test_management（严格只读，含多端轮次与研发自测单）
    同时输出碰撞挤压警示带（collisions）与时间轴建议边界。
    """
    today = date.today()
    tenant_id = project.tenant_id

    milestones = list(
        (
            await db.execute(
                select(ProjectMilestone)
                .where(
                    ProjectMilestone.tenant_id == tenant_id,
                    ProjectMilestone.project_id == project.id,
                    ProjectMilestone.is_deleted.is_(False),
                )
                .options(selectinload(ProjectMilestone.owner))
                .order_by(ProjectMilestone.sort_order.asc(), ProjectMilestone.planned_start.asc().nullslast())
            )
        )
        .scalars()
        .all()
    )

    versions = list(
        (
            await db.execute(
                select(Version)
                .where(
                    Version.tenant_id == tenant_id,
                    Version.project_id == project.id,
                    Version.is_deleted.is_(False),
                )
                .order_by(Version.target_release_date.asc().nullslast(), Version.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    version_map = {str(v.id): v for v in versions}
    version_ids = [v.id for v in versions]

    # 轨道 1：项目里程碑
    bound_test_map, wi_progress_map = await load_milestones_linked_progress(
        db, tenant_id=tenant_id, project_id=project.id, milestones=milestones
    )
    milestone_nodes: list[dict[str, Any]] = []
    all_dates: list[date] = []
    if project.planned_start_date:
        all_dates.append(project.planned_start_date)
    if project.planned_end_date:
        all_dates.append(project.planned_end_date)

    submit_milestones: list[dict[str, Any]] = []
    planned_qa_milestones: list[dict[str, Any]] = []
    for m in milestones:
        bt = bound_test_map.get(m.id)
        wi = wi_progress_map.get(m.id)
        delay = compute_milestone_delay_days(m, today)
        prog = compute_milestone_progress(m, bound_test_info=bt, wi_info=wi)
        stay = compute_milestone_stay_days(m, today)
        eff_status = (
            "completed"
            if (m.status == "completed" or bool(bt and bt.get("all_closed")))
            else ("delayed" if delay > 0 else ("in_progress" if (m.status == "pending" and bt and bt.get("instantiated")) else m.status))
        )
        v_obj = version_map.get(str(m.version_id)) if m.version_id else None
        for d_val in (m.planned_start, m.planned_end, m.baseline_end, m.actual_start, m.actual_end):
            if d_val:
                all_dates.append(d_val)
        node = {
            "id": str(m.id),
            "node_type": "milestone",
            "track": "project",
            "editable": True,
            "name": m.name,
            "description": m.description,
            "stage_type": m.stage_type,
            "parallel_group": m.parallel_group,
            "platform_tags": m.platform_tags or [],
            "depends_on_ids": [str(x) for x in (m.depends_on_ids or [])],
            "version_id": str(m.version_id) if m.version_id else None,
            "version_label": v_obj.version_number if v_obj else None,
            "status": eff_status,
            "raw_status": m.status,
            "progress_pct": prog,
            "delay_days": delay,
            "stay_days": stay,
            "owner_id": str(m.owner_id) if m.owner_id else None,
            "owner_name": (m.owner.full_name or m.owner.username) if m.owner else None,
            "planned_start": m.planned_start.isoformat() if m.planned_start else None,
            "planned_end": m.planned_end.isoformat() if m.planned_end else None,
            "planned_hours": float(m.planned_hours) if m.planned_hours is not None else None,
            "baseline_end": m.baseline_end.isoformat() if m.baseline_end else None,
            "actual_start": m.actual_start.isoformat() if m.actual_start else None,
            "actual_end": m.actual_end.isoformat() if m.actual_end else None,
            "sort_order": m.sort_order,
            "checklist_json": m.checklist_json or [],
            "deliverables_json": m.deliverables_json or [],
            "gate_binding_json": m.gate_binding_json,
            "bound_test": bt,
            "linked_work_items": wi,
            "last_nudged_at": m.last_nudged_at.isoformat() if m.last_nudged_at else None,
        }
        milestone_nodes.append(node)
        if m.stage_type == "submit_test" and m.planned_end and eff_status != "completed":
            submit_milestones.append(node)
        if m.stage_type == "qa_regression" and m.planned_start and eff_status != "completed" and not bt:
            planned_qa_milestones.append(node)

    # 轨道 2：开发计划（Sprint -> REQ -> TASK 树形轨道，经 work_items.facade 聚合）
    dev_track: list[dict[str, Any]] = []
    sprints = list(
        (
            await db.execute(
                select(ProjectSprint)
                .where(
                    ProjectSprint.tenant_id == tenant_id,
                    ProjectSprint.project_id == project.id,
                    ProjectSprint.is_deleted.is_(False),
                )
                .order_by(ProjectSprint.start_date.asc().nullslast(), ProjectSprint.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    dev_data: dict[str, Any] = {"requirements": [], "standalone_tasks": []}
    if module_registry.is_enabled("work_items"):
        from app.modules.work_items.facade import get_project_dev_track_for_gantt

        dev_data = await get_project_dev_track_for_gantt(
            db, tenant_id=tenant_id, project_id=project.id
        )

    reqs_by_sprint: dict[str | None, list[dict[str, Any]]] = {}
    for rn in dev_data.get("requirements") or []:
        reqs_by_sprint.setdefault(rn.get("sprint_id"), []).append(rn)
        for d_s in (rn.get("planned_start"), rn.get("planned_end")):
            if d_s:
                try:
                    all_dates.append(date.fromisoformat(d_s))
                except ValueError:
                    pass
    standalone_by_sprint: dict[str | None, list[dict[str, Any]]] = {}
    for tn in dev_data.get("standalone_tasks") or []:
        standalone_by_sprint.setdefault(tn.get("sprint_id"), []).append(tn)
        for d_s in (tn.get("planned_start"), tn.get("planned_end")):
            if d_s:
                try:
                    all_dates.append(date.fromisoformat(d_s))
                except ValueError:
                    pass

    def _build_dev_children(sp_key: str | None) -> list[dict[str, Any]]:
        ch: list[dict[str, Any]] = []
        for rn in reqs_by_sprint.get(sp_key, []):
            t_children = [
                {
                    "id": tk["id"],
                    "node_type": "task",
                    "track": "dev",
                    "editable": False,
                    "code": tk["code"],
                    "name": tk["title"],
                    "task_type": tk.get("task_type", "dev"),
                    "status": tk["status"],
                    "priority": tk["priority"],
                    "version_id": tk.get("version_id") or rn.get("version_id"),
                    "platform_tags": [tk["platform_tag"]] if tk.get("platform_tag") else [],
                    "owner_id": tk.get("owner_id"),
                    "owner_name": tk.get("assignee_name"),
                    "planned_start": tk.get("planned_start"),
                    "planned_end": tk.get("planned_end"),
                    "is_blocked": bool(tk.get("is_blocked", False)),
                    "blocked_reason": tk.get("blocked_reason"),
                    "progress_pct": 100 if tk["status"] == "done" else (50 if tk["status"] in ("in_progress", "in_review") else 0),
                    "link_url": f"/management/projects/{project.id}?tab=work_items&sub=tasks&task={tk['id']}",
                }
                for tk in (rn.get("tasks") or [])
            ]
            ch.append(
                {
                    "id": rn["id"],
                    "node_type": "requirement",
                    "track": "dev",
                    "editable": False,
                    "code": rn["code"],
                    "name": rn["title"],
                    "status": rn["status"],
                    "priority": rn["priority"],
                    "version_id": rn.get("version_id"),
                    "is_scope_change": rn.get("is_scope_change", False),
                    "platform_tags": rn.get("platform_tags") or [],
                    "owner_id": rn.get("owner_id"),
                    "owner_name": rn.get("owner_name"),
                    "planned_start": rn.get("planned_start"),
                    "planned_end": rn.get("planned_end"),
                    "progress_pct": rn.get("progress_pct", 0),
                    "task_total": rn.get("task_total", 0),
                    "task_done": rn.get("task_done", 0),
                    "dev_task_total": rn.get("dev_task_total", 0),
                    "dev_task_done": rn.get("dev_task_done", 0),
                    "qa_task_total": rn.get("qa_task_total", 0),
                    "qa_task_done": rn.get("qa_task_done", 0),
                    "link_url": f"/management/projects/{project.id}?tab=work_items&sub=requirements&req={rn['id']}",
                    "children": t_children,
                }
            )
        for tk in standalone_by_sprint.get(sp_key, []):
            ch.append(
                {
                    "id": tk["id"],
                    "node_type": "task",
                    "track": "dev",
                    "editable": False,
                    "code": tk["code"],
                    "name": tk["title"],
                    "task_type": tk.get("task_type", "dev"),
                    "status": tk["status"],
                    "priority": tk["priority"],
                    "version_id": tk.get("version_id"),
                    "platform_tags": [tk["platform_tag"]] if tk.get("platform_tag") else [],
                    "owner_id": tk.get("owner_id"),
                    "owner_name": tk.get("assignee_name"),
                    "planned_start": tk.get("planned_start"),
                    "planned_end": tk.get("planned_end"),
                    "is_blocked": bool(tk.get("is_blocked", False)),
                    "blocked_reason": tk.get("blocked_reason"),
                    "progress_pct": 100 if tk["status"] == "done" else (50 if tk["status"] in ("in_progress", "in_review") else 0),
                    "link_url": f"/management/projects/{project.id}?tab=work_items&sub=tasks&task={tk['id']}",
                }
            )
        return ch

    active_sprint_ends: list[dict[str, Any]] = []
    for sp in sprints:
        sp_key = str(sp.id)
        for d_val in (sp.start_date, sp.end_date):
            if d_val:
                all_dates.append(d_val)
        children = _build_dev_children(sp_key)
        tot_c = len(children)
        avg_p = round(sum(c.get("progress_pct", 0) for c in children) / tot_c) if tot_c > 0 else (100 if sp.status == "completed" else 0)
        sp_ver_ids = list(
            dict.fromkeys(
                [
                    *([str(sp.version_id)] if getattr(sp, "version_id", None) else []),
                    *[c["version_id"] for c in children if c.get("version_id")],
                ]
            )
        )
        sp_node = {
            "id": sp_key,
            "node_type": "sprint",
            "track": "dev",
            "editable": False,
            "code": "SPRINT",
            "name": sp.name,
            "status": sp.status,
            "version_id": str(sp.version_id) if getattr(sp, "version_id", None) else (sp_ver_ids[0] if len(sp_ver_ids) == 1 else None),
            "version_ids": sp_ver_ids,
            "owner_id": str(sp.owner_id) if getattr(sp, "owner_id", None) else None,
            "planned_start": sp.start_date.isoformat() if sp.start_date else None,
            "planned_end": sp.end_date.isoformat() if sp.end_date else None,
            "progress_pct": avg_p,
            "children": children,
        }
        dev_track.append(sp_node)
        if sp.status in ("active", "planned") and sp.end_date:
            active_sprint_ends.append(sp_node)

    unassigned_children = _build_dev_children(None)
    if unassigned_children:
        u_starts = [date.fromisoformat(c["planned_start"]) for c in unassigned_children if c.get("planned_start")]
        u_ends = [date.fromisoformat(c["planned_end"]) for c in unassigned_children if c.get("planned_end")]
        dev_track.append(
            {
                "id": f"backlog_{project.id}",
                "node_type": "backlog_group",
                "track": "dev",
                "editable": False,
                "code": "BACKLOG",
                "name": "未分配迭代的需求与任务",
                "status": "planned",
                "planned_start": min(u_starts).isoformat() if u_starts else None,
                "planned_end": max(u_ends).isoformat() if u_ends else None,
                "progress_pct": round(sum(c.get("progress_pct", 0) for c in unassigned_children) / len(unassigned_children)),
                "children": unassigned_children,
            }
        )

    # 轨道 3：测试计划（严格只读，实时聚合 test_management）
    testing_track: list[dict[str, Any]] = []
    if module_registry.is_enabled("test_management"):
        from app.modules.test_management.facade import get_project_master_plan_testing_track

        t_data = await get_project_master_plan_testing_track(
            db, tenant_id=tenant_id, project_id=project.id, version_ids=version_ids
        )
        for p in t_data["plans"]:
            children: list[dict[str, Any]] = []
            for st in p.get("self_tests") or []:
                children.append(
                    {
                        "id": st["id"],
                        "node_type": "self_test",
                        "track": "testing",
                        "editable": False,
                        "code": st["code"],
                        "name": f"自测准入 · {st['name']}",
                        "status": st["status"],
                        "platform_tags": [st.get("platform_type") or "web"],
                        "planned_start": st.get("created_at"),
                        "planned_end": st.get("accepted_at") or st.get("created_at"),
                        "progress_pct": 100 if st["status"] == "accepted" else (60 if st["status"] == "submitted" else 20),
                        "link_url": f"/testing/self-tests/{st['id']}?from_project={project.id}",
                    }
                )
            for r in p.get("rounds") or []:
                for raw_d in (r.get("planned_start"), r.get("planned_end"), r.get("actual_start"), r.get("actual_end")):
                    if raw_d:
                        try:
                            all_dates.append(date.fromisoformat(raw_d))
                        except ValueError:
                            pass
                children.append(
                    {
                        "id": r["id"],
                        "node_type": "test_round",
                        "track": "testing",
                        "editable": False,
                        "code": f"R{r.get('round_no', 1)}",
                        "name": r["name"],
                        "status": r["status"],
                        "platform_tags": [r.get("platform_type") or "web"],
                        "owner_id": r.get("owner_id"),
                        "owner_name": r.get("owner_name"),
                        "planned_start": r.get("planned_start"),
                        "planned_end": r.get("planned_end"),
                        "actual_start": r.get("actual_start"),
                        "actual_end": r.get("actual_end"),
                        "progress_pct": round(float(r.get("execution_rate") or 0)),
                        "pass_rate": r.get("pass_rate", 0.0),
                        "failed": r.get("failed", 0),
                        "blocked": r.get("blocked", 0),
                        "delay_days": r.get("delay_days", 0),
                        "total_cases": r.get("total_cases", 0),
                        "link_url": f"/testing/suites/{r['id']}?from_project={project.id}&tab=plan",
                    }
                )
            for raw_d in (p.get("planned_start"), p.get("planned_end"), p.get("actual_start"), p.get("actual_end")):
                if raw_d:
                    try:
                        all_dates.append(date.fromisoformat(raw_d))
                    except ValueError:
                        pass
            testing_track.append(
                {
                    "id": p["id"],
                    "node_type": "test_plan",
                    "track": "testing",
                    "editable": False,
                    "code": p["code"],
                    "name": p["name"],
                    "status": p["status"],
                    "version_ids": p.get("version_ids") or [],
                    "owner_id": p.get("owner_id"),
                    "owner_name": p.get("owner_name"),
                    "planned_start": p.get("planned_start"),
                    "planned_end": p.get("planned_end"),
                    "actual_start": p.get("actual_start"),
                    "actual_end": p.get("actual_end"),
                    "progress_pct": round(float(p.get("execution_rate") or 0)),
                    "pass_rate": p.get("pass_rate", 0.0),
                    "failed": p.get("failed", 0),
                    "blocked": p.get("blocked", 0),
                    "delay_days": p.get("delay_days", 0),
                    "total_cases": p.get("total_cases", 0),
                    "link_url": f"/testing/plans/{p['id']}?from_project={project.id}",
                    "children": children,
                }
            )

    # 碰撞挤压检测：提测里程碑结束日 / 活跃开发迭代结束日 > 测试计划开始日（自然日）
    collisions: list[dict[str, Any]] = []
    collision_sources = [
        *[(sm["id"], sm["name"], sm["planned_end"], "提测挤压测试窗口") for sm in submit_milestones],
        *[(sp["id"], f"迭代「{sp['name']}」", sp["planned_end"], "开发迭代挤压测试窗口") for sp in active_sprint_ends if sp.get("planned_end")],
    ]
    collision_targets = [
        *[(tp["id"], tp["name"], tp["planned_start"]) for tp in testing_track if tp.get("planned_start")],
        *[(qm["id"], qm["name"], qm["planned_start"]) for qm in planned_qa_milestones if qm.get("planned_start")],
    ]
    for src_id, src_name, src_end_str, prefix_lbl in collision_sources:
        sm_end = date.fromisoformat(src_end_str)
        for tgt_id, tgt_name, tgt_start_str in collision_targets:
            if src_id == tgt_id:
                continue
            tp_start = date.fromisoformat(tgt_start_str)
            if sm_end > tp_start:
                s_days = (sm_end - tp_start).days
                collisions.append(
                    {
                        "source_id": src_id,
                        "source_name": src_name,
                        "target_id": tgt_id,
                        "target_name": tgt_name,
                        "overlap_start": tp_start.isoformat(),
                        "overlap_end": sm_end.isoformat(),
                        "squeeze_days": s_days,
                        "label": f"{prefix_lbl} {s_days} 天",
                    }
                )

    if not all_dates:
        range_start = today - timedelta(days=3)
        range_end = today + timedelta(days=28)
    else:
        range_start = min(all_dates + [today]) - timedelta(days=3)
        range_end = max(all_dates + [today]) + timedelta(days=7)

    return {
        "project": {
            "id": str(project.id),
            "name": project.name,
            "code": project.code,
            "status": project.status.value if hasattr(project.status, "value") else str(project.status),
            "progress_pct": project.progress_pct,
            "planned_start": project.planned_start_date.isoformat() if project.planned_start_date else None,
            "planned_end": project.planned_end_date.isoformat() if project.planned_end_date else None,
            "baseline_end": project.baseline_end_date.isoformat() if project.baseline_end_date else None,
            "actual_start": project.actual_start_date.isoformat() if project.actual_start_date else None,
            "actual_end": project.actual_end_date.isoformat() if project.actual_end_date else None,
        },
        "today": today.isoformat(),
        "range_start": range_start.isoformat(),
        "range_end": range_end.isoformat(),
        "tracks": {
            "project": milestone_nodes,
            "dev": dev_track,
            "testing": testing_track,
        },
        "versions": [
            {
                "id": str(v.id),
                "version_number": v.version_number,
                "version_name": v.version_name,
                "status": v.status,
                "target_release_date": v.target_release_date.isoformat() if v.target_release_date else None,
                "baseline_release_date": v.baseline_release_date.isoformat() if v.baseline_release_date else None,
                "actual_release_date": v.actual_release_date.isoformat() if v.actual_release_date else None,
            }
            for v in versions
        ],
        "collisions": collisions,
    }


# ===================== 首屏 5 秒 AI 作战简报（带确定性优雅降级） =====================

async def build_project_executive_facts(
    db: AsyncSession,
    *,
    project: Project,
) -> dict[str, Any]:
    """构建零幻觉确定性项目作战事实包（Web/终端 MCP/飞书群三端同源）"""
    eval_res = await evaluate_project_health_and_metrics(db, project=project)
    master = await build_project_master_plan(db, project=project)
    mc = eval_res["metrics_cache"]

    # 拉取最近 1 条健康脉冲
    latest_pulse = (
        await db.execute(
            select(ProjectStatusUpdate)
            .where(
                ProjectStatusUpdate.tenant_id == project.tenant_id,
                ProjectStatusUpdate.project_id == project.id,
            )
            .order_by(ProjectStatusUpdate.created_at.desc())
            .limit(1)
        )
    ).scalars().first()

    # TOP 阻塞项组装（带站内直达路径）
    top_blockers: list[dict[str, Any]] = []
    for m in master["tracks"]["project"]:
        if m["delay_days"] > 0 and m["raw_status"] != "completed":
            top_blockers.append(
                {
                    "type": "milestone",
                    "severity": "high" if m["delay_days"] > 2 else "medium",
                    "title": f"节点【{m['name']}】已逾期 {m['delay_days']} 天",
                    "owner_name": m.get("owner_name") or "未指定",
                    "url": f"/management/projects/{project.id}?tab=plan&milestone={m['id']}",
                }
            )
    for col in master["collisions"]:
        top_blockers.append(
            {
                "type": "collision",
                "severity": "high",
                "title": f"【{col['source_name']}】挤压测试计划【{col['target_name']}】{col['squeeze_days']} 天",
                "owner_name": "项目/测试协同",
                "url": f"/management/projects/{project.id}?tab=plan",
            }
        )
    if mc["defects"]["p0"] > 0:
        top_blockers.append(
            {
                "type": "defect",
                "severity": "high",
                "title": f"存在 {mc['defects']['p0']} 个未关闭 P0 致命缺陷",
                "owner_name": "研发团队",
                "url": f"/management/projects/{project.id}?tab=work_items&sub=defects",
            }
        )
    if module_registry.is_enabled("work_items"):
        try:
            from app.modules.work_items.facade import list_project_intrinsic_blockers

            intr = await list_project_intrinsic_blockers(
                db, tenant_id=project.tenant_id, project_id=project.id
            )
            for bt in intr.get("blocked_tasks", [])[:3]:
                top_blockers.append(
                    {
                        "type": "blocked_task",
                        "entity_type": "task",
                        "entity_id": bt["id"],
                        "severity": "high" if bt.get("priority") in ("P0", "P1") else "medium",
                        "title": f"任务阻塞【{bt['task_code']} {bt['title']}】：{bt['blocked_reason']}",
                        "owner_name": bt.get("assignee_name") or "未指派",
                        "url": f"/management/projects/{project.id}?tab=work_items&sub=tasks&task={bt['id']}",
                    }
                )
        except Exception:
            pass
    if mc["defects"]["p1"] > 0:
        top_blockers.append(
            {
                "type": "defect",
                "severity": "medium",
                "title": f"存在 {mc['defects']['p1']} 个未关闭 P1 严重缺陷",
                "owner_name": "研发团队",
                "url": f"/management/projects/{project.id}?tab=work_items",
            }
        )

    return {
        "project_id": str(project.id),
        "project_name": project.name,
        "project_code": project.code,
        "status": project.status.value if hasattr(project.status, "value") else str(project.status),
        "health_status": eval_res["effective_health"],
        "system_health": eval_res["system_health"],
        "health_override_mode": project.health_override_mode,
        "health_reasons": eval_res["reasons"],
        "progress_pct": eval_res["progress_pct"],
        "planned_end_date": project.planned_end_date.isoformat() if project.planned_end_date else None,
        "baseline_end_date": project.baseline_end_date.isoformat() if project.baseline_end_date else None,
        "metrics": mc,
        "collisions": master["collisions"],
        "top_blockers": top_blockers[:5],
        "latest_pulse": (
            {
                "id": str(latest_pulse.id),
                "title": latest_pulse.title,
                "health_status": latest_pulse.health_status,
                "created_at": latest_pulse.created_at.isoformat() if latest_pulse.created_at else None,
            }
            if latest_pulse
            else None
        ),
        "generated_at": utc_now().isoformat(),
    }


def _render_deterministic_brief_md(facts: dict[str, Any]) -> str:
    """当 LLM 不可用或超时时的纯确定性结构化作战简报降级模板"""
    mc = facts["metrics"]
    ms = mc["milestones"]
    df = mc["defects"]
    ts = mc["testing"]
    health_label = {"green": "🟢 正常推进", "yellow": "🟡 需要关注", "red": "🔴 存在延期/阻塞风险"}.get(
        facts["health_status"], "🟢 正常"
    )
    nxt = mc.get("next_milestone")
    nxt_txt = (
        f"下一节点「{nxt['name']}」（距到期 {nxt['days_left']} 天）"
        if nxt and nxt.get("days_left") is not None
        else (f"下一节点「{nxt['name']}」" if nxt else "暂无待完成里程碑")
    )
    lines = [
        f"### 1. 当前态势",
        f"- **健康状态**：{health_label}，整体进度 **{facts['progress_pct']}%**；{nxt_txt}。",
        "",
        f"### 2. 三线计划态势",
        f"- **项目计划（里程碑）**：共 {ms['total']} 个，已完成 {ms['completed']}、进行中 {ms['in_progress']}、延期 {ms['delayed']}。",
        f"- **研发需求与任务**：需求 {mc.get('requirements', {}).get('done', 0)}/{mc.get('requirements', {}).get('total', 0)}（基线后插单 {mc.get('requirements', {}).get('scope_change', 0)}），任务 {mc.get('tasks', {}).get('done', 0)}/{mc.get('tasks', {}).get('total', 0)}；未关闭缺陷 {df['open']} 个（P0: **{df['p0']}** / P1: **{df['p1']}**）。",
        f"- **测试计划与风险**：测试计划 {ts['plan_count']} 个，执行率 **{ts['execution_rate']}%** / 通过率 **{ts['pass_rate']}%**；未解 RAID 风险 {mc.get('risks', {}).get('open_total', 0)} 条（高优 {mc.get('risks', {}).get('open_high', 0)}）。",
        "",
        f"### 3. 今日重点关注与阻塞",
    ]
    if facts["top_blockers"]:
        for b in facts["top_blockers"][:3]:
            lines.append(f"- [{b['title']}]({b['url']})（责任：{b['owner_name']}）")
    else:
        lines.append("- 当前无高优阻塞项或排期碰撞，各项指标正常。")

    lines.extend(["", "### 4. 发版就绪度提醒"])
    gaps = []
    if df["p0"] > 0:
        gaps.append(f"清零 {df['p0']} 个 P0 缺陷")
    if df["p1"] > 0:
        gaps.append(f"收敛 {df['p1']} 个 P1 缺陷")
    if ts["plan_count"] > 0 and ts["pass_rate"] < 95:
        gaps.append(f"提升测试通过率至 95%+（当前 {ts['pass_rate']}%）")
    if facts["collisions"]:
        gaps.append("协调压缩或调整提测/测试计划排期冲突")
    lines.append(f"- {'；'.join(gaps)}。" if gaps else "- 核心质量指标已接近发版门禁标准，可进入发版体检。")
    return "\n".join(lines)


async def get_project_executive_brief(
    db: AsyncSession,
    *,
    project: Project,
    user: User,
    force_refresh: bool = False,
    use_llm: bool = True,
) -> dict[str, Any]:
    """获取首屏 5 秒 AI 作战简报（Redis 缓存 5 分钟 + LLM 超时优雅降级为确定性卡片）"""
    cache_key = f"proj:brief:{project.tenant_id}:{project.id}"
    rc = None
    try:
        from app.core.redis import redis_client

        rc = redis_client
    except Exception:
        rc = None

    if rc and not force_refresh:
        try:
            raw = await rc.get(cache_key)
            if raw:
                text = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
                return json.loads(text)
        except Exception:
            pass

    facts = await build_project_executive_facts(db, project=project)
    brief_md = _render_deterministic_brief_md(facts)
    ai_powered = False
    ai_model = None

    if use_llm and module_registry.is_enabled("ai_platform"):
        try:
            from app.modules.ai_platform.facade import ai_service

            prompt = (
                "你是资深研发项目总监。请严格基于下面给出的项目客观事实 JSON，用极简中文 Markdown 输出 4 段作战简报"
                "（总字数控制在 260 字以内，严禁编造任何 JSON 中不存在的数据）：\n"
                "1. 当前态势一句话（含健康灯与距发版/下个节点节奏）\n"
                "2. 三线计划偏差（项目计划/缺陷修复/测试计划真实进度与是否存在窗口挤压）\n"
                "3. 今日必须拍板的 TOP 阻塞与行动建议\n"
                "4. 发版就绪度一句话判断\n\n"
                f"事实 JSON：\n{json.dumps(facts, ensure_ascii=False)}"
            )
            res = await asyncio.wait_for(
                ai_service.complete(
                    [{"role": "user", "content": prompt}],
                    temperature=0.2,
                    max_tokens=700,
                    user_id=user.id,
                    tenant_id=user.tenant_id,
                    source="project_executive_brief",
                ),
                timeout=12.0,
            )
            if res and (res.content or "").strip() and not res.content.startswith("[AI-Platform Mock]"):
                brief_md = res.content.strip()
                ai_powered = True
                ai_model = res.model
        except Exception as exc:
            logger.info("AI 作战简报降级为确定性事实卡片 project=%s: %s", project.id, exc)

    payload = {
        "facts": facts,
        "brief_md": brief_md,
        "ai_powered": ai_powered,
        "ai_model": ai_model,
        "generated_at": facts["generated_at"],
    }
    if rc:
        try:
            await rc.set(cache_key, json.dumps(payload, ensure_ascii=False), ex=300)
        except Exception:
            pass
    return payload


# ===================== 统一版本发布质量门禁（Single Source of Truth） =====================

async def evaluate_version_release_gate(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    version: Version,
    project: Project | None = None,
) -> dict[str, Any]:
    """
    统一发布质量门禁体检：
    1. 配置真源：config_center `tm.quality_gate.default` (project > tenant > platform) + version.quality_gate_override；
    2. 缺陷：work_items.facade.get_defect_report_stats(version_ids=[version.id])；
    3. 手工测试/自测单/测试报告：test_management.facade.get_version_full_quality_metrics(version.id)；
    4. 接口/UI 自动化：严格按确定性可选绑定（version.bound_automation_json 优先，回退 project.bound_automation_json），未绑定自动跳过！
    5. 发版 Checklist：version.release_checklist 必选项。
    """
    if project is None and version.project_id:
        project = (
            await db.execute(select(Project).where(Project.id == version.project_id, Project.tenant_id == tenant_id))
        ).scalars().first()

    # 1. 解析统一门禁配置
    from app.modules.test_management.facade import DEFAULT_QUALITY_GATE, get_quality_gate_config

    gate_cfg = dict(DEFAULT_QUALITY_GATE)
    gate_cfg.setdefault("max_ai_pending_review", 0)
    gate_cfg.setdefault("min_ui_pass_rate", 90.0)
    gate_cfg.setdefault("require_report_go", False)
    gate_cfg.setdefault("require_checklist_done", True)
    gate_cfg.setdefault("require_requirements_accepted", False)
    resolved_cfg = await get_quality_gate_config(
        db,
        tenant_id=tenant_id,
        project_id=project.id if project else None,
        plan_override=version.quality_gate_override,
    )
    gate_cfg.update(resolved_cfg)

    checks: list[dict[str, Any]] = []

    # 1.5 版本关联需求交付验收（兼容直绑 version_id 与经迭代归属）
    requirement_metrics: dict[str, Any] = {
        "total": 0,
        "accepted": 0,
        "in_testing": 0,
        "in_progress": 0,
        "pending_review": 0,
        "items": [],
    }
    if module_registry.is_enabled("work_items"):
        from app.modules.work_items.facade import get_versions_requirement_summary

        sp_rows = (
            await db.execute(
                select(ProjectSprint.id, ProjectSprint.version_id).where(
                    ProjectSprint.tenant_id == tenant_id,
                    ProjectSprint.version_id == version.id,
                    ProjectSprint.is_deleted.is_(False),
                )
            )
        ).all()
        sp_ver_map = {sid: vid for sid, vid in sp_rows if vid}
        req_sum_map = await get_versions_requirement_summary(
            db,
            tenant_id=tenant_id,
            project_id=project.id if project else version.project_id,
            version_ids=[version.id],
            sprint_version_map=sp_ver_map,
        )
        requirement_metrics = req_sum_map.get(version.id, requirement_metrics)
        req_tot = int(requirement_metrics.get("total", 0) or 0)
        req_acc = int(requirement_metrics.get("accepted", 0) or 0)
        require_req_acc = bool(gate_cfg.get("require_requirements_accepted", False))
        if req_tot == 0:
            checks.append(
                {
                    "key": "requirements_accepted",
                    "label": "版本关联需求交付验收",
                    "category": "requirements",
                    "threshold": "全部验收" if require_req_acc else "可选参考",
                    "actual": "无关联需求",
                    "status": "skipped",
                    "detail": "该版本暂未关联需求工作项（允许自由跳步跳过）",
                }
            )
        else:
            unacc = req_tot - req_acc
            passed_req = (unacc == 0) or (not require_req_acc)
            checks.append(
                {
                    "key": "requirements_accepted",
                    "label": "版本关联需求交付验收",
                    "category": "requirements",
                    "threshold": "全部验收通过" if require_req_acc else "建议验收（未设硬阻断）",
                    "actual": f"{req_acc}/{req_tot} 已验收",
                    "status": "pass" if passed_req else "fail",
                    "detail": (
                        f"关联 {req_tot} 项需求已全部验收通过"
                        if unacc == 0
                        else f"已验收 {req_acc}/{req_tot}，尚有 {unacc} 项未完成验收"
                        + ("" if require_req_acc else "（当前未开启强制阻断）")
                    ),
                }
            )

    # 2. 缺陷门禁（work_items）
    defect_metrics = {"total": 0, "open_total": 0, "closed_total": 0, "open_p0": 0, "open_p1": 0, "defects": []}
    if module_registry.is_enabled("work_items"):
        from app.modules.work_items.facade import get_defect_report_stats

        defect_metrics = await get_defect_report_stats(
            db,
            tenant_id=tenant_id,
            defect_ids=[],
            project_id=project.id if project else None,
            version_id=version.id,
        )
        max_p0 = int(gate_cfg.get("max_open_p0", 0) or 0)
        max_p1 = int(gate_cfg.get("max_open_p1", 0) or 0)
        checks.append(
            {
                "key": "max_open_p0",
                "label": "P0 致命缺陷清零",
                "category": "defect",
                "threshold": f"≤ {max_p0}",
                "actual": defect_metrics["open_p0"],
                "status": "pass" if defect_metrics["open_p0"] <= max_p0 else "fail",
                "detail": f"当前未关闭 P0 缺陷 {defect_metrics['open_p0']} 个",
            }
        )
        checks.append(
            {
                "key": "max_open_p1",
                "label": "P1 严重缺陷收敛",
                "category": "defect",
                "threshold": f"≤ {max_p1}",
                "actual": defect_metrics["open_p1"],
                "status": "pass" if defect_metrics["open_p1"] <= max_p1 else "fail",
                "detail": f"当前未关闭 P1 缺陷 {defect_metrics['open_p1']} 个",
            }
        )
    else:
        checks.append({"key": "defects", "label": "缺陷质量门禁", "category": "defect", "status": "skipped", "detail": "工作项模块未启用"})

    # 3. 手工测试 / 自测单 / 测试报告（test_management）
    tm_metrics: dict[str, Any] = {}
    if module_registry.is_enabled("test_management"):
        from app.modules.test_management.facade import get_version_full_quality_metrics

        tm_metrics = await get_version_full_quality_metrics(db, tenant_id=tenant_id, version_id=version.id)
        has_cases = int(tm_metrics.get("total_cases", 0) or 0) > 0
        min_exec = float(gate_cfg.get("min_execution_rate", 100.0) or 0)
        min_pass = float(gate_cfg.get("min_pass_rate", 95.0) or 0)
        max_blk = int(gate_cfg.get("max_blocked_cases", 0) or 0)
        max_ai_rev = int(gate_cfg.get("max_ai_pending_review", 0) or 0)

        if has_cases:
            checks.append(
                {
                    "key": "min_execution_rate",
                    "label": "手工用例执行率",
                    "category": "testing",
                    "threshold": f"≥ {min_exec}%",
                    "actual": f"{tm_metrics['execution_rate']}%",
                    "status": "pass" if tm_metrics["execution_rate"] >= min_exec else "fail",
                    "detail": f"总用例 {tm_metrics['total_cases']}，未执行 {tm_metrics['not_executed']}",
                }
            )
            checks.append(
                {
                    "key": "min_pass_rate",
                    "label": "手工用例通过率",
                    "category": "testing",
                    "threshold": f"≥ {min_pass}%",
                    "actual": f"{tm_metrics['pass_rate']}%",
                    "status": "pass" if tm_metrics["pass_rate"] >= min_pass else "fail",
                    "detail": f"通过 {tm_metrics['passed']} / 失败 {tm_metrics['failed']}",
                }
            )
            checks.append(
                {
                    "key": "max_blocked_cases",
                    "label": "阻塞测试用例",
                    "category": "testing",
                    "threshold": f"≤ {max_blk}",
                    "actual": tm_metrics["blocked"],
                    "status": "pass" if tm_metrics["blocked"] <= max_blk else "fail",
                    "detail": f"当前阻塞 {tm_metrics['blocked']} 条",
                }
            )
            checks.append(
                {
                    "key": "max_ai_pending_review",
                    "label": "AI 待人工复核用例",
                    "category": "testing",
                    "threshold": f"≤ {max_ai_rev}",
                    "actual": tm_metrics["ai_pending_review"],
                    "status": "pass" if tm_metrics["ai_pending_review"] <= max_ai_rev else "fail",
                    "detail": f"待人工复核 {tm_metrics['ai_pending_review']} 条",
                }
            )
        else:
            checks.append(
                {
                    "key": "manual_testing",
                    "label": "手工测试计划与轮次",
                    "category": "testing",
                    "threshold": f"通过率 ≥ {min_pass}%",
                    "actual": "无关联用例",
                    "status": "skipped",
                    "detail": "该版本暂未关联手工测试轮次（可选跳过）",
                }
            )

        if gate_cfg.get("require_self_test_accepted"):
            st_ok = bool(tm_metrics.get("self_test_accepted"))
            checks.append(
                {
                    "key": "require_self_test_accepted",
                    "label": "研发自测单验收",
                    "category": "testing",
                    "threshold": "全部验收通过",
                    "actual": "已验收" if st_ok else f"共 {tm_metrics.get('self_test_count', 0)} 单未全部验收",
                    "status": "pass" if st_ok else "fail",
                    "detail": "关联研发自测准入单状态校验",
                }
            )
        if gate_cfg.get("require_report_go"):
            rep = tm_metrics.get("latest_report")
            rep_ok = bool(rep and rep.get("release_decision") == "go")
            checks.append(
                {
                    "key": "require_report_go",
                    "label": "测试报告发布结论",
                    "category": "testing",
                    "threshold": "已签发且结论为 Go",
                    "actual": rep.get("release_decision") if rep else "未签发报告",
                    "status": "pass" if rep_ok else "fail",
                    "detail": f"最新报告：{rep.get('report_code')} {rep.get('title')}" if rep else "尚无已签发测试报告",
                }
            )

    # 4. 确定性可选绑定自动化（接口 & UI）：版本绑定优先，回退项目默认绑定；未绑定自动跳过
    bound_auto = (
        version.bound_automation_json
        if version.bound_automation_json is not None
        else (project.bound_automation_json if project else {})
    ) or {}
    api_plan_ids = list(bound_auto.get("api_plan_ids") or [])
    ui_task_ids = list(bound_auto.get("ui_task_ids") or [])
    ui_cmp_ids = list(bound_auto.get("ui_comparison_ids") or [])

    api_metrics: dict[str, Any] = {"bound_count": 0, "pass_rate": None, "items": []}
    if module_registry.is_enabled("api_testing") and api_plan_ids:
        from app.modules.api_testing.facade import get_plans_latest_pass_rate

        api_metrics = await get_plans_latest_pass_rate(db, tenant_id=tenant_id, plan_ids=api_plan_ids)
        min_api = float(gate_cfg.get("min_api_pass_rate", 98.0) or 0)
        rate = api_metrics.get("pass_rate")
        checks.append(
            {
                "key": "min_api_pass_rate",
                "label": f"已绑定接口自动化（{api_metrics['bound_count']} 个计划）",
                "category": "automation",
                "threshold": f"≥ {min_api}%",
                "actual": f"{rate}%" if rate is not None else "暂无执行记录",
                "status": "pass" if (rate is not None and rate >= min_api) else "fail",
                "detail": f"已执行 {api_metrics['executed_count']}/{api_metrics['bound_count']} 个绑定计划",
            }
        )
    else:
        checks.append(
            {
                "key": "min_api_pass_rate",
                "label": "接口自动化回归",
                "category": "automation",
                "threshold": f"≥ {gate_cfg.get('min_api_pass_rate', 98.0)}%",
                "actual": "未绑定",
                "status": "skipped",
                "detail": "未显式绑定确定性接口测试计划（可选跳过）",
            }
        )

    ui_metrics: dict[str, Any] = {"bound_count": 0, "pass_rate": None, "items": []}
    if module_registry.is_enabled("ui_testing") and (ui_task_ids or ui_cmp_ids):
        from app.modules.ui_testing.facade import get_ui_targets_latest_pass_rate

        ui_metrics = await get_ui_targets_latest_pass_rate(
            db, tenant_id=tenant_id, task_ids=ui_task_ids, comparison_ids=ui_cmp_ids
        )
        min_ui = float(gate_cfg.get("min_ui_pass_rate", 90.0) or 0)
        rate = ui_metrics.get("pass_rate")
        checks.append(
            {
                "key": "min_ui_pass_rate",
                "label": f"已绑定 UI 自动化（{ui_metrics['bound_count']} 项）",
                "category": "automation",
                "threshold": f"≥ {min_ui}%",
                "actual": f"{rate}%" if rate is not None else "暂无执行记录",
                "status": "pass" if (rate is not None and rate >= min_ui) else "fail",
                "detail": f"已执行 {ui_metrics['executed_count']}/{ui_metrics['bound_count']} 个绑定任务",
            }
        )
    else:
        checks.append(
            {
                "key": "min_ui_pass_rate",
                "label": "UI 自动化 / 视觉比对",
                "category": "automation",
                "threshold": f"≥ {gate_cfg.get('min_ui_pass_rate', 90.0)}%",
                "actual": "未绑定",
                "status": "skipped",
                "detail": "未显式绑定确定性 UI 自动化任务（可选跳过）",
            }
        )

    # 5. 发版 Checklist
    checklist = list(version.release_checklist or [])
    if gate_cfg.get("require_checklist_done", True) and checklist:
        req_items = [c for c in checklist if isinstance(c, dict) and c.get("required", True)]
        undone = [c for c in req_items if not c.get("done")]
        checks.append(
            {
                "key": "require_checklist_done",
                "label": "发布检查清单必选项",
                "category": "checklist",
                "threshold": "必选项全部勾选",
                "actual": f"{len(req_items) - len(undone)}/{len(req_items)}",
                "status": "pass" if not undone else "fail",
                "detail": f"尚有 {len(undone)} 项必选发版项未确认" if undone else "所有必选发版项已确认",
            }
        )

    failed_checks = [c for c in checks if c["status"] == "fail"]
    passed_checks = [c for c in checks if c["status"] == "pass"]
    overall_passed = len(failed_checks) == 0

    return {
        "version_id": str(version.id),
        "version_number": version.version_number,
        "version_name": version.version_name,
        "overall_passed": overall_passed,
        "passed_count": len(passed_checks),
        "failed_count": len(failed_checks),
        "skipped_count": sum(1 for c in checks if c["status"] == "skipped"),
        "checks": checks,
        "gate_config": gate_cfg,
        "bound_automation": bound_auto,
        "requirement_metrics": requirement_metrics,
        "defect_metrics": {
            "total": defect_metrics.get("total", 0),
            "open_total": defect_metrics.get("open_total", 0),
            "closed_total": defect_metrics.get("closed_total", 0),
            "open_p0": defect_metrics.get("open_p0", 0),
            "open_p1": defect_metrics.get("open_p1", 0),
        },
        "testing_metrics": tm_metrics,
        "api_metrics": api_metrics,
        "ui_metrics": ui_metrics,
        "evaluated_at": utc_now().isoformat(),
    }


async def generate_version_release_notes(
    db: AsyncSession,
    *,
    version: Version,
    project: Project | None,
    user: User,
    use_ai: bool = True,
) -> dict[str, Any]:
    """自动汇总版本交付需求（REQ）、修复缺陷（DTS）与质量门禁产出三段式 Release Notes（支持 LLM 润色与确定性降级）"""
    gate = await evaluate_version_release_gate(db, tenant_id=user.tenant_id, version=version, project=project)
    req_metrics = gate.get("requirement_metrics") or {}
    req_items: list[dict[str, Any]] = list(req_metrics.get("items") or [])
    delivered_reqs = [r for r in req_items if r.get("is_accepted")]
    pending_reqs = [r for r in req_items if not r.get("is_accepted")]

    fixed_defects: list[dict[str, Any]] = []
    open_high: list[dict[str, Any]] = []
    if module_registry.is_enabled("work_items"):
        from app.modules.work_items.facade import get_defect_report_stats

        dstat = await get_defect_report_stats(
            db,
            tenant_id=user.tenant_id,
            defect_ids=[],
            project_id=project.id if project else None,
            version_id=version.id,
        )
        for d in dstat.get("defects") or []:
            if d.get("is_resolved"):
                fixed_defects.append(d)
            elif d.get("severity", "").upper() in ("P0", "P1"):
                open_high.append(d)

    milestones = list(
        (
            await db.execute(
                select(ProjectMilestone).where(
                    ProjectMilestone.tenant_id == user.tenant_id,
                    ProjectMilestone.version_id == version.id,
                    ProjectMilestone.is_deleted.is_(False),
                )
            )
        )
        .scalars()
        .all()
    )

    lines = [
        f"# {project.name if project else ''} {version.version_number} ({version.version_name}) 发布说明",
        f"> 计划/实际发版日：{version.actual_release_date or version.target_release_date or date.today()} | Git Tag：`{version.git_tag or '未标注'}`",
        "",
    ]
    if req_items:
        lines.append(f"## 一、新特性与需求交付（已验收 {len(delivered_reqs)}/{len(req_items)} 项）")
        target_list = delivered_reqs if delivered_reqs else req_items
        for r in target_list[:40]:
            st_tag = "" if r.get("is_accepted") else f"（当前状态：{r.get('status')}）"
            lines.append(f"- `[{r['req_code']}]` ({r['priority']}) {r['title']}{st_tag}")
    else:
        lines.append("## 一、版本阶段节点与核心交付")
        if milestones:
            for m in milestones:
                lines.append(f"- **{m.name}**（{m.status}）")
        else:
            lines.append("- 本版本常规功能迭代与稳定性升级。")

    lines.extend(["", f"## 二、问题修复（共 {len(fixed_defects)} 项）"])
    if fixed_defects:
        for d in fixed_defects[:30]:
            lines.append(f"- `[{d['defect_num']}]` ({d['severity']}) {d['title']}")
    else:
        lines.append("- 无关联已修复缺陷记录。")

    lines.extend(["", "## 三、质量验收与已知风险"])
    tm = gate.get("testing_metrics") or {}
    gate_summary = "✅ 全部通过" if gate["overall_passed"] else f"⚠️ 存在 {gate['failed_count']} 项待关注"
    lines.append(
        f"- 质量门禁体检：{gate_summary}；"
        + (f"关联需求验收 {len(delivered_reqs)}/{len(req_items)} 项；" if req_items else "")
        + f"手工用例通过率 {tm.get('pass_rate', 0)}%，执行率 {tm.get('execution_rate', 0)}%。"
    )
    if pending_reqs:
        lines.append(f"- **待跟进未完成验收需求（{len(pending_reqs)} 项）**：")
        for pr in pending_reqs[:10]:
            lines.append(f"  - `[{pr['req_code']}]` {pr['title']}（{pr['status']}）")
    if open_high:
        lines.append("- **已知未闭环高优缺陷**：")
        for d in open_high[:10]:
            lines.append(f"  - `[{d['defect_num']}]` ({d['severity']}) {d['title']}")
    elif not pending_reqs:
        lines.append("- 当前无未闭环 P0/P1 高危缺陷或未验收遗留需求。")

    draft_md = "\n".join(lines)
    ai_powered = False

    if use_ai and module_registry.is_enabled("ai_platform"):
        try:
            from app.modules.ai_platform.facade import ai_service

            res = await asyncio.wait_for(
                ai_service.complete(
                    [
                        {
                            "role": "user",
                            "content": (
                                "请将以下版本发布草稿润色为面向业务与技术团队的专业中文 Release Notes（严格保留所有真实需求编号 REQ-xxx、缺陷编号与客观数据，不要编造新内容）：\n\n"
                                + draft_md
                            ),
                        }
                    ],
                    temperature=0.3,
                    max_tokens=1500,
                    user_id=user.id,
                    tenant_id=user.tenant_id,
                    source="version_release_notes",
                ),
                timeout=15.0,
            )
            if res and (res.content or "").strip() and not res.content.startswith("[AI-Platform Mock]"):
                draft_md = res.content.strip()
                ai_powered = True
        except Exception as exc:
            logger.info("AI Release Notes 降级为结构化草稿 version=%s: %s", version.id, exc)

    return {"release_notes_md": draft_md, "ai_powered": ai_powered}


# ===================== 变更审计写入 Helper =====================

async def record_project_activity(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    action_type: str,
    summary: str,
    target_type: str | None = None,
    target_id: str | uuid.UUID | None = None,
    detail: dict[str, Any] | None = None,
) -> ProjectActivity:
    act = ProjectActivity(
        tenant_id=tenant_id,
        project_id=project_id,
        actor_id=actor_id,
        action_type=action_type,
        target_type=target_type,
        target_id=str(target_id) if target_id is not None else None,
        summary=summary[:500],
        detail_json=detail or {},
    )
    db.add(act)
    return act


__all__ = [
    "SYSTEM_PROJECT_TEMPLATES",
    "ensure_system_templates",
    "apply_template_to_project",
    "sync_legacy_leads_from_members",
    "sync_members_from_legacy_lead_ids",
    "validate_milestone_dag",
    "compute_milestone_progress",
    "compute_milestone_stay_days",
    "compute_milestone_delay_days",
    "evaluate_project_health_and_metrics",
    "refresh_project_metrics_cache",
    "build_project_master_plan",
    "build_project_executive_facts",
    "get_project_executive_brief",
    "evaluate_version_release_gate",
    "generate_version_release_notes",
    "record_project_activity",
]
