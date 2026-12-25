"""兼容再导出：已下沉至 `app.modules.test_management.ai_adapter`"""

from app.modules.test_management.ai_adapter import (
    REQUIREMENT_KB_PROVIDER,
    REQUIREMENT_PROVIDER,
    register_test_management_ai_adapters,
)

__all__ = ["REQUIREMENT_PROVIDER", "REQUIREMENT_KB_PROVIDER", "register_test_management_ai_adapters"]
