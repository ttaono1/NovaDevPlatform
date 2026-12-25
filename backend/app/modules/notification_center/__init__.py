"""独立通知中心模块（L0-C）"""

from app.core.module_registry import ModuleManifest
from app.modules.notification_center.facade import (
    notification_center,
    register_channel_provider,
    register_reminder_source,
)

MODULE_MANIFEST = ModuleManifest(
    code="notification_center",
    name="通知中心",
    version="1.0.0",
    required=True,
    depends_on=("infra", "iam", "config_center"),
)

__all__ = [
    "MODULE_MANIFEST",
    "notification_center",
    "register_channel_provider",
    "register_reminder_source",
]
