"""
NovaDev 宿主业务域 AI 适配器兼容聚合入口

各业务域 AI 适配器现已全部下沉至各自模块自主注册：
- `work_items` -> `app.modules.work_items.ai_adapter`
- `projects` -> `app.modules.projects.ai_adapter`
- `test_management` -> `app.modules.test_management.ai_adapter`
- `api_testing` -> `app.modules.api_testing.ai_adapter`
- `ai_platform` -> `app.modules.ai_platform.adapters.builtin_providers`

保留 `register_novadev_ai_domains()` 供历史单测与独立脚本一次性装配全部内置适配器。
"""

from __future__ import annotations

from app.modules.ai_platform.adapters.builtin_providers import (
    CODE_REPO_KB_PROVIDER,
    SCOPE_MEMORY_KB_PROVIDER,
    register_ai_platform_builtin_providers,
)
from app.modules.ai_platform.adapters.registry import DraftResourceHandler, domain_registry
from app.modules.ai_platform.adapters.testops_tools import execute_confirmed_intent, update_pending_intent
from app.modules.api_testing.ai_adapter import (
    EXECUTION_PROVIDER,
    SUITE_PROVIDER,
    TEST_PLAN_PROVIDER,
)
from app.modules.projects.ai_adapter import PROJECT_PROVIDER
from app.modules.test_management.ai_adapter import REQUIREMENT_KB_PROVIDER, REQUIREMENT_PROVIDER


def register_novadev_ai_domains(*, include_work_items: bool | None = None, force: bool = False) -> None:
    """兼容一次性注册全部 NovaDev 业务域适配器（生产环境由 ModuleRegistry 按模块开关注册）"""
    _ = force
    if include_work_items is None:
        from app.core.module_registry import module_registry

        include_work_items = (
            module_registry.is_enabled("work_items")
            if module_registry.get_manifest("work_items") is not None
            else True
        )

    register_ai_platform_builtin_providers()
    for provider in (PROJECT_PROVIDER, TEST_PLAN_PROVIDER, EXECUTION_PROVIDER, SUITE_PROVIDER, REQUIREMENT_PROVIDER):
        domain_registry.register_entity_provider(provider)
    domain_registry.register_kb_provider(REQUIREMENT_KB_PROVIDER)
    domain_registry.register_draft_handler(
        DraftResourceHandler(
            intent_type="trigger_test_plan",
            display_label="触发测试计划",
            validate_and_merge=update_pending_intent,
            execute_confirm=execute_confirmed_intent,
        )
    )
    if include_work_items:
        from app.modules.work_items.ai_adapter import DEFECT_KB_PROVIDER, DEFECT_PROVIDER

        domain_registry.register_entity_provider(DEFECT_PROVIDER)
        domain_registry.register_kb_provider(DEFECT_KB_PROVIDER)
        for intent_type, label in (("create_defect", "新建缺陷"), ("transition_defect", "缺陷状态流转")):
            domain_registry.register_draft_handler(
                DraftResourceHandler(
                    intent_type=intent_type,
                    display_label=label,
                    validate_and_merge=update_pending_intent,
                    execute_confirm=execute_confirmed_intent,
                )
            )


__all__ = [
    "register_novadev_ai_domains",
    "PROJECT_PROVIDER",
    "REQUIREMENT_PROVIDER",
    "REQUIREMENT_KB_PROVIDER",
    "TEST_PLAN_PROVIDER",
    "EXECUTION_PROVIDER",
    "SUITE_PROVIDER",
    "SCOPE_MEMORY_KB_PROVIDER",
    "CODE_REPO_KB_PROVIDER",
]
