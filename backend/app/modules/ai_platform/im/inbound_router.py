"""
飞书入站消息与交互卡片动作统一路由器

负责：
1. 事件幂等去重（`ai_im_events` UNIQUE(tenant_id, channel, event_id)）
2. `open_id` -> `AIUserImBinding` -> 本地激活 `User` 反向鉴权
3. 卡片按钮回调处理：
   - 缺陷一键「开始处理」状态流转 + 原地 Patch 刷新卡片
   - 自愈补丁「采纳补丁并重跑」/「拒绝补丁」审批落库 + 原地 Patch 刷新卡片
   - 可插拔扩展钩子（供 Step 3 写意图确认卡 `intent_confirm` 与 Step 5 Claude 会话台 `claude_approval` / `dispatch_to_claude` 接入）
4. 入站聊天消息优先级路由：
   - `/cc` 或 `@cc` -> Claude 会话台 会话处理器（Step 5 注册）
   - `/ai` 或 `@ai` 或 1v1 私聊直接提问 -> 内置助手流式卡片回答（2s 节流 Patch）
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from typing import Any, Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import async_session_factory
from app.models.defect import Defect, DefectHistory
from app.models.self_healing import AiPatchDecision, SelfHealingAttempt
from app.models.user import User
from app.modules.ai_platform.facade import ai_service
from app.modules.ai_platform.im.cards import (
    build_ai_streaming_reply_card,
    build_self_healing_approval_card,
    build_task_assigned_card,
)
from app.modules.ai_platform.im.feishu_client import load_tenant_feishu_client
from app.modules.ai_platform.models.im import AIImEvent, AINotificationDelivery, AIUserImBinding

logger = logging.getLogger(__name__)

CardActionHandler = Callable[[AsyncSession, User, dict[str, Any], str], Awaitable[dict[str, Any] | None]]
ChatCommandHandler = Callable[[AsyncSession, User, dict[str, Any]], Awaitable[bool]]

_EXTRA_CARD_HANDLERS: dict[str, CardActionHandler] = {}
_CLAUDE_CHAT_HANDLER: ChatCommandHandler | None = None
_ASSISTANT_CHAT_HANDLER: ChatCommandHandler | None = None


def register_card_action_handler(action_name: str, handler: CardActionHandler) -> None:
    _EXTRA_CARD_HANDLERS[action_name] = handler


def register_claude_feishu_chat_handler(handler: ChatCommandHandler) -> None:
    global _CLAUDE_CHAT_HANDLER
    _CLAUDE_CHAT_HANDLER = handler


def register_assistant_feishu_chat_handler(handler: ChatCommandHandler) -> None:
    global _ASSISTANT_CHAT_HANDLER
    _ASSISTANT_CHAT_HANDLER = handler


async def _claim_idempotent_event(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    event_id: str,
    event_type: str,
    open_id: str | None,
    chat_id: str | None,
    message_id: str | None,
    payload_summary: dict[str, Any],
) -> AIImEvent | None:
    """幂等登记事件；若 event_id 已存在则返回 None 直接跳过"""
    if not event_id:
        event_id = f"auto_{uuid.uuid4()}"
    existing = (
        await db.execute(
            select(AIImEvent).where(
                AIImEvent.tenant_id == tenant_id,
                AIImEvent.channel == "feishu",
                AIImEvent.event_id == event_id,
            )
        )
    ).scalars().first()
    if existing is not None:
        return None

    ev = AIImEvent(
        tenant_id=tenant_id,
        channel="feishu",
        event_id=event_id,
        event_type=event_type,
        open_id=open_id,
        chat_id=chat_id,
        message_id=message_id,
        payload=payload_summary,
        handled=False,
    )
    db.add(ev)
    await db.commit()
    await db.refresh(ev)
    return ev


async def resolve_bound_user_by_open_id(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    open_id: str,
) -> User | None:
    if not open_id:
        return None
    bind = (
        await db.execute(
            select(AIUserImBinding).where(
                AIUserImBinding.tenant_id == tenant_id,
                AIUserImBinding.channel == "feishu",
                AIUserImBinding.open_id == open_id,
            )
        )
    ).scalars().first()
    if bind is None:
        return None
    user = (
        await db.execute(
            select(User)
            .where(User.id == bind.user_id)
            .options(selectinload(User.groups))
        )
    ).scalars().first()
    if user is None or not user.is_active:
        return None
    return user


# ===================== 卡片按钮交互回调分发 =====================


async def dispatch_feishu_card_action(
    tenant_id: uuid.UUID,
    raw_event: dict[str, Any],
) -> dict[str, Any]:
    """
    处理飞书 `card.action.trigger`（兼容长连接与 HTTP 卡片回调 V1/V2 结构）。
    返回飞书标准 toast / card 响应。
    """
    header = raw_event.get("header") or {}
    event_body = raw_event.get("event") or raw_event
    event_id = str(header.get("event_id") or raw_event.get("token") or uuid.uuid4())
    operator = event_body.get("operator") or {}
    open_id = str(operator.get("open_id") or raw_event.get("open_id") or "")
    context_obj = event_body.get("context") or {}
    open_message_id = str(
        context_obj.get("open_message_id") or raw_event.get("open_message_id") or ""
    )
    action_obj = event_body.get("action") or {}
    action_val = action_obj.get("value") or {}
    if isinstance(action_val, str):
        try:
            action_val = json.loads(action_val)
        except Exception:
            action_val = {}

    action_name = str(action_val.get("action") or "")

    async with async_session_factory() as db:
        ev_rec = await _claim_idempotent_event(
            db,
            tenant_id=tenant_id,
            event_id=event_id,
            event_type="card.action.trigger",
            open_id=open_id,
            chat_id=str(context_obj.get("open_chat_id") or ""),
            message_id=open_message_id,
            payload_summary={"action": action_name},
        )
        if ev_rec is None:
            return {"toast": {"type": "info", "content": "该操作已处理，请勿重复点击"}}

        user = await resolve_bound_user_by_open_id(db, tenant_id, open_id)
        if user is None:
            ev_rec.handled = True
            ev_rec.result = "unbound_user"
            await db.commit()
            return {"toast": {"type": "error", "content": "您的飞书账号尚未绑定 NovaDev 平台用户，请联系管理员绑定"}}

        ev_rec.user_id = user.id

        # 1. 缺陷状态快捷流转（开始处理）
        if action_name == "defect_transition":
            resp = await _handle_defect_transition_card(db, user, action_val, open_message_id)
            ev_rec.handled = True
            ev_rec.result = "defect_transition_ok"
            await db.commit()
            return resp

        # 2. AI 自愈补丁人工审批
        if action_name == "self_healing_decision":
            resp = await _handle_self_healing_decision_card(db, user, action_val, open_message_id)
            ev_rec.handled = True
            ev_rec.result = "self_healing_decision_ok"
            await db.commit()
            return resp

        # 3. 扩展动作钩子（写意图确认卡 / Claude 工具审批 / 一键派发 Claude）
        ext_handler = _EXTRA_CARD_HANDLERS.get(action_name)
        if ext_handler is not None:
            resp = await ext_handler(db, user, action_val, open_message_id)
            ev_rec.handled = True
            ev_rec.result = f"{action_name}_ok"
            await db.commit()
            return resp or {"toast": {"type": "success", "content": "操作已执行"}}

        ev_rec.handled = True
        ev_rec.result = f"unknown_action:{action_name}"
        await db.commit()
        return {"toast": {"type": "warning", "content": f"暂不支持的卡片操作: {action_name}"}}


async def _handle_defect_transition_card(
    db: AsyncSession,
    user: User,
    action_val: dict[str, Any],
    open_message_id: str,
) -> dict[str, Any]:
    try:
        defect_id = uuid.UUID(str(action_val.get("defect_id")))
    except Exception:
        return {"toast": {"type": "error", "content": "缺陷 ID 非法"}}

    target_status = str(action_val.get("target_status") or "处理中")
    defect = (
        await db.execute(
            select(Defect)
            .where(Defect.id == defect_id, Defect.tenant_id == user.tenant_id)
            .options(
                selectinload(Defect.assignees),
                selectinload(Defect.developers),
                selectinload(Defect.testers),
            )
        )
    ).scalars().first()
    if defect is None:
        return {"toast": {"type": "error", "content": "目标缺陷不存在"}}

    allowed_ids = {u.id for u in (defect.assignees or []) + (defect.developers or []) + (defect.testers or [])}
    if defect.reporter_id:
        allowed_ids.add(defect.reporter_id)
    if not user.is_superuser and user.id not in allowed_ids:
        return {"toast": {"type": "error", "content": "无权限操作：您不是该缺陷的当前责任人或干系人"}}

    from app.modules.work_items.defects.workflow import WorkflowValidationError
    from app.modules.work_items.facade import publish_pending_events, transition_defect as facade_transition_defect

    try:
        updated_defect, pending_events = await facade_transition_defect(
            db,
            user,
            defect.id,
            target_status,
            comment=f"{user.full_name or user.username} 在飞书卡片流转状态至「{target_status}」",
            auto_commit=False,
        )
    except WorkflowValidationError as exc:
        return {"toast": {"type": "error", "content": exc.message}}
    except PermissionError as exc:
        return {"toast": {"type": "error", "content": str(exc)}}

    if updated_defect is None:
        return {"toast": {"type": "error", "content": "目标缺陷不存在"}}

    deliv = (
        await db.execute(
            select(AINotificationDelivery).where(AINotificationDelivery.message_id == open_message_id)
        )
    ).scalars().first()
    ctx = dict((deliv.card_context if deliv else None) or {})
    ctx.setdefault("entity_type", "defect")
    ctx.setdefault("entity_id", str(updated_defect.id))
    ctx.setdefault("display_num", updated_defect.defect_num or str(updated_defect.id)[:8])
    ctx.setdefault("title", updated_defect.title)
    ctx["status_label"] = target_status
    ctx.setdefault("priority", updated_defect.severity)
    note = f"{user.full_name or user.username} 已在飞书变更为「{target_status}」"
    updated_card = build_task_assigned_card(**ctx, actioned_note=note)

    if deliv:
        deliv.status = "actioned"
        deliv.card_context = ctx
    await db.commit()
    await publish_pending_events(pending_events)

    client = await load_tenant_feishu_client(db, user.tenant_id)
    if client and open_message_id:
        asyncio.create_task(client.patch_card(open_message_id, updated_card))

    return {"toast": {"type": "success", "content": f"已将缺陷状态更新为「{target_status}」"}}


async def _handle_self_healing_decision_card(
    db: AsyncSession,
    user: User,
    action_val: dict[str, Any],
    open_message_id: str,
) -> dict[str, Any]:
    try:
        attempt_id = uuid.UUID(str(action_val.get("attempt_id")))
    except Exception:
        return {"toast": {"type": "error", "content": "自愈记录 ID 非法"}}

    decision = str(action_val.get("decision") or "rejected")
    attempt = (
        await db.execute(
            select(SelfHealingAttempt).where(
                SelfHealingAttempt.id == attempt_id,
                SelfHealingAttempt.tenant_id == user.tenant_id,
            )
        )
    ).scalars().first()
    if attempt is None:
        return {"toast": {"type": "error", "content": "自愈尝试记录不存在"}}
    if attempt.status in ("applied", "rejected"):
        return {"toast": {"type": "info", "content": f"该补丁已处于终态: {attempt.status}"}}

    from app.modules.ai_platform.adapters.recipient_resolver import RecipientResolver

    owners = await RecipientResolver.resolve_self_healing_recipients(db, attempt)
    if not user.is_superuser and owners and all(o.id != user.id for o in owners):
        return {"toast": {"type": "error", "content": "仅该执行任务的责任人或管理员可审批自愈补丁"}}

    attempt.status = "applied" if decision == "accepted" else "rejected"
    db.add(
        AiPatchDecision(
            tenant_id=user.tenant_id,
            attempt_id=attempt.id,
            patch_key=f"feishu:{attempt.id}",
            decision=decision,
            decided_by_id=user.id,
        )
    )

    deliv = (
        await db.execute(
            select(AINotificationDelivery).where(AINotificationDelivery.message_id == open_message_id)
        )
    ).scalars().first()
    ctx = dict((deliv.card_context if deliv else None) or {})
    ctx.setdefault("attempt_id", str(attempt.id))
    ctx.setdefault("execution_id", str(attempt.execution_id))
    ctx.setdefault("scenario_or_plan_name", f"Execution {str(attempt.execution_id)[:8]}")
    ctx.setdefault("failure_type", attempt.failure_type)
    ctx.setdefault("patch_summary_md", "已由飞书私聊完成人工裁决。")
    label = "已采纳自愈补丁" if decision == "accepted" else "已拒绝自愈补丁"
    note = f"{label}（审批人：{user.full_name or user.username}）"
    updated_card = build_self_healing_approval_card(**ctx, decision_note=note)

    if deliv:
        deliv.status = "actioned"
    await db.commit()

    client = await load_tenant_feishu_client(db, user.tenant_id)
    if client and open_message_id:
        asyncio.create_task(client.patch_card(open_message_id, updated_card))

    return {"toast": {"type": "success", "content": note}}


# ===================== 入站聊天消息路由（/cc、/ai、1v1 私聊流式回复） =====================


async def dispatch_feishu_inbound_message(
    tenant_id: uuid.UUID,
    raw_event: dict[str, Any],
) -> None:
    """处理飞书 `im.message.receive_v1` 事件"""
    header = raw_event.get("header") or {}
    event_id = str(header.get("event_id") or "")
    ev = raw_event.get("event") or {}
    sender = (ev.get("sender") or {}).get("sender_id") or {}
    open_id = str(sender.get("open_id") or "")
    msg = ev.get("message") or {}
    chat_id = str(msg.get("chat_id") or "")
    chat_type = str(msg.get("chat_type") or "p2p")  # "p2p" | "group"
    message_id = str(msg.get("message_id") or "")
    msg_type = str(msg.get("message_type") or "text")

    raw_content = msg.get("content") or "{}"
    try:
        content_obj = json.loads(raw_content) if isinstance(raw_content, str) else raw_content
    except Exception:
        content_obj = {}
    text = str(content_obj.get("text") or "").strip()
    # 剥离飞书 @_user_1 占位符
    import re

    clean_text = re.sub(r"@_user_\d+\s*", "", text).strip()

    async with async_session_factory() as db:
        ev_rec = await _claim_idempotent_event(
            db,
            tenant_id=tenant_id,
            event_id=event_id,
            event_type="im.message.receive_v1",
            open_id=open_id,
            chat_id=chat_id,
            message_id=message_id,
            payload_summary={"chat_type": chat_type, "msg_type": msg_type, "text_preview": clean_text[:80]},
        )
        if ev_rec is None:
            return

        client = await load_tenant_feishu_client(db, tenant_id)
        if client is None:
            return

        user = await resolve_bound_user_by_open_id(db, tenant_id, open_id)
        if user is None:
            if chat_type == "p2p" and open_id:
                await client.send_private_text(
                    open_id,
                    "您好，您的飞书账号尚未与 NovaDev 平台账号绑定，请联系管理员在「系统配置 -> 飞书集成」完成绑定。",
                )
            ev_rec.handled = True
            ev_rec.result = "unbound"
            await db.commit()
            return

        ev_rec.user_id = user.id
        event_ctx = {
            "open_id": open_id,
            "chat_id": chat_id,
            "chat_type": chat_type,
            "message_id": message_id,
            "thread_id": msg.get("thread_id"),
            "msg_type": msg_type,
            "content_obj": content_obj,
            "text": clean_text,
        }

        # 优先级 1：/cc 或 @cc Claude 会话台 命令/会话（剥离前缀再下发）
        if clean_text.lower().startswith(("/cc", "@cc")) and _CLAUDE_CHAT_HANDLER is not None:
            event_ctx["text"] = clean_text[3:].strip()
            handled = await _CLAUDE_CHAT_HANDLER(db, user, event_ctx)
            if handled:
                ev_rec.handled = True
                ev_rec.result = "claude_handled"
                await db.commit()
                return

        # 优先级 2：内置快速对话助手（/ai、@ai 或 1v1 私聊直接提问）
        is_ai_prefix = clean_text.lower().startswith(("/ai ", "@ai ", "@助手 "))
        if is_ai_prefix:
            clean_text = clean_text.split(" ", 1)[1].strip()
            event_ctx["text"] = clean_text

        if not clean_text:
            ev_rec.handled = True
            ev_rec.result = "empty"
            await db.commit()
            return

        if chat_type != "p2p" and not is_ai_prefix and "@_user_" not in text:
            # 群聊未 @机器人 且无 /ai 前缀则忽略
            ev_rec.handled = True
            ev_rec.result = "group_ignored"
            await db.commit()
            return

        if _ASSISTANT_CHAT_HANDLER is not None:
            handled = await _ASSISTANT_CHAT_HANDLER(db, user, event_ctx)
            if handled:
                ev_rec.handled = True
                ev_rec.result = "assistant_engine_handled"
                await db.commit()
                return

        # 默认快速流式回答（发蓝卡受理 -> 2s 节流 Patch -> 绿卡完成）
        ev_rec.handled = True
        ev_rec.result = "quick_stream_started"
        await db.commit()
        asyncio.create_task(_stream_quick_feishu_answer(client, user, event_ctx))


async def _stream_quick_feishu_answer(client, user: User, event_ctx: dict[str, Any]) -> None:
    actor_name = user.full_name or user.username
    ack_card = build_ai_streaming_reply_card(
        title="🤖 NovaDev 助手 · 处理中",
        actor_name=actor_name,
        status="running",
        markdown_body="已受理提问，正在检索数据并生成回答…",
    )
    try:
        if event_ctx["chat_type"] == "p2p":
            reply_msg_id = await client.send_private_card(event_ctx["open_id"], ack_card)
        else:
            reply_msg_id = await client.reply_card(event_ctx["message_id"], ack_card)
    except Exception as exc:
        logger.error("飞书发送受理蓝卡失败: %s", exc)
        return

    buf: list[str] = []
    last_patch = time.monotonic()
    try:
        async for piece in ai_service.stream_text(
            messages=[
                {"role": "system", "content": "你是 NovaDev 企业级智能研发助手，回答简洁准确。"},
                {"role": "user", "content": event_ctx["text"]},
            ],
            user_id=user.id,
            tenant_id=user.tenant_id,
            source="feishu_quick_chat",
        ):
            buf.append(piece)
            now = time.monotonic()
            if now - last_patch >= 2.0:
                last_patch = now
                await client.patch_card(
                    reply_msg_id,
                    build_ai_streaming_reply_card(
                        title="🤖 NovaDev 助手 · 生成中",
                        actor_name=actor_name,
                        status="running",
                        markdown_body="".join(buf),
                    ),
                )

        final_text = "".join(buf).strip() or "（无输出内容）"
        await client.patch_card(
            reply_msg_id,
            build_ai_streaming_reply_card(
                title="🤖 NovaDev 助手",
                actor_name=actor_name,
                status="done",
                markdown_body=final_text,
            ),
        )
    except Exception as exc:
        await client.patch_card(
            reply_msg_id,
            build_ai_streaming_reply_card(
                title="🤖 NovaDev 助手 · 执行异常",
                actor_name=actor_name,
                status="failed",
                markdown_body=f"请求处理失败：{exc}",
            ),
        )
