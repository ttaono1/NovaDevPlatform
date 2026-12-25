"""
UI 自动化与视觉比对模块入口（ui_testing）

统一收拢 4 组 UI 路由（ai/ui-test、ui-elements、ui-comparison、ui-automation）及 2 项定时任务
（孤儿任务回收、截图产物清理）；当 ENABLED_MODULES 关闭 ui_testing 时，路由与定时任务同步卸载。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.core.module_registry import ModuleManifest


def _register_routes(api_router: APIRouter) -> None:
    from app.modules.ui_testing.api import register_ui_testing_routes

    register_ui_testing_routes(api_router)


def _register_schedulers(scheduler_svc: Any) -> None:
    from app.modules.ui_testing.jobs import (
        cleanup_ui_artifacts_job,
        sweep_ui_automation_orphans_job,
    )

    scheduler_svc.scheduler.add_job(
        sweep_ui_automation_orphans_job,
        trigger="cron",
        minute="*/5",
        id="system_ui_automation_orphan_sweep",
        replace_existing=True,
    )
    scheduler_svc.scheduler.add_job(
        cleanup_ui_artifacts_job,
        trigger="cron",
        hour=4,
        minute=0,
        id="system_ui_artifacts_cleanup",
        replace_existing=True,
    )


MODULE_MANIFEST = ModuleManifest(
    code="ui_testing",
    name="UI 自动化与视觉比对",
    version="1.0.0",
    required=False,
    depends_on=("infra", "iam"),
    optional_depends_on=("projects", "work_items", "ai_platform"),
    register_routes=_register_routes,
    register_schedulers=_register_schedulers,
)

__all__ = ["MODULE_MANIFEST"]
