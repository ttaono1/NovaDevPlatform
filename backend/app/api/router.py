"""
API 路由入口

汇总尚未迁移的传统路由（`build_legacy_api_v1_router`）；
已完成模块化的域（`infra` / `work_items` / `ai_platform` 等）由 `ModuleRegistry.bootstrap_api` 独占挂载，杜绝重复路由。
"""

from fastapi import APIRouter

from app.api.v1 import (
    ai_api_generate,
    ai_generate,
    ai_review,
    ai_scenario_generate,
    api_asset,
    api_documents,
    api_preset_scripts,
    api_sync,
    auth,
    certificates,
    dashboard,
    documents,
    environments,
    execution,
    execution_suites,
    generation_config_rules,
    health,
    notifications,
    project_generation_config,
    projects,
    public,
    requirement_docs,
    scheduled_tasks,
    settings_api,
    specialized_testing,
    sys_admin,
    test_cases,
    test_files,
    test_plans,
    test_report_ai,
    test_scenarios,
    test_steps,
    test_suites,
    ui_comparison,
    ui_element_api,
    ui_test,
    users,
    versions,
)
from app.modules.ui_automation import api as ui_automation


def build_legacy_api_v1_router() -> APIRouter:
    """构建全新的 v1 路由器并挂载尚未迁入 ModuleRegistry 的既有路由"""
    router = APIRouter(prefix="/api/v1")

    # 基础模块
    router.include_router(health.router, prefix="/health", tags=["Health"])
    router.include_router(auth.router, prefix="/auth", tags=["Auth"])
    router.include_router(users.router, prefix="/users", tags=["Users"])
    router.include_router(projects.router, prefix="/projects", tags=["Projects"])
    router.include_router(versions.router, prefix="/versions", tags=["Versions"])
    router.include_router(dashboard.router, prefix="/dashboard", tags=["Dashboard"])

    # 测试资产与接口测试
    router.include_router(api_asset.router, prefix="/api-assets", tags=["API Assets"])
    router.include_router(api_preset_scripts.router, prefix="/api-preset-scripts", tags=["API Preset Scripts"])
    router.include_router(api_sync.router, prefix="/api-sync", tags=["API Sync"])
    router.include_router(test_cases.router, prefix="/test-cases", tags=["Test Cases"])
    router.include_router(test_suites.router, prefix="/test-suites", tags=["Test Suites"])
    router.include_router(test_scenarios.router, prefix="/test-scenarios", tags=["Test Scenarios"])
    router.include_router(test_steps.router, prefix="/test-steps", tags=["Test Steps"])
    router.include_router(test_plans.router, prefix="/test-plans", tags=["Test Plans"])
    router.include_router(certificates.router, prefix="/certificates", tags=["Certificates"])
    router.include_router(test_files.router, prefix="/test-files", tags=["Test Files"])
    router.include_router(requirement_docs.router, prefix="/requirement-docs", tags=["Requirement Documents"])
    router.include_router(execution.router, prefix="/executions", tags=["Executions"])
    router.include_router(specialized_testing.router, prefix="/specialized-testing", tags=["Specialized Testing"])

    # AI 生成/评审（测试管理与接口测试域）
    router.include_router(documents.router, prefix="/documents", tags=["Documents"])
    router.include_router(api_documents.router, prefix="/api-documents", tags=["API Documents"])
    router.include_router(ai_api_generate.router, prefix="/ai-api-generate", tags=["AI API Generate"])
    router.include_router(
        project_generation_config.router, prefix="/project-generation-config", tags=["Project Generation Config"]
    )
    router.include_router(
        generation_config_rules.router, prefix="/generation-config-rules", tags=["Generation Config Rules"]
    )
    router.include_router(ai_generate.router, prefix="/ai/generate", tags=["AI Generate"])
    router.include_router(ai_review.router, prefix="/ai/review", tags=["AI Review"])
    router.include_router(test_report_ai.router, prefix="/test-report", tags=["Test Report AI"])
    router.include_router(ai_scenario_generate.router, prefix="/ai/generate-scenario", tags=["AI Generate Scenario"])

    # UI 自动化与视觉比对
    router.include_router(ui_test.router, prefix="/ai/ui-test", tags=["AI UI Test"])
    router.include_router(ui_element_api.router, prefix="/ui-elements", tags=["UI-Elements"])
    router.include_router(ui_comparison.router, prefix="/ui-comparison", tags=["UI Comparison"])
    router.include_router(ui_automation.router, prefix="/ui-automation", tags=["UI Automation"])

    # 配置与系统管理
    router.include_router(sys_admin.router, prefix="/sys", tags=["System Admin"])
    router.include_router(settings_api.router, prefix="/settings_api", tags=["Settings"])
    router.include_router(environments.router, prefix="/environments", tags=["Environments"])
    router.include_router(execution_suites.router, prefix="/execution-suites", tags=["Execution Suites"])
    router.include_router(scheduled_tasks.router, prefix="/scheduled-tasks", tags=["Scheduled Tasks"])
    router.include_router(notifications.router, prefix="/notifications", tags=["Notifications"])
    router.include_router(public.router, prefix="/public", tags=["Public"])

    return router


# 兼容直接导入 api_v1_router 的旧引用
api_v1_router = build_legacy_api_v1_router()
