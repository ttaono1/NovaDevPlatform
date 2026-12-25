"""
飞书 1v1 定向提醒引擎：
1. 缺陷指派 / 自愈补丁待审实时 1v1 私聊推送
2. 每 15 分钟临近到期（24h 内橙色卡）& 已逾期（东八区次日 00:00 起算红色卡）扫描与幂等推送
3. 每日个人任务状态汇总卡（按租户配置 `daily_digest_time` 东八区定时点对点私聊，无待办不打扰）
"""

from __future__ import annotations

import logging
import uuid
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import async_session_factory
from app.modules.config_center.models import FeishuIntegrationConfig
from app.modules.notification_center.facade import notification_center
from app.models.defect import Defect
from app.models.execution_suite import ExecutionSuite
from app.models.project import Project
from app.models.self_healing import SelfHealingAttempt
from app.models.test_execution import TestExecution
from app.models.user import User
from app.modules.ai_platform.adapters.recipient_resolver import (
    RecipientResolver,
    resolve_frontend_base_url,
    send_targeted_private_notification,
)
from app.modules.ai_platform.im.cards import (
    build_batch_defects_assigned_card,
    build_daily_task_digest_card,
    build_due_reminder_card,
    build_self_healing_approval_card,
    build_task_assigned_card,
)
from app.modules.ai_platform.im.feishu_client import load_tenant_feishu_client
from app.modules.ai_platform.models.im import AINotificationDelivery, AIUserImBinding

logger = logging.getLogger(__name__)
SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")

CLOSED_DEFECT_STATES = {"已关闭", "关闭", "closed", "已拒绝", "rejected", "已取消", "cancelled"}
CLOSED_SUITE_STATES = {"completed", "archived", "cancelled", "已完成", "已归档"}


def classify_due_stage_east8(due_dt: datetime | None, now_utc: datetime | None = None) -> str | None:
    """
    东八区日期口径到期阶段判定：
    - 到期日当天（<= due_local_date）不算逾期，次日 00:00 起判定为 `"overdue"`
    - 未逾期但距离到期时刻 <= 24 小时判定为 `"pre"`
    - 其余返回 `None`
    """
    if due_dt is None:
        return None
    now = now_utc or datetime.now(timezone.utc)
    if due_dt.tzinfo is None:
        due_local = due_dt.replace(tzinfo=SHANGHAI_TZ)
    else:
        due_local = due_dt.astimezone(SHANGHAI_TZ)

    now_local = now.astimezone(SHANGHAI_TZ)
    today_local: date = now_local.date()
    due_date_local: date = due_local.date()

    if today_local > due_date_local:
        return "overdue"
    if due_local - now_local <= timedelta(hours=24):
        return "pre"
    return None


def parse_defect_due_datetime(defect: Defect) -> datetime | None:
    if getattr(defect, "due_date", None):
        return defect.due_date
    raw = (defect.custom_data or {}).get("截止时间") or (defect.custom_data or {}).get("due_date")
    if isinstance(raw, str) and raw.strip():
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(raw.strip(), fmt)
                if fmt == "%Y-%m-%d":
                    dt = dt.replace(hour=23, minute=59)
                return dt.replace(tzinfo=SHANGHAI_TZ)
            except ValueError:
                continue
    return None


