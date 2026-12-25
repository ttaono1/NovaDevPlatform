"""
接口自动化测试模块入口（api_testing）

统一收拢全部 17 组接口测试路由、执行失败一键转缺陷桥接、`ExecutionProvider` 门面，
并向 `infra` 仪表盘与 `config_center` 注册插件卡片/配置分区。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.core.module_registry import ModuleManifest


def _register_routes(api_router: APIRouter) -> None:
    from app.modules.api_testing.api import register_api_testing_routes

    register_api_testing_routes(api_router)


def _register_dashboard_providers() -> None:
    from app.modules.api_testing.facade import get_today_execution_stats
    from app.modules.infra.dashboard_registry import DashboardWidgetProvider, register_dashboard_provider

    register_dashboard_provider(
        DashboardWidgetProvider(
            code="api_testing.today_executions",
            module_code="api_testing",
            title="接口自动化执行概览",
            order=30,
            fetch=get_today_execution_stats,
        )
    )


def _register_config_sections() -> list[dict[str, Any]]:
    return [
        {
            "key": "api-test-settings",
            "module_code": "api_testing",
            "title": "接口测试配置",
            "route": "/api-test/settings",
            "permission": "api:asset:view",
            "order": 60,
        }
    ]


def _register_ai_adapters() -> None:
    from app.modules.api_testing.ai_adapter import register_api_testing_ai_adapters

    register_api_testing_ai_adapters()


MODULE_MANIFEST = ModuleManifest(
    code="api_testing",
    name="接口自动化测试",
    version="1.0.0",
    required=False,
    depends_on=("infra", "iam"),
    optional_depends_on=("projects", "work_items", "notification_center", "ai_platform"),
    register_routes=_register_routes,
    register_ai_adapters=_register_ai_adapters,
    register_dashboard_providers=_register_dashboard_providers,
    register_config_sections=_register_config_sections,
)

__all__ = ["MODULE_MANIFEST"]
