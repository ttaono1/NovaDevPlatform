"""AI 中台自有知识源与通用草稿处理器（项目长期记忆 + 代码仓文档 + 批量派发/记忆提炼草稿）"""

from __future__ import annotations

import asyncio
import re
import uuid
from typing import Any

from sqlalchemy import desc, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.modules.ai_platform.adapters.registry import (
    DraftResourceHandler,
    KnowledgeSourceProvider,
    domain_registry,
)
from app.modules.ai_platform.adapters.testops_tools import (
    execute_confirmed_intent,
    get_visible_projects,
    update_pending_intent,
)
from app.modules.ai_platform.code_repo.service import (
    get_code_repo_dir,
    get_visible_code_repos,
    search_repo_markdown_docs,
)
from app.modules.ai_platform.models.assistant import AIScopeMemory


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


async def _fetch_memory_docs(db: AsyncSession, tenant_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(AIScopeMemory)
            .where(AIScopeMemory.tenant_id == tenant_id, AIScopeMemory.enabled == True)  # noqa: E712
            .order_by(desc(AIScopeMemory.updated_at))
            .limit(200)
        )
    ).scalars().all()
    return [
        {
            "entity_id": str(m.id),
            "project_id": str(m.project_id),
            "title": m.title,
            "body": m.content,
            "url_path": "/ai/assistant",
        }
        for m in rows
    ]


async def _filter_visible_memories(db: AsyncSession, user: User, ids: list[str]) -> set[str]:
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
            select(AIScopeMemory.id, AIScopeMemory.project_id).where(
                AIScopeMemory.tenant_id == user.tenant_id,
                AIScopeMemory.enabled == True,  # noqa: E712
                AIScopeMemory.id.in_(uuids),
            )
        )
    ).all()
    if user.is_superuser:
        return {str(r[0]) for r in rows}
    vis_pids = {p.id for p in await get_visible_projects(db, user)}
    return {str(r[0]) for r in rows if r[1] in vis_pids}


async def _search_memories(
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
        conds.extend([AIScopeMemory.title.ilike(like), AIScopeMemory.content.ilike(like)])
    stmt = select(AIScopeMemory).where(
        AIScopeMemory.tenant_id == user.tenant_id,
        AIScopeMemory.enabled == True,  # noqa: E712
        or_(*conds),
    )
    if project_id is not None:
        stmt = stmt.where(AIScopeMemory.project_id == project_id)
    rows = (await db.execute(stmt.order_by(desc(AIScopeMemory.updated_at)).limit(limit * 2))).scalars().all()
    out: list[dict[str, Any]] = []
    for m in rows:
        sc = _score_text_fields(terms, title=m.title or "", code=m.category or "", body=m.content or "") + 1.0
        out.append(
            {
                "entity_id": str(m.id),
                "project_id": m.project_id,
                "title": f"[项目记忆/{m.category}] {m.title}",
                "snippet": (m.content or "")[:320],
                "url_path": "/ai/assistant",
                "score": sc,
                "updated_at": m.updated_at.isoformat() if m.updated_at else None,
            }
        )
    out.sort(key=lambda x: x["score"], reverse=True)
    return out[:limit]


SCOPE_MEMORY_KB_PROVIDER = KnowledgeSourceProvider(
    source_type="scope_memory",
    display_label="项目长期记忆",
    description="团队确认沉淀的测试环境约定、账号规则与架构决策",
    fetch_documents=_fetch_memory_docs,
    filter_visible_ids=_filter_visible_memories,
    search_documents=_search_memories,
)


async def _fetch_code_repo_docs(_db: AsyncSession, _tenant_id: uuid.UUID) -> list[dict[str, Any]]:
    return []


async def _filter_visible_code_repo_docs(db: AsyncSession, user: User, ids: list[str]) -> set[str]:
    repos = await get_visible_code_repos(db, user)
    vis_repo_ids = {str(r.id) for r in repos}
    allowed: set[str] = set()
    for raw in ids:
        repo_part = raw.split(":", 1)[0]
        if repo_part in vis_repo_ids:
            allowed.add(raw)
    return allowed


async def _search_code_repo_docs(
    db: AsyncSession,
    user: User,
    query: str,
    project_id: uuid.UUID | None,
    limit: int,
) -> list[dict[str, Any]]:
    repos = await get_visible_code_repos(db, user, project_id=project_id)
    out: list[dict[str, Any]] = []
    for repo in repos[:6]:
        rdir = get_code_repo_dir(repo.id)
        if not (rdir / ".git").is_dir():
            continue
        hits = await asyncio.to_thread(search_repo_markdown_docs, rdir, query, limit=3)
        for h in hits:
            out.append(
                {
                    "entity_id": f"{repo.id}:{h['rel_path']}",
                    "project_id": repo.project_id,
                    "title": f"[{repo.name}] {h['rel_path']}",
                    "snippet": h["snippet"],
                    "url_path": "/ai/assistant",
                    "score": float(h["score"]),
                    "updated_at": repo.last_synced_at.isoformat() if repo.last_synced_at else None,
                    "meta": {"repo_id": str(repo.id), "rel_path": h["rel_path"]},
                }
            )
    out.sort(key=lambda x: x["score"], reverse=True)
    return out[:limit]


CODE_REPO_KB_PROVIDER = KnowledgeSourceProvider(
    source_type="code_repo",
    display_label="代码仓文档",
    description="已同步项目代码仓库中的 README 与 docs/*.md 文档",
    fetch_documents=_fetch_code_repo_docs,
    filter_visible_ids=_filter_visible_code_repo_docs,
    search_documents=_search_code_repo_docs,
)


def register_ai_platform_builtin_providers() -> None:
    domain_registry.register_kb_provider(SCOPE_MEMORY_KB_PROVIDER)
    domain_registry.register_kb_provider(CODE_REPO_KB_PROVIDER)
    for intent_type, label in (
        ("dispatch_claude_batch", "派发 Claude 批量执行"),
        ("propose_scope_memory", "新增项目记忆"),
    ):
        domain_registry.register_draft_handler(
            DraftResourceHandler(
                intent_type=intent_type,
                display_label=label,
                validate_and_merge=update_pending_intent,
                execute_confirm=execute_confirmed_intent,
            )
        )


__all__ = [
    "SCOPE_MEMORY_KB_PROVIDER",
    "CODE_REPO_KB_PROVIDER",
    "register_ai_platform_builtin_providers",
]
