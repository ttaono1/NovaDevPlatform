"""
独立单实例后台守护进程（`ai-worker`）
启动方式：`python -m app.worker_main`（对应 `AI_WORKER_ROLE=worker`）

与 `main.py` 共用同一套 `ModuleRegistry`，按 `ENABLED_MODULES` 装配：
- 仅运行已启用模块的后台常驻协程（`register_worker_loops`）、事件订阅与定时调度器；
- 关闭 `work_items` 时，Worker 不注册缺陷 `ReminderSourceProvider` 与缺陷定时汇总任务，绝不扫描缺陷表；
- 停机时优雅关闭调度器、飞书 WS 与 `EventBus` 在途任务。
"""

from __future__ import annotations

import asyncio
import logging
import signal
from typing import Awaitable, Callable

import app.models  # noqa: F401  ORM 元数据始终全量注册
from app.core.config import settings
from app.core.crypto import install_log_redaction
from app.core.database import init_db
from app.core.event_bus import event_bus
from app.core.module_registry import module_registry
from app.core.redis import redis_manager
from app.modules.registry_bootstrap import register_all_modules

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - [novadev-worker] - %(name)s - %(levelname)s - %(message)s",
)
install_log_redaction()
logger = logging.getLogger(__name__)

_EXTRA_WORKER_LOOPS: list[Callable[[asyncio.Event], Awaitable[None]]] = []


def register_background_worker_loop(fn: Callable[[asyncio.Event], Awaitable[None]]) -> None:
    _EXTRA_WORKER_LOOPS.append(fn)


def bootstrap_worker_loops(*, enabled_modules: str | None = None, reset_registry: bool = False):
    """装配 Worker 运行时并返回应启动的常驻协程列表（便于单测直接验证开关隔离）"""
    register_all_modules(enabled_modules=enabled_modules, reset=reset_registry)
    return module_registry.bootstrap_worker()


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

    registered_loops = bootstrap_worker_loops()

    from app.services.scheduler import scheduler_service

    try:
        await scheduler_service.start()
        logger.info("✅ APScheduler started inside ai-worker.")
    except Exception as exc:
        logger.warning("APScheduler 启动异常: %s", exc)

    tasks: list[asyncio.Task] = []
    for name, loop_fn in registered_loops:
        tasks.append(asyncio.create_task(loop_fn(stop_event), name=name))
    for idx, extra_fn in enumerate(_EXTRA_WORKER_LOOPS):
        tasks.append(asyncio.create_task(extra_fn(stop_event), name=f"extra_worker_{idx}"))

    await stop_event.wait()
    logger.info("👋 Stopping ai-worker...")
    await event_bus.drain(timeout=5.0)
    await scheduler_service.shutdown()
    if module_registry.is_enabled("ai_platform"):
        try:
            from app.modules.ai_platform.im.feishu_ws_runner import feishu_ws_manager

            await feishu_ws_manager.shutdown()
        except Exception as exc:
            logger.warning("Feishu WS shutdown error: %s", exc)
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    await redis_manager.close()


if __name__ == "__main__":
    asyncio.run(main())
