"""项目管理域 AI 适配器（由 projects 模块在启用时自主注册至 ai_platform.domain_registry）"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.module_registry import module_registry
from app.models.project import Project
from app.models.user import User
from app.modules.ai_platform.adapters.registry import (
    EntityContextProvider,
    EntityContextSnapshot,
    domain_registry,
)
from app.modules.ai_platform.adapters.testops_tools import get_visible_projects


async def _get_project_snapshot(db: AsyncSession, user: User, entity_id: str) -> EntityContextSnapshot:
    pid = uuid.UUID(str(entity_id))
    visible = await get_visible_projects(db, user)
    proj = next((p for p in visible if p.id == pid), None)
    if proj is None:
        if user.is_superuser:
            proj = (
                await db.execute(select(Project).where(Project.id == pid, Project.tenant_id == user.tenant_id))
            ).scalars().first()
        if proj is None:
            raise PermissionError("项目不存在或您无权访问该项目")

    total_defects = 0
    open_defects = 0
    if module_registry.is_enabled("work_items"):
        from app.modules.work_items.facade import get_project_summary

        summary_map = await get_project_summary(db, tenant_id=user.tenant_id, project_ids=[proj.id])
        bucket = summary_map.get(proj.id, {})
        total_defects = int(bucket.get("total", 0))
        open_defects = int(bucket.get("open", 0))

    lines = [
        f"### 当前项目：{proj.name}",
        f"- **项目 ID**：`{proj.id}`",
    ]
    if module_registry.is_enabled("work_items"):
        lines.append(f"- **缺陷概览**：总计 {total_defects} 条，未闭环 {open_defects} 条")
    if proj.description:
        lines.append(f"- **项目简介**：{proj.description[:500]}")

    return EntityContextSnapshot(
        entity_type="project",
        entity_id=str(proj.id),
        title=proj.name,
        project_id=str(proj.id),
        project_name=proj.name,
        url_path=f"/projects/{proj.id}",
        summary_md="\n".join(lines)[:2000],
        meta={"total_defects": total_defects, "open_defects": open_defects},
    )


async def _render_project_dispatch(db: AsyncSession, tenant_id: uuid.UUID, entity_id: str) -> tuple[str, str]:
    try:
        pid = uuid.UUID(str(entity_id))
    except ValueError:
        return f"project:{entity_id}", f"- **project `{entity_id}`**"
    p = (await db.execute(select(Project).where(Project.id == pid, Project.tenant_id == tenant_id))).scalars().first()
    if not p:
        return f"project:{entity_id[:8]}", f"- 项目 ID: `{entity_id}`"
    block = (
        f"### 项目 {p.name} (`{p.id}`)\n"
        f'- 请调用 `mcp__novadev__batch_project_overview(project_id="{p.id}")` 与 `mcp__novadev__get_defect_stats_and_list(project_id="{p.id}")` 汇总项目质量态势与高优阻塞项。\n'
    )
    return p.name, block


PROJECT_PROVIDER = EntityContextProvider(
    entity_type="project",
    display_label="项目",
    get_snapshot=_get_project_snapshot,
    render_dispatch_prompt=_render_project_dispatch,
    url_path=lambda eid: f"/projects/{eid}",
)


def register_projects_ai_adapters() -> None:
    if not module_registry.is_enabled("ai_platform"):
        return
    domain_registry.register_entity_provider(PROJECT_PROVIDER)


__all__ = ["PROJECT_PROVIDER", "register_projects_ai_adapters"]
