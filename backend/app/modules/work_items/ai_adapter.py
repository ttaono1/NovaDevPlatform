"""
工作项域 AI 适配器（从 app/domains/ai_adapters 迁入，按 ENABLED_MODULES 自主注册）

包含：
- DEFECT_PROVIDER（EntityContextProvider：缺陷上下文快照 + Claude 派发 Prompt + 启停终态回写）
- DEFECT_KB_PROVIDER（KnowledgeSourceProvider：缺陷经验库检索）
- register_work_items_ai_adapters()（供 ModuleManifest.register_ai_adapters 钩子调用）
"""

from __future__ import annotations

import logging
import re
import uuid
from typing import Any

from sqlalchemy import desc, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.user import User
from app.modules.projects.facade import (
    apply_project_scope_filter,
    assert_project_access,
    get_projects_map,
    get_versions_map,
    get_visible_project_ids,
)
from app.modules.work_items.defects.models import (
    Defect,
    DefectComment,
    DefectHistory,
)

logger = logging.getLogger(__name__)


def _extract_query_terms(query: str) -> list[str]:
    raw = str(query or "").strip()
    parts = [p.strip() for p in re.split(r"[\s,，。；;:/\\|]+", raw) if len(p.strip()) >= 2]
    if not parts and raw:
        parts = [raw]
    return parts[:6]


def _score_text_fields(terms: list[str], *, title: str = "", code: str = "", body: str = "") -> float:
    low_title = (title or "").lower()
    low_code = (code or "").lower()
    low_body = (body or "").lower()
    score = 0.0
    for t in terms:
        tl = t.lower()
        if tl in low_title:
            score += 4.0
        if tl in low_code:
            score += 3.0
        cnt = low_body.count(tl)
        if cnt:
            score += min(cnt, 5) * 1.0
    return score


async def _get_defect_snapshot(db: AsyncSession, user: User, entity_id: str) -> Any:
    from app.modules.ai_platform.adapters.registry import EntityContextSnapshot

    did = uuid.UUID(str(entity_id))
    defect = (
        await db.execute(
            select(Defect)
            .where(Defect.id == did, Defect.tenant_id == user.tenant_id)
            .options(
                selectinload(Defect.module),
                selectinload(Defect.assignees),
                selectinload(Defect.comments),
                selectinload(Defect.histories),
            )
        )
    ).scalars().first()
    if defect is None:
        raise ValueError(f"缺陷不存在: {entity_id}")

    await assert_project_access(db, user, defect.project_id, module="work_items", action="read")

    proj_map = await get_projects_map(db, user.tenant_id, [defect.project_id])
    ver_map = (
        await get_versions_map(db, user.tenant_id, [defect.affected_version_id])
        if defect.affected_version_id
        else {}
    )
    proj_brief = proj_map.get(defect.project_id)
    ver_brief = ver_map.get(defect.affected_version_id) if defect.affected_version_id else None

    num = defect.defect_num or str(defect.id)[:8]
    proj_name = proj_brief.name if proj_brief else ""
    mod_name = defect.module.name if defect.module else ""
    ver_name = ver_brief.display_label if ver_brief else ""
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
    """Fail-Soft 联动：派发缺陷时若为新建/open 则流转为处理中并写 DefectHistory"""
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


async def _fetch_defect_docs(db: AsyncSession, tenant_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(Defect)
            .where(Defect.tenant_id == tenant_id)
            .order_by(desc(Defect.updated_at))
            .limit(200)
        )
    ).scalars().all()
    return [
        {
            "entity_id": str(d.id),
            "project_id": str(d.project_id),
            "title": f"[{d.defect_num or str(d.id)[:8]}] {d.title}",
            "body": "\n".join(filter(None, [d.description, d.root_cause, d.fix_suggestion])),
            "url_path": f"/defects/{d.id}",
        }
        for d in rows
    ]


async def _filter_visible_defects(db: AsyncSession, user: User, ids: list[str]) -> set[str]:
    uuids = []
    for raw in ids:
        try:
            uuids.append(uuid.UUID(raw))
        except ValueError:
            continue
    if not uuids:
        return set()
    rows = (
        await db.execute(
            select(Defect.id, Defect.project_id).where(
                Defect.tenant_id == user.tenant_id,
                Defect.id.in_(uuids),
            )
        )
    ).all()
    visible_pids = await get_visible_project_ids(db, user, module="work_items", action="read")
    if visible_pids is None:
        return {str(r[0]) for r in rows}
    return {str(r[0]) for r in rows if r[1] is None or r[1] in visible_pids}


