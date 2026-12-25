"""
全平台模块注册装配入口（同时服务 main.py 与 worker_main.py）

注册 L0（4 基础模块）+ L1（6 业务模块，未迁移域采用轻量 bridge manifest 占位）+ L2（ai_platform），
确保 GET /api/v1/system/modules 从 Phase 0 第一天起返回全量准确的模块视图，且 ENABLED_MODULES 真实生效。
"""

from __future__ import annotations

from app.core.event_bus import event_bus
from app.core.module_registry import ModuleManifest, module_registry
from app.modules.ai_platform.manifest import MODULE_MANIFEST as AI_PLATFORM_MANIFEST
from app.modules.config_center import MODULE_MANIFEST as CONFIG_CENTER_MANIFEST
from app.modules.iam import MODULE_MANIFEST as IAM_MANIFEST
from app.modules.infra import MODULE_MANIFEST as INFRA_MANIFEST
from app.modules.notification_center import MODULE_MANIFEST as NOTIFICATION_CENTER_MANIFEST
from app.modules.notification_center.facade import notification_center
from app.modules.projects import MODULE_MANIFEST as PROJECTS_MANIFEST
from app.modules.work_items import MODULE_MANIFEST as WORK_ITEMS_MANIFEST

# 尚未进入迁移阶段的既有业务域轻量 bridge manifest（供 /system/modules 完整展示与前置校验）
TEST_MANAGEMENT_MANIFEST = ModuleManifest(
    code="test_management",
    name="测试管理",
    version="1.0.0",
    depends_on=("infra", "iam"),
    optional_depends_on=("projects", "work_items", "ai_platform"),
)
API_TESTING_MANIFEST = ModuleManifest(
    code="api_testing",
    name="接口自动化测试",
    version="1.0.0",
    depends_on=("infra", "iam"),
    optional_depends_on=("projects", "work_items", "ai_platform"),
)
UI_TESTING_MANIFEST = ModuleManifest(
    code="ui_testing",
    name="UI 自动化与视觉比对",
    version="1.0.0",
    depends_on=("infra", "iam"),
    optional_depends_on=("projects", "work_items", "ai_platform"),
)
SPECIALIZED_TESTING_MANIFEST = ModuleManifest(
    code="specialized_testing",
    name="专项测试",
    version="1.0.0",
    menu_parent="test_management",
    depends_on=("infra", "iam"),
    optional_depends_on=("projects", "ai_platform"),
)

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
)


def register_all_modules(*, enabled_modules: str | None = None, reset: bool = False) -> set[str]:
    """注册全平台内置模块并解析 ENABLED_MODULES；reset=True 供单测安全切换开关"""
    if reset:
        module_registry.clear()
        event_bus.clear()
        notification_center.clear_reminder_sources()
        notification_center.unregister_channel_provider("feishu_dm")
    for mf in ALL_BUILTIN_MANIFESTS:
        module_registry.register(mf)
    return module_registry.configure(enabled_modules)


__all__ = ["ALL_BUILTIN_MANIFESTS", "register_all_modules"]
