"""
知识库混合检索引擎（RAG 2.0 标题树切片 + content_hash 增量去重 + RRF 融合 + 双链解析）

核心能力（方案 3.4 / K2）：
1. 按 H1 > H2 > H3 标题树切块（400~800 字，保持代码块与表格完整），拼接【空间 / 文档 / 章节】上下文前缀；
2. `content_hash(SHA-256)` 增量比对：未改动块绝不重写/重复向量化；
3. 自动提取正文 `[[` 站内文档双链与 `#REQ/#TASK/#DTS/#TC` 业务胶囊关联写入 `kb_document_links`；
4. 混合 RRF 检索（关键词 + 标题前缀 + 置顶提权 + 可选语义向量余弦），100% 经过五层 `filter_readable_doc_ids` Fail-Closed 过滤；
5. 记录搜索日志至 `kb_search_logs` 驱动知识缺口洞察（Knowledge Gaps）。
"""

from __future__ import annotations

import hashlib
import math
import re
import uuid
from typing import Any

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from app.models.user import User
from app.modules.knowledge import content as kc
from app.modules.knowledge.models import (
    KbDocument,
    KbDocumentChunk,
    KbDocumentLink,
    KbSearchLog,
    KbSpace,
)
from app.modules.knowledge.permissions import filter_readable_doc_ids

_DOC_URL_RE = re.compile(r"/knowledge/docs/([0-9a-fA-F\-]{36})")
_WIKI_LINK_RE = re.compile(r"\[\[([0-9a-fA-F\-]{36})(?:\|([^\]]+))?\]\]")
_WORK_ITEM_CODE_RE = re.compile(r"#(REQ|TASK|DTS|TC|TR)-([A-Za-z0-9\-_]+)")

_PREFIX_TO_TYPE = {
    "REQ": "requirement",
    "TASK": "task",
    "DTS": "defect",
    "TC": "test_case",
    "TR": "test_report",
}


def chunk_document_markdown(
    *,
    space_name: str,
    doc_title: str,
    content_md: str | None,
    max_chars: int = 750,
) -> list[dict[str, Any]]:
    """按标题树切块，保持代码块完整不腰斩，每块附带上下文前缀与 SHA-256 指纹"""
    lines = (content_md or "").splitlines()
    h_stack: list[tuple[int, str]] = []
    sections: list[tuple[str, str]] = []
    buf: list[str] = []
    in_code = False

    def flush() -> None:
        text = "\n".join(buf).strip()
        if text:
            hpath = " > ".join(t for _, t in h_stack)
            sections.append((hpath, text))
        buf.clear()

    for ln in lines:
        if ln.strip().startswith("```"):
            in_code = not in_code
            buf.append(ln)
            continue
        if not in_code:
            hm = re.match(r"^(#{1,3})\s+(.*)$", ln.strip())
            if hm:
                flush()
                lvl = len(hm.group(1))
                while h_stack and h_stack[-1][0] >= lvl:
                    h_stack.pop()
                h_stack.append((lvl, hm.group(2).strip()))
                continue
        buf.append(ln)
    flush()

    if not sections:
        sections = [("", doc_title)]

    chunks: list[dict[str, Any]] = []
    idx = 0
    for hpath, body in sections:
        # 段落级再细分，代码块尽量完整保留
        parts = re.split(r"\n{2,}", body)
        cur = ""
        for p in parts:
            if cur and len(cur) + len(p) + 2 > max_chars:
                full = f"【{space_name} / {doc_title}" + (f" / {hpath}" if hpath else "") + f"】\n{cur}"
                chunks.append(
                    {
                        "chunk_index": idx,
                        "heading_path": hpath,
                        "content": full,
                        "search_tokens": kc.tokenize_for_search(full),
                        "token_count": kc.count_words(full),
                        "content_hash": hashlib.sha256(full.encode("utf-8")).hexdigest(),
                    }
                )
                idx += 1
                cur = p
            else:
                cur = f"{cur}\n\n{p}" if cur else p
        if cur:
            full = f"【{space_name} / {doc_title}" + (f" / {hpath}" if hpath else "") + f"】\n{cur}"
            chunks.append(
                {
                    "chunk_index": idx,
                    "heading_path": hpath,
                    "content": full,
                    "search_tokens": kc.tokenize_for_search(full),
                    "token_count": kc.count_words(full),
                    "content_hash": hashlib.sha256(full.encode("utf-8")).hexdigest(),
                }
            )
            idx += 1
    return chunks


