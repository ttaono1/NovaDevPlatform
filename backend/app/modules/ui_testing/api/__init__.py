"""
UI 自动化与视觉比对路由聚合入口

统一收口 4 组 UI 域路由，100% 保持原前缀不变：
- `/ai/ui-test`       AI-UI 自动化任务
- `/ui-elements`      UI 元素库
- `/ui-comparison`    Figma 设计稿采集与 UI 视觉比对
- `/ui-automation`    多端 UI 自动化 Agent/设备/Worker 回调（复用 ui_automation 子引擎）
"""

from __future__ import annotations

from fastapi import APIRouter


def register_ui_testing_routes(api_router: APIRouter) -> None:
    from app.modules.ui_testing.automation import api as ui_automation_api
    from app.modules.ui_testing.api import ui_comparison, ui_elements, ui_test

    api_router.include_router(ui_test.router, prefix="/ai/ui-test", tags=["AI UI Test"])
    api_router.include_router(ui_elements.router, prefix="/ui-elements", tags=["UI-Elements"])
    api_router.include_router(ui_comparison.router, prefix="/ui-comparison", tags=["UI Comparison"])
    api_router.include_router(ui_automation_api.router, prefix="/ui-automation", tags=["UI Automation"])


__all__ = ["register_ui_testing_routes"]
