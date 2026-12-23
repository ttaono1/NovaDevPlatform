"""
独立单实例后台守护进程（`ai-worker`）
启动方式：`python -m app.worker_main`（对应 `AI_WORKER_ROLE=worker`）

承载所有必须全局单实例运行的常驻任务：
1. 飞书自建应用 WebSocket 长连接守护（`feishu_ws_manager` + Redis 租约锁）
2. 每 15 分钟临近到期与逾期任务 1v1 私聊扫描（`run_due_reminders_scan`）
3. 每分钟检查东八区 `daily_digest_time` 推送每日个人任务状态私聊汇总（`run_daily_personal_digest`）
4. 可扩展后台协程注册表（供 Step 5 Claude 会话台 批量任务 `BatchWatcher` 无缝挂载）
"""

from __future__ import annotations

import asyncio
import logging
import signal
from typing import Awaitable, Callable

from app.core.config import settings
from app.core.crypto import install_log_redaction
from app.core.database import init_db
from app.core.redis import redis_manager
from app.modules.ai_platform.im.feishu_ws_runner import feishu_ws_manager
from app.modules.ai_platform.im.reminders import (
    run_daily_personal_digest,
    run_due_reminders_scan,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - [novadev-worker] - %(name)s - %(levelname)s - %(message)s",
)
install_log_redaction()
from app.domains.ai_adapters import register_novadev_ai_domains

register_novadev_ai_domains()
logger = logging.getLogger(__name__)

_EXTRA_WORKER_LOOPS: list[Callable[[asyncio.Event], Awaitable[None]]] = []


def register_background_worker_loop(fn: Callable[[asyncio.Event], Awaitable[None]]) -> None:
    _EXTRA_WORKER_LOOPS.append(fn)


async def _due_reminder_loop(stop_event: asyncio.Event) -> None:
    while not stop_event.is_set():
        try:
            sent = await run_due_reminders_scan()
            if sent:
                logger.info("📌 本轮临近到期/逾期 1v1 私聊推送完成: %d 条", sent)
        except Exception as exc:
            logger.warning("逾期提醒扫描异常: %s", exc)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=900.0)  # 15 分钟
        except asyncio.TimeoutError:
            pass


async def _daily_digest_loop(stop_event: asyncio.Event) -> None:
    while not stop_event.is_set():
        try:
            sent = await run_daily_personal_digest(force=False)
            if sent:
                logger.info("📊 今日个人任务状态私聊汇总推送完成: %d 人", sent)
        except Exception as exc:
            logger.warning("每日汇总巡检异常: %s", exc)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=60.0)  # 每分钟校准 HH:MM
        except asyncio.TimeoutError:
            pass


async def main() -> None:
    logger.info("🚀 Starting NovaDev Standalone ai-worker (%s)", settings.environment)
    await init_db()

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    # 显式注册飞书 /ai、/cc 路由及卡片审批回调处理器，并启动平台定时调度器
    try:
        import app.modules.ai_platform.assistant.engine  # noqa: F401
        import app.modules.ai_platform.claude.runtime  # noqa: F401
    except Exception as exc:
        logger.warning("飞书 AI 处理器模块注册失败: %s", exc)

    from app.services.scheduler import scheduler_service

    try:
        await scheduler_service.start()
        logger.info("✅ APScheduler started inside ai-worker.")
    except Exception as exc:
        logger.warning("APScheduler 启动异常: %s", exc)

    # 显式挂载 Claude批量派发后台 Watcher（避免 python -m app.worker_main 的 __main__ 双模块导入导致注册丢失）
    tasks = [
        asyncio.create_task(feishu_ws_manager.run_forever(), name="feishu_ws"),
        asyncio.create_task(_due_reminder_loop(stop_event), name="due_reminders"),
        asyncio.create_task(_daily_digest_loop(stop_event), name="daily_digest"),
    ]
    try:
        from app.modules.ai_platform.claude.batch_watcher import batch_watcher_loop

        tasks.append(asyncio.create_task(batch_watcher_loop(stop_event), name="claude_batch_watcher"))
    except Exception as exc:
        logger.warning("Claude BatchWatcher 挂载失败: %s", exc)
    try:
        from app.modules.ai_platform.governance.cli_audit_sync import terminal_cli_audit_sync_loop

        tasks.append(asyncio.create_task(terminal_cli_audit_sync_loop(stop_event), name="terminal_cli_audit_sync"))
    except Exception as exc:
        logger.warning("终端 CLI 审计同步协程挂载失败: %s", exc)
    try:
        from app.modules.ai_platform.claude.runtime import expire_stale_claude_approvals_loop

        tasks.append(asyncio.create_task(expire_stale_claude_approvals_loop(stop_event), name="approval_expiry_guard"))
    except Exception as exc:
        logger.warning("审批超时兜底协程挂载失败: %s", exc)
    try:
        from app.modules.ai_platform.claude.reconcile import claude_reconcile_loop

        tasks.append(asyncio.create_task(claude_reconcile_loop(stop_event), name="claude_reconcile_loop"))
    except Exception as exc:
        logger.warning("Claude 崩溃对账协程挂载失败: %s", exc)
    for idx, extra_fn in enumerate(_EXTRA_WORKER_LOOPS):
        tasks.append(asyncio.create_task(extra_fn(stop_event), name=f"extra_worker_{idx}"))

    await stop_event.wait()
    logger.info("👋 Stopping ai-worker...")
    await scheduler_service.shutdown()
    await feishu_ws_manager.shutdown()
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    await redis_manager.close()


if __name__ == "__main__":
    asyncio.run(main())
