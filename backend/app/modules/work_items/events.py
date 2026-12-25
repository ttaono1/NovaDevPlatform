"""
工作项域纯快照领域事件定义与订阅装配（严禁携带活 SQLAlchemy ORM 对象）
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

from app.core.database import async_session_factory
from app.core.event_bus import DomainEventBus

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DefectCreatedEvent:
    tenant_id: uuid.UUID
    defect_id: uuid.UUID
    defect_num: str
    title: str
    severity: str
    status: str
    project_id: uuid.UUID
    actor_id: uuid.UUID
    actor_name: str
    assignee_ids: tuple[uuid.UUID, ...] = ()


@dataclass(frozen=True)
class DefectUpdatedEvent:
    tenant_id: uuid.UUID
    defect_id: uuid.UUID
    defect_num: str
    title: str
    severity: str
    status: str
    project_id: uuid.UUID
    actor_id: uuid.UUID
    actor_name: str
    assignee_changed: bool = False
    assignee_ids: tuple[uuid.UUID, ...] = ()


@dataclass(frozen=True)
class DefectStatusChangedEvent:
    tenant_id: uuid.UUID
    defect_id: uuid.UUID
    defect_num: str
    title: str
    severity: str
    old_status: str
    new_status: str
    project_id: uuid.UUID
    actor_id: uuid.UUID
    actor_name: str
    assignee_ids: tuple[uuid.UUID, ...] = ()
    assignee_changed: bool = False
    notify: bool = True


@dataclass(frozen=True)
class DefectBatchItemSnapshot:
    defect_id: uuid.UUID
    defect_num: str
    title: str
    severity: str
    old_status: str
    new_status: str
    project_id: uuid.UUID
    assignee_ids: tuple[uuid.UUID, ...] = ()
    status_changed: bool = False
    assignee_changed: bool = False


@dataclass(frozen=True)
class DefectBatchAssignedEvent:
    tenant_id: uuid.UUID
    actor_id: uuid.UUID
    actor_name: str
    action_label: str
    items: tuple[DefectBatchItemSnapshot, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class DefectCommentCreatedEvent:
    tenant_id: uuid.UUID
    defect_id: uuid.UUID
    defect_num: str
    defect_title: str
    actor_id: uuid.UUID
    actor_name: str
    replied_user_id: uuid.UUID | None = None
    mentioned_user_ids: tuple[uuid.UUID, ...] = ()
    comment_snippet: str = ""
    is_edit: bool = False


@dataclass(frozen=True)
class DefectDeletedEvent:
    tenant_id: uuid.UUID
    defect_id: uuid.UUID
    defect_num: str | None = None
    actor_id: uuid.UUID | None = None


async def _on_defect_deleted_cleanup_links(event: DefectDeletedEvent) -> None:
    """订阅缺陷删除事件：独立短事务自动清理 work_item_links 悬空关联"""
    from app.modules.work_items.shared.link_service import cleanup_links_for_entity

    async with async_session_factory() as db:
        removed = await cleanup_links_for_entity(
            db,
            tenant_id=event.tenant_id,
            entity_type="defect",
            entity_id=event.defect_id,
            auto_commit=True,
        )
        if removed:
            logger.info("Cleaned up %d dangling work_item_links for deleted defect %s", removed, event.defect_id)


def register_work_item_events(bus: DomainEventBus) -> None:
    """将工作项域的全部事件订阅者注册至全局 EventBus（轻量同步 + 外部 HTTP 后台托管）"""
    from app.modules.work_items.defects.notifications import (
        handle_defect_batch_external,
        handle_defect_batch_in_app,
        handle_defect_comment_in_app,
        handle_defect_created_external,
        handle_defect_created_in_app,
        handle_defect_status_changed_external,
        handle_defect_status_changed_in_app,
        handle_defect_updated_external,
        handle_defect_updated_in_app,
    )

    # 轻量站内信与悬空关联清理：同步执行（独立短事务，快且稳）
    bus.subscribe(DefectCreatedEvent, handle_defect_created_in_app, background=False, module_code="work_items")
    bus.subscribe(DefectUpdatedEvent, handle_defect_updated_in_app, background=False, module_code="work_items")
    bus.subscribe(DefectStatusChangedEvent, handle_defect_status_changed_in_app, background=False, module_code="work_items")
    bus.subscribe(DefectBatchAssignedEvent, handle_defect_batch_in_app, background=False, module_code="work_items")
    bus.subscribe(DefectCommentCreatedEvent, handle_defect_comment_in_app, background=False, module_code="work_items")
    bus.subscribe(DefectDeletedEvent, _on_defect_deleted_cleanup_links, background=False, module_code="work_items")

    # 外部 HTTP 投递（飞书群 Webhook / 飞书 1v1 私聊）：托管后台异步执行，不阻塞保存响应
    bus.subscribe(DefectCreatedEvent, handle_defect_created_external, background=True, module_code="work_items")
    bus.subscribe(DefectUpdatedEvent, handle_defect_updated_external, background=True, module_code="work_items")
    bus.subscribe(DefectStatusChangedEvent, handle_defect_status_changed_external, background=True, module_code="work_items")
    bus.subscribe(DefectBatchAssignedEvent, handle_defect_batch_external, background=True, module_code="work_items")


__all__ = [
    "DefectCreatedEvent",
    "DefectUpdatedEvent",
    "DefectStatusChangedEvent",
    "DefectBatchItemSnapshot",
    "DefectBatchAssignedEvent",
    "DefectCommentCreatedEvent",
    "DefectDeletedEvent",
    "register_work_item_events",
]
