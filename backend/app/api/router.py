"""
API 路由入口

汇总所有 API 路由并挂载到主路由器
"""

from fastapi import APIRouter

from app.api.v1 import (
    auth,
    projects,
    users,
    health,
    execution,
    test_cases,
    test_suites,
    test_scenarios,
    test_steps,
    test_plans,
    certificates,
    documents,
    ai_generate,
    ai_review,
    settings_api,
    environments,
    versions,
    dashboard,
    execution_suites,
    requirement_docs,
    sys_admin,
    ui_test,
    ui_element_api,
    defects,
    defect_config,
    notifications,
    api_documents,
    test_files,
    ai_api_generate,
    project_generation_config,
    generation_config_rules,
    public,
    test_report_ai,
)

# 创建 v1 版本路由器
api_v1_router = APIRouter(prefix="/api/v1")

# 基础模块
api_v1_router.include_router(health.router, prefix="/health", tags=["Health"])
api_v1_router.include_router(auth.router, prefix="/auth", tags=["Auth"])
api_v1_router.include_router(users.router, prefix="/users", tags=["Users"])
api_v1_router.include_router(projects.router, prefix="/projects", tags=["Projects"])
api_v1_router.include_router(versions.router, prefix="/versions", tags=["Versions"])
api_v1_router.include_router(dashboard.router, prefix="/dashboard", tags=["Dashboard"])

# 测试资产
from app.api.v1 import api_asset, api_preset_scripts, api_sync
api_v1_router.include_router(api_asset.router, prefix="/api-assets", tags=["API Assets"])
api_v1_router.include_router(api_preset_scripts.router, prefix="/api-preset-scripts", tags=["API Preset Scripts"])
api_v1_router.include_router(api_sync.router, prefix="/api-sync", tags=["API Sync"])
api_v1_router.include_router(test_cases.router, prefix="/test-cases", tags=["Test Cases"])
api_v1_router.include_router(test_suites.router, prefix="/test-suites", tags=["Test Suites"])
api_v1_router.include_router(test_scenarios.router, prefix="/test-scenarios", tags=["Test Scenarios"])
api_v1_router.include_router(test_steps.router, prefix="/test-steps", tags=["Test Steps"])
api_v1_router.include_router(test_plans.router, prefix="/test-plans", tags=["Test Plans"])
api_v1_router.include_router(certificates.router, prefix="/certificates", tags=["Certificates"])
api_v1_router.include_router(test_files.router, prefix="/test-files", tags=["Test Files"])
# api_v1_router.include_router(test_execution.router, tags=["Test Execution"]) # File missing
api_v1_router.include_router(requirement_docs.router, prefix="/requirement-docs", tags=["Requirement Documents"])

# 执行
api_v1_router.include_router(execution.router, prefix="/executions", tags=["Executions"])

# 专项测试（SSE/ASR/E2EE 压测）
from app.api.v1 import specialized_testing
api_v1_router.include_router(
    specialized_testing.router, prefix="/specialized-testing", tags=["Specialized Testing"]
)

# AI 模块
api_v1_router.include_router(documents.router, prefix="/documents", tags=["Documents"])
api_v1_router.include_router(api_documents.router, prefix="/api-documents", tags=["API Documents"])
api_v1_router.include_router(ai_api_generate.router, prefix="/ai-api-generate", tags=["AI API Generate"])
api_v1_router.include_router(
    project_generation_config.router, prefix="/project-generation-config", tags=["Project Generation Config"]
)
api_v1_router.include_router(
    generation_config_rules.router, prefix="/generation-config-rules", tags=["Generation Config Rules"]
)
api_v1_router.include_router(ai_generate.router, prefix="/ai/generate", tags=["AI Generate"])
api_v1_router.include_router(ai_review.router, prefix="/ai/review", tags=["AI Review"])
# ai-work-testing 功能测试报告的 AI 结论/风险草稿（服务间直连，X-Internal-Secret 鉴权）
api_v1_router.include_router(test_report_ai.router, prefix="/test-report", tags=["Test Report AI"])

# AI 快速新建场景(自然语言意图 -> 接口编排方案,见 test_scenarios 模块的场景列表页入口)
from app.api.v1 import ai_scenario_generate
api_v1_router.include_router(
    ai_scenario_generate.router, prefix="/ai/generate-scenario", tags=["AI Generate Scenario"]
)
api_v1_router.include_router(ui_test.router, prefix="/ai/ui-test", tags=["AI UI Test"])
api_v1_router.include_router(ui_element_api.router, prefix="/ui-elements", tags=["UI-Elements"])

# Figma 设计稿采集 + UI 比对测试(挂在 UI 自动化测试模块下的子功能)
from app.api.v1 import ui_comparison
api_v1_router.include_router(ui_comparison.router, prefix="/ui-comparison", tags=["UI Comparison"])

# UI 自动化多端测试: Agent 注册/心跳/列表 + ui-worker(Midscene Worker)执行结果回调
# 路由实现放在 app/modules/ui_automation/（按领域组织的模块，见该包 __init__.py 说明），
# 这里只是全局注册点，不属于任何模块
from app.modules.ui_automation import api as ui_automation
api_v1_router.include_router(ui_automation.router, prefix="/ui-automation", tags=["UI Automation"])

# 独立 AI 平台统一模块（统一 LLM 网关管理、MCP、助手、Claude 会话台、Skill、Host Agent、终端、飞书私聊闭环）
from app.modules.ai_platform.router import ai_platform_api_router, mcp_rpc_router
api_v1_router.include_router(ai_platform_api_router, prefix="/ai-platform")
api_v1_router.include_router(mcp_rpc_router)

# 配置中心
api_v1_router.include_router(sys_admin.router, prefix="/sys", tags=["System Admin"])
api_v1_router.include_router(settings_api.router, prefix="/settings_api", tags=["Settings"])
api_v1_router.include_router(environments.router, prefix="/environments", tags=["Environments"])

# 执行套件
api_v1_router.include_router(execution_suites.router, prefix="/execution-suites", tags=["Execution Suites"])

# 定时任务
from app.api.v1 import scheduled_tasks
api_v1_router.include_router(scheduled_tasks.router, prefix="/scheduled-tasks", tags=["Scheduled Tasks"])

# 缺陷管理
api_v1_router.include_router(defects.router, prefix="/defects", tags=["Defects"])
api_v1_router.include_router(defect_config.router, prefix="/defects/config", tags=["Defect Config"])

# 站内通知
api_v1_router.include_router(notifications.router, prefix="/notifications", tags=["Notifications"])

# 免登录公开路由(独立文件+独立挂载,和其余全部要认证的业务路由分开,故意公开一目了然)
api_v1_router.include_router(public.router, prefix="/public", tags=["Public"])
