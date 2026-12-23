"""
NovaDev 宿主业务域默认知识源提供器（IoC 注册至 DomainRegistry）

当前注册 4 类零成本 PG/本地只读知识源：
1. `requirement`（需求文档）
2. `defect`（缺陷经验库：标题/描述/根因分析/修复建议）
3. `scope_memory`（项目长期记忆：团队约定、环境规则、复盘结论）
4. `code_repo`（项目绑定代码仓的 README 与 docs/*.md）

未来在「项目管理」下新增 Wiki 知识库模块时：
只需在此新增一个 `WIKI_KB_PROVIDER = KnowledgeSourceProvider(source_type="wiki", ...)` 并在
`register_novadev_ai_domains()` 中注册，智能助手、缺陷详情 AI 面板与 Claude MCP 即刻自动支持检索 Wiki，
无需修改 `ai_platform` 中台任何代码。
"""

from __future__ import annotations

import asyncio
import re
import uuid
from typing import Any

from sqlalchemy import desc, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.defect import Defect
from app.models.requirement_document import RequirementDocument
from app.models.user import User
from app.modules.ai_platform.adapters.registry import KnowledgeSourceProvider
from app.modules.ai_platform.adapters.testops_tools import get_visible_projects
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


async def _visible_project_id_set(db: AsyncSession, user: User) -> set[uuid.UUID]:
    projs = await get_visible_projects(db, user)
    return {p.id for p in projs}


# --------------------- 1. 需求文档知识源 ---------------------


async def _fetch_requirement_docs(db: AsyncSession, tenant_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(RequirementDocument)
            .where(RequirementDocument.tenant_id == tenant_id, RequirementDocument.is_deleted == False)
            .order_by(desc(RequirementDocument.updated_at))
            .limit(200)
        )
    ).scalars().all()
    return [
        {
            "entity_id": str(r.id),
            "project_id": str(r.project_id) if r.project_id else None,
            "title": r.name or r.filename or str(r.id)[:8],
            "body": f"{r.code or ''} {r.filename or ''} {r.link or ''}",
            "url_path": "/ai/documents",
        }
        for r in rows
    ]


async def _filter_visible_requirements(db: AsyncSession, user: User, ids: list[str]) -> set[str]:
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
            select(RequirementDocument.id, RequirementDocument.project_id).where(
                RequirementDocument.tenant_id == user.tenant_id,
                RequirementDocument.is_deleted == False,
                RequirementDocument.id.in_(uuids),
            )
        )
    ).all()
    if user.is_superuser:
        return {str(r[0]) for r in rows}
    vis_pids = await _visible_project_id_set(db, user)
    return {str(r[0]) for r in rows if r[1] is None or r[1] in vis_pids}


async def _search_requirements(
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
                RequirementDocument.name.ilike(like),
                RequirementDocument.code.ilike(like),
                RequirementDocument.filename.ilike(like),
            ]
        )
    stmt = select(RequirementDocument).where(
        RequirementDocument.tenant_id == user.tenant_id,
        RequirementDocument.is_deleted == False,
        RequirementDocument.is_folder == False,
        or_(*conds),
    )
    if project_id is not None:
        stmt = stmt.where(RequirementDocument.project_id == project_id)
    rows = (await db.execute(stmt.order_by(desc(RequirementDocument.updated_at)).limit(limit * 3))).scalars().all()
    out: list[dict[str, Any]] = []
    for r in rows:
        sc = _score_text_fields(terms, title=r.name or "", code=r.code or "", body=f"{r.filename or ''} {r.link or ''}")
        if sc <= 0:
            continue
        out.append(
            {
                "entity_id": str(r.id),
                "project_id": r.project_id,
                "title": f"[{r.code}] {r.name}" if r.code else (r.name or r.filename or str(r.id)[:8]),
                "snippet": f"文件：{r.filename or '-'} | 版本：v{r.version or 1} | 状态：{r.status}",
                "url_path": "/ai/documents",
                "score": sc,
                "updated_at": r.updated_at.isoformat() if r.updated_at else None,
            }
        )
    out.sort(key=lambda x: x["score"], reverse=True)
    return out[:limit]


REQUIREMENT_KB_PROVIDER = KnowledgeSourceProvider(
    source_type="requirement",
    display_label="需求文档",
    description="平台内上传与维护的需求文档及版本记录",
    fetch_documents=_fetch_requirement_docs,
    filter_visible_ids=_filter_visible_requirements,
    search_documents=_search_requirements,
)


# --------------------- 2. 缺陷经验库知识源 ---------------------


async def _fetch_defect_docs(db: AsyncSession, tenant_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(Defect)
            .where(Defect.tenant_id == tenant_id, Defect.is_deleted == False)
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
                Defect.is_deleted == False,
                Defect.id.in_(uuids),
            )
        )
    ).all()
    if user.is_superuser:
        return {str(r[0]) for r in rows}
    vis_pids = await _visible_project_id_set(db, user)
    return {str(r[0]) for r in rows if r[1] in vis_pids}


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
    stmt = select(Defect).where(
        Defect.tenant_id == user.tenant_id,
        Defect.is_deleted == False,
        or_(*conds),
    )
    if project_id is not None:
        stmt = stmt.where(Defect.project_id == project_id)
    rows = (await db.execute(stmt.order_by(desc(Defect.updated_at)).limit(limit * 3))).scalars().all()
    out: list[dict[str, Any]] = []
    for d in rows:
        body = " ".join(filter(None, [d.root_cause, d.fix_suggestion, d.description]))
        sc = _score_text_fields(terms, title=d.title or "", code=d.defect_num or "", body=body)
        if d.root_cause:
            sc += 0.8  # 有根因沉淀的缺陷经验权重更高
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


DEFECT_KB_PROVIDER = KnowledgeSourceProvider(
    source_type="defect",
    display_label="缺陷经验库",
    description="历史缺陷单、根因分析与修复建议沉淀",
    fetch_documents=_fetch_defect_docs,
    filter_visible_ids=_filter_visible_defects,
    search_documents=_search_defects,
)


# --------------------- 3. 项目长期记忆知识源 ---------------------


async def _fetch_memory_docs(db: AsyncSession, tenant_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(AIScopeMemory)
            .where(AIScopeMemory.tenant_id == tenant_id, AIScopeMemory.enabled == True)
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
                AIScopeMemory.enabled == True,
                AIScopeMemory.id.in_(uuids),
            )
        )
    ).all()
    if user.is_superuser:
        return {str(r[0]) for r in rows}
    vis_pids = await _visible_project_id_set(db, user)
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
        AIScopeMemory.enabled == True,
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


# --------------------- 4. 代码仓文档（README / docs/*.md）知识源 ---------------------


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


ALL_NOVADEV_KB_PROVIDERS = (
    REQUIREMENT_KB_PROVIDER,
    DEFECT_KB_PROVIDER,
    SCOPE_MEMORY_KB_PROVIDER,
    CODE_REPO_KB_PROVIDER,
)