async def notify_defect_assigned_private(
    db: AsyncSession,
    defect: Defect,
    actor: User | None = None,
) -> list[str]:
    """当缺陷新建指派或变更责任人时，仅向责任人发送 1v1 飞书私聊交互卡"""
    recipients = await RecipientResolver.resolve_defect_recipients(db, defect)
    if not recipients:
        return []

    cfg = (
        await db.execute(select(FeishuIntegrationConfig).where(FeishuIntegrationConfig.tenant_id == defect.tenant_id))
    ).scalars().first()
    base_url = resolve_frontend_base_url(cfg.frontend_url if cfg else None)
    proj = (await db.execute(select(Project).where(Project.id == defect.project_id))).scalars().first()
    due_dt = parse_defect_due_datetime(defect)
    due_str = due_dt.astimezone(SHANGHAI_TZ).strftime("%Y-%m-%d %H:%M") if due_dt else "未设置"
    detail_url = f"{base_url}/defects/{defect.id}"
    display_num = defect.defect_num or str(defect.id)[:8]

    ctx = {
        "entity_type": "defect",
        "entity_id": str(defect.id),
        "display_num": display_num,
        "title": defect.title,
        "status_label": defect.status,
        "priority": defect.severity,
        "project_name": proj.name if proj else "",
        "due_str": due_str,
        "actor_name": (actor.full_name or actor.username) if actor else "",
        "detail_url": detail_url,
    }
    card = build_task_assigned_card(**ctx)
    return await send_targeted_private_notification(
        db,
        tenant_id=defect.tenant_id,
        recipients=recipients,
        actor_id=actor.id if actor else None,
        event_category="defect_assign",
        title=f"缺陷指派: [{display_num}] {defect.title}",
        summary_text=f"状态: {defect.status} | 级别: {defect.severity}",
        card=card,
        ref_type="defect",
        ref_id=str(defect.id),
        card_context=ctx,
        create_in_app=False,
    )


async def notify_defects_batch_assigned_private(
    db: AsyncSession,
    defects: list[Defect],
    actor: User | None = None,
    action_label: str = "批量指派",
) -> int:
    """
    批量缺陷指派/流转飞书 1v1 聚合提醒：
    - 过滤操作人本人
    - 同一接收人命中 1~2 条：发常规单条指派交互卡
    - 同一接收人命中 >= 3 条：合并为 1 条批量汇总私聊卡（列出前 5 条单号/标题 + 总数 + 跳转我的待办）
    """
    if not defects:
        return 0

    tenant_id = defects[0].tenant_id
    cfg = (
        await db.execute(select(FeishuIntegrationConfig).where(FeishuIntegrationConfig.tenant_id == tenant_id))
    ).scalars().first()
    base_url = resolve_frontend_base_url(cfg.frontend_url if cfg else None)
    todo_url = f"{base_url}/defects?scope=todo"
    actor_name = (actor.full_name or actor.username) if actor else ""
    actor_id = actor.id if actor else None

    # 预加载项目名，避免循环查询
    project_ids = {d.project_id for d in defects if d.project_id}
    project_name_map: dict[uuid.UUID, str] = {}
    if project_ids:
        proj_res = await db.execute(select(Project).where(Project.id.in_(project_ids)))
        for proj in proj_res.scalars().all():
            project_name_map[proj.id] = proj.name

    # 按接收人聚合
    per_recipient: dict[uuid.UUID, tuple[User, list[Defect]]] = {}
    for defect in defects:
        recipients = await RecipientResolver.resolve_defect_recipients(db, defect)
        for u in recipients:
            if actor_id and u.id == actor_id:
                continue
            if u.id not in per_recipient:
                per_recipient[u.id] = (u, [])
            per_recipient[u.id][1].append(defect)

    sent_cards = 0
    for _uid, (recipient_user, user_defects) in per_recipient.items():
        if len(user_defects) <= 2:
            for defect in user_defects:
                due_dt = parse_defect_due_datetime(defect)
                due_str = due_dt.astimezone(SHANGHAI_TZ).strftime("%Y-%m-%d %H:%M") if due_dt else "未设置"
                detail_url = f"{base_url}/defects/{defect.id}"
                display_num = defect.defect_num or str(defect.id)[:8]
                ctx = {
                    "entity_type": "defect",
                    "entity_id": str(defect.id),
                    "display_num": display_num,
                    "title": defect.title,
                    "status_label": defect.status,
                    "priority": defect.severity,
                    "project_name": project_name_map.get(defect.project_id, ""),
                    "due_str": due_str,
                    "actor_name": actor_name,
                    "detail_url": detail_url,
                }
                card = build_task_assigned_card(**ctx)
                await send_targeted_private_notification(
                    db,
                    tenant_id=tenant_id,
                    recipients=[recipient_user],
                    actor_id=actor_id,
                    event_category="defect_assign",
                    title=f"缺陷指派: [{display_num}] {defect.title}",
                    summary_text=f"状态: {defect.status} | 级别: {defect.severity}",
                    card=card,
                    ref_type="defect",
                    ref_id=str(defect.id),
                    card_context=ctx,
                    create_in_app=False,
                )
                sent_cards += 1
        else:
            items = [
                {
                    "defect_num": d.defect_num or str(d.id)[:8],
                    "title": d.title,
                    "severity": d.severity or "",
                }
                for d in user_defects
            ]
            card = build_batch_defects_assigned_card(
                items=items,
                total_count=len(user_defects),
                actor_name=actor_name,
                todo_url=todo_url,
                action_label=action_label,
            )
            await send_targeted_private_notification(
                db,
                tenant_id=tenant_id,
                recipients=[recipient_user],
                actor_id=actor_id,
                event_category="defect_assign",
                title=f"批量指派缺陷汇总 · 共 {len(user_defects)} 条",
                summary_text=f"{actor_name or '同事'}向您{action_label}了 {len(user_defects)} 条缺陷",
                card=card,
                ref_type="defect_batch",
                ref_id=str(user_defects[0].id),
                aggregate_window_seconds=0,
                create_in_app=False,
            )
            sent_cards += 1
    return sent_cards


