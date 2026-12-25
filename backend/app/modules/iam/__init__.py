"""L0-A 租户、账号、组织与统一权限中心（iam，Phase 2A 深度升级）"""

from app.core.module_registry import ModuleManifest

MODULE_MANIFEST = ModuleManifest(
    code="iam",
    name="租户账号与权限中心",
    version="1.0.0",
    required=True,
    depends_on=("infra",),
)

__all__ = ["MODULE_MANIFEST"]
