"""
项目管理域模块入口（projects）

挂载 `/projects` 与 `/versions` 路由，并向 `infra` 仪表盘注册项目/版本概览卡片 Provider。
"""

from __future__ import annotations

from fastapi import APIRouter

from app.core.module_registry import ModuleManifest


def _register_routes(api_router: APIRouter) -> None:
    from app.modules.projects.api import register_projects_routes

    register_projects_routes(api_router)


def _register_dashboard_providers() -> None:
    from app.modules.infra.dashboard_registry import DashboardWidgetProvider, register_dashboard_provider
    from app.modules.projects.facade import get_project_dashboard_stats

    register_dashboard_provider(
        DashboardWidgetProvider(
            code="projects.overview",
            module_code="projects",
            title="项目与版本概览",
            order=10,
            fetch=get_project_dashboard_stats,
        )
    )


def _register_ai_adapters() -> None:
    from app.modules.projects.ai_adapter import register_projects_ai_adapters

    register_projects_ai_adapters()


MODULE_MANIFEST = ModuleManifest(
    code="projects",
    name="项目管理",
    version="1.0.0",
    required=False,
    depends_on=("infra", "iam"),
    optional_depends_on=("config_center", "notification_center", "ai_platform"),
    register_routes=_register_routes,
    register_ai_adapters=_register_ai_adapters,
    register_dashboard_providers=_register_dashboard_providers,
)

__all__ = ["MODULE_MANIFEST"]
