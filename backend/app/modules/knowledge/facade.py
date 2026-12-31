"""知识库对外唯一公开口（供 projects / work_items / test_management 等模块调用，禁止跨模块直接导入 models/service）"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User


async def get_project_space(db: AsyncSession, user: User, project_id: uuid.UUID) -> dict[str, Any]:
    from app.modules.knowledge import service as svc

    sp = await svc.ensure_project_space(db, user, project_id)
    sp2, role = await svc.get_space(db, user, sp.id)
    return svc.space_dict(sp2, role)


async def create_doc_draft(
    db: AsyncSession,
    user: User,
    space_id: uuid.UUID,
    title: str,
    content_json: dict[str, Any] | None = None,
    parent_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """在指定空间新建一篇草稿文档（缺陷沉淀 / 质量报告归档 / AI 结论入库复用）"""
    from app.modules.knowledge import service as svc

    sp, role = await svc.get_space(db, user, space_id)
    doc = await svc.create_doc(db, user, sp, parent_id, title, "doc", role=role, template_json=content_json)
    return doc.id


async def search_docs(db: AsyncSession, user: User, query: str, *, project_id: uuid.UUID | None = None, limit: int = 10) -> list[dict[str, Any]]:
    from app.modules.knowledge import service as svc

    return await svc.search_docs(db, user, query, project_id=project_id, limit=limit)


__all__ = ["get_project_space", "create_doc_draft", "search_docs"]