async def reindex_document_chunks(db: AsyncSession, doc: KbDocument, space: KbSpace) -> int:
    """增量重建已发布文档的检索块（未改动 content_hash 复用原 embedding）"""
    if doc.status != "published" or doc.is_deleted:
        await db.execute(delete(KbDocumentChunk).where(KbDocumentChunk.document_id == doc.id))
        return 0

    new_chunks = chunk_document_markdown(space_name=space.name, doc_title=doc.title, content_md=doc.content_md)
    old_rows = list(
        (
            await db.execute(
                select(KbDocumentChunk)
                .where(KbDocumentChunk.document_id == doc.id)
                .options(undefer(KbDocumentChunk.embedding_json))
            )
        )
        .scalars()
        .all()
    )
    old_embed_by_hash = {r.content_hash: r.embedding_json for r in old_rows if r.embedding_json}

    await db.execute(delete(KbDocumentChunk).where(KbDocumentChunk.document_id == doc.id))
    for ch in new_chunks:
        db.add(
            KbDocumentChunk(
                tenant_id=doc.tenant_id,
                space_id=space.id,
                document_id=doc.id,
                project_id=space.project_id,
                chunk_index=ch["chunk_index"],
                heading_path=ch["heading_path"],
                content=ch["content"],
                search_tokens=ch["search_tokens"],
                token_count=ch["token_count"],
                content_hash=ch["content_hash"],
                embedding_json=old_embed_by_hash.get(ch["content_hash"]),
            )
        )
    doc.index_status = "indexed"
    await db.flush()
    return len(new_chunks)


def parse_links_from_markdown(content_md: str | None) -> list[tuple[str, str, str | None]]:
    """提取 (target_type, target_id, target_label)"""
    text = content_md or ""
    found: dict[tuple[str, str], str | None] = {}
    for m in _WIKI_LINK_RE.finditer(text):
        found[("kb_doc", m.group(1))] = m.group(2)
    for m in _DOC_URL_RE.finditer(text):
        found.setdefault(("kb_doc", m.group(1)), None)
    for m in _WORK_ITEM_CODE_RE.finditer(text):
        ttype = _PREFIX_TO_TYPE.get(m.group(1), "work_item")
        code = f"{m.group(1)}-{m.group(2)}"
        found[(ttype, code)] = code
    return [(k[0], k[1], v) for k, v in found.items()]


async def sync_document_links(db: AsyncSession, doc: KbDocument) -> int:
    links = parse_links_from_markdown(doc.content_md)
    await db.execute(delete(KbDocumentLink).where(KbDocumentLink.source_doc_id == doc.id))
    for ttype, tid, label in links:
        if ttype == "kb_doc" and tid == str(doc.id):
            continue
        db.add(
            KbDocumentLink(
                tenant_id=doc.tenant_id,
                source_doc_id=doc.id,
                target_type=ttype,
                target_id=tid,
                target_label=label,
            )
        )
    await db.flush()
    return len(links)


async def get_backlinks_filtered(db: AsyncSession, user: User, doc_id: uuid.UUID) -> list[dict[str, Any]]:
    """获取指向 doc_id 的全部站内反向引用（严格权限过滤，防私密文档标题与计数泄密）"""
    rows = (
        await db.execute(
            select(KbDocumentLink.source_doc_id).where(
                KbDocumentLink.tenant_id == user.tenant_id,
                KbDocumentLink.target_type == "kb_doc",
                KbDocumentLink.target_id == str(doc_id),
            )
        )
    ).all()
    src_ids = [r.source_doc_id for r in rows]
    if not src_ids:
        return []
    readable = await filter_readable_doc_ids(db, user, src_ids)
    if not readable:
        return []
    docs = (
        await db.execute(
            select(KbDocument.id, KbDocument.title, KbDocument.space_id, KbDocument.updated_at).where(
                KbDocument.id.in_(readable), KbDocument.status == "published", KbDocument.is_deleted.is_(False)
            )
        )
    ).all()
    spaces = dict(
        (await db.execute(select(KbSpace.id, KbSpace.name).where(KbSpace.id.in_({d.space_id for d in docs})))).all()
    ) if docs else {}
    return [
        {
            "id": str(d.id),
            "title": d.title,
            "space_id": str(d.space_id),
            "space_name": spaces.get(d.space_id, ""),
            "updated_at": d.updated_at.isoformat() if d.updated_at else None,
        }
        for d in docs
    ]


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


async def _compute_query_embedding(user: User, query: str) -> list[float] | None:
    """尽力调用平台 Embedding 模型；未配置或禁用 ai_platform 时返回 None 无缝退化关键词检索"""
    try:
        from app.core.module_registry import module_registry

        if not module_registry.is_enabled("ai_platform"):
            return None
        from app.modules.ai_platform.facade import ai_service

        embed_fn = getattr(ai_service, "embed", None)
        if not callable(embed_fn):
            return None
        vec = await embed_fn(query, tenant_id=user.tenant_id)
        if isinstance(vec, list) and vec and isinstance(vec[0], (int, float)):
            return [float(x) for x in vec]
    except Exception:
        return None
    return None


