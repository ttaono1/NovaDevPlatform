"""
测试管理域领域事件定义与订阅装配（严禁携带活 SQLAlchemy ORM 对象，严禁直连 work_items 内部表）

- 发布：SelfTestAssignedEvent / SelfTestSubmittedEvent / SelfTestRejectedEvent / TestReportPublishedEvent
- 订阅：监听 work_items 发布的 DefectStatusChangedEvent：
  当缺陷流转至 is_resolved=True 时，经 work_items.facade 批量查关联，定位未结轮（status != 'closed'）
  且当前为 fail/blocked 的 suite_cases，仅当该执行项关联的全部缺陷均已解决时置 needs_retest=True，
  并经 notification_center（使用标准 action_url）通知原执行人。
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass

from sqlalchemy import select

from app.core.database import async_session_factory
from app.core.event_bus import DomainEventBus
from app.core.module_registry import module_registry

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SelfTestAssignedEvent:
    tenant_id: uuid.UUID
    self_test_id: uuid.UUID
    self_test_code: str
    name: str
    actor_id: uuid.UUID
    actor_name: str
    assignee_ids: tuple[uuid.UUID, ...] = ()


@dataclass(frozen=True)
class SelfTestSubmittedEvent:
    tenant_id: uuid.UUID
    self_test_id: uuid.UUID
    self_test_code: str
    name: str
    actor_id: uuid.UUID
    actor_name: str
    creator_id: uuid.UUID | None = None


@dataclass(frozen=True)
class SelfTestRejectedEvent:
    tenant_id: uuid.UUID
    self_test_id: uuid.UUID
    self_test_code: str
    name: str
    reject_reason: str
    actor_id: uuid.UUID
    actor_name: str
    assignee_ids: tuple[uuid.UUID, ...] = ()


@dataclass(frozen=True)
class TestReportPublishedEvent:
    tenant_id: uuid.UUID
    report_id: uuid.UUID
    report_code: str
    title: str
    release_decision: str
    actor_id: uuid.UUID
    actor_name: str


async def _on_defect_status_changed_mark_retest(event) -> None:
    """订阅缺陷状态流转事件：关联全部缺陷均已解决且轮次未结轮时，自动点亮 suite_case.needs_retest 并通知测试"""
    if not getattr(event, "is_resolved", False):
        return
    if not module_registry.is_enabled("work_items"):
        return

    from app.models.execution_suite import ExecutionSuite
    from app.models.suite_case import SuiteCase
    from app.modules.notification_center.facade import notification_center
    from app.modules.notification_center.types import NotificationMessage
    from app.modules.test_management.facade import normalize_execution_status, normalize_suite_status
    from app.modules.work_items.facade import (
        get_defect_resolution_map,
        get_linked_entity_ids_batch,
    )

    async with async_session_factory() as db:
        # 1. 单次批量查询该缺陷关联的 suite_case（零直连 WorkItemLink，零 N+1）
        defect_to_scs = await get_linked_entity_ids_batch(
            db,
            tenant_id=event.tenant_id,
            entity_type="defect",
            entity_ids=[event.defect_id],
            other_type="suite_case",
        )
        raw_sc_ids = defect_to_scs.get(str(event.defect_id).lower(), [])
        sc_ids: list[uuid.UUID] = []
        for s in raw_sc_ids:
            try:
                sc_ids.append(uuid.UUID(s))
            except ValueError:
                continue
        if not sc_ids:
            return

        sc_rows = list(
            (
                await db.execute(
                    select(SuiteCase).where(
                        SuiteCase.tenant_id == event.tenant_id,
                        SuiteCase.id.in_(sc_ids),
                    )
                )
            )
            .scalars()
            .all()
        )
        if not sc_rows:
            return

        suite_ids = list({sc.suite_id for sc in sc_rows})
        suites = {
            s.id: s
            for s in (
                await db.execute(
                    select(ExecutionSuite).where(
                        ExecutionSuite.tenant_id == event.tenant_id,
                        ExecutionSuite.id.in_(suite_ids),
                        ExecutionSuite.is_deleted == False,  # noqa: E712
                    )
                )
            )
            .scalars()
            .all()
        }

        candidate_scs: list[tuple[SuiteCase, ExecutionSuite]] = []
        for sc in sc_rows:
            su = suites.get(sc.suite_id)
            if su is None or normalize_suite_status(su.status) == "closed":
                continue
            if normalize_execution_status(sc.execution_status) not in ("fail", "blocked"):
                continue
            candidate_scs.append((sc, su))
        if not candidate_scs:
            return

        # 2. 单次批量查候选 suite_cases 关联的所有缺陷及其解决态（消除 N+1）
        sc_to_defects = await get_linked_entity_ids_batch(
            db,
            tenant_id=event.tenant_id,
            entity_type="suite_case",
            entity_ids=[sc.id for sc, _ in candidate_scs],
            other_type="defect",
        )
        all_defect_uuids: list[uuid.UUID] = []
        seen_d: set[uuid.UUID] = set()
        for d_strs in sc_to_defects.values():
            for ds in d_strs:
                try:
                    u = uuid.UUID(ds)
                    if u not in seen_d:
                        seen_d.add(u)
                        all_defect_uuids.append(u)
                except ValueError:
                    continue
        if not all_defect_uuids:
            return

        res_map = await get_defect_resolution_map(
            db, tenant_id=event.tenant_id, defect_ids=all_defect_uuids
        )

        updated_targets: list[tuple[SuiteCase, ExecutionSuite]] = []
        for sc, su in candidate_scs:
            d_strs = sc_to_defects.get(str(sc.id).lower(), [])
            d_uuids: list[uuid.UUID] = []
            for ds in d_strs:
                try:
                    d_uuids.append(uuid.UUID(ds))
                except ValueError:
                    continue
            if d_uuids and all(res_map.get(did, {}).get("is_resolved", False) for did in d_uuids):
                sc.needs_retest = True
                updated_targets.append((sc, su))

        if not updated_targets:
            return
        await db.commit()

        for sc, su in updated_targets:
            recipients: list[uuid.UUID] = []
            for uid in (sc.executor_id, sc.assignee_id, su.owner_id, su.responsible_person_id):
                if uid and uid != event.actor_id and uid not in recipients:
                    recipients.append(uid)
            if not recipients:
                continue
            try:
                await notification_center.send(
                    db,
                    NotificationMessage(
                        tenant_id=event.tenant_id,
                        source="test_management",
                        event_type="defect_fixed_needs_retest",
                        title=f"🔥 缺陷已修复待复测：{sc.snap_case_number or ''} {sc.snap_title or ''}".strip(),
                        summary=(
                            f"缺陷 [{event.defect_num}] {event.title} 已流转至「{event.new_status}」，"
                            f"轮次「{su.name}」对应失败用例已标记为待复测，请及时回归验证。"
                        ),
                        recipients=tuple(recipients),
                        actor_id=event.actor_id,
                        channels=("in_app", "feishu_dm"),
                        link_type="custom",
                        action_url=f"/testing/suites/{su.id}?filter=retest&suiteCaseId={sc.id}",
                        dedup_key=f"tm_retest:{sc.id}:{event.defect_id}",
                    ),
                )
                await db.commit()
            except Exception as exc:
                logger.warning("发送待复测通知失败: %s", exc)


async def _on_self_test_assigned(event: SelfTestAssignedEvent) -> None:
    if not event.assignee_ids:
        return
    from app.modules.notification_center.facade import notification_center
    from app.modules.notification_center.types import NotificationMessage

    async with async_session_factory() as db:
        await notification_center.send(
            db,
            NotificationMessage(
                tenant_id=event.tenant_id,
                source="test_management",
                event_type="self_test_assigned",
                title=f"🛠️ 收到开发自测单：[{event.self_test_code}] {event.name}",
                summary=f"{event.actor_name} 向你派发了开发自测清单，请完成自测打勾并填写提测交付物后提交提测。",
                recipients=tuple(u for u in event.assignee_ids if u != event.actor_id) or event.assignee_ids,
                actor_id=event.actor_id,
                channels=("in_app", "feishu_dm"),
                link_type="custom",
                action_url=f"/testing/self-tests/{event.self_test_id}",
                dedup_key=f"tm_st_assign:{event.self_test_id}",
            ),
        )
        await db.commit()


async def _on_self_test_submitted(event: SelfTestSubmittedEvent) -> None:
    if not event.creator_id or event.creator_id == event.actor_id:
        return
    from app.modules.notification_center.facade import notification_center
    from app.modules.notification_center.types import NotificationMessage

    async with async_session_factory() as db:
        await notification_center.send(
            db,
            NotificationMessage(
                tenant_id=event.tenant_id,
                source="test_management",
                event_type="self_test_submitted",
                title=f"📦 开发已提交提测：[{event.self_test_code}] {event.name}",
                summary=f"{event.actor_name} 已完成自测并提交提测，请及时验收并开启测试轮次。",
                recipients=(event.creator_id,),
                actor_id=event.actor_id,
                channels=("in_app", "feishu_dm"),
                link_type="custom",
                action_url=f"/testing/self-tests/{event.self_test_id}",
            ),
        )
        await db.commit()


async def _on_self_test_rejected(event: SelfTestRejectedEvent) -> None:
    if not event.assignee_ids:
        return
    from app.modules.notification_center.facade import notification_center
    from app.modules.notification_center.types import NotificationMessage

    async with async_session_factory() as db:
        await notification_center.send(
            db,
            NotificationMessage(
                tenant_id=event.tenant_id,
                source="test_management",
                event_type="self_test_rejected",
                title=f"⚠️ 提测自测单被打回：[{event.self_test_code}] {event.name}",
                summary=f"{event.actor_name} 打回了该提测单，原因：{event.reject_reason or '请补充自测证据'}",
                recipients=event.assignee_ids,
                actor_id=event.actor_id,
                channels=("in_app", "feishu_dm"),
                link_type="custom",
                action_url=f"/testing/self-tests/{event.self_test_id}",
            ),
        )
        await db.commit()


def register_test_management_events(bus: DomainEventBus) -> None:
    bus.subscribe(SelfTestAssignedEvent, _on_self_test_assigned, background=True, module_code="test_management")
    bus.subscribe(SelfTestSubmittedEvent, _on_self_test_submitted, background=True, module_code="test_management")
    bus.subscribe(SelfTestRejectedEvent, _on_self_test_rejected, background=True, module_code="test_management")
    if module_registry.is_enabled("work_items"):
        from app.modules.work_items.events import DefectStatusChangedEvent

        bus.subscribe(
            DefectStatusChangedEvent,
            _on_defect_status_changed_mark_retest,
            background=False,
            module_code="test_management",
        )


__all__ = [
    "SelfTestAssignedEvent",
    "SelfTestSubmittedEvent",
    "SelfTestRejectedEvent",
    "TestReportPublishedEvent",
    "register_test_management_events",
]
