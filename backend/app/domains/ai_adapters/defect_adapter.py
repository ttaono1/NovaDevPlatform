"""缺陷管理领域插件（Defect Domain）"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.defect import Defect, DefectComment, DefectHistory
from app.models.user import User
from app.modules.ai_platform.adapters.registry import EntityContextProvider, EntityContextSnapshot
from app.modules.ai_platform.adapters.testops_tools import get_visible_projects

logger = logging.getLogger(__name__)


async def _get_defect_snapshot(db: AsyncSession, user: User, entity_id: str) -> EntityContextSnapshot:
    did = uuid.UUID(str(entity_id))
    defect = (
        await db.execute(
            select(Defect)
            .where(Defect.id == did, Defect.tenant_id == user.tenant_id)
            .options(
                selectinload(Defect.project),
                selectinload(Defect.module),
                selectinload(Defect.assignees),
                selectinload(Defect.affected_version),
                selectinload(Defect.comments),
                selectinload(Defect.histories),
            )
        )
    ).scalars().first()
    if defect is None:
        raise ValueError(f"缺陷不存在: {entity_id}")

    visible = await get_visible_projects(db, user)
    if not user.is_superuser and defect.project_id not in {p.id for p in visible}:
        raise PermissionError("您无权访问该缺陷所属项目")

    num = defect.defect_num or str(defect.id)[:8]
    proj_name = defect.project.name if defect.project else ""
    mod_name = defect.module.name if defect.module else ""
    ver_name = defect.affected_version.name if defect.affected_version else ""
    assignee_names = [a.full_name or a.username for a in (defect.assignees or [])]

    lines = [
        f"### 当前缺陷：[{num}] {defect.title}",
        f"- **项目**：{proj_name or defect.project_id} | **严重程度**：`{defect.severity}` | **当前状态**：`{defect.status}`",
    ]
    meta_parts: list[str] = []
    if mod_name:
        meta_parts.append(f"模块：{mod_name}")
    if ver_name:
        meta_parts.append(f"影响版本：{ver_name}")
    if assignee_names:
        meta_parts.append(f"责任人：{'、'.join(assignee_names)}")
    if defect.attachments:
        meta_parts.append(f"附件：{len(defect.attachments)} 个")
    if meta_parts:
        lines.append("- " + " | ".join(meta_parts))
    if defect.description:
        lines.append(f"- **缺陷描述**：\n{defect.description[:1200]}")
    if defect.root_cause:
        lines.append(f"- **已有根因记录**：{defect.root_cause[:400]}")
    recent_comments = list(defect.comments or [])[-3:]
    if recent_comments:
        lines.append("- **最近评论**：")
        for c in recent_comments:
            who = (c.user.full_name or c.user.username) if c.user else "成员"
            lines.append(f"  - {who}：{(c.content or '')[:200]}")

    return EntityContextSnapshot(
        entity_type="defect",
        entity_id=str(defect.id),
        title=f"[{num}] {defect.title}",
        project_id=str(defect.project_id),
        project_name=proj_name,
        url_path=f"/defects/{defect.id}",
        summary_md="\n".join(lines)[:2400],
        meta={
            "defect_num": num,
            "severity": defect.severity,
            "status": defect.status,
            "module_name": mod_name,
            "assignees": assignee_names,
        },
    )


async def _render_defect_dispatch(db: AsyncSession, tenant_id: uuid.UUID, entity_id: str) -> tuple[str, str]:
    try:
        did = uuid.UUID(str(entity_id))
    except ValueError:
        return f"defect:{entity_id}", f"- **defect `{entity_id}`**"
    d = (await db.execute(select(Defect).where(Defect.id == did, Defect.tenant_id == tenant_id))).scalars().first()
    if not d:
        return f"defect:{entity_id[:8]}", f"- 缺陷 ID: `{entity_id}`"
    num = d.defect_num or str(d.id)[:8]
    block = (
        f"### 缺陷 [{num}] {d.title}\n"
        f"- 严重程度: `{d.severity}` | 当前状态: `{d.status}` | 缺陷 ID: `{d.id}`\n"
        f"- 详细描述:\n{(d.description or '（无描述）')[:1500]}\n"
    )
    return f"[{num}] {d.title}", block


async def _on_defect_dispatch_started(db: AsyncSession, actor: User, entity_id: str, batch_id: uuid.UUID) -> None:
    """Fail-Soft 联动：派发缺陷时若为新建/open 则流转为处理中并写正确结构的 DefectHistory"""
    try:
        did = uuid.UUID(str(entity_id))
        d = (await db.execute(select(Defect).where(Defect.id == did, Defect.tenant_id == actor.tenant_id))).scalars().first()
        if d is None:
            return
        old_st = (d.status or "").strip()
        if old_st.lower() in ("new", "open", "新建", "待处理"):
            d.status = "处理中"
            db.add(
                DefectHistory(
                    defect_id=d.id,
                    operator_id=actor.id,
                    from_status=old_st,
                    to_status=d.status,
                    comment=f"已派发给 Claude 批量任务 ({str(batch_id)[:8]}) 自动分析处理",
                )
            )
            await db.flush()
    except Exception as exc:
        logger.debug("Fail-Soft 缺陷状态联动跳过 (%s): %s", entity_id, exc)


async def _on_defect_dispatch_finished(
    db: AsyncSession,
    actor_id: uuid.UUID,
    tenant_id: uuid.UUID,
    entity_id: str,
    summary: str,
) -> None:
    """终态幂等回写缺陷评论与流转记录"""
    try:
        did = uuid.UUID(str(entity_id))
        d = (await db.execute(select(Defect).where(Defect.id == did, Defect.tenant_id == tenant_id))).scalars().first()
        if d is None:
            return
        content = f"🤖 **[Claude 自动处理结论]**\n\n{summary[:2000]}"
        db.add(DefectComment(defect_id=d.id, user_id=actor_id, content=content))
        db.add(
            DefectHistory(
                defect_id=d.id,
                operator_id=actor_id,
                from_status=d.status,
                to_status=d.status,
                comment=f"[Claude 执行结论] {summary[:400]}",
            )
        )
    except Exception as exc:
        logger.debug("缺陷终态回写跳过 (%s): %s", entity_id, exc)


DEFECT_PROVIDER = EntityContextProvider(
    entity_type="defect",
    display_label="缺陷",
    get_snapshot=_get_defect_snapshot,
    render_dispatch_prompt=_render_defect_dispatch,
    url_path=lambda eid: f"/defects/{eid}",
    on_dispatch_started=_on_defect_dispatch_started,
    on_dispatch_finished=_on_defect_dispatch_finished,
)
