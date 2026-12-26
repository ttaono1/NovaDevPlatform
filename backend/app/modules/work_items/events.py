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
    is_resolved: bool = False
    is_closed: bool = False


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


async def _on_user_offboarded_handover_defects(event: Any) -> None:
    """
    订阅 IAM UserOffboardedEvent（独立短事务）：
    - 若指定了交接人：将离职用户名下所有未关闭缺陷自动转派给交接人、写入 DefectHistory，并经通知中心提醒交接人；
    - 若未指定交接人：记录未关闭缺陷数并通知操作管理员及时人工转派。
    """
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from app.models.user import User
    from app.modules.notification_center.facade import notification_center
    from app.modules.notification_center.types import NotificationMessage
    from app.modules.work_items.defects.models import Defect, DefectHistory, DefectState

    async with async_session_factory() as db:
        closed_states = set(
            (
                await db.execute(
                    select(DefectState.name).where(
                        DefectState.tenant_id == event.tenant_id,
                        DefectState.is_closed == True,  # noqa: E712
                    )
                )
            )
            .scalars()
            .all()
        ) or {"已关闭", "关闭", "已拒绝"}

        stmt = (
            select(Defect)
            .where(
                Defect.tenant_id == event.tenant_id,
                Defect.assignees.any(User.id == event.user_id),
            )
            .options(selectinload(Defect.assignees))
        )
        defects = [d for d in (await db.execute(stmt)).scalars().all() if d.status not in closed_states]
        if not defects:
            return

        offboarded_label = event.full_name or event.username
        if event.handover_to_user_id:
            handover_user = await db.get(User, event.handover_to_user_id)
            if handover_user is not None:
                for d in defects:
                    new_assignees = [u for u in (d.assignees or []) if u.id != event.user_id]
                    if all(u.id != handover_user.id for u in new_assignees):
                        new_assignees.append(handover_user)
                    d.assignees = new_assignees
                    db.add(
                        DefectHistory(
                            defect_id=d.id,
                            operator_id=event.actor_id,
                            from_status=d.status,
                            to_status=d.status,
                            comment=f"离职交接：原责任人 {offboarded_label} 已离职，自动转派给 {handover_user.full_name or handover_user.username}",
                        )
                    )
                await db.commit()
                await notification_center.send(
                    db,
                    NotificationMessage(
                        tenant_id=event.tenant_id,
                        source="defect",
                        event_type="offboard_handover",
                        title=f"离职工作交接：{len(defects)} 条未关闭缺陷已转派给你",
                        summary=f"成员 {offboarded_label} 已办理离职，其名下 {len(defects)} 条未关闭缺陷已自动转派至你的待办列表，请及时跟进。",
                        recipients=(handover_user.id,),
                        actor_id=event.actor_id,
                        channels=("in_app", "feishu_dm"),
                        link_type="defect_list",
                        dedup_key=f"offboard_handover:{event.user_id}:{handover_user.id}",
                    ),
                )
                await db.commit()
                return

        # 未指定交接人时，提醒执行离职操作的管理员手动处理在办缺陷
        await notification_center.send(
            db,
            NotificationMessage(
                tenant_id=event.tenant_id,
                source="defect",
                event_type="offboard_pending_defects",
                title=f"离职待转派提醒：{offboarded_label} 仍有 {len(defects)} 条未关闭缺陷",
                summary=f"成员 {offboarded_label} 已离职但未指定交接人，名下尚有 {len(defects)} 条未关闭缺陷，请前往缺陷列表批量转派。",
                recipients=(event.actor_id,),
                actor_id=event.actor_id,
                channels=("in_app",),
                link_type="defect_list",
            ),
        )
        await db.commit()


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

    from app.modules.iam.events import UserOffboardedEvent

    # 轻量站内信与悬空关联清理：同步执行（独立短事务，快且稳）
    bus.subscribe(DefectCreatedEvent, handle_defect_created_in_app, background=False, module_code="work_items")
    bus.subscribe(DefectUpdatedEvent, handle_defect_updated_in_app, background=False, module_code="work_items")
    bus.subscribe(DefectStatusChangedEvent, handle_defect_status_changed_in_app, background=False, module_code="work_items")
    bus.subscribe(DefectBatchAssignedEvent, handle_defect_batch_in_app, background=False, module_code="work_items")
    bus.subscribe(DefectCommentCreatedEvent, handle_defect_comment_in_app, background=False, module_code="work_items")
    bus.subscribe(DefectDeletedEvent, _on_defect_deleted_cleanup_links, background=False, module_code="work_items")
    bus.subscribe(UserOffboardedEvent, _on_user_offboarded_handover_defects, background=False, module_code="work_items")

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
