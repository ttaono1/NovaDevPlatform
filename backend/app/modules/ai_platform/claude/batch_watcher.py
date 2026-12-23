"""
Claude 批量派发后台守护 Watcher（运行于独立 `ai-worker` 容器）

对齐 V3 方案 §6.2 硬约束：
1. 每 3 秒扫描处于 `queued` / `running` 状态的 `AIClaudeBatchTask`；
2. 对已完成的 Run，**必须先确认该会话在 HostAgentHub 上的进程级 `backgroundTasks` 已清空**（防止后台子 Agent 仍在跑就误判成功）；
3. 终态自动执行幂等回写（`commented=True`）并向批次创建人推送飞书 1v1 私聊通知卡片。
"""

from __future__ import annotations

import asyncio
import logging
from sqlalchemy import select

from app.core.database import async_session_factory
from app.models.user import User
from app.modules.ai_platform.adapters.recipient_resolver import send_targeted_private_notification
from app.modules.ai_platform.claude.batch_service import (
    try_advance_batch_task,
    writeback_batch_item_comment_idempotent,
)
from app.modules.ai_platform.host.hub import host_agent_hub
from app.modules.ai_platform.im.cards import build_ai_streaming_reply_card
from app.modules.ai_platform.models.claude import (
    AIClaudeBatchItem,
    AIClaudeBatchTask,
    AIClaudeRun,
)

logger = logging.getLogger(__name__)


async def scan_batch_tasks_once() -> int:
    processed = 0
    async with async_session_factory() as db:
        batches = list(
            (
                await db.execute(
                    select(AIClaudeBatchTask).where(AIClaudeBatchTask.status.in_(["queued", "running"]))
                )
            ).scalars().all()
        )
        for batch in batches:
            if batch.active_run_id is None:
                await try_advance_batch_task(db, batch.id)
                processed += 1
                continue

            run = (
                await db.execute(select(AIClaudeRun).where(AIClaudeRun.id == batch.active_run_id))
            ).scalars().first()
            if run is None or run.status in ("queued", "running"):
                continue

            # 硬约束：跨容器检查该会话是否仍有未结束的进程级 backgroundTasks
            if batch.session_id and await host_agent_hub.get_session_background_tasks_async(str(batch.session_id)):
                continue

            # 本轮 Run 已彻底收敛，更新归属该 Run 的明细项
            run_items = list(
                (
                    await db.execute(
                        select(AIClaudeBatchItem).where(
                            AIClaudeBatchItem.batch_task_id == batch.id,
                            AIClaudeBatchItem.run_id == run.id,
                        )
                    )
                ).scalars().all()
            )
            ok = run.status == "completed"
            summary = (run.result_text or "").strip() or (run.error_message or f"执行结束({run.status})")
            for it in run_items:
                it.status = "succeeded" if ok else "failed"
                if not ok:
                    it.error_message = (run.error_message or "Run failed")[:480]
                await writeback_batch_item_comment_idempotent(db, batch.creator_id, it, summary)

            batch.active_run_id = None
            await db.commit()

            # 若为 per_item 且还有剩余 queued 项，继续推下一项；否则结算整批终态并通知创建人
            all_items = list(
                (
                    await db.execute(
                        select(AIClaudeBatchItem).where(AIClaudeBatchItem.batch_task_id == batch.id)
                    )
                ).scalars().all()
            )
            has_queued = any(i.status == "queued" for i in all_items)
            batch.succeeded_items = sum(1 for i in all_items if i.status == "succeeded")
            batch.failed_items = sum(1 for i in all_items if i.status == "failed")

            if has_queued:
                await db.commit()
                await try_advance_batch_task(db, batch.id)
            else:
                if batch.failed_items == 0:
                    batch.status = "succeeded"
                elif batch.succeeded_items > 0:
                    batch.status = "partial"
                else:
                    batch.status = "failed"
                await db.commit()
                await _notify_batch_creator(db, batch, summary)
            processed += 1
    return processed


async def _notify_batch_creator(db, batch: AIClaudeBatchTask, summary: str) -> None:
    try:
        creator = (await db.execute(select(User).where(User.id == batch.creator_id))).scalars().first()
        if creator is None:
            return
        card = build_ai_streaming_reply_card(
            title=f"🛠 Claude 批量派发完成（{batch.status}）",
            actor_name=creator.full_name or creator.username,
            status="done" if batch.status == "succeeded" else "failed",
            markdown_body=(
                f"- 总计 **{batch.total_items}** 项 | 成功 **{batch.succeeded_items}** | 失败 **{batch.failed_items}**\n"
                f"- 策略：`{batch.strategy}`\n\n"
                f"**最新执行摘要：**\n{summary[:800]}"
            ),
        )
        await send_targeted_private_notification(
            db,
            tenant_id=batch.tenant_id,
            recipients=[creator],
            actor_id=None,
            event_category="claude_batch_done",
            title=f"Claude 批量任务完成 ({batch.succeeded_items}/{batch.total_items})",
            summary_text=f"状态: {batch.status}",
            card=card,
            ref_type="claude_batch",
            ref_id=str(batch.id),
        )
    except Exception as exc:
        logger.debug("批量派发飞书私聊通知跳过: %s", exc)


async def batch_watcher_loop(stop_event: asyncio.Event) -> None:
    logger.info("🚀 Claude BatchWatcher started (3s poll)")
    while not stop_event.is_set():
        try:
            await scan_batch_tasks_once()
        except Exception as exc:
            logger.warning("Claude BatchWatcher 扫描异常: %s", exc)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=3.0)
        except asyncio.TimeoutError:
            pass
