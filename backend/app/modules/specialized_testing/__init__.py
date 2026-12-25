"""
专项测试域模块入口（specialized_testing）

封装 SSE 流式压测 / 离线 ASR 压测 / E2EE 加解密与接口规范管理；
由 ModuleRegistry 按 ENABLED_MODULES 独占挂载 `/api/v1/specialized-testing`，0 破坏保留原有 URL。
"""

from __future__ import annotations

from fastapi import APIRouter

from app.core.module_registry import ModuleManifest


def _register_routes(api_router: APIRouter) -> None:
    from app.modules.specialized_testing.api import router as specialized_router

    api_router.include_router(
        specialized_router,
        prefix="/specialized-testing",
        tags=["Specialized Testing"],
    )


MODULE_MANIFEST = ModuleManifest(
    code="specialized_testing",
    name="专项测试",
    version="1.0.0",
    required=False,
    menu_parent="test_management",
    depends_on=("infra", "iam"),
    optional_depends_on=("projects", "ai_platform"),
    register_routes=_register_routes,
)

__all__ = ["MODULE_MANIFEST"]
