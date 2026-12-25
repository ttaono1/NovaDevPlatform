"""
通知中心定时任务（从 services/scheduler.py 解耦至 notification_center 自注册）
"""

from __future__ import annotations

import logging

from app.core.database import async_session_factory

logger = logging.getLogger(__name__)


async def cleanup_old_notifications_job(days: int = 30) -> int:
    """清理 N 天前已读的站内通知"""
    try:
        from app.services.in_app_notification_service import InAppNotificationService

        async with async_session_factory() as db:
            count = await InAppNotificationService.cleanup_old_notifications(db, days=days)
            await db.commit()
            if count > 0:
                logger.info("🗑️ Cleaned up %s old in-app notifications", count)
            return int(count or 0)
    except Exception as exc:
        logger.error("❌ Notification cleanup failed: %s", exc)
        return 0


__all__ = ["cleanup_old_notifications_job"]
