"""兼容再导出：已下沉至 `app.modules.api_testing.ai_adapter`"""

from app.modules.api_testing.ai_adapter import (
    EXECUTION_PROVIDER,
    SUITE_PROVIDER,
    TEST_PLAN_PROVIDER,
    register_api_testing_ai_adapters,
)

__all__ = ["TEST_PLAN_PROVIDER", "EXECUTION_PROVIDER", "SUITE_PROVIDER", "register_api_testing_ai_adapters"]