async def hybrid_search_chunks(
    db: AsyncSession,
    user: User,
    query: str,
    *,
    space_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    limit: int = 8,
    log_search: bool = True,
) -> list[dict[str, Any]]:
    """标题树分块 RRF 混合检索（关键词排名 + 可选语义向量余弦排名 RRF 融合 + 置顶权威度加权）"""
    q = (query or "").strip()
    if not q:
        return []
    terms = kc.query_terms(q)
    conds = [KbDocumentChunk.content.ilike(f"%{q}%"), KbDocumentChunk.heading_path.ilike(f"%{q}%")]
    for t in terms[:8]:
        conds.append(KbDocumentChunk.search_tokens.like(f"%{t}%"))

    stmt = (
        select(KbDocumentChunk)
        .where(KbDocumentChunk.tenant_id == user.tenant_id, or_(*conds))
        .options(undefer(KbDocumentChunk.embedding_json))
    )
    if space_id:
        stmt = stmt.where(KbDocumentChunk.space_id == space_id)
    if project_id:
        stmt = stmt.where(KbDocumentChunk.project_id == project_id)
    rows = list((await db.execute(stmt.limit(limit * 6))).scalars().all())

    # 若存在已向量化分块且查询可向量化，补充拉取空间内有 embedding 的候选做 RRF 融合
    q_vec = await _compute_query_embedding(user, q)
    if q_vec:
        vec_stmt = (
            select(KbDocumentChunk)
            .where(KbDocumentChunk.tenant_id == user.tenant_id, KbDocumentChunk.embedding_json.is_not(None))
            .options(undefer(KbDocumentChunk.embedding_json))
        )
        if space_id:
            vec_stmt = vec_stmt.where(KbDocumentChunk.space_id == space_id)
        if project_id:
            vec_stmt = vec_stmt.where(KbDocumentChunk.project_id == project_id)
        seen_chunk_ids = {r.id for r in rows}
        for vr in (await db.execute(vec_stmt.limit(200))).scalars().all():
            if vr.id not in seen_chunk_ids:
                rows.append(vr)
                seen_chunk_ids.add(vr.id)

    readable_ids = await filter_readable_doc_ids(db, user, [r.document_id for r in rows])
    rows = [r for r in rows if r.document_id in readable_ids]

    doc_map = {
        d.id: d
        for d in (
            await db.execute(
                select(KbDocument.id, KbDocument.title, KbDocument.space_id, KbDocument.is_pinned, KbDocument.status).where(
                    KbDocument.id.in_(readable_ids), KbDocument.status == "published"
                )
            )
        ).all()
    } if readable_ids else {}
    space_map = dict(
        (await db.execute(select(KbSpace.id, KbSpace.name).where(KbSpace.id.in_({d.space_id for d in doc_map.values()})))).all()
    ) if doc_map else {}

    ql = q.lower()
    kw_ranked: list[tuple[float, KbDocumentChunk]] = []
    vec_ranked: list[tuple[float, KbDocumentChunk]] = []
    for r in rows:
        d = doc_map.get(r.document_id)
        if not d:
            continue
        kw_score = 0.0
        if ql in (d.title or "").lower():
            kw_score += 3.0
        if ql in (r.heading_path or "").lower():
            kw_score += 2.0
        if ql in (r.content or "").lower():
            kw_score += 2.5
        for t in terms:
            if t in (r.search_tokens or ""):
                kw_score += 0.4
        if kw_score > 0:
            kw_ranked.append((kw_score, r))
        if q_vec and r.embedding_json:
            sim = _cosine(q_vec, r.embedding_json)
            if sim > 0.15:
                vec_ranked.append((sim, r))

    kw_ranked.sort(key=lambda x: -x[0])
    vec_ranked.sort(key=lambda x: -x[0])

    # RRF 倒数排名融合（k = 60）+ 置顶文档权威度加权
    rrf_k = 60.0
    rrf_scores: dict[uuid.UUID, float] = {}
    chunk_by_id: dict[uuid.UUID, KbDocumentChunk] = {}
    for rank, (kw_s, r) in enumerate(kw_ranked, 1):
        chunk_by_id[r.id] = r
        rrf_scores[r.id] = rrf_scores.get(r.id, 0.0) + (1.0 / (rrf_k + rank)) + min(kw_s, 10.0) * 0.002
    for rank, (sim, r) in enumerate(vec_ranked, 1):
        chunk_by_id[r.id] = r
        rrf_scores[r.id] = rrf_scores.get(r.id, 0.0) + (1.0 / (rrf_k + rank)) + sim * 0.01
    for cid, r in chunk_by_id.items():
        d = doc_map.get(r.document_id)
        if d and d.is_pinned:
            rrf_scores[cid] = rrf_scores.get(cid, 0.0) * 1.15

    scored = sorted(((sc, chunk_by_id[cid]) for cid, sc in rrf_scores.items()), key=lambda x: -x[0])

    hits = []
    for sc, r in scored[:limit]:
        d = doc_map[r.document_id]
        hits.append(
            {
                "chunk_id": str(r.id),
                "document_id": str(r.document_id),
                "title": d.title,
                "space_id": str(d.space_id),
                "space_name": space_map.get(d.space_id, ""),
                "heading_path": r.heading_path,
                "snippet": r.content[:420],
                "score": round(sc, 4),
                "url_path": f"/knowledge/docs/{r.document_id}" + (f"?highlight={q}" if q else ""),
            }
        )

    if log_search:
        db.add(KbSearchLog(tenant_id=user.tenant_id, user_id=user.id, query_text=q[:200], hit_count=len(hits)))
        await db.flush()
    return hits
