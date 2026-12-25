"""兼容再导出：知识源提供器已分别下沉至 test_management / work_items / ai_platform"""

from app.modules.ai_platform.adapters.builtin_providers import (
    CODE_REPO_KB_PROVIDER,
    SCOPE_MEMORY_KB_PROVIDER,
)
from app.modules.test_management.ai_adapter import REQUIREMENT_KB_PROVIDER
from app.modules.work_items.ai_adapter import DEFECT_KB_PROVIDER

ALL_NOVADEV_KB_PROVIDERS = (
    REQUIREMENT_KB_PROVIDER,
    DEFECT_KB_PROVIDER,
    SCOPE_MEMORY_KB_PROVIDER,
    CODE_REPO_KB_PROVIDER,
)

__all__ = [
    "REQUIREMENT_KB_PROVIDER",
    "DEFECT_KB_PROVIDER",
    "SCOPE_MEMORY_KB_PROVIDER",
    "CODE_REPO_KB_PROVIDER",
    "ALL_NOVADEV_KB_PROVIDERS",
]
