"""知识库 → ai_platform 统一知识源接入（单一对外检索链路：WIKI_KB_PROVIDER）"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User

logger = logging.getLogger(__name__)


async def _search_wiki(db: AsyncSession, user: User, query: str, project_id: uuid.UUID | None, limit: int) -> list[dict[str, Any]]:
    from app.modules.knowledge.service import search_docs

    hits = await search_docs(db, user, query, project_id=project_id, limit=limit)
    return [
        {
            "entity_id": h["id"],
            "title": h["title"],
            "snippet": h["snippet"],
            "url_path": f"/knowledge/docs/{h['id']}",
            "score": float(h["score"]) / 100.0 + 0.5,
            "updated_at": h["updated_at"],
            "meta": {
                "space_id": h["space_id"],
                "space_name": h["space_name"],
                "source_ref": h.get("source_ref"),
            },
        }
        for h in hits
    ]


async def _filter_visible_wiki(db: AsyncSession, user: User, entity_ids: list[str]) -> set[str]:
    """Fail-Closed：复用五层权限统一过滤（空间 + 祖先私密子树 + 仅已发布）"""
    from app.modules.knowledge.models import KbDocument
    from app.modules.knowledge.permissions import filter_readable_doc_ids

    try:
        ids = [uuid.UUID(x) for x in entity_ids]
    except Exception:
        return set()
    published = {
        r.id
        for r in (
            await db.execute(
                select(KbDocument.id).where(
                    KbDocument.id.in_(ids),
                    KbDocument.tenant_id == user.tenant_id,
                    KbDocument.is_deleted.is_(False),
                    KbDocument.status == "published",
                )
            )
        ).all()
    }
    readable = await filter_readable_doc_ids(db, user, published)
    return {str(i) for i in readable}


async def _fetch_wiki_docs(db: AsyncSession, tenant_id: uuid.UUID) -> list[dict[str, Any]]:
    """供 ai_platform 统一向量化批量拉取已发布知识库文档（绝不返回未发布草稿）"""
    from sqlalchemy.orm import undefer
    from app.modules.knowledge.models import KbDocument, KbSpace

    rows = (
        await db.execute(
            select(KbDocument, KbSpace.project_id, KbSpace.name)
            .join(KbSpace, KbSpace.id == KbDocument.space_id)
            .where(
                KbDocument.tenant_id == tenant_id,
                KbDocument.is_deleted.is_(False),
                KbDocument.doc_type == "doc",
                KbDocument.status == "published",
                KbSpace.is_deleted.is_(False),
            )
            .options(undefer(KbDocument.content_md))
            .limit(500)
        )
    ).all()
    return [
        {
            "entity_id": str(doc.id),
            "title": doc.title,
            "content": doc.content_md or doc.summary or "",
            "project_id": str(proj_id) if proj_id else None,
            "url_path": f"/knowledge/docs/{doc.id}",
            "meta": {"space_id": str(doc.space_id), "space_name": sp_name, "source_ref": doc.source_ref},
        }
        for doc, proj_id, sp_name in rows
    ]


async def _get_doc_entity_snapshot(db: AsyncSession, user: User, entity_id: str):
    from app.modules.ai_platform.adapters.registry import EntityContextSnapshot
    from app.modules.knowledge import service as svc

    doc, sp, _role = await svc.get_doc(db, user, uuid.UUID(entity_id))
    return EntityContextSnapshot(
        entity_type="kb_doc",
        entity_id=str(doc.id),
        title=doc.title,
        project_id=str(sp.project_id) if sp.project_id else None,
        project_name=sp.name,
        url_path=f"/knowledge/docs/{doc.id}",
        summary_md=(doc.content_md or doc.summary or "")[:3500],
        meta={"space_id": str(sp.id), "version_no": doc.version_no, "source_type": doc.source_type},
    )


async def _render_doc_dispatch_prompt(db: AsyncSession, tenant_id: uuid.UUID, entity_id: str) -> tuple[str, str]:
    from sqlalchemy.orm import undefer
    from app.modules.knowledge.models import KbDocument

    doc = (
        await db.execute(
            select(KbDocument)
            .where(KbDocument.id == uuid.UUID(entity_id), KbDocument.tenant_id == tenant_id)
            .options(undefer(KbDocument.content_md))
        )
    ).scalars().first()
    if not doc:
        return "知识文档", ""
    return f"知识文档：{doc.title}", f"# {doc.title}\n\n{(doc.content_md or '')[:6000]}"


def register_knowledge_ai_adapters() -> None:
    from app.core.module_registry import module_registry

    if not module_registry.is_enabled("ai_platform"):
        return
    try:
        from app.modules.ai_platform.adapters.registry import (
            EntityContextProvider,
            KnowledgeSourceProvider,
            domain_registry,
        )
    except Exception as exc:  # pragma: no cover
        logger.debug("AI platform unavailable while registering knowledge adapters: %s", exc)
        return
    domain_registry.register_kb_provider(
        KnowledgeSourceProvider(
            source_type="wiki",
            display_label="知识库文档",
            description="系统知识库（Wiki）中已发布且当前用户有权阅读的文档",
            fetch_documents=_fetch_wiki_docs,
            filter_visible_ids=_filter_visible_wiki,
            search_documents=_search_wiki,
        )
    )
    domain_registry.register_entity_provider(
        EntityContextProvider(
            entity_type="kb_doc",
            display_label="知识库文档",
            aliases=("wiki", "knowledge_doc", "kb"),
            get_snapshot=_get_doc_entity_snapshot,
            render_dispatch_prompt=_render_doc_dispatch_prompt,
            url_path=lambda eid: f"/knowledge/docs/{eid}",
        )
    )
