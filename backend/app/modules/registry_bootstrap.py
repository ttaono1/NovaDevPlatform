"""
全平台模块注册装配入口（同时服务 main.py 与 worker_main.py）

全平台 12 个内置模块（4 个 L0 基础模块 + 7 个 L1 业务域（含 knowledge 系统知识库）+ 1 个 L2 AI 中台）已 100% 完成独立模块化，
全部由 ModuleRegistry 按 ENABLED_MODULES 统一驱动装配。
"""

from __future__ import annotations

from app.core.event_bus import event_bus
from app.core.module_registry import ModuleManifest, module_registry
from app.modules.ai_platform.manifest import MODULE_MANIFEST as AI_PLATFORM_MANIFEST
from app.modules.api_testing import MODULE_MANIFEST as API_TESTING_MANIFEST
from app.modules.config_center import MODULE_MANIFEST as CONFIG_CENTER_MANIFEST
from app.modules.iam import MODULE_MANIFEST as IAM_MANIFEST
from app.modules.knowledge import MODULE_MANIFEST as KNOWLEDGE_MANIFEST
from app.modules.infra import MODULE_MANIFEST as INFRA_MANIFEST
from app.modules.notification_center import MODULE_MANIFEST as NOTIFICATION_CENTER_MANIFEST
from app.modules.notification_center.facade import notification_center
from app.modules.projects import MODULE_MANIFEST as PROJECTS_MANIFEST
from app.modules.specialized_testing import MODULE_MANIFEST as SPECIALIZED_TESTING_MANIFEST
from app.modules.test_management import MODULE_MANIFEST as TEST_MANAGEMENT_MANIFEST
from app.modules.ui_testing import MODULE_MANIFEST as UI_TESTING_MANIFEST
from app.modules.work_items import MODULE_MANIFEST as WORK_ITEMS_MANIFEST

ALL_BUILTIN_MANIFESTS: tuple[ModuleManifest, ...] = (
    INFRA_MANIFEST,
    IAM_MANIFEST,
    CONFIG_CENTER_MANIFEST,
    NOTIFICATION_CENTER_MANIFEST,
    PROJECTS_MANIFEST,
    WORK_ITEMS_MANIFEST,
    TEST_MANAGEMENT_MANIFEST,
    API_TESTING_MANIFEST,
    UI_TESTING_MANIFEST,
    SPECIALIZED_TESTING_MANIFEST,
    AI_PLATFORM_MANIFEST,
    KNOWLEDGE_MANIFEST,
)


def register_all_modules(*, enabled_modules: str | None = None, reset: bool = False) -> set[str]:
    """注册全平台内置模块并解析 ENABLED_MODULES；reset=True 供单测安全切换开关"""
    if reset:
        from app.modules.config_center.section_registry import clear_config_sections
        from app.modules.infra.dashboard_registry import clear_dashboard_providers

        module_registry.clear()
        event_bus.clear()
        notification_center.clear_reminder_sources()
        notification_center.reset_default_providers()
        clear_dashboard_providers()
        clear_config_sections()
    for mf in ALL_BUILTIN_MANIFESTS:
        module_registry.register(mf)
    return module_registry.configure(enabled_modules)


__all__ = ["ALL_BUILTIN_MANIFESTS", "register_all_modules"]
