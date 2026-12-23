"""测试计划、执行记录与测试套件领域插件"""

from __future__ import annotations

import uuid

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.execution_suite import ExecutionSuite
from app.models.project import Project
from app.models.test_execution import TestExecution
from app.models.test_plan import TestPlan
from app.models.user import User
from app.modules.ai_platform.adapters.registry import EntityContextProvider, EntityContextSnapshot
from app.modules.ai_platform.adapters.testops_tools import get_visible_projects


async def _get_test_plan_snapshot(db: AsyncSession, user: User, entity_id: str) -> EntityContextSnapshot:
    pid = uuid.UUID(str(entity_id))
    plan = (
        await db.execute(select(TestPlan).where(TestPlan.id == pid, TestPlan.tenant_id == user.tenant_id))
    ).scalars().first()
    if plan is None:
        raise ValueError(f"测试计划不存在: {entity_id}")

    proj_id_val = getattr(plan, "project_id", None)
    proj_name = ""
    if proj_id_val:
        visible = await get_visible_projects(db, user)
        if not user.is_superuser and proj_id_val not in {p.id for p in visible}:
            raise PermissionError("无权访问该测试计划所属项目")
        proj_obj = next((p for p in visible if p.id == proj_id_val), None)
        proj_name = proj_obj.name if proj_obj else ""

    recent_execs = list(
        (
            await db.execute(
                select(TestExecution)
                .where(TestExecution.plan_id == plan.id, TestExecution.tenant_id == user.tenant_id)
                .order_by(desc(TestExecution.created_at))
                .limit(5)
            )
        )
        .scalars()
        .all()
    )
    lines = [
        f"### 当前测试计划：{plan.name}",
        f"- **计划 ID**：`{plan.id}`" + (f" | **所属项目**：{proj_name}" if proj_name else ""),
    ]
    if getattr(plan, "description", None):
        lines.append(f"- **说明**：{str(plan.description)[:400]}")
    if recent_execs:
        lines.append("- **最近执行记录**：")
        for ex in recent_execs:
            lines.append(
                f"  - `{str(ex.id)[:8]}` 状态 `{ex.status}`（通过 {getattr(ex, 'passed_steps', 0)} / 失败 {getattr(ex, 'failed_steps', 0)}）"
            )

    return EntityContextSnapshot(
        entity_type="test_plan",
        entity_id=str(plan.id),
        title=plan.name,
        project_id=str(proj_id_val) if proj_id_val else None,
        project_name=proj_name,
        url_path=f"/api-test/plans/{plan.id}",
        summary_md="\n".join(lines)[:2000],
        meta={"recent_execution_count": len(recent_execs)},
    )


async def _render_test_plan_dispatch(db: AsyncSession, tenant_id: uuid.UUID, entity_id: str) -> tuple[str, str]:
    try:
        pid = uuid.UUID(str(entity_id))
    except ValueError:
        return f"test_plan:{entity_id}", f"- **test_plan `{entity_id}`**"
    pl = (await db.execute(select(TestPlan).where(TestPlan.id == pid, TestPlan.tenant_id == tenant_id))).scalars().first()
    if not pl:
        return f"test_plan:{entity_id[:8]}", f"- 测试计划 ID: `{entity_id}`"
    block = (
        f"### 测试计划 {pl.name} (`{pl.id}`)\n"
        f"- 请调用 `mcp__novadev__get_execution_summary(plan_id=\"{pl.id}\")` 核查最近执行态势并分析阻塞项。\n"
    )
    return pl.name, block


async def _get_execution_snapshot(db: AsyncSession, user: User, entity_id: str) -> EntityContextSnapshot:
    eid = uuid.UUID(str(entity_id))
    ex = (
        await db.execute(select(TestExecution).where(TestExecution.id == eid, TestExecution.tenant_id == user.tenant_id))
    ).scalars().first()
    if ex is None:
        raise ValueError(f"测试执行记录不存在: {entity_id}")
    proj_id = getattr(ex, "project_id", None)
    proj_name = ""
    if proj_id:
        visible = await get_visible_projects(db, user)
        if not user.is_superuser and proj_id not in {p.id for p in visible}:
            raise PermissionError("无权访问该执行记录所属项目")
        proj_obj = next((p for p in visible if p.id == proj_id), None)
        proj_name = proj_obj.name if proj_obj else ""
    summary = (
        f"### 测试执行记录 `{str(ex.id)[:8]}`\n"
        f"- **状态**：`{ex.status}` | **总步骤**：{getattr(ex, 'total_steps', 0)} | **失败**：{getattr(ex, 'failed_steps', 0)}\n"
        f"- 触发来源：`{getattr(ex, 'trigger_source', '-')}` | 触发人：`{getattr(ex, 'trigger_by', '-')}`"
    )
    return EntityContextSnapshot(
        entity_type="execution",
        entity_id=str(ex.id),
        title=f"执行 {str(ex.id)[:8]}",
        project_id=str(proj_id) if proj_id else None,
        project_name=proj_name,
        url_path="/api-test/executions",
        summary_md=summary,
        meta={"status": str(ex.status)},
    )


