"""需求文档领域插件（Requirement Domain）"""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.requirement_document import RequirementDocument
from app.models.test_case import TestCase
from app.models.user import User
from app.modules.ai_platform.adapters.registry import EntityContextProvider, EntityContextSnapshot
from app.modules.ai_platform.adapters.testops_tools import get_visible_projects


async def _get_requirement_snapshot(db: AsyncSession, user: User, entity_id: str) -> EntityContextSnapshot:
    rid = uuid.UUID(str(entity_id))
    doc = (
        await db.execute(
            select(RequirementDocument).where(
                RequirementDocument.id == rid,
                RequirementDocument.tenant_id == user.tenant_id,
            )
        )
    ).scalars().first()
    if doc is None:
        raise ValueError(f"需求文档不存在: {entity_id}")

    proj_name = ""
    if doc.project_id:
        visible = await get_visible_projects(db, user)
        if not user.is_superuser and doc.project_id not in {p.id for p in visible}:
            raise PermissionError("无权访问该需求文档所属项目")
        proj_obj = next((p for p in visible if p.id == doc.project_id), None)
        proj_name = proj_obj.name if proj_obj else ""

    case_cnt = 0
    try:
        case_cnt = int(
            (
                await db.execute(
                    select(func.count(TestCase.id)).where(TestCase.document_id == doc.id)
                )
            ).scalar()
            or 0
        )
    except Exception:
        pass

    lines = [
        f"### 当前需求文档：{doc.name}",
        f"- **编码**：`{doc.code}` | **版本**：v{doc.version} | **已关联用例**：{case_cnt} 条",
    ]
    if proj_name:
        lines.append(f"- **所属项目**：{proj_name}")
    if doc.link:
        lines.append(f"- **文档链接**：{doc.link}")
    if doc.filename:
        lines.append(f"- **附件文件名**：{doc.filename}")

    return EntityContextSnapshot(
        entity_type="requirement",
        entity_id=str(doc.id),
        title=doc.name,
        project_id=str(doc.project_id) if doc.project_id else None,
        project_name=proj_name,
        url_path="/ai/documents",
        summary_md="\n".join(lines)[:2000],
        meta={"code": doc.code, "version": doc.version, "case_count": case_cnt},
    )


async def _render_requirement_dispatch(db: AsyncSession, tenant_id: uuid.UUID, entity_id: str) -> tuple[str, str]:
    try:
        rid = uuid.UUID(str(entity_id))
    except ValueError:
        return f"requirement:{entity_id}", f"- **requirement `{entity_id}`**"
    doc = (
        await db.execute(
            select(RequirementDocument).where(
                RequirementDocument.id == rid,
                RequirementDocument.tenant_id == tenant_id,
            )
        )
    ).scalars().first()
    if not doc:
        return f"requirement:{entity_id[:8]}", f"- 需求文档 ID: `{entity_id}`"
    block = (
        f"### 需求文档 [{doc.code}] {doc.name}\n"
        f"- 文档 ID: `{doc.id}` | 版本: v{doc.version}\n"
        + (f"- 文档链接: {doc.link}\n" if doc.link else "")
        + "- 请分析该需求的边界条件、潜在风险点，并给出研发拆解或测试覆盖建议。\n"
    )
    return f"[{doc.code}] {doc.name}", block


REQUIREMENT_PROVIDER = EntityContextProvider(
    entity_type="requirement",
    display_label="需求文档",
    get_snapshot=_get_requirement_snapshot,
    render_dispatch_prompt=_render_requirement_dispatch,
    url_path=lambda _eid: "/ai/documents",
)