async def _search_defects(
    db: AsyncSession,
    user: User,
    query: str,
    project_id: uuid.UUID | None,
    limit: int,
) -> list[dict[str, Any]]:
    terms = _extract_query_terms(query)
    if not terms:
        return []
    conds = []
    for t in terms:
        like = f"%{t}%"
        conds.extend(
            [
                Defect.title.ilike(like),
                Defect.defect_num.ilike(like),
                Defect.description.ilike(like),
                Defect.root_cause.ilike(like),
                Defect.fix_suggestion.ilike(like),
            ]
        )
    stmt = select(Defect).where(Defect.tenant_id == user.tenant_id, or_(*conds))
    visible_pids = await get_visible_project_ids(db, user, module="work_items", action="read")
    stmt = apply_project_scope_filter(stmt, Defect.project_id, visible_pids)
    if project_id is not None:
        stmt = stmt.where(Defect.project_id == project_id)
    rows = (await db.execute(stmt.order_by(desc(Defect.updated_at)).limit(limit * 3))).scalars().all()
    out: list[dict[str, Any]] = []
    for d in rows:
        body = " ".join(filter(None, [d.root_cause, d.fix_suggestion, d.description]))
        sc = _score_text_fields(terms, title=d.title or "", code=d.defect_num or "", body=body)
        if d.root_cause:
            sc += 0.8
        if sc <= 0:
            continue
        snippet_parts = [f"状态：{d.status} | 严重度：{d.severity}"]
        if d.root_cause:
            snippet_parts.append(f"根因：{d.root_cause[:140]}")
        elif d.description:
            snippet_parts.append(d.description[:140])
        if d.fix_suggestion:
            snippet_parts.append(f"修复建议：{d.fix_suggestion[:120]}")
        out.append(
            {
                "entity_id": str(d.id),
                "project_id": d.project_id,
                "title": f"[{d.defect_num or str(d.id)[:8]}] {d.title}",
                "snippet": " | ".join(snippet_parts),
                "url_path": f"/defects/{d.id}",
                "score": sc,
                "updated_at": d.updated_at.isoformat() if d.updated_at else None,
            }
        )
    out.sort(key=lambda x: x["score"], reverse=True)
    return out[:limit]


def _build_providers() -> tuple[Any, Any]:
    from app.modules.ai_platform.adapters.registry import EntityContextProvider, KnowledgeSourceProvider

    defect_provider = EntityContextProvider(
        entity_type="defect",
        display_label="缺陷",
        get_snapshot=_get_defect_snapshot,
        render_dispatch_prompt=_render_defect_dispatch,
        url_path=lambda eid: f"/defects/{eid}",
        on_dispatch_started=_on_defect_dispatch_started,
        on_dispatch_finished=_on_defect_dispatch_finished,
    )
    defect_kb_provider = KnowledgeSourceProvider(
        source_type="defect",
        display_label="缺陷经验库",
        description="历史缺陷单、根因分析与修复建议沉淀",
        fetch_documents=_fetch_defect_docs,
        filter_visible_ids=_filter_visible_defects,
        search_documents=_search_defects,
    )
    return defect_provider, defect_kb_provider


DEFECT_PROVIDER, DEFECT_KB_PROVIDER = _build_providers()


def register_work_items_ai_adapters() -> None:
    """仅当 ai_platform 模块启用时向 domain_registry 注册缺陷实体与知识源"""
    from app.core.module_registry import module_registry

    if not module_registry.is_enabled("ai_platform"):
        return
    try:
        from app.modules.ai_platform.adapters.registry import DraftResourceHandler, domain_registry
        from app.modules.ai_platform.adapters.testops_tools import execute_confirmed_intent, update_pending_intent
    except Exception as exc:
        logger.debug("AI platform unavailable while registering work_items adapters: %s", exc)
        return

    domain_registry.register_entity_provider(DEFECT_PROVIDER)
    domain_registry.register_kb_provider(DEFECT_KB_PROVIDER)
    for intent_type, label in (
        ("create_defect", "新建缺陷"),
        ("transition_defect", "缺陷状态流转"),
    ):
        domain_registry.register_draft_handler(
            DraftResourceHandler(
                intent_type=intent_type,
                display_label=label,
                validate_and_merge=update_pending_intent,
                execute_confirm=execute_confirmed_intent,
            )
        )


__all__ = ["DEFECT_PROVIDER", "DEFECT_KB_PROVIDER", "register_work_items_ai_adapters"]