async def _render_execution_dispatch(db: AsyncSession, tenant_id: uuid.UUID, entity_id: str) -> tuple[str, str]:
    try:
        eid = uuid.UUID(str(entity_id))
    except ValueError:
        return f"execution:{entity_id}", f"- **execution `{entity_id}`**"
    ex = (
        await db.execute(select(TestExecution).where(TestExecution.id == eid, TestExecution.tenant_id == tenant_id))
    ).scalars().first()
    if not ex:
        return f"execution:{entity_id[:8]}", f"- 执行记录 ID: `{entity_id}`"
    block = (
        f"### 测试执行失败 [{str(ex.id)[:8]}]\n"
        f"- 状态: `{ex.status}` | 总步骤: {getattr(ex, 'total_steps', 0)} | 失败: {getattr(ex, 'failed_steps', 0)}\n"
        f"- 请先调用 `mcp__novadev__get_failed_steps_with_diagnosis(execution_id=\"{ex.id}\")` 获取失败请求快照与自愈诊断，再定位代码根因。\n"
    )
    return f"执行 {str(ex.id)[:8]}", block


async def _get_suite_snapshot(db: AsyncSession, user: User, entity_id: str) -> EntityContextSnapshot:
    sid = uuid.UUID(str(entity_id))
    su = (
        await db.execute(select(ExecutionSuite).where(ExecutionSuite.id == sid, ExecutionSuite.tenant_id == user.tenant_id))
    ).scalars().first()
    if su is None:
        raise ValueError(f"测试套件不存在: {entity_id}")
    proj_id = getattr(su, "project_id", None)
    proj_name = ""
    if proj_id:
        p = (await db.execute(select(Project).where(Project.id == proj_id))).scalars().first()
        proj_name = p.name if p else ""
    title = getattr(su, "name", None) or f"套件 {str(su.id)[:8]}"
    return EntityContextSnapshot(
        entity_type="suite",
        entity_id=str(su.id),
        title=title,
        project_id=str(proj_id) if proj_id else None,
        project_name=proj_name,
        url_path=f"/cases/suites/{su.id}/execute",
        summary_md=f"### 测试套件：{title}\n- 套件 ID：`{su.id}`",
    )


async def _render_suite_dispatch(db: AsyncSession, tenant_id: uuid.UUID, entity_id: str) -> tuple[str, str]:
    try:
        sid = uuid.UUID(str(entity_id))
    except ValueError:
        return f"suite:{entity_id}", f"- **suite `{entity_id}`**"
    su = (
        await db.execute(select(ExecutionSuite).where(ExecutionSuite.id == sid, ExecutionSuite.tenant_id == tenant_id))
    ).scalars().first()
    if not su:
        return f"suite:{entity_id[:8]}", f"- 套件 ID: `{entity_id}`"
    title = getattr(su, "name", None) or f"套件 {str(su.id)[:8]}"
    block = f"### 执行套件 {title} (`{su.id}`)\n- 请分析该套件下的失败用例与阻塞缺陷并输出修复方案。\n"
    return title, block


TEST_PLAN_PROVIDER = EntityContextProvider(
    entity_type="test_plan",
    display_label="测试计划",
    aliases=("plan",),
    get_snapshot=_get_test_plan_snapshot,
    render_dispatch_prompt=_render_test_plan_dispatch,
    url_path=lambda eid: f"/api-test/plans/{eid}",
)

EXECUTION_PROVIDER = EntityContextProvider(
    entity_type="execution",
    display_label="执行记录",
    get_snapshot=_get_execution_snapshot,
    render_dispatch_prompt=_render_execution_dispatch,
    url_path=lambda _eid: "/api-test/executions",
)

SUITE_PROVIDER = EntityContextProvider(
    entity_type="suite",
    display_label="测试套件",
    get_snapshot=_get_suite_snapshot,
    render_dispatch_prompt=_render_suite_dispatch,
    url_path=lambda eid: f"/cases/suites/{eid}/execute",
)
