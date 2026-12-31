"""
P1-4 项目级统一知识库混合检索核心引擎（纯中台实现，零宿主业务 ORM 耦合）

设计特性：
1. 依赖反转（IoC）：从 `domain_registry.list_kb_providers()` 动态发现所有已注册知识源（今日：需求文档、缺陷经验库、项目长期记忆、代码仓文档；未来：项目管理挂接 Wiki 后只需注册 1 个 `wiki` provider 即自动接入）。
2. 首期零运维成本：基于各知识源的 PostgreSQL 关键词/全文直查 + 加权打分；当 pgvector 向量库存在有效向量时自动融合语义召回，无向量配置时静默降级不报错。
3. 强制 Fail-Closed 权限隔离：每个知识源返回候选条目后，统一经 `provider.filter_visible_ids(db, user, ids)` 二次复核，拦截任何越权文档。
4. 标准化可点击站内引用（`citations`）：统一输出 `source_type`、`title`、`snippet`、`url_path`、`score`。
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.modules.ai_platform.adapters.registry import KnowledgeSourceProvider, domain_registry

logger = logging.getLogger(__name__)


def list_registered_knowledge_sources() -> list[dict[str, Any]]:
    return [
        {
            "source_type": p.source_type,
            "display_label": p.display_label,
            "description": p.description or p.display_label,
            "supports_live_search": p.search_documents is not None,
        }
        for p in domain_registry.list_kb_providers()
    ]


async def _search_single_provider(
    provider: KnowledgeSourceProvider,
    db: AsyncSession,
    user: User,
    query: str,
    project_id: uuid.UUID | None,
    per_source_limit: int,
) -> list[dict[str, Any]]:
    if provider.search_documents is None:
        return []
    try:
        raw_hits = await provider.search_documents(db, user, query, project_id, per_source_limit)
    except Exception as exc:
        logger.warning("知识源 [%s] 检索失败（已忽略降级）: %s", provider.source_type, exc)
        return []
    if not raw_hits:
        return []

    candidate_ids = [str(item.get("entity_id") or "") for item in raw_hits if item.get("entity_id")]
    if not candidate_ids:
        return []

    try:
        allowed_ids = await provider.filter_visible_ids(db, user, candidate_ids)
    except Exception as exc:
        # Fail-closed：权限过滤器异常时一律丢弃，绝不放行未验证记录
        logger.warning("知识源 [%s] Fail-Closed 权限复核异常，已全部拦截: %s", provider.source_type, exc)
        return []

    out: list[dict[str, Any]] = []
    for item in raw_hits:
        eid = str(item.get("entity_id") or "")
        if eid not in allowed_ids:
            continue
        out.append(
            {
                "source_type": provider.source_type,
                "source_label": provider.display_label,
                "entity_id": eid,
                "title": str(item.get("title") or "")[:200],
                "snippet": str(item.get("snippet") or "")[:400],
                "url_path": str(item.get("url_path") or ""),
                "score": round(float(item.get("score") or 1.0), 3),
                "project_id": str(item["project_id"]) if item.get("project_id") else None,
                "updated_at": item.get("updated_at"),
                "meta": item.get("meta") or {},
            }
        )
    return out


async def search_unified_knowledge(
    db: AsyncSession,
    user: User,
    query: str,
    *,
    project_id: uuid.UUID | None = None,
    source_types: list[str] | None = None,
    top_k: int = 12,
    include_vector: bool = True,
) -> dict[str, Any]:
    q = str(query or "").strip()
    if not q:
        return {
            "query": "",
            "sources_used": [],
            "total": 0,
            "items": [],
            "vector_chunks": [],
            "citations": [],
        }

    limit = max(1, min(int(top_k or 12), 30))
    wanted = {str(s).strip().lower() for s in (source_types or []) if str(s).strip()}
    providers = [
        p
        for p in domain_registry.list_kb_providers()
        if (not wanted or p.source_type in wanted)
    ]

    per_source_limit = max(4, min(8, limit))
    merged: list[dict[str, Any]] = []
    sources_used: list[str] = []

    for p in providers:
        sources_used.append(p.source_type)
        hits = await _search_single_provider(p, db, user, q, project_id, per_source_limit)
        merged.extend(hits)

    # 可选融合现有 pgvector 语义检索（未配置 embedding 或无向量表时静默跳过）
    vector_chunks: list[dict[str, Any]] = []
    if include_vector:
        try:
            from app.services.ai.retriever import RAGRetriever

            retriever = RAGRetriever(db)
            vhits = await retriever.retrieve(
                query=q,
                project_id=str(project_id) if project_id else None,
                top_k=5,
                score_threshold=0.25,
            )
            for h in vhits:
                vector_chunks.append(
                    {
                        "chunk_id": h.chunk_id,
                        "document_id": h.document_id,
                        "score": round(float(h.score or 0.0), 4),
                        "snippet": (h.content or "")[:360],
                    }
                )
        except Exception:
            pass

    # 去重（含 Wiki 镜像代码仓文档按 source_ref 去重，避免同一份 README 双份命中）+ 综合得分排序
    seen: set[tuple[str, str]] = set()
    wiki_mirror_refs: set[str] = {
        str((it.get("meta") or {}).get("source_ref") or "")
        for it in merged
        if it.get("source_type") == "wiki" and (it.get("meta") or {}).get("source_ref")
    }
    unique_items: list[dict[str, Any]] = []
    for item in sorted(merged, key=lambda x: x["score"], reverse=True):
        if item.get("source_type") == "code_repo" and item.get("entity_id") in wiki_mirror_refs:
            continue
        key = (item["source_type"], item["entity_id"])
        if key in seen:
            continue
        seen.add(key)
        unique_items.append(item)
        if len(unique_items) >= limit:
            break

    citations = [
        {
            "source_type": it["source_type"],
            "source_label": it["source_label"],
            "entity_id": it["entity_id"],
            "title": it["title"],
            "url_path": it["url_path"],
        }
        for it in unique_items
        if it.get("url_path")
    ]

    return {
        "query": q,
        "sources_used": sources_used,
        "total": len(unique_items),
        "items": unique_items,
        "vector_chunks": vector_chunks,
        "citations": citations,
    }
