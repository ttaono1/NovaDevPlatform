"""
工作项域模块入口（work_items — 一期缺陷独立模块化）

暴露标准 MODULE_MANIFEST，所有钩子采用延迟导入，确保单独导入 models/schemas 时零循环依赖：
- register_routes：/api/v1/defects 与 /api/v1/defects/config（0 破坏保留既有 URL）
- register_events：缺陷生命周期事件订阅 + 向 notification_center 注册缺陷 ReminderSourceProvider
- register_ai_adapters：向 ai_platform.domain_registry 自主注册 DEFECT_PROVIDER 与 DEFECT_KB_PROVIDER
- register_schedulers：自注册每日缺陷待办汇总定时任务（从 services/scheduler.py 解耦）
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.core.module_registry import ModuleManifest


def _register_routes(api_router: APIRouter) -> None:
    from app.modules.work_items.defects.api import config_router, defects_router
    from app.modules.work_items.requirements.api import router as requirements_router
    from app.modules.work_items.shared.attachments_api import router as attachments_router
    from app.modules.work_items.tasks.api import router as tasks_router

    api_router.include_router(defects_router, prefix="/defects", tags=["Defects"])
    api_router.include_router(config_router, prefix="/defects/config", tags=["Defect Config"])
    api_router.include_router(requirements_router, prefix="/requirements", tags=["Requirements"])
    api_router.include_router(tasks_router, prefix="/tasks", tags=["Tasks"])
    api_router.include_router(attachments_router, prefix="/work-items", tags=["Work Items Shared"])


def _register_events(bus: Any) -> None:
    from app.modules.notification_center.facade import register_reminder_source
    from app.modules.notification_center.types import ReminderSourceProvider
    from app.modules.work_items.events import register_work_item_events
    from app.modules.work_items.facade import fetch_due_reminder_items, fetch_open_digest_items

    register_work_item_events(bus)
    register_reminder_source(
        ReminderSourceProvider(
            source_code="work_items.defects",
            fetch_due_items=fetch_due_reminder_items,
            fetch_open_digest_items=fetch_open_digest_items,
        )
    )


def _register_ai_adapters() -> None:
    from app.modules.work_items.ai_adapter import register_work_items_ai_adapters

    register_work_items_ai_adapters()


def _register_schedulers(scheduler_svc: Any) -> None:
    from app.modules.work_items.defects.notifications import check_and_send_defect_summaries_job

    scheduler_svc.scheduler.add_job(
        check_and_send_defect_summaries_job,
        trigger="cron",
        minute="*",
        id="system_defect_todo_check",
        replace_existing=True,
    )


def _register_dashboard_providers() -> None:
    from app.modules.infra.dashboard_registry import DashboardWidgetProvider, register_dashboard_provider
    from app.modules.work_items.facade import get_defect_dashboard_stats

    register_dashboard_provider(
        DashboardWidgetProvider(
            code="work_items.defects_overview",
            module_code="work_items",
            title="缺陷待办概览",
            order=15,
            fetch=get_defect_dashboard_stats,
        )
    )


def _register_config_sections() -> list[dict[str, Any]]:
    return [
        {
            "key": "defect-config",
            "module_code": "work_items",
            "title": "缺陷工作流与字段配置",
            "route": "/defects/config",
            "permission": "defect:config:view",
            "order": 50,
        }
    ]


MODULE_MANIFEST = ModuleManifest(
    code="work_items",
    name="工作项与缺陷管理",
    version="1.0.0",
    required=False,
    depends_on=("infra", "iam"),
    optional_depends_on=("config_center", "notification_center", "projects", "ai_platform"),
    register_routes=_register_routes,
    register_events=_register_events,
    register_ai_adapters=_register_ai_adapters,
    register_schedulers=_register_schedulers,
    register_dashboard_providers=_register_dashboard_providers,
    register_config_sections=_register_config_sections,
)

__all__ = ["MODULE_MANIFEST"]
