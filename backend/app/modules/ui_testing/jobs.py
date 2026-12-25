"""
UI 自动化域定时任务（从 services/scheduler.py 解耦至 ui_testing 模块自注册）

当 ENABLED_MODULES 关闭 ui_testing 时，这些调度任务不会注册也不会触发。
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


async def sweep_ui_automation_orphans_job() -> int:
    """回收 UI 自动化任务队列里长时间未 ACK 的孤儿消息"""
    try:
        from app.modules.ui_testing.automation.queue import sweep_orphans

        cleaned = await sweep_orphans()
        if cleaned:
            logger.warning("🧹 UI automation orphan sweep: cleaned %s stale message(s)", cleaned)
        return int(cleaned or 0)
    except Exception as exc:
        logger.error("❌ UI automation orphan sweep failed: %s", exc)
        return 0


async def cleanup_ui_artifacts_job(retention_days: int = 30) -> int:
    """清理超过保留期（默认 30 天）的 UI 自动化截图目录"""
    try:
        from app.modules.ui_testing.automation.artifacts import cleanup_ui_artifacts

        removed = await cleanup_ui_artifacts(retention_days=retention_days)
        if removed:
            logger.info("🗑️ UI artifacts cleanup: removed %s expired execution folder(s)", removed)
        return int(removed or 0)
    except Exception as exc:
        logger.error("❌ UI artifacts cleanup failed: %s", exc)
        return 0


__all__ = ["sweep_ui_automation_orphans_job", "cleanup_ui_artifacts_job"]