async def notify_self_healing_verified_private(
    db: AsyncSession,
    attempt: SelfHealingAttempt,
) -> list[str]:
    """当自愈候选补丁诊断/验证就绪进入 `pending` 或 `verified` 时，向责任人发送 1v1 审批私聊卡片"""
    if attempt.status not in ("pending", "verified"):
        return []
    recipients = await RecipientResolver.resolve_self_healing_recipients(db, attempt)
    if not recipients:
        return []

    cfg = (
        await db.execute(select(FeishuIntegrationConfig).where(FeishuIntegrationConfig.tenant_id == attempt.tenant_id))
    ).scalars().first()
    base_url = resolve_frontend_base_url(cfg.frontend_url if cfg else None)
    exec_row = (
        await db.execute(select(TestExecution).where(TestExecution.id == attempt.execution_id))
    ).scalars().first()
    target_name = getattr(exec_row, "name", None) or f"Execution {str(attempt.execution_id)[:8]}"

    patch_lines: list[str] = []
    p_json = attempt.patch_json or {}
    if isinstance(p_json.get("diagnoses"), list):
        for diag in p_json["diagnoses"][:4]:
            if isinstance(diag, dict):
                sid = str(diag.get("step_id") or "")[:8]
                summary = diag.get("root_cause") or diag.get("reason") or diag.get("failure_type") or "候选修复补丁"
                patch_lines.append(f"· 步骤 `{sid}`：{str(summary)[:80]}")
    else:
        for step_id, patch_info in list(p_json.items())[:4]:
            if isinstance(patch_info, dict):
                reason = patch_info.get("reason") or patch_info.get("field") or "参数修正"
                patch_lines.append(f"· 步骤 `{str(step_id)[:8]}`：{reason}")
    patch_md = "\n".join(patch_lines) or "已生成无回归验证通过的候选修复补丁。"
    detail_url = f"{base_url}/api-test/executions"

    ctx = {
        "attempt_id": str(attempt.id),
        "execution_id": str(attempt.execution_id),
        "scenario_or_plan_name": target_name,
        "failure_type": attempt.failure_type,
        "patch_summary_md": patch_md,
        "detail_url": detail_url,
    }
    card = build_self_healing_approval_card(**ctx)
    return await send_targeted_private_notification(
        db,
        tenant_id=attempt.tenant_id,
        recipients=recipients,
        actor_id=None,
        event_category="self_healing_verify",
        title=f"AI 自愈补丁待审批: {target_name}",
        summary_text=patch_md,
        card=card,
        ref_type="self_healing",
        ref_id=str(attempt.id),
        dedup_key_prefix=f"self_healing:{attempt.id}:verified",
        card_context=ctx,
        skip_actor=False,
    )


