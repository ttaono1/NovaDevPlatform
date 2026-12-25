"""L0-C 独立通知中心（严守零反向导入 ai_platform / L1 业务域红线）"""

from __future__ import annotations

from fastapi import APIRouter

from app.core.module_registry import ModuleManifest
from app.modules.notification_center.facade import (
    notification_center,
    register_channel_provider,
    register_reminder_source,
)


def _register_routes(api_router: APIRouter) -> None:
    from app.modules.notification_center.api import router as notif_router

    api_router.include_router(notif_router, prefix="/notifications", tags=["Notifications"])


def _register_schedulers(scheduler_svc) -> None:
    from app.modules.notification_center.jobs import cleanup_old_notifications_job

    scheduler_svc.scheduler.add_job(
        cleanup_old_notifications_job,
        trigger="cron",
        hour=3,
        minute=0,
        id="system_notification_cleanup",
        replace_existing=True,
    )


MODULE_MANIFEST = ModuleManifest(
    code="notification_center",
    name="通知中心",
    version="1.0.0",
    required=True,
    depends_on=("infra", "iam", "config_center"),
    register_routes=_register_routes,
    register_schedulers=_register_schedulers,
)

__all__ = [
    "MODULE_MANIFEST",
    "notification_center",
    "register_channel_provider",
    "register_reminder_source",
]
