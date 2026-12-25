"""项目管理域模块包（Phase 0 先行提供 facade 契约）"""

from app.core.module_registry import ModuleManifest

MODULE_MANIFEST = ModuleManifest(
    code="projects",
    name="项目管理",
    version="1.0.0",
    required=False,
    depends_on=("infra", "iam"),
    optional_depends_on=("config_center", "notification_center", "ai_platform"),
)

__all__ = ["MODULE_MANIFEST"]
