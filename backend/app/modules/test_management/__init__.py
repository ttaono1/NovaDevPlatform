"""
测试管理模块入口（test_management）

收拢用例库、测试套件、需求文档、AI 用例生成/评审及测试报告 AI 总结 7 组路由，
并向 `infra` 仪表盘注册用例统计卡片 Provider。
"""

from __future__ import annotations

from fastapi import APIRouter

from app.core.module_registry import ModuleManifest


def _register_routes(api_router: APIRouter) -> None:
    from app.modules.test_management.api import register_test_management_routes

    register_test_management_routes(api_router)


def _register_dashboard_providers() -> None:
    from app.modules.infra.dashboard_registry import DashboardWidgetProvider, register_dashboard_provider
    from app.modules.test_management.facade import get_test_case_stats

    register_dashboard_provider(
        DashboardWidgetProvider(
            code="test_management.cases_overview",
            module_code="test_management",
            title="测试用例资产概览",
            order=20,
            fetch=get_test_case_stats,
        )
    )


def _register_ai_adapters() -> None:
    from app.modules.test_management.ai_adapter import register_test_management_ai_adapters

    register_test_management_ai_adapters()


def _register_events(bus) -> None:
    from app.modules.test_management.events import register_test_management_events

    register_test_management_events(bus)


MODULE_MANIFEST = ModuleManifest(
    code="test_management",
    name="测试管理",
    version="1.0.0",
    required=False,
    depends_on=("infra", "iam"),
    optional_depends_on=("projects", "work_items", "ai_platform"),
    register_routes=_register_routes,
    register_events=_register_events,
    register_ai_adapters=_register_ai_adapters,
    register_dashboard_providers=_register_dashboard_providers,
)

__all__ = ["MODULE_MANIFEST"]
