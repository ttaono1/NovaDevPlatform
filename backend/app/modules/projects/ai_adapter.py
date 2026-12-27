"""
项目管理域 AI 适配器（由 projects 模块在启用时自主注册至 ai_platform.domain_registry）

注册清单（v2.4 冻结定稿）：
1. EntityContextProvider: `project`（增强版项目全貌快照 + MCP 派发模板）
2. 4 个 DraftResourceHandler（AI 草稿卡人工确认落库）：
   - `project_plan_bootstrap`：PRD → 自动生成项目 DAG 里程碑（+ 可选初始迭代）
   - `requirement_task_split`：需求 → 按多端拆分研发/测试子任务
   - `project_pulse_update`：一键起草并确认发布本周健康脉冲（冻结指标快照）
   - `project_risk_draft`：一键登记 RAID 风险/阻塞/决策
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.module_registry import module_registry
from app.models.base import utc_now
from app.models.project import Project
from app.models.user import User
from app.modules.ai_platform.adapters.registry import (
    DraftResourceHandler,
    EntityContextProvider,
    EntityContextSnapshot,
    domain_registry,
)
from app.modules.ai_platform.adapters.testops_tools import get_visible_projects
from app.modules.ai_platform.models.assistant import AIIntent
from app.modules.projects.models import ProjectMilestone, ProjectRisk, ProjectSprint, ProjectStatusUpdate
from app.modules.projects.scope import assert_project_admin, assert_project_collaborate


async def _load_project_for_user(db: AsyncSession, user: User, project_id_raw: Any) -> Project:
    pid = uuid.UUID(str(project_id_raw))
    proj = (
        await db.execute(
            select(Project).where(
                Project.id == pid,
                Project.tenant_id == user.tenant_id,
                Project.is_deleted.is_(False),
            )
        )
    ).scalars().first()
    if proj is None:
        raise ValueError("目标项目不存在")
    return proj


async def _get_project_snapshot(db: AsyncSession, user: User, entity_id: str) -> EntityContextSnapshot:
    pid = uuid.UUID(str(entity_id))
    visible = await get_visible_projects(db, user)
    proj = next((p for p in visible if p.id == pid), None)
    if proj is None:
        if user.is_superuser:
            proj = (
                await db.execute(
                    select(Project).where(
                        Project.id == pid,
                        Project.tenant_id == user.tenant_id,
                        Project.is_deleted.is_(False),
                    )
                )
            ).scalars().first()
        if proj is None:
            raise PermissionError("项目不存在或您无权访问该项目")

    from app.modules.projects.service import build_project_executive_facts

    facts = await build_project_executive_facts(db, project=proj)
    mc = facts["metrics"]
    ms = mc["milestones"]
    df = mc["defects"]
    ts = mc["testing"]
    rq = mc.get("requirements") or {}
    tk = mc.get("tasks") or {}
    rk = mc.get("risks") or {}

    health_cn = {"green": "正常(绿)", "yellow": "关注(黄)", "red": "风险(红)"}.get(facts["health_status"], "正常")
    reasons_txt = "；".join(r["label"] for r in (facts.get("health_reasons") or [])[:3]) or "无告警"

    lines = [
        f"### 当前项目：{proj.name} (`{proj.code}`)",
        f"- **项目 ID**：`{proj.id}` | **模式**：`{proj.management_mode}` | **可见性**：`{proj.visibility}`",
        f"- **健康状态**：{health_cn}（{reasons_txt}） | **整体进度**：{facts['progress_pct']}%",
        f"- **计划/基线截止**：计划 `{facts['planned_end_date'] or '未设'}` / 基线 `{facts['baseline_end_date'] or '未锁定'}`",
        f"- **里程碑进展**：共 {ms['total']} 个（已完成 {ms['completed']} / 进行中 {ms['in_progress']} / 延期 {ms['delayed']}）",
    ]
    if module_registry.is_enabled("work_items"):
        lines.append(
            f"- **需求/任务/缺陷**：需求 {rq.get('done', 0)}/{rq.get('total', 0)}，任务 {tk.get('done', 0)}/{tk.get('total', 0)}，未闭环缺陷 {df['open']} 条（P0: {df['p0']} / P1: {df['p1']}）"
        )
    if rk.get("open_total", 0) > 0:
        lines.append(f"- **RAID 风险阻塞**：开放 {rk['open_total']} 条（高优 {rk.get('open_high', 0)}，逾期 {rk.get('overdue_high', 0)}）")
    if module_registry.is_enabled("test_management"):
        lines.append(
            f"- **测试质量**：关联测试计划 {ts['plan_count']} 个，执行率 {ts['execution_rate']}%，通过率 {ts['pass_rate']}%"
        )
    if facts.get("collisions"):
        lines.append(f"- **排期冲突预警**：{facts['collisions'][0]['label']}")
    if proj.description:
        lines.append(f"- **项目简介**：{proj.description[:400]}")

    return EntityContextSnapshot(
        entity_type="project",
        entity_id=str(proj.id),
        title=proj.name,
        project_id=str(proj.id),
        project_name=proj.name,
        url_path=f"/management/projects/{proj.id}",
        summary_md="\n".join(lines)[:2400],
        meta={
            "health_status": facts["health_status"],
            "progress_pct": facts["progress_pct"],
            "total_defects": df["total"],
            "open_defects": df["open"],
            "open_p0": df["p0"],
            "open_p1": df["p1"],
            "open_risks": rk.get("open_total", 0),
        },
    )


async def _render_project_dispatch(db: AsyncSession, tenant_id: uuid.UUID, entity_id: str) -> tuple[str, str]:
    try:
        pid = uuid.UUID(str(entity_id))
    except ValueError:
        return f"project:{entity_id}", f"- **project `{entity_id}`**"
    p = (
        await db.execute(
            select(Project).where(Project.id == pid, Project.tenant_id == tenant_id, Project.is_deleted.is_(False))
        )
    ).scalars().first()
    if not p:
        return f"project:{entity_id[:8]}", f"- 项目 ID: `{entity_id}`"
    block = (
        f"### 项目 {p.name} (`{p.id}`)\n"
        f'- 请调用 `mcp__novadev__get_project_executive_brief(project_id="{p.id}")`、`mcp__novadev__list_project_master_plan(project_id="{p.id}")` 与 `mcp__novadev__list_project_work_items(project_id="{p.id}")` 综合分析项目三线排期、高优阻塞、质量门禁与下一步行动建议。\n'
    )
    return p.name, block


# ===================== 4 个 DraftResourceHandler 实现 =====================

async def _validate_plan_bootstrap(db: AsyncSession, user: User, intent: AIIntent, updates: dict[str, Any]) -> AIIntent:
    payload = dict(intent.action_payload or {})
    payload.update(updates or {})
    proj = await _load_project_for_user(db, user, payload.get("project_id"))
    await assert_project_admin(db, user, proj)
    milestones = payload.get("milestones") or []
    if not isinstance(milestones, list) or not milestones:
        raise ValueError("milestones 列表不能为空")
    intent.action_payload = payload
    intent.diff_preview = {
        "project_id": str(proj.id),
        "project_name": proj.name,
        "milestones_count": len(milestones),
        "milestones": milestones[:20],
        "requirements_count": len(payload.get("requirements") or []),
        "sprint_name": payload.get("initial_sprint_name"),
    }
    intent.title = f"初始化项目排期：{proj.name}（{len(milestones)} 个里程碑）"
    return intent


async def _confirm_plan_bootstrap(db: AsyncSession, user: User, intent: AIIntent) -> dict[str, Any]:
    from app.modules.projects.service import record_project_activity, refresh_project_metrics_cache

    payload = dict(intent.action_payload or {})
    proj = await _load_project_for_user(db, user, payload.get("project_id"))
    await assert_project_admin(db, user, proj)
    ms_defs = payload.get("milestones") or []
    base_d = proj.planned_start_date or date.today()

    created: list[ProjectMilestone] = []
    for idx, item in enumerate(ms_defs):
        p_start = date.fromisoformat(item["planned_start"]) if item.get("planned_start") else (base_d + timedelta(days=int(item.get("offset_start", idx * 4))))
        dur = max(1, int(item.get("duration_days", 3) or 3))
        p_end = date.fromisoformat(item["planned_end"]) if item.get("planned_end") else (p_start + timedelta(days=dur - 1))
        ms = ProjectMilestone(
            tenant_id=user.tenant_id,
            project_id=proj.id,
            name=str(item.get("name") or f"阶段 {idx + 1}")[:200],
            description=item.get("description"),
            stage_type=str(item.get("stage_type") or "custom"),
            parallel_group=item.get("parallel_group"),
            platform_tags=list(item.get("platform_tags") or ["all"]),
            depends_on_ids=[],
            status="pending",
            owner_id=user.id,
            planned_start=p_start,
            planned_end=p_end,
            sort_order=idx * 10,
            checklist_json=list(item.get("checklist") or []),
            created_by_id=user.id,
        )
        db.add(ms)
        created.append(ms)
    await db.flush()
    for idx, item in enumerate(ms_defs):
        dep_idx = item.get("depends_on_idx") or []
        dep_ids = [str(created[i].id) for i in dep_idx if isinstance(i, int) and 0 <= i < len(created) and i != idx]
        if dep_ids:
            created[idx].depends_on_ids = dep_ids

    created_sprint_id: uuid.UUID | None = None
    if payload.get("initial_sprint_name"):
        sp = ProjectSprint(
            tenant_id=user.tenant_id,
            project_id=proj.id,
            name=str(payload["initial_sprint_name"])[:160],
            goal=payload.get("initial_sprint_goal"),
            status="planned",
            start_date=base_d,
            end_date=base_d + timedelta(days=13),
            created_by_id=user.id,
        )
        db.add(sp)
        await db.flush()
        created_sprint_id = sp.id

    created_reqs = 0
    if payload.get("requirements") and module_registry.is_enabled("work_items"):
        from app.modules.work_items.facade import create_requirement_or_task_via_facade

        for rq in (payload.get("requirements") or [])[:30]:
            title = str(rq.get("title") or "").strip() if isinstance(rq, dict) else str(rq).strip()
            if not title:
                continue
            await create_requirement_or_task_via_facade(
                db,
                actor=user,
                item_type="requirement",
                project_id=proj.id,
                sprint_id=created_sprint_id,
                title=title[:240],
                description=rq.get("description") if isinstance(rq, dict) else None,
                priority=str(rq.get("priority") or "P1") if isinstance(rq, dict) else "P1",
                story_points=float(rq.get("story_points") or 2.0) if isinstance(rq, dict) else 2.0,
                auto_commit=False,
            )
            created_reqs += 1

    await record_project_activity(
        db,
        tenant_id=user.tenant_id,
        project_id=proj.id,
        actor_id=user.id,
        action_type="schedule_changed",
        target_type="project",
        target_id=proj.id,
        summary=f"{user.full_name or user.username} 采纳 AI 排期草案，生成 {len(created)} 个里程碑节点"
        + (f" 与 {created_reqs} 条初始需求" if created_reqs else ""),
    )
    await refresh_project_metrics_cache(db, tenant_id=user.tenant_id, project_id=proj.id)
    return {
        "project_id": str(proj.id),
        "created_milestones": len(created),
        "created_requirements": created_reqs,
        "created_sprint_id": str(created_sprint_id) if created_sprint_id else None,
        "url": f"/management/projects/{proj.id}?tab=plan",
    }


async def _validate_req_task_split(db: AsyncSession, user: User, intent: AIIntent, updates: dict[str, Any]) -> AIIntent:
    payload = dict(intent.action_payload or {})
    payload.update(updates or {})
    proj = await _load_project_for_user(db, user, payload.get("project_id"))
    await assert_project_collaborate(db, user, proj)
    tasks = payload.get("tasks") or []
    if not isinstance(tasks, list) or not tasks:
        raise ValueError("待拆分 tasks 列表不能为空")
    intent.action_payload = payload
    intent.diff_preview = {
        "project_id": str(proj.id),
        "requirement_id": payload.get("requirement_id"),
        "tasks_count": len(tasks),
        "tasks": tasks[:25],
    }
    intent.title = f"需求拆分任务草案（{len(tasks)} 个子任务）"
    return intent


async def _confirm_req_task_split(db: AsyncSession, user: User, intent: AIIntent) -> dict[str, Any]:
    from app.modules.work_items.facade import create_requirement_or_task_via_facade

    payload = dict(intent.action_payload or {})
    proj = await _load_project_for_user(db, user, payload.get("project_id"))
    req_id = uuid.UUID(str(payload["requirement_id"])) if payload.get("requirement_id") else None
    sprint_id = uuid.UUID(str(payload["sprint_id"])) if payload.get("sprint_id") else None
    created = []
    for item in (payload.get("tasks") or []):
        res = await create_requirement_or_task_via_facade(
            db,
            actor=user,
            item_type="task",
            project_id=proj.id,
            requirement_id=req_id,
            sprint_id=sprint_id,
            title=str(item.get("title") or "研发任务")[:240],
            description=item.get("description"),
            priority=str(item.get("priority") or "P1"),
            platform_tag=item.get("platform_tag"),
            story_points=float(item["story_points"]) if item.get("story_points") is not None else 1.0,
            estimate_hours=float(item["estimate_hours"]) if item.get("estimate_hours") is not None else None,
            auto_commit=False,
        )
        created.append(res)
    return {
        "project_id": str(proj.id),
        "created_count": len(created),
        "tasks": created,
        "url": f"/management/projects/{proj.id}?tab=work_items",
    }


async def _validate_pulse_update(db: AsyncSession, user: User, intent: AIIntent, updates: dict[str, Any]) -> AIIntent:
    payload = dict(intent.action_payload or {})
    payload.update(updates or {})
    proj = await _load_project_for_user(db, user, payload.get("project_id"))
    await assert_project_admin(db, user, proj)
    hs = str(payload.get("health_status") or "green")
    if hs not in ("green", "yellow", "red"):
        raise ValueError("health_status 必须是 green/yellow/red")
    if not str(payload.get("title") or "").strip():
        raise ValueError("脉冲标题不能为空")
    intent.action_payload = payload
    intent.diff_preview = {
        "project_id": str(proj.id),
        "project_name": proj.name,
        "title": payload["title"],
        "health_status": hs,
        "content_md": str(payload.get("content_md") or "")[:1200],
    }
    intent.title = f"发布项目脉冲：{payload['title'][:60]}"
    return intent


async def _confirm_pulse_update(db: AsyncSession, user: User, intent: AIIntent) -> dict[str, Any]:
    from app.modules.projects.service import evaluate_project_health_and_metrics, refresh_project_metrics_cache

    payload = dict(intent.action_payload or {})
    proj = await _load_project_for_user(db, user, payload.get("project_id"))
    await assert_project_admin(db, user, proj)
    eval_res = await evaluate_project_health_and_metrics(db, project=proj)
    row = ProjectStatusUpdate(
        tenant_id=user.tenant_id,
        project_id=proj.id,
        author_id=user.id,
        health_status=str(payload.get("health_status") or eval_res["system_health"]),
        system_health_status=eval_res["system_health"],
        title=str(payload.get("title") or f"{proj.name} 项目进展").strip()[:200],
        content_md=str(payload.get("content_md") or "").strip(),
        metrics_snapshot_json={"captured_at": utc_now().isoformat(), **eval_res["metrics_cache"]},
    )
    db.add(row)
    proj.health_summary = row.title
    await refresh_project_metrics_cache(db, tenant_id=user.tenant_id, project_id=proj.id)
    await db.flush()
    return {
        "pulse_id": str(row.id),
        "project_id": str(proj.id),
        "url": f"/management/projects/{proj.id}?tab=overview",
    }


async def _validate_risk_draft(db: AsyncSession, user: User, intent: AIIntent, updates: dict[str, Any]) -> AIIntent:
    payload = dict(intent.action_payload or {})
    payload.update(updates or {})
    proj = await _load_project_for_user(db, user, payload.get("project_id"))
    await assert_project_collaborate(db, user, proj)
    if not str(payload.get("title") or "").strip():
        raise ValueError("风险/阻塞标题不能为空")
    intent.action_payload = payload
    intent.diff_preview = {
        "project_id": str(proj.id),
        "project_name": proj.name,
        "item_type": payload.get("item_type") or "risk",
        "level": payload.get("level") or "high",
        "title": payload["title"],
        "mitigation_plan": payload.get("mitigation_plan"),
    }
    intent.title = f"登记项目风险：[{str(payload.get('level') or 'high').upper()}] {str(payload['title'])[:50]}"
    return intent


async def _confirm_risk_draft(db: AsyncSession, user: User, intent: AIIntent) -> dict[str, Any]:
    from app.modules.projects.service import record_project_activity, refresh_project_metrics_cache

    payload = dict(intent.action_payload or {})
    proj = await _load_project_for_user(db, user, payload.get("project_id"))
    await assert_project_collaborate(db, user, proj)
    due = date.fromisoformat(payload["due_date"]) if payload.get("due_date") else None
    owner_id = user.id
    if payload.get("owner_id"):
        cand = uuid.UUID(str(payload["owner_id"]))
        valid_u = (
            await db.execute(select(User.id).where(User.id == cand, User.tenant_id == user.tenant_id))
        ).scalar_one_or_none()
        if valid_u:
            owner_id = valid_u
    risk = ProjectRisk(
        tenant_id=user.tenant_id,
        project_id=proj.id,
        item_type=str(payload.get("item_type") or "risk"),
        title=str(payload["title"]).strip()[:240],
        description=payload.get("description"),
        level=str(payload.get("level") or "high"),
        status="open",
        owner_id=owner_id,
        due_date=due,
        mitigation_plan=payload.get("mitigation_plan"),
        created_by_id=user.id,
    )
    db.add(risk)
    await db.flush()
    await record_project_activity(
        db,
        tenant_id=user.tenant_id,
        project_id=proj.id,
        actor_id=user.id,
        action_type="risk_updated",
        target_type="risk",
        target_id=risk.id,
        summary=f"{user.full_name or user.username} 采纳 AI 草案登记风险【{risk.title}】",
    )
    await refresh_project_metrics_cache(db, tenant_id=user.tenant_id, project_id=proj.id)
    return {
        "risk_id": str(risk.id),
        "project_id": str(proj.id),
        "url": f"/management/projects/{proj.id}?tab=docs",
    }


PROJECT_PROVIDER = EntityContextProvider(
    entity_type="project",
    display_label="项目",
    get_snapshot=_get_project_snapshot,
    render_dispatch_prompt=_render_project_dispatch,
    url_path=lambda eid: f"/management/projects/{eid}",
)

PROJECT_DRAFT_HANDLERS: tuple[DraftResourceHandler, ...] = (
    DraftResourceHandler(
        intent_type="project_plan_bootstrap",
        display_label="项目排期初始化草案",
        validate_and_merge=_validate_plan_bootstrap,
        execute_confirm=_confirm_plan_bootstrap,
    ),
    DraftResourceHandler(
        intent_type="requirement_task_split",
        display_label="需求拆解任务草案",
        validate_and_merge=_validate_req_task_split,
        execute_confirm=_confirm_req_task_split,
    ),
    DraftResourceHandler(
        intent_type="project_pulse_update",
        display_label="项目健康脉冲草案",
        validate_and_merge=_validate_pulse_update,
        execute_confirm=_confirm_pulse_update,
    ),
    DraftResourceHandler(
        intent_type="project_risk_draft",
        display_label="项目风险/阻塞登记草案",
        validate_and_merge=_validate_risk_draft,
        execute_confirm=_confirm_risk_draft,
    ),
)


def register_projects_ai_adapters() -> None:
    if not module_registry.is_enabled("ai_platform"):
        return
    domain_registry.register_entity_provider(PROJECT_PROVIDER)
    for handler in PROJECT_DRAFT_HANDLERS:
        domain_registry.register_draft_handler(handler)


__all__ = ["PROJECT_PROVIDER", "PROJECT_DRAFT_HANDLERS", "register_projects_ai_adapters"]
