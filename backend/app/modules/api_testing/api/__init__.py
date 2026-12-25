"""
接口自动化测试路由聚合入口（api_testing）

统一挂载全部 17 组接口测试路由 + 执行失败一键转缺陷桥接路由，100% 保持原前缀不变。
"""

from __future__ import annotations

from fastapi import APIRouter


def register_api_testing_routes(api_router: APIRouter) -> None:
    from app.modules.api_testing.api import (
        ai_api_generate,
        ai_scenario_generate,
        api_asset,
        api_documents,
        api_preset_scripts,
        api_sync,
        certificates,
        defect_bridge,
        environments,
        execution,
        generation_config_rules,
        project_generation_config,
        scheduled_tasks,
        test_files,
        test_plans,
        test_scenarios,
        test_steps,
        test_suites,
    )

    api_router.include_router(api_asset.router, prefix="/api-assets", tags=["API Assets"])
    api_router.include_router(api_preset_scripts.router, prefix="/api-preset-scripts", tags=["API Preset Scripts"])
    api_router.include_router(api_sync.router, prefix="/api-sync", tags=["API Sync"])
    api_router.include_router(api_documents.router, prefix="/api-documents", tags=["API Documents"])
    api_router.include_router(ai_api_generate.router, prefix="/ai-api-generate", tags=["AI API Generate"])
    api_router.include_router(
        project_generation_config.router,
        prefix="/project-generation-config",
        tags=["Project Generation Config"],
    )
    api_router.include_router(
        generation_config_rules.router,
        prefix="/generation-config-rules",
        tags=["Generation Config Rules"],
    )
    api_router.include_router(environments.router, prefix="/environments", tags=["Environments"])
    api_router.include_router(certificates.router, prefix="/certificates", tags=["Certificates"])
    api_router.include_router(test_files.router, prefix="/test-files", tags=["Test Files"])
    api_router.include_router(test_scenarios.router, prefix="/test-scenarios", tags=["Test Scenarios"])
    api_router.include_router(test_steps.router, prefix="/test-steps", tags=["Test Steps"])
    api_router.include_router(test_plans.router, prefix="/test-plans", tags=["Test Plans"])
    api_router.include_router(execution.router, prefix="/executions", tags=["Executions"])
    api_router.include_router(defect_bridge.router, prefix="/executions", tags=["Executions"])
    api_router.include_router(test_suites.router, prefix="/test-suites", tags=["Test Suites"])
    api_router.include_router(scheduled_tasks.router, prefix="/scheduled-tasks", tags=["Scheduled Tasks"])
    api_router.include_router(
        ai_scenario_generate.router,
        prefix="/ai/generate-scenario",
        tags=["AI Generate Scenario"],
    )


__all__ = ["register_api_testing_routes"]
