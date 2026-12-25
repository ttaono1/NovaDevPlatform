"""
NovaDev 宿主业务域 AI 适配器统一注册入口（IoC 依赖反转）

依赖方向：NovaDev 业务宿主 ──register()──▶ ai_platform.adapters.registry（纯中台空注册表）
- AI 平台核心本身不写死任何「缺陷 / 需求 / 测试计划 / 项目」业务名词；
- NovaDev 启动时调用 `register_novadev_ai_domains()` 自动把本平台默认业务域注册进去；
- 未来新增项目计划、Wiki 文档等模块，或换其他宿主系统复用 ai_platform 时，只需在各自宿主侧注册，AI 中台核心零改动。
"""

from __future__ import annotations

from app.domains.ai_adapters.kb_providers import (
    CODE_REPO_KB_PROVIDER,
    REQUIREMENT_KB_PROVIDER,
    SCOPE_MEMORY_KB_PROVIDER,
)
from app.domains.ai_adapters.project_adapter import PROJECT_PROVIDER
from app.domains.ai_adapters.requirement_adapter import REQUIREMENT_PROVIDER
from app.domains.ai_adapters.test_plan_adapter import (
    EXECUTION_PROVIDER,
    SUITE_PROVIDER,
    TEST_PLAN_PROVIDER,
)
from app.modules.ai_platform.adapters.registry import DraftResourceHandler, domain_registry
from app.modules.ai_platform.adapters.testops_tools import execute_confirmed_intent, update_pending_intent

_REGISTERED = False


def register_novadev_ai_domains(*, include_work_items: bool | None = None, force: bool = False) -> None:
    """
    注册尚未迁出为独立模块的其他宿主域 AI 适配器；
    - 由 ai_platform.manifest 调用时显式传 include_work_items=False（work_items 由自身按开关注册）；
    - 由旧脚本/单测直接无参调用时，兼容包含 work_items 适配器（除非已显式在 ModuleRegistry 中关闭 work_items）。
    """
    global _REGISTERED
    if _REGISTERED and not force:
        if include_work_items is True:
            from app.modules.work_items.ai_adapter import DEFECT_KB_PROVIDER, DEFECT_PROVIDER

            domain_registry.register_entity_provider(DEFECT_PROVIDER)
            domain_registry.register_kb_provider(DEFECT_KB_PROVIDER)
        return

    if include_work_items is None:
        from app.core.module_registry import module_registry

        include_work_items = (
            module_registry.is_enabled("work_items")
            if module_registry.get_manifest("work_items") is not None
            else True
        )

    providers: list = [
        PROJECT_PROVIDER,
        TEST_PLAN_PROVIDER,
        EXECUTION_PROVIDER,
        SUITE_PROVIDER,
        REQUIREMENT_PROVIDER,
    ]
    kb_providers: list = [
        REQUIREMENT_KB_PROVIDER,
        SCOPE_MEMORY_KB_PROVIDER,
        CODE_REPO_KB_PROVIDER,
    ]
    draft_items: list[tuple[str, str]] = [
        ("trigger_test_plan", "触发测试计划"),
        ("dispatch_claude_batch", "派发 Claude 批量执行"),
        ("propose_scope_memory", "新增项目记忆"),
    ]

    if include_work_items:
        from app.modules.work_items.ai_adapter import DEFECT_KB_PROVIDER, DEFECT_PROVIDER

        providers.insert(0, DEFECT_PROVIDER)
        kb_providers.insert(1, DEFECT_KB_PROVIDER)
        draft_items = [("create_defect", "新建缺陷"), ("transition_defect", "缺陷状态流转")] + draft_items

    for provider in providers:
        domain_registry.register_entity_provider(provider)

    for intent_type, label in draft_items:
        domain_registry.register_draft_handler(
            DraftResourceHandler(
                intent_type=intent_type,
                display_label=label,
                validate_and_merge=update_pending_intent,
                execute_confirm=execute_confirmed_intent,
            )
        )

    for kb_provider in kb_providers:
        domain_registry.register_kb_provider(kb_provider)

    _REGISTERED = True


__all__ = ["register_novadev_ai_domains"]
