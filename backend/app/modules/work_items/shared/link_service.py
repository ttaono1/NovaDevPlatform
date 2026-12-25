"""
通用跨实体关联服务（link_service）

规范：
- UUID 字符串统一规范化为小写 36 位标准格式，Commit SHA/外部 ID 去除首尾空白；
- 支持正/反向双向查询（`OR(source=..., target=...)`）；
- 支持 `visible_project_ids` 项目权限过滤（防后期开启 `members_only` 时通过 `target_meta` 泄露无权项目标题）；
- 提供 `cleanup_links_for_entity` 供 `DefectDeletedEvent` 等删除事件清理悬空关联。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Iterable

from sqlalchemy import and_, delete, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.work_items.shared.link_models import WorkItemLink

VALID_RELATION_TYPES = {
    "found_in",
    "blocks",
    "relates_to",
    "generated_from",
    "fixes",
    "automated_by",
}


def normalize_entity_id(raw_id: str | uuid.UUID) -> str:
    """规范化实体标识：UUID 一律小写标准串，非 UUID（如 Commit SHA）去首尾空白"""
    if isinstance(raw_id, uuid.UUID):
        return str(raw_id).lower()
    text_id = str(raw_id or "").strip()
    if not text_id:
        raise ValueError("实体标识不能为空")
    try:
        return str(uuid.UUID(text_id)).lower()
    except ValueError:
        return text_id


@dataclass(frozen=True)
class LinkCreateSpec:
    target_type: str
    target_id: str | uuid.UUID
    relation_type: str = "relates_to"
    target_project_id: uuid.UUID | None = None
    target_meta: dict[str, Any] | None = None


async def create_link(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    source_type: str,
    source_id: str | uuid.UUID,
    target_type: str,
    target_id: str | uuid.UUID,
    relation_type: str = "relates_to",
    source_project_id: uuid.UUID | None = None,
    target_project_id: uuid.UUID | None = None,
    target_meta: dict[str, Any] | None = None,
    created_by_id: uuid.UUID | None = None,
    auto_commit: bool = True,
) -> WorkItemLink:
    src_type = source_type.strip().lower()
    tgt_type = target_type.strip().lower()
    rel = (relation_type or "relates_to").strip().lower()
    src_id = normalize_entity_id(source_id)
    tgt_id = normalize_entity_id(target_id)

    if src_type == tgt_type and src_id == tgt_id:
        raise ValueError("不能将实体关联到自身")

    existing_stmt = select(WorkItemLink).where(
        WorkItemLink.tenant_id == tenant_id,
        WorkItemLink.source_type == src_type,
        WorkItemLink.source_id == src_id,
        WorkItemLink.relation_type == rel,
        WorkItemLink.target_type == tgt_type,
        WorkItemLink.target_id == tgt_id,
    )
    existing = (await db.execute(existing_stmt)).scalars().first()
    if existing is not None:
        if target_meta:
            existing.target_meta = {**(existing.target_meta or {}), **target_meta}
        if target_project_id is not None and existing.target_project_id is None:
            existing.target_project_id = target_project_id
        if auto_commit:
            await db.commit()
            await db.refresh(existing)
        else:
            await db.flush()
        return existing

    link = WorkItemLink(
        tenant_id=tenant_id,
        source_type=src_type,
        source_id=src_id,
        source_project_id=source_project_id,
        relation_type=rel,
        target_type=tgt_type,
        target_id=tgt_id,
        target_project_id=target_project_id,
        target_meta=dict(target_meta or {}),
        created_by_id=created_by_id,
    )
    try:
        async with db.begin_nested():
            db.add(link)
            await db.flush()
    except IntegrityError:
        existing = (await db.execute(existing_stmt)).scalars().first()
        if existing is not None:
            return existing
        raise
    if auto_commit:
        await db.commit()
        await db.refresh(link)
    return link


async def create_links_batch(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    source_type: str,
    source_id: str | uuid.UUID,
    links: Iterable[LinkCreateSpec | dict[str, Any]],
    source_project_id: uuid.UUID | None = None,
    created_by_id: uuid.UUID | None = None,
    auto_commit: bool = False,
) -> list[WorkItemLink]:
    created: list[WorkItemLink] = []
    for raw in links:
        if isinstance(raw, LinkCreateSpec):
            spec = raw
        else:
            spec = LinkCreateSpec(
                target_type=str(raw["target_type"]),
                target_id=raw["target_id"],
                relation_type=str(raw.get("relation_type") or "relates_to"),
                target_project_id=raw.get("target_project_id"),
                target_meta=raw.get("target_meta"),
            )
        item = await create_link(
            db,
            tenant_id=tenant_id,
            source_type=source_type,
            source_id=source_id,
            target_type=spec.target_type,
            target_id=spec.target_id,
            relation_type=spec.relation_type,
            source_project_id=source_project_id,
            target_project_id=spec.target_project_id,
            target_meta=spec.target_meta,
            created_by_id=created_by_id,
            auto_commit=False,
        )
        created.append(item)
    if auto_commit:
        await db.commit()
    return created


async def list_links_for_entity(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    entity_type: str,
    entity_id: str | uuid.UUID,
    visible_project_ids: set[uuid.UUID] | None = None,
) -> list[WorkItemLink]:
    """双向查询某实体的全部关联记录，并在开启项目隔离时过滤无权项目快照"""
    etype = entity_type.strip().lower()
    eid = normalize_entity_id(entity_id)

    stmt = (
        select(WorkItemLink)
        .where(
            WorkItemLink.tenant_id == tenant_id,
            or_(
                and_(WorkItemLink.source_type == etype, WorkItemLink.source_id == eid),
                and_(WorkItemLink.target_type == etype, WorkItemLink.target_id == eid),
            ),
        )
        .order_by(WorkItemLink.created_at.desc())
    )
    rows = list((await db.execute(stmt)).scalars().all())
    if visible_project_ids is None:
        return rows

    filtered: list[WorkItemLink] = []
    for row in rows:
        is_outgoing = row.source_type == etype and row.source_id == eid
        other_project_id = row.target_project_id if is_outgoing else row.source_project_id
        if other_project_id is None or other_project_id in visible_project_ids:
            filtered.append(row)
    return filtered


async def delete_link(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    link_id: uuid.UUID,
    entity_type: str | None = None,
    entity_id: str | uuid.UUID | None = None,
    auto_commit: bool = True,
) -> bool:
    stmt = select(WorkItemLink).where(
        WorkItemLink.id == link_id,
        WorkItemLink.tenant_id == tenant_id,
    )
    if entity_type is not None and entity_id is not None:
        etype = entity_type.strip().lower()
        eid = normalize_entity_id(entity_id)
        stmt = stmt.where(
            or_(
                and_(WorkItemLink.source_type == etype, WorkItemLink.source_id == eid),
                and_(WorkItemLink.target_type == etype, WorkItemLink.target_id == eid),
            )
        )
    link = (await db.execute(stmt)).scalars().first()
    if link is None:
        return False
    await db.delete(link)
    if auto_commit:
        await db.commit()
    else:
        await db.flush()
    return True


async def cleanup_links_for_entity(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    entity_type: str,
    entity_id: str | uuid.UUID,
    auto_commit: bool = True,
) -> int:
    """实体删除后清理全部正向/反向悬空关联记录"""
    etype = entity_type.strip().lower()
    eid = normalize_entity_id(entity_id)
    stmt = delete(WorkItemLink).where(
        WorkItemLink.tenant_id == tenant_id,
        or_(
            and_(WorkItemLink.source_type == etype, WorkItemLink.source_id == eid),
            and_(WorkItemLink.target_type == etype, WorkItemLink.target_id == eid),
        ),
    )
    result = await db.execute(stmt)
    if auto_commit:
        await db.commit()
    else:
        await db.flush()
    return int(result.rowcount or 0)