async def run_due_reminders_scan() -> int:
    """每 15 分钟经 ReminderSourceProvider 扫描各启用业务域临近到期与逾期条目，点对点私聊责任人（幂等不重发）"""
    sent_total = 0
    now = datetime.now(timezone.utc)
    sources = notification_center.list_reminder_sources()
    if not sources:
        return 0

    async with async_session_factory() as db:
        cfgs = (
            await db.execute(
                select(FeishuIntegrationConfig).where(
                    FeishuIntegrationConfig.enabled.is_(True),
                    FeishuIntegrationConfig.due_reminder_enabled.is_(True),
                )
            )
        ).scalars().all()

        for cfg in cfgs:
            base_url = resolve_frontend_base_url(cfg.frontend_url)
            for source in sources:
                if source.fetch_due_items is None:
                    continue
                try:
                    due_items = await source.fetch_due_items(db, cfg.tenant_id)
                except Exception as exc:
                    logger.warning("ReminderSourceProvider %s fetch_due_items failed: %s", source.source_code, exc)
                    continue

                for item in due_items:
                    stage = classify_due_stage_east8(item.due_at, now_utc=now)
                    if stage not in ("pre", "overdue") or item.due_at is None:
                        continue
                    if not item.recipient_user_ids:
                        continue
                    recipients = list(
                        (
                            await db.execute(
                                select(User).where(
                                    User.id.in_(item.recipient_user_ids),
                                    User.tenant_id == cfg.tenant_id,
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    if not recipients:
                        continue

                    due_str = item.due_at.astimezone(SHANGHAI_TZ).strftime("%Y-%m-%d %H:%M")
                    card = build_due_reminder_card(
                        stage=stage,
                        title=item.title,
                        status_label=item.status,
                        priority=item.priority,
                        due_str=due_str,
                        detail_url=f"{base_url}{item.detail_path}",
                    )
                    msg_ids = await send_targeted_private_notification(
                        db,
                        tenant_id=cfg.tenant_id,
                        recipients=recipients,
                        actor_id=None,
                        event_category=f"due_{stage}",
                        title=f"{'任务已逾期' if stage == 'overdue' else '任务临近到期'}: {item.title}",
                        summary_text=f"截止时间: {due_str} | 当前状态: {item.status}",
                        card=card,
                        ref_type=item.entity_type,
                        ref_id=item.entity_id,
                        dedup_key_prefix=f"due:{item.entity_type}:{item.entity_id}:{stage}",
                        skip_actor=False,
                    )
                    sent_total += len(msg_ids)

    return sent_total


async def run_daily_personal_digest(force: bool = False) -> int:
    """
    每日个人任务状态 1v1 私聊汇总（默认东八区 09:00）：
    通过已注册的 ReminderSourceProvider 动态聚合各启用模块待办（关闭 work_items 时绝不扫描缺陷表），无待办不打扰。
    """
    sent_total = 0
    now_utc = datetime.now(timezone.utc)
    now_local = now_utc.astimezone(SHANGHAI_TZ)
    current_hhmm = now_local.strftime("%H:%M")
    today_key = now_local.strftime("%Y-%m-%d")
    sources = notification_center.list_reminder_sources()

    async with async_session_factory() as db:
        cfgs = (
            await db.execute(
                select(FeishuIntegrationConfig).where(FeishuIntegrationConfig.enabled.is_(True))
            )
        ).scalars().all()

        for cfg in cfgs:
            target_hhmm = (cfg.daily_digest_time or "09:00").strip()
            if not force and current_hhmm != target_hhmm:
                continue

            client = await load_tenant_feishu_client(db, cfg.tenant_id)
            if client is None:
                continue

            base_url = resolve_frontend_base_url(cfg.frontend_url)
            bindings = (
                await db.execute(
                    select(AIUserImBinding).where(
                        AIUserImBinding.tenant_id == cfg.tenant_id,
                        AIUserImBinding.channel == "feishu",
                        AIUserImBinding.notify_enabled.is_(True),
                    )
                )
            ).scalars().all()

            # 经 ReminderSourceProvider 拉取启用模块的开放待办（如 work_items.defects）
            provider_items = []
            for source in sources:
                if source.fetch_open_digest_items is None:
                    continue
                try:
                    provider_items.extend(await source.fetch_open_digest_items(db, cfg.tenant_id))
                except Exception as exc:
                    logger.warning("ReminderSourceProvider %s fetch_open_digest_items failed: %s", source.source_code, exc)

            all_suites = (
                await db.execute(select(ExecutionSuite).where(ExecutionSuite.tenant_id == cfg.tenant_id))
            ).scalars().all()

            for bind in bindings:
                if (bind.preference_overrides or {}).get("daily_digest") is False:
                    continue
                user = (await db.execute(select(User).where(User.id == bind.user_id))).scalars().first()
                if not user or not user.is_active:
                    continue

                dedup_key = f"daily_digest:{user.id}:{today_key}"
                exists = (
                    await db.execute(
                        select(AINotificationDelivery).where(
                            AINotificationDelivery.tenant_id == cfg.tenant_id,
                            AINotificationDelivery.dedup_key == dedup_key,
                        )
                    )
                ).scalars().first()
                if exists:
                    continue

                my_provider_items = [it for it in provider_items if user.id in it.assignee_user_ids]
                my_suites = [
                    s
                    for s in all_suites
                    if (getattr(s, "responsible_person_id", None) == user.id or getattr(s, "owner_id", None) == user.id)
                    and str(getattr(s, "status", "") or "").lower() not in CLOSED_SUITE_STATES
                ]

                total_open = len(my_provider_items) + len(my_suites)
                if total_open == 0:
                    continue

                status_counter: Counter[str] = Counter()
                overdue_items: list[dict[str, str]] = []
                upcoming_items: list[dict[str, str]] = []

                for it in my_provider_items:
                    status_counter[it.status or "待处理"] += 1
                    if it.due_at:
                        due_local = it.due_at.astimezone(SHANGHAI_TZ)
                        item_info = {
                            "title": it.title[:48],
                            "code": it.code,
                            "status": it.status,
                            "due": due_local.strftime("%m-%d"),
                        }
                        if now_local.date() > due_local.date():
                            overdue_items.append(item_info)
                        elif 0 <= (due_local.date() - now_local.date()).days <= 3:
                            upcoming_items.append(item_info)

                for s in my_suites:
                    st_label = str(getattr(s, "status", None) or "进行中")
                    status_counter[st_label] += 1

                dist_text = " · ".join(f"{k} {v}" for k, v in status_counter.most_common(5))
                card = build_daily_task_digest_card(
                    user_display_name=user.full_name or user.username,
                    total_open=total_open,
                    status_distribution_text=dist_text,
                    overdue_items=overdue_items,
                    upcoming_items=upcoming_items,
                    dashboard_url=f"{base_url}/dashboard",
                )
                try:
                    msg_id = await client.send_private_card(bind.open_id, card)
                    db.add(
                        AINotificationDelivery(
                            tenant_id=cfg.tenant_id,
                            user_id=user.id,
                            channel="feishu",
                            event_category="daily_digest",
                            dedup_key=dedup_key,
                            message_id=msg_id,
                            status="sent",
                        )
                    )
                    await db.commit()
                    sent_total += 1
                except Exception as exc:
                    logger.error("每日任务汇总私聊发送失败 (user=%s): %s", user.username, exc)

    return sent_total
