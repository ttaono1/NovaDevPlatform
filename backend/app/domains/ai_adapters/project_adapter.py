"""项目管理领域插件（Project Domain）"""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.defect import Defect
from app.models.project import Project
from app.models.user import User
from app.modules.ai_platform.adapters.registry import EntityContextProvider, EntityContextSnapshot
from app.modules.ai_platform.adapters.testops_tools import get_visible_projects
from app.modules.ai_platform.im.reminders import CLOSED_DEFECT_STATES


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

    defects = list((await db.execute(select(Defect).where(Defect.project_id == proj.id))).scalars().all())
    open_cnt = 0
    high_cnt = 0
    for d in defects:
        st = (d.status or "").strip()
        if st not in CLOSED_DEFECT_STATES and st.lower() not in CLOSED_DEFECT_STATES:
            open_cnt += 1
            if (d.severity or "").upper() in ("P0", "P1", "CRITICAL", "HIGH", "致命", "严重"):
                high_cnt += 1

    lines = [
        f"### 当前项目：{proj.name}",
        f"- **项目 ID**：`{proj.id}`",
        f"- **缺陷概览**：总计 {len(defects)} 条，未闭环 {open_cnt} 条（其中高优 P0/P1：{high_cnt} 条）",
    ]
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
        meta={"total_defects": len(defects), "open_defects": open_cnt, "high_defects": high_cnt},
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
        f"- 请调用 `mcp__novadev__batch_project_overview(project_id=\"{p.id}\")` 与 `mcp__novadev__get_defect_stats_and_list(project_id=\"{p.id}\")` 汇总项目质量态势与高优阻塞项。\n"
    )
    return p.name, block


PROJECT_PROVIDER = EntityContextProvider(
    entity_type="project",
    display_label="项目",
    get_snapshot=_get_project_snapshot,
    render_dispatch_prompt=_render_project_dispatch,
    url_path=lambda eid: f"/projects/{eid}",
)
