"""
项目管理域领域事件定义、6 条开关式自动化规则订阅者、每日燃尽快照任务与统一到期提醒 Provider

遵守 DomainEventBus 纯快照载荷规范：事件内仅携带 UUID 与基础标量，严禁传入 ORM 实例。
所有自动化规则与定时提醒自动静默 archived / suspended / terminated 项目，防消息骚扰。
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app.core.database import async_session_factory
from app.modules.projects.scope import invalidate_project_scope_cache

logger = logging.getLogger(__name__)

SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
SILENT_PROJECT_STATUSES = {"archived", "suspended", "terminated"}

DEFAULT_AUTOMATION_CONFIG: dict[str, bool] = {
    "p0_auto_blocker": True,
    "submit_test_notify_qa": True,
    "milestone_overdue_daily_alert": True,
    "report_go_release_ready": True,
    "sprint_burndown_alert": True,
    "milestone_auto_actual_dates": True,
    "weekly_pulse_reminder": False,
}

# 兼容早期模板键名映射，确保历史模板创建项目的开关继续生效
_AUTOMATION_KEY_ALIASES: dict[str, tuple[str, ...]] = {
    "milestone_overdue_daily_alert": ("milestone_overdue_alert", "high_risk_due_alert"),
    "report_go_release_ready": ("gate_green_notify_release",),
}


def is_automation_enabled(project: Any, rule_key: str) -> bool:
    st = project.status.value if hasattr(project.status, "value") else str(project.status or "")
    if st in SILENT_PROJECT_STATUSES:
        return False
    cfg = project.automation_config_json or {}
    if rule_key in cfg:
        return bool(cfg[rule_key])
    for alias in _AUTOMATION_KEY_ALIASES.get(rule_key, ()):
        if alias in cfg:
            return bool(cfg[alias])
    return DEFAULT_AUTOMATION_CONFIG.get(rule_key, False)


@dataclass(frozen=True)
class ProjectAccessChangedEvent:
    tenant_id: uuid.UUID
    project_id: uuid.UUID
    reason: str = "member_or_visibility_changed"
    affected_user_ids: tuple[uuid.UUID, ...] = ()
    clear_all_tenant: bool = False


@dataclass(frozen=True)
class ProjectMetricsDirtyEvent:
    tenant_id: uuid.UUID
    project_id: uuid.UUID
    trigger: str = "unknown"


@dataclass(frozen=True)
class MilestoneDelayedEvent:
    tenant_id: uuid.UUID
    project_id: uuid.UUID
    milestone_id: uuid.UUID
    milestone_name: str
    delay_days: int


@dataclass(frozen=True)
class MilestoneStatusChangedEvent:
    tenant_id: uuid.UUID
    project_id: uuid.UUID
    milestone_id: uuid.UUID
    milestone_name: str
    stage_type: str
    old_status: str
    new_status: str
    actor_id: uuid.UUID
    actor_name: str


@dataclass(frozen=True)
class VersionGateOverriddenEvent:
    tenant_id: uuid.UUID
    project_id: uuid.UUID
    version_id: uuid.UUID
    version_number: str
    actor_id: uuid.UUID
    actor_name: str
    reason: str
    failed_items: tuple[str, ...] = ()


async def _on_project_access_changed(event: ProjectAccessChangedEvent) -> None:
    await invalidate_project_scope_cache(
        event.tenant_id,
        user_ids=event.affected_user_ids or None,
        clear_all_tenant=event.clear_all_tenant,
    )


async def _on_project_metrics_dirty(event: ProjectMetricsDirtyEvent) -> None:
    from app.modules.projects.service import refresh_project_metrics_cache

    try:
        async with async_session_factory() as db:
            await refresh_project_metrics_cache(db, tenant_id=event.tenant_id, project_id=event.project_id)
            await db.commit()
    except Exception as exc:
        logger.warning("异步刷新项目指标缓存失败 project=%s: %s", event.project_id, exc)


async def _on_defect_changed_refresh_metrics(event: Any) -> None:
    """缺陷状态变更或编辑后异步刷新对应项目 metrics_cache_json，保持列表页实时准确"""
    project_id = getattr(event, "project_id", None)
    tenant_id = getattr(event, "tenant_id", None)
    if not project_id or not tenant_id:
        return
    from app.modules.projects.service import refresh_project_metrics_cache

    try:
        async with async_session_factory() as db:
            await refresh_project_metrics_cache(db, tenant_id=tenant_id, project_id=project_id)
            await db.commit()
    except Exception as exc:
        logger.debug("缺陷变更刷新项目缓存跳过 project=%s: %s", project_id, exc)


async def _on_version_gate_overridden(event: VersionGateOverriddenEvent) -> None:
    """特批放行时自动通过 notification_center 通知项目 PM 与测试负责人"""
    from sqlalchemy import select
    from app.core.module_registry import module_registry
    from app.models.project import Project
    from app.modules.projects.models import ProjectMember

    if not module_registry.is_enabled("notification_center"):
        return
    try:
        async with async_session_factory() as db:
            proj = (
                await db.execute(select(Project).where(Project.id == event.project_id))
            ).scalars().first()
            members = (
                await db.execute(
                    select(ProjectMember).where(
                        ProjectMember.project_id == event.project_id,
                        ProjectMember.tenant_id == event.tenant_id,
                    )
                )
            ).scalars().all()
            recipients: set[uuid.UUID] = set()
            for m in members:
                titles = set(m.titles or [])
                if m.role in ("project_owner", "project_admin") or bool(titles & {"pm", "test_lead"}):
                    recipients.add(m.user_id)
            recipients.discard(event.actor_id)
            if not recipients:
                return

            from app.modules.notification_center.facade import notification_center
            from app.modules.notification_center.types import NotificationField, NotificationMessage

            proj_name = proj.name if proj else str(event.project_id)[:8]
            failed_text = "；".join(event.failed_items[:5]) if event.failed_items else "存在未达标门禁项"
            await notification_center.send(
                db,
                NotificationMessage(
                    tenant_id=event.tenant_id,
                    source="projects",
                    event_type="project.version_gate_overridden",
                    title=f"[特批发版预警] {proj_name} · {event.version_number}",
                    summary=f"{event.actor_name} 特批放行版本 {event.version_number}，原因：{event.reason}",
                    recipients=list(recipients),
                    actor_id=event.actor_id,
                    channels=("in_app", "feishu_dm"),
                    fields=[
                        NotificationField(label="项目", value=proj_name),
                        NotificationField(label="版本", value=event.version_number),
                        NotificationField(label="特批人", value=event.actor_name),
                        NotificationField(label="特批原因", value=event.reason),
                        NotificationField(label="未达标项", value=failed_text),
                    ],
                    link_type="project",
                    link_id=str(event.project_id),
                    action_url=f"/management/projects/{event.project_id}?tab=releases",
                ),
            )
            await db.commit()
    except Exception as exc:
        logger.warning("特批放行通知发送失败 version=%s: %s", event.version_id, exc)


# ===================== 开关式自动化规则订阅者 =====================

async def _on_defect_created_auto_blocker(event: Any) -> None:
    """自动化规则 1（p0_auto_blocker）：新增 P0 致命缺陷时自动在项目 RAID 台账登记高优阻塞项"""
    project_id = getattr(event, "project_id", None)
    tenant_id = getattr(event, "tenant_id", None)
    if not project_id or not tenant_id:
        return

    from sqlalchemy import select
    from app.models.project import Project
    from app.modules.projects.models import ProjectRisk
    from app.modules.projects.service import record_project_activity, refresh_project_metrics_cache

    sev_up = str(getattr(event, "severity", "") or "").strip().upper()
    is_p0 = sev_up in ("P0", "CRITICAL", "致命", "阻塞")

    try:
        async with async_session_factory() as db:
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
                return
            if is_p0 and is_automation_enabled(proj, "p0_auto_blocker"):
                d_num = getattr(event, "defect_num", "") or str(getattr(event, "defect_id", ""))[:8]
                title = f"[P0 阻塞] {d_num} {getattr(event, 'title', '')}"[:240]
                dup = (
                    await db.execute(
                        select(ProjectRisk.id).where(
                            ProjectRisk.tenant_id == tenant_id,
                            ProjectRisk.project_id == project_id,
                            ProjectRisk.title == title,
                            ProjectRisk.is_deleted.is_(False),
                        )
                    )
                ).first()
                if not dup:
                    assignees = getattr(event, "assignee_ids", ()) or ()
                    owner_id = assignees[0] if assignees else (proj.owner_id or getattr(event, "actor_id", None))
                    risk = ProjectRisk(
                        tenant_id=tenant_id,
                        project_id=project_id,
                        item_type="blocker",
                        title=title,
                        description=f"由自动化规则 p0_auto_blocker 根据 P0 缺陷 {d_num} 自动登记",
                        level="high",
                        status="open",
                        owner_id=owner_id,
                        created_by_id=getattr(event, "actor_id", None),
                    )
                    db.add(risk)
                    await db.flush()
                    await record_project_activity(
                        db,
                        tenant_id=tenant_id,
                        project_id=project_id,
                        actor_id=getattr(event, "actor_id", None),
                        action_type="risk_updated",
                        target_type="risk",
                        target_id=risk.id,
                        summary=f"[自动化] 检测到 P0 缺陷 {d_num}，已自动登记高优阻塞项",
                        detail={"rule": "p0_auto_blocker", "defect_num": d_num},
                    )
            # 无论是否 P0，新建缺陷后顺手刷新项目快照缓存
            await refresh_project_metrics_cache(db, tenant_id=tenant_id, project_id=project_id)
            await db.commit()
    except Exception as exc:
        logger.warning("缺陷创建项目自动化/缓存刷新失败 project=%s: %s", project_id, exc)


async def _on_milestone_status_changed_automation(event: MilestoneStatusChangedEvent) -> None:
    """自动化规则 2（submit_test_notify_qa）：提测节点开始或完成时自动通知项目测试负责人"""
    if event.stage_type != "submit_test" or event.new_status not in ("in_progress", "completed"):
        return
    from sqlalchemy import select
    from app.core.module_registry import module_registry
    from app.models.project import Project
    from app.modules.projects.models import ProjectMember

    if not module_registry.is_enabled("notification_center"):
        return
    try:
        async with async_session_factory() as db:
            proj = (
                await db.execute(
                    select(Project).where(
                        Project.id == event.project_id,
                        Project.tenant_id == event.tenant_id,
                        Project.is_deleted.is_(False),
                    )
                )
            ).scalars().first()
            if not proj or not is_automation_enabled(proj, "submit_test_notify_qa"):
                return
            members = (
                await db.execute(
                    select(ProjectMember).where(
                        ProjectMember.project_id == proj.id,
                        ProjectMember.tenant_id == event.tenant_id,
                    )
                )
            ).scalars().all()
            qa_ids = [m.user_id for m in members if "test_lead" in (m.titles or [])]
            if not qa_ids:
                qa_ids = [m.user_id for m in members if m.role in ("project_owner", "project_admin")]
            qa_ids = [uid for uid in set(qa_ids) if uid != event.actor_id]
            if not qa_ids:
                return
            from app.modules.notification_center.facade import notification_center
            from app.modules.notification_center.types import NotificationField, NotificationMessage

            st_cn = "已启动提测" if event.new_status == "in_progress" else "已完成提测"
            await notification_center.send(
                db,
                NotificationMessage(
                    tenant_id=event.tenant_id,
                    source="projects",
                    event_type="project.submit_test_ready",
                    title=f"[提测协同提醒] {proj.name} · {event.milestone_name} {st_cn}",
                    summary=f"{event.actor_name} 将提测节点更新为 {event.new_status}，请测试团队做好测试计划与首轮冒烟准备",
                    recipients=qa_ids,
                    actor_id=event.actor_id,
                    channels=("in_app", "feishu_dm"),
                    fields=[
                        NotificationField(label="项目", value=proj.name),
                        NotificationField(label="节点", value=event.milestone_name),
                    ],
                    link_type="project",
                    link_id=str(proj.id),
                    action_url=f"/management/projects/{proj.id}?tab=plan",
                ),
            )
            await db.commit()
    except Exception as exc:
        logger.warning("自动化规则 submit_test_notify_qa 执行失败 project=%s: %s", event.project_id, exc)


async def _on_test_report_published_release_ready(event: Any) -> None:
    """自动化规则 4（report_go_release_ready）：测试报告发布 GO 且 0 未关闭 P0/P1 时推送可发版就绪提醒"""
    if str(getattr(event, "release_decision", "") or "").lower() != "go":
        return
    from sqlalchemy import select
    from app.core.module_registry import module_registry
    from app.models.project import Project
    from app.modules.projects.models import ProjectMember

    if not module_registry.is_enabled("notification_center") or not module_registry.is_enabled("test_management"):
        return
    try:
        async with async_session_factory() as db:
            from app.modules.test_management.facade import get_test_report_brief

            rep = await get_test_report_brief(db, tenant_id=event.tenant_id, report_id=event.report_id)
            if not rep or not rep.get("project_id"):
                return
            proj = (
                await db.execute(
                    select(Project).where(
                        Project.id == rep["project_id"],
                        Project.tenant_id == event.tenant_id,
                        Project.is_deleted.is_(False),
                    )
                )
            ).scalars().first()
            if not proj or not is_automation_enabled(proj, "report_go_release_ready"):
                return
            if module_registry.is_enabled("work_items"):
                from app.modules.work_items.facade import get_open_high_severity_counts_by_project

                hi = (
                    await get_open_high_severity_counts_by_project(
                        db, tenant_id=event.tenant_id, project_ids=[proj.id]
                    )
                ).get(proj.id, {})
                if int(hi.get("p0", 0) or 0) > 0 or int(hi.get("p1", 0) or 0) > 0:
                    return
            members = (
                await db.execute(
                    select(ProjectMember).where(
                        ProjectMember.project_id == proj.id,
                        ProjectMember.tenant_id == event.tenant_id,
                    )
                )
            ).scalars().all()
            recipients = list(
                {
                    m.user_id
                    for m in members
                    if m.role in ("project_owner", "project_admin") or "pm" in (m.titles or [])
                }
            )
            if not recipients:
                return
            from app.modules.notification_center.facade import notification_center
            from app.modules.notification_center.types import NotificationField, NotificationMessage

            await notification_center.send(
                db,
                NotificationMessage(
                    tenant_id=event.tenant_id,
                    source="projects",
                    event_type="project.release_ready",
                    title=f"[可发版就绪] {proj.name} 测试报告已发布 GO",
                    summary=f"测试报告【{rep['title']}】已给出 GO 结论且无未闭环 P0/P1 缺陷，可前往版本与发版页执行最终发版体检",
                    recipients=recipients,
                    actor_id=getattr(event, "actor_id", None),
                    channels=("in_app", "feishu_dm"),
                    fields=[
                        NotificationField(label="项目", value=proj.name),
                        NotificationField(label="测试报告", value=rep["title"]),
                    ],
                    link_type="project",
                    link_id=str(proj.id),
                    action_url=f"/management/projects/{proj.id}?tab=releases",
                ),
            )
            await db.commit()
    except Exception as exc:
        logger.warning("自动化规则 report_go_release_ready 执行失败: %s", exc)


# ===================== 定时任务：每日 23:55 迭代燃尽快照 & 滞后预警 + 指标巡检 =====================

async def snapshot_active_sprints_burndown_job() -> None:
    """每日 23:55 冻结进行中迭代当日剩余点数与 Scope Creep 插单点，并按需触发燃尽滞后预警"""
    from sqlalchemy import select
    from app.core.module_registry import module_registry
    from app.models.project import Project
    from app.modules.projects.models import ProjectMember, ProjectSprint

    if not module_registry.is_enabled("work_items"):
        return
    try:
        from app.modules.work_items.facade import get_sprint_work_items_stats

        today = datetime.now(SHANGHAI_TZ).date()
        today_iso = today.isoformat()
        async with async_session_factory() as db:
            sprints = list(
                (
                    await db.execute(
                        select(ProjectSprint).where(
                            ProjectSprint.is_deleted.is_(False),
                            ProjectSprint.status == "active",
                        )
                    )
                )
                .scalars()
                .all()
            )
            for sp in sprints:
                proj = (
                    await db.execute(
                        select(Project).where(Project.id == sp.project_id, Project.is_deleted.is_(False))
                    )
                ).scalars().first()
                if not proj:
                    continue
                stats = await get_sprint_work_items_stats(
                    db,
                    tenant_id=sp.tenant_id,
                    project_id=sp.project_id,
                    sprint_id=sp.id,
                    committed_scope=sp.committed_scope_json or None,
                )
                s_start = sp.start_date or (sp.started_at.date() if sp.started_at else today)
                s_end = sp.end_date or today
                tot_days = max(1, (s_end - s_start).days)
                elapsed = max(0, min(tot_days, (today - s_start).days))
                comm = float(stats.get("committed_points", 0.0))
                ideal = round(max(0.0, comm * (1.0 - elapsed / tot_days)), 1)
                rem = float(stats.get("remaining_points", 0.0))
                point = {
                    "date": today_iso,
                    "ideal": ideal,
                    "remaining": rem,
                    "completed": float(stats.get("completed_points", 0.0)),
                    "added": float(stats.get("added_points", 0.0)),
                }
                existing = [p for p in list(sp.daily_burndown_json or []) if p.get("date") != today_iso]
                existing.append(point)
                existing.sort(key=lambda x: str(x.get("date") or ""))
                sp.daily_burndown_json = existing

                # 自动化规则 5（sprint_burndown_alert）：实际剩余落后理想线 >20% 时提醒 PM/Owner
                if (
                    comm > 0
                    and (rem - ideal) / comm > 0.20
                    and is_automation_enabled(proj, "sprint_burndown_alert")
                    and module_registry.is_enabled("notification_center")
                ):
                    members = (
                        await db.execute(
                            select(ProjectMember).where(
                                ProjectMember.project_id == proj.id,
                                ProjectMember.tenant_id == proj.tenant_id,
                            )
                        )
                    ).scalars().all()
                    recs = list(
                        {
                            m.user_id
                            for m in members
                            if m.role in ("project_owner", "project_admin") or "pm" in (m.titles or [])
                        }
                    )
                    if recs:
                        from app.modules.notification_center.facade import notification_center
                        from app.modules.notification_center.types import NotificationField, NotificationMessage

                        await notification_center.send(
                            db,
                            NotificationMessage(
                                tenant_id=proj.tenant_id,
                                source="projects",
                                event_type="project.sprint_burndown_lag",
                                title=f"[迭代燃尽滞后] {proj.name} · {sp.name}",
                                summary=f"迭代实际剩余 {rem}pt，落后理想线({ideal}pt)超过 20%，请关注范围裁剪或加人协同",
                                recipients=recs,
                                channels=("in_app", "feishu_dm"),
                                fields=[
                                    NotificationField(label="项目", value=proj.name),
                                    NotificationField(label="迭代", value=sp.name),
                                    NotificationField(label="剩余 / 理想", value=f"{rem}pt / {ideal}pt"),
                                ],
                                link_type="project",
                                link_id=str(proj.id),
                                action_url=f"/management/projects/{proj.id}?tab=plan",
                                dedup_key=f"sprint_lag:{sp.id}:{today_iso}",
                            ),
                        )
            await db.commit()
    except Exception as exc:
        logger.warning("每日迭代燃尽快照任务失败: %s", exc)


async def reconcile_projects_metrics_cache_job() -> None:
    """周期巡检刷新活跃项目聚合快照缓存（防止自然日跨天逾期状态未实时刷新）"""
    from sqlalchemy import select
    from app.models.project import Project, ProjectStatus
    from app.modules.projects.service import refresh_project_metrics_cache

    try:
        async with async_session_factory() as db:
            projs = list(
                (
                    await db.execute(
                        select(Project.id, Project.tenant_id).where(
                            Project.is_deleted.is_(False),
                            Project.status.in_([ProjectStatus.NEW, ProjectStatus.PLANNED, ProjectStatus.IN_PROGRESS]),
                        )
                    )
                ).all()
            )
            for pid, tid in projs:
                try:
                    await refresh_project_metrics_cache(db, tenant_id=tid, project_id=pid)
                except Exception:
                    continue
            await db.commit()
    except Exception as exc:
        logger.warning("周期刷新活跃项目快照缓存失败: %s", exc)


# ===================== 统一 ReminderSourceProvider（东八区 18:00 精准转换 UTC，纳入每日聚合） =====================

def _shanghai_eod_utc(d: date) -> datetime:
    return datetime.combine(d, time(18, 0), tzinfo=SHANGHAI_TZ).astimezone(timezone.utc)


async def fetch_project_due_reminders(db: Any, tenant_id: uuid.UUID) -> list[Any]:
    """向 notification_center 提供即将到期/逾期里程碑与高优 RAID 风险（自动跳过已归档/暂停/终止项目）"""
    from sqlalchemy import select
    from app.models.project import Project
    from app.modules.notification_center.types import DueReminderItem
    from app.modules.projects.models import ProjectMilestone, ProjectRisk

    active_projs = list(
        (
            await db.execute(
                select(Project).where(
                    Project.tenant_id == tenant_id,
                    Project.is_deleted.is_(False),
                )
            )
        )
        .scalars()
        .all()
    )
    enabled_proj_map = {
        p.id: p for p in active_projs if is_automation_enabled(p, "milestone_overdue_daily_alert")
    }
    if not enabled_proj_map:
        return []
    pids = list(enabled_proj_map.keys())
    items: list[DueReminderItem] = []

    ms_rows = list(
        (
            await db.execute(
                select(ProjectMilestone).where(
                    ProjectMilestone.tenant_id == tenant_id,
                    ProjectMilestone.project_id.in_(pids),
                    ProjectMilestone.is_deleted.is_(False),
                    ProjectMilestone.status != "completed",
                    ProjectMilestone.planned_end.is_not(None),
                )
            )
        )
        .scalars()
        .all()
    )
    for m in ms_rows:
        p = enabled_proj_map.get(m.project_id)
        rec = m.owner_id or (p.owner_id if p else None)
        if not rec or not m.planned_end:
            continue
        items.append(
            DueReminderItem(
                entity_type="milestone",
                entity_id=str(m.id),
                display_num=f"MS-{str(m.id)[:6]}",
                title=f"[{p.name if p else ''}] 里程碑：{m.name}",
                status=m.status,
                priority="P1",
                due_at=_shanghai_eod_utc(m.planned_end),
                recipient_user_ids=(rec,),
                detail_path=f"/management/projects/{m.project_id}?tab=plan&milestone={m.id}",
                project_id=m.project_id,
            )
        )

    risk_rows = list(
        (
            await db.execute(
                select(ProjectRisk).where(
                    ProjectRisk.tenant_id == tenant_id,
                    ProjectRisk.project_id.in_(pids),
                    ProjectRisk.is_deleted.is_(False),
                    ProjectRisk.status.in_(("open", "mitigating")),
                    ProjectRisk.due_date.is_not(None),
                )
            )
        )
        .scalars()
        .all()
    )
    for r in risk_rows:
        p = enabled_proj_map.get(r.project_id)
        rec = r.owner_id or (p.owner_id if p else None)
        if not rec or not r.due_date:
            continue
        items.append(
            DueReminderItem(
                entity_type="project_risk",
                entity_id=str(r.id),
                display_num=f"RISK-{str(r.id)[:6]}",
                title=f"[{p.name if p else ''}] 风险：{r.title}",
                status=r.status,
                priority="P0" if r.level == "high" else "P1",
                due_at=_shanghai_eod_utc(r.due_date),
                recipient_user_ids=(rec,),
                detail_path=f"/management/projects/{r.project_id}?tab=docs",
                project_id=r.project_id,
            )
        )
    return items


async def fetch_project_open_digest(db: Any, tenant_id: uuid.UUID) -> list[Any]:
    """向 notification_center 每日个人任务汇总提供未完成里程碑、高优风险与周五脉冲提醒"""
    from sqlalchemy import select
    from app.models.project import Project
    from app.modules.notification_center.types import DigestTodoItem
    from app.modules.projects.models import ProjectMember, ProjectMilestone, ProjectRisk

    active_projs = list(
        (
            await db.execute(
                select(Project).where(
                    Project.tenant_id == tenant_id,
                    Project.is_deleted.is_(False),
                )
            )
        )
        .scalars()
        .all()
    )
    enabled_pids = [p.id for p in active_projs if is_automation_enabled(p, "milestone_overdue_daily_alert")]
    out: list[DigestTodoItem] = []

    if enabled_pids:
        ms_rows = (
            await db.execute(
                select(ProjectMilestone).where(
                    ProjectMilestone.tenant_id == tenant_id,
                    ProjectMilestone.project_id.in_(enabled_pids),
                    ProjectMilestone.is_deleted.is_(False),
                    ProjectMilestone.status != "completed",
                    ProjectMilestone.owner_id.is_not(None),
                )
            )
        ).scalars().all()
        for m in ms_rows:
            out.append(
                DigestTodoItem(
                    entity_type="milestone",
                    entity_id=str(m.id),
                    code=f"MS-{str(m.id)[:6]}",
                    title=m.name,
                    status=m.status,
                    due_at=_shanghai_eod_utc(m.planned_end) if m.planned_end else None,
                    assignee_user_ids=(m.owner_id,),
                )
            )

        risk_rows = (
            await db.execute(
                select(ProjectRisk).where(
                    ProjectRisk.tenant_id == tenant_id,
                    ProjectRisk.project_id.in_(enabled_pids),
                    ProjectRisk.is_deleted.is_(False),
                    ProjectRisk.status.in_(("open", "mitigating")),
                    ProjectRisk.owner_id.is_not(None),
                )
            )
        ).scalars().all()
        for r in risk_rows:
            out.append(
                DigestTodoItem(
                    entity_type="project_risk",
                    entity_id=str(r.id),
                    code=f"RISK-{str(r.id)[:6]}",
                    title=r.title,
                    status=r.status,
                    due_at=_shanghai_eod_utc(r.due_date) if r.due_date else None,
                    assignee_user_ids=(r.owner_id,),
                )
            )

    # 周五健康脉冲撰写提醒（规则 6：weekly_pulse_reminder）
    now_sh = datetime.now(SHANGHAI_TZ)
    if now_sh.weekday() == 4:  # Friday
        pulse_projs = [p for p in active_projs if is_automation_enabled(p, "weekly_pulse_reminder")]
        if pulse_projs:
            pp_ids = [p.id for p in pulse_projs]
            admins = (
                await db.execute(
                    select(ProjectMember.project_id, ProjectMember.user_id).where(
                        ProjectMember.tenant_id == tenant_id,
                        ProjectMember.project_id.in_(pp_ids),
                        ProjectMember.role.in_(("project_owner", "project_admin")),
                    )
                )
            ).all()
            admins_by_p: dict[uuid.UUID, list[uuid.UUID]] = {}
            for pid, uid in admins:
                admins_by_p.setdefault(pid, []).append(uid)
            for p in pulse_projs:
                uids = tuple(dict.fromkeys(admins_by_p.get(p.id) or ([p.owner_id] if p.owner_id else [])))
                if uids:
                    out.append(
                        DigestTodoItem(
                            entity_type="weekly_pulse",
                            entity_id=str(p.id),
                            code=p.code,
                            title=f"请发布【{p.name}】本周项目健康脉冲",
                            status="待发布",
                            due_at=_shanghai_eod_utc(now_sh.date()),
                            assignee_user_ids=uids,
                        )
                    )
    return out


def register_project_events(bus: Any) -> None:
    from app.core.module_registry import module_registry

    bus.subscribe(ProjectAccessChangedEvent, _on_project_access_changed, background=False, module_code="projects")
    bus.subscribe(ProjectMetricsDirtyEvent, _on_project_metrics_dirty, background=True, module_code="projects")
    bus.subscribe(VersionGateOverriddenEvent, _on_version_gate_overridden, background=True, module_code="projects")
    bus.subscribe(
        MilestoneStatusChangedEvent, _on_milestone_status_changed_automation, background=True, module_code="projects"
    )

    if module_registry.is_enabled("work_items"):
        try:
            from app.modules.work_items.events import (
                DefectCreatedEvent,
                DefectStatusChangedEvent,
                DefectUpdatedEvent,
            )

            bus.subscribe(DefectCreatedEvent, _on_defect_created_auto_blocker, background=True, module_code="projects")
            bus.subscribe(DefectStatusChangedEvent, _on_defect_changed_refresh_metrics, background=True, module_code="projects")
            bus.subscribe(DefectUpdatedEvent, _on_defect_changed_refresh_metrics, background=True, module_code="projects")
        except Exception:
            pass
    if module_registry.is_enabled("test_management"):
        try:
            from app.modules.test_management.events import TestReportPublishedEvent

            bus.subscribe(
                TestReportPublishedEvent, _on_test_report_published_release_ready, background=True, module_code="projects"
            )
        except Exception:
            pass


__all__ = [
    "DEFAULT_AUTOMATION_CONFIG",
    "is_automation_enabled",
    "ProjectAccessChangedEvent",
    "ProjectMetricsDirtyEvent",
    "MilestoneDelayedEvent",
    "MilestoneStatusChangedEvent",
    "VersionGateOverriddenEvent",
    "snapshot_active_sprints_burndown_job",
    "reconcile_projects_metrics_cache_job",
    "fetch_project_due_reminders",
    "fetch_project_open_digest",
    "register_project_events",
]
