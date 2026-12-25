"""L0-B 统一配置与基础数据中心（config_center）"""

from app.core.module_registry import ModuleManifest
from app.modules.config_center.models import FeishuIntegrationConfig

MODULE_MANIFEST = ModuleManifest(
    code="config_center",
    name="统一配置与数据中心",
    version="1.0.0",
    required=True,
    depends_on=("infra", "iam"),
)

__all__ = ["MODULE_MANIFEST", "FeishuIntegrationConfig"]
