"""
统一责任人解析器（RecipientResolver）与 1v1 飞书私聊投递器（含高频变更降噪聚合）

彻底解决原 `ai-testops` 三大缺陷：
1. 不再向飞书群 Webhook 广播，只解析确切责任人并走 `open_id` 1v1 私聊 + 站内信双写；
2. 补齐 `TestExecution` 在定时触发（`trigger_by=None`）和 CI 触发（`trigger_by="CI_System"`）时的责任人追溯链；
3. 对高频状态变更按 `(user_id, event_category, ref_id)` 做 60 秒窗口降噪（原地 Patch 同一张卡片而非连发刷屏）。
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.models.defect import Defect
from app.models.execution_suite import ExecutionSuite
from app.models.notification import InAppNotification
from app.models.project import Project
from app.models.scheduled_task import ScheduledTask
from app.models.self_healing import SelfHealingAttempt
from app.models.test_execution import TestExecution
from app.models.test_plan import TestPlan
from app.models.test_scenario import TestScenario
from app.models.user import User
from app.modules.ai_platform.im.feishu_client import load_tenant_feishu_client
from app.modules.ai_platform.models.im import AINotificationDelivery, AIUserImBinding

logger = logging.getLogger(__name__)


class RecipientResolver:
    """确定性业务实体责任人解析链"""

    @staticmethod
    async def resolve_defect_recipients(db: AsyncSession, defect: Defect) -> list[User]:
        users: list[User] = []
        if getattr(defect, "assignees", None):
            users.extend(defect.assignees)
        elif getattr(defect, "developers", None):
            users.extend(defect.developers)
        elif getattr(defect, "testers", None):
            users.extend(defect.testers)
        elif defect.reporter_id:
            rep = (await db.execute(select(User).where(User.id == defect.reporter_id))).scalars().first()
            if rep:
                users.append(rep)
        return RecipientResolver._dedup_active(users)

    @staticmethod
    async def resolve_execution_recipients(db: AsyncSession, execution: TestExecution) -> list[User]:
        """
        执行记录责任人回退链：
        1. `trigger_by`（非空且非 CI_System 时按 username 匹配）
        2. `scheduled_task.created_by_id`
        3. `plan.owner_id` -> `plan.created_by_id`
        4. `scenario.owner_id` -> `scenario.created_by_id`
        5. `project.test_leads` -> `project.owner_id`
        """
        # 1. trigger_by
        tb = (execution.trigger_by or "").strip()
        if tb and tb.lower() not in ("ci_system", "system", "scheduler"):
            u = (
                await db.execute(
                    select(User).where(User.tenant_id == execution.tenant_id, User.username == tb)
                )
            ).scalars().first()
            if u and u.is_active:
                return [u]

        # 2. scheduled_task
        if getattr(execution, "scheduled_task_id", None):
            st = (
                await db.execute(select(ScheduledTask).where(ScheduledTask.id == execution.scheduled_task_id))
            ).scalars().first()
            if st and st.created_by_id:
                u = (await db.execute(select(User).where(User.id == st.created_by_id))).scalars().first()
                if u and u.is_active:
                    return [u]

        # 3. plan
        project_id = getattr(execution, "project_id", None)
        if getattr(execution, "plan_id", None):
            plan = (await db.execute(select(TestPlan).where(TestPlan.id == execution.plan_id))).scalars().first()
            if plan:
                project_id = project_id or plan.project_id
                for cand_uid in (getattr(plan, "owner_id", None), getattr(plan, "created_by_id", None)):
                    if cand_uid:
                        u = (await db.execute(select(User).where(User.id == cand_uid))).scalars().first()
                        if u and u.is_active:
                            return [u]

        # 4. scenario
        if getattr(execution, "scenario_id", None):
            sc = (
                await db.execute(select(TestScenario).where(TestScenario.id == execution.scenario_id))
            ).scalars().first()
            if sc:
                project_id = project_id or sc.project_id
                for cand_uid in (getattr(sc, "owner_id", None), getattr(sc, "created_by_id", None)):
                    if cand_uid:
                        u = (await db.execute(select(User).where(User.id == cand_uid))).scalars().first()
                        if u and u.is_active:
                            return [u]

        # 5. project test_leads / owner_id
        if project_id:
            proj = (
                await db.execute(
                    select(Project).where(Project.id == project_id).options(selectinload(Project.test_leads))
                )
            ).scalars().first()
            if proj:
                if getattr(proj, "test_leads", None):
                    active_leads = RecipientResolver._dedup_active(list(proj.test_leads))
                    if active_leads:
                        return active_leads
                if proj.owner_id:
                    u = (await db.execute(select(User).where(User.id == proj.owner_id))).scalars().first()
                    if u and u.is_active:
                        return [u]

        return []

    @staticmethod
    async def resolve_self_healing_recipients(db: AsyncSession, attempt: SelfHealingAttempt) -> list[User]:
        exec_row = (
            await db.execute(select(TestExecution).where(TestExecution.id == attempt.execution_id))
        ).scalars().first()
        if not exec_row:
            return []
        return await RecipientResolver.resolve_execution_recipients(db, exec_row)

    @staticmethod
    async def resolve_suite_recipients(db: AsyncSession, suite: ExecutionSuite) -> list[User]:
        for uid in (
            getattr(suite, "responsible_person_id", None),
            getattr(suite, "owner_id", None),
            getattr(suite, "created_by_id", None),
        ):
            if uid:
                u = (await db.execute(select(User).where(User.id == uid))).scalars().first()
                if u and u.is_active:
                    return [u]
        return []

    @staticmethod
    def _dedup_active(users: list[User]) -> list[User]:
        seen: set[uuid.UUID] = set()
        out: list[User] = []
        for u in users:
            if u and u.is_active and u.id not in seen:
                seen.add(u.id)
                out.append(u)
        return out


async def send_targeted_private_notification(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    recipients: list[User],
    actor_id: uuid.UUID | None,
    event_category: str,
    title: str,
    summary_text: str,
    card: dict[str, Any],
    ref_type: str | None = None,
    ref_id: str | None = None,
    dedup_key_prefix: str | None = None,
    aggregate_window_seconds: int = 60,
    card_context: dict[str, Any] | None = None,
    skip_actor: bool = True,
    create_in_app: bool = True,
) -> list[str]:
    """
    定向通知核心管线：
    1. 过滤操作人自己（可配置 `skip_actor=False` 用于个人日报/本人确认）与停用账号；
    2. 按需写入站内通知 `InAppNotification`（当调用方已通过旧站内信服务落库时传 `create_in_app=False` 避免双写）；
    3. 检查个人 `AIUserImBinding` 绑定状态与事件偏好；
    4. 若处于聚合降噪窗口内且已有飞书 `message_id`，直接 `patch_card` 原地更新而非重复刷屏；
    5. 否则通过飞书自建应用 `send_private_card(open_id)` 点对点私聊送达并落库 `AINotificationDelivery`。
    """
    feishu_client = await load_tenant_feishu_client(db, tenant_id)
    if not create_in_app and feishu_client is None:
        return []

    sent_message_ids: list[str] = []
    now = datetime.now(timezone.utc)

    for user in recipients:
        if not user or not user.is_active:
            continue
        if skip_actor and actor_id and user.id == actor_id:
            continue

        # 1. 站内通知落库（仅当未由上游业务接口单独落库时写入，防止重复站内信）
        if create_in_app:
            in_app = InAppNotification(
                tenant_id=tenant_id,
                recipient_id=user.id,
                sender_id=actor_id,
                source="system",
                type=event_category,
                title=title[:200],
                content=summary_text[:1000],
                link_type=ref_type,
                link_id=str(ref_id) if ref_id else None,
            )
            db.add(in_app)

        if feishu_client is None:
            continue

        # 2. 查询飞书 open_id 绑定与个人偏好
        binding = (
            await db.execute(
                select(AIUserImBinding).where(
                    AIUserImBinding.tenant_id == tenant_id,
                    AIUserImBinding.channel == "feishu",
                    AIUserImBinding.user_id == user.id,
                )
            )
        ).scalars().first()
        if binding is None or not binding.notify_enabled or not binding.open_id:
            continue
        if (binding.preference_overrides or {}).get(event_category) is False:
            continue

        # 3. 严格幂等去重（如逾期/每日汇总）
        if dedup_key_prefix:
            exact_dedup = f"{dedup_key_prefix}:{user.id}"
            already = (
                await db.execute(
                    select(AINotificationDelivery).where(
                        AINotificationDelivery.tenant_id == tenant_id,
                        AINotificationDelivery.dedup_key == exact_dedup,
                    )
                )
            ).scalars().first()
            if already is not None:
                continue
        else:
            exact_dedup = f"{event_category}:{ref_type or 'na'}:{ref_id or 'na'}:{user.id}:{int(now.timestamp() * 1000)}"

        # 4. 滑动窗口降噪聚合：60s 内同一对象状态连续变化则原地 Patch 卡片，避免刷屏
        if aggregate_window_seconds > 0 and ref_type and ref_id and not dedup_key_prefix:
            win_since = now - timedelta(seconds=aggregate_window_seconds)
            recent_deliv = (
                await db.execute(
                    select(AINotificationDelivery)
                    .where(
                        AINotificationDelivery.tenant_id == tenant_id,
                        AINotificationDelivery.user_id == user.id,
                        AINotificationDelivery.event_category == event_category,
                        AINotificationDelivery.ref_type == ref_type,
                        AINotificationDelivery.ref_id == str(ref_id),
                        AINotificationDelivery.created_at >= win_since,
                    )
                    .order_by(desc(AINotificationDelivery.created_at))
                )
            ).scalars().first()
            if recent_deliv and recent_deliv.message_id:
                try:
                    await feishu_client.patch_card(recent_deliv.message_id, card)
                    recent_deliv.aggregated_count += 1
                    if card_context is not None:
                        recent_deliv.card_context = card_context
                    sent_message_ids.append(recent_deliv.message_id)
                    continue
                except Exception as exc:
                    logger.warning("飞书降噪聚合 Patch 失败，回退发送新私聊卡: %s", exc)

        # 5. 发送 1v1 机器人私聊卡片
        try:
            msg_id = await feishu_client.send_private_card(binding.open_id, card)
            deliv = AINotificationDelivery(
                tenant_id=tenant_id,
                user_id=user.id,
                channel="feishu",
                event_category=event_category,
                ref_type=ref_type,
                ref_id=str(ref_id) if ref_id else None,
                dedup_key=exact_dedup,
                message_id=msg_id,
                card_context=card_context or {},
                status="sent",
            )
            db.add(deliv)
            sent_message_ids.append(msg_id)
        except Exception as exc:
            logger.error("飞书 1v1 私聊卡片发送失败 (user=%s): %s", user.username, exc)

    await db.commit()
    return sent_message_ids


def resolve_frontend_base_url(feishu_frontend_url: str | None = None) -> str:
    return (feishu_frontend_url or settings.frontend_url or "http://localhost:9096").rstrip("/")
